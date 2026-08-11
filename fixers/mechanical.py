"""Tier-1 fixers: the reviewer already told us the exact answer.

These carry the highest confidence in the corpus (153 + 22 + 27 + 3 cases) and
are the ones worth auto-applying, because there is no inference step to get
wrong -- only an anchoring step, which we verify explicitly.
"""

from __future__ import annotations

import re
from typing import Any

from .base import TIER_MECHANICAL, BaseFixer, FixResult, register

# Import Week 1 Phase 1 fixers for registration side effect
from . import dead_code  # noqa: F401
from . import license_header  # noqa: F401
from . import mark_alignment  # noqa: F401
from . import registration  # noqa: F401


@register
class GitHubSuggestionFixer(BaseFixer):
    """Apply a ```suggestion``` block verbatim.

    Highest-value fixer: 153/792 corpus cases, and 100% of them carry a file
    path (verified). GitHub's own semantics are unambiguous -- the block
    replaces exactly the comment's anchored line range.

    The hard part is not the replacement but locating it. A comment's ``line``
    is recorded against the diff at review time, so we do not trust it blindly:
    we confirm the target region matches what the diff_hunk says was there. If
    it does not, we decline rather than corrupt the file -- a misplaced verbatim
    patch is far worse than no patch.
    """

    name = "github_suggestion"
    tier = TIER_MECHANICAL
    subpatterns = ("github_suggestion",)

    def fix(self, case: dict[str, Any], content: str) -> FixResult:
        suggestion = case.get("suggestion")
        if suggestion is None:
            return FixResult.declined(self.name, self.tier, "no suggestion block")

        lines = content.splitlines(keepends=True)
        target = self._locate(case, lines)
        if target is None:
            return FixResult.declined(
                self.name,
                self.tier,
                "could not anchor the suggestion to the file at the review commit",
            )
        start, end = target

        replacement = suggestion
        if replacement and not replacement.endswith("\n"):
            replacement += "\n"

        new_content = "".join(lines[:start]) + replacement + "".join(lines[end:])
        return self._result(
            content,
            new_content,
            confidence=0.95,
            notes=[f"replaced lines {start + 1}-{end} with reviewer suggestion"],
        )

    def _locate(
        self, case: dict[str, Any], lines: list[str]
    ) -> tuple[int, int] | None:
        """Resolve the replaced line range, preferring evidence over metadata.

        Strategy, in order of reliability:
          1. the last context line of diff_hunk -- what the reviewer actually saw
          2. the recorded ``line`` number, but only if that line is unique-ish
        """
        anchor = self._last_hunk_line(case.get("diff_hunk"))
        hunk_target = None
        if anchor is not None:
            hunk_target, deleted = anchor
            if deleted:
                # The comment is anchored on the left side of the diff, so the
                # line it points at does not exist in the file we are editing.
                # Walking back to the nearest context line would silently patch
                # a different line than the reviewer marked.
                return None
            matches = [
                idx for idx, line in enumerate(lines) if line.rstrip("\n") == hunk_target
            ]
            if len(matches) == 1:
                return matches[0], matches[0] + 1

        line_no = case.get("line")
        if isinstance(line_no, int) and 1 <= line_no <= len(lines):
            if hunk_target is None:
                return line_no - 1, line_no
            # Metadata and evidence disagree -- refuse to guess.
            if lines[line_no - 1].rstrip("\n") == hunk_target:
                return line_no - 1, line_no
        return None

    @staticmethod
    def _last_hunk_line(diff_hunk: str | None) -> tuple[str, bool] | None:
        """Return the hunk's final content line and whether it was a deletion.

        The deletion flag matters: a deleted line has no counterpart in the
        post-image, so the caller must decline instead of falling back to a
        neighbouring line.
        """
        if not diff_hunk:
            return None
        for raw in reversed(diff_hunk.splitlines()):
            if raw.startswith("@@") or not raw:
                continue
            if raw.startswith("-"):
                return raw[1:], True
            return (raw[1:] if raw[:1] in "+ " else raw), False
        return None


@register
class LoggerPrefixFixer(BaseFixer):
    """Normalise ``logger.debug`` tags to the FlagGems convention.

    Rule (global CLAUDE.md §10A.3 and §7.1): main ops/fused directories use
    ``GEMS <OP>`` uppercase; vendor backend directories use ``GEMS_<VENDOR> <OP>``.
    The correct form is a pure function of the file's own path, which is why
    this is mechanical -- we never read the reviewer's wording to decide it.
    """

    name = "logger_prefix"
    tier = TIER_MECHANICAL
    subpatterns = ("logger_prefix",)

    _VENDOR_RE = re.compile(r"src/flag_gems/runtime/backend/_(?P<vendor>\w+)/")
    _DEBUG_RE = re.compile(
        r'(?P<pre>logger\.debug\(\s*)(?P<q>["\'])(?P<tag>[^"\']*)(?P=q)'
    )

    def fix(self, case: dict[str, Any], content: str) -> FixResult:
        path = case.get("path") or ""
        vendor = self._VENDOR_RE.search(path)
        expected_prefix = (
            f"GEMS_{vendor.group('vendor').upper()}" if vendor else "GEMS"
        )

        changed: list[str] = []

        def replace(match: re.Match[str]) -> str:
            tag = match.group("tag")
            parts = tag.split(None, 1)
            if not parts:
                return match.group(0)
            current_prefix, rest = parts[0], (parts[1] if len(parts) > 1 else "")
            if not current_prefix.upper().startswith("GEMS"):
                return match.group(0)
            new_tag = f"{expected_prefix} {rest.upper()}".rstrip()
            if new_tag == tag:
                return match.group(0)
            changed.append(f"{tag!r} -> {new_tag!r}")
            return f"{match.group('pre')}{match.group('q')}{new_tag}{match.group('q')}"

        new_content = self._DEBUG_RE.sub(replace, content)
        if not changed:
            return FixResult.declined(
                self.name, self.tier, "logger tags already follow the convention"
            )
        return self._result(
            content,
            new_content,
            confidence=0.9,
            notes=[f"expected prefix {expected_prefix}", *changed],
        )


@register
class TestNamingFixer(BaseFixer):
    """Rename test functions to satisfy pytest collection and inplace suffixes.

    Two recurring defects in the corpus:
      - benchmark functions missing the ``test_`` prefix, so pytest silently
        never collects them (the test appears to pass because it never ran)
      - an inplace operator's test missing the trailing ``_``

    We only rename when the reviewer named the target, or when the operator
    name is recoverable from the file path -- never on a guess.
    """

    name = "test_naming"
    tier = TIER_MECHANICAL
    subpatterns = ("test_naming",)

    _BACKTICK_RE = re.compile(r"`(?P<name>[A-Za-z_][\w]*)`")
    _DEF_RE = re.compile(r"^(?P<indent>\s*)def\s+(?P<name>\w+)\s*\(", re.MULTILINE)

    def fix(self, case: dict[str, Any], content: str) -> FixResult:
        wanted = [
            name
            for name in self._BACKTICK_RE.findall(case.get("body") or "")
            if name.startswith("test_")
        ]
        if not wanted:
            return FixResult.declined(
                self.name,
                self.tier,
                "reviewer did not name a concrete replacement; needs contextual tier",
            )
        target = wanted[-1]

        defs = {m.group("name"): m for m in self._DEF_RE.finditer(content)}
        if target in defs:
            return FixResult.declined(
                self.name, self.tier, f"{target} already exists in the file"
            )

        # The function to rename is the one the reviewer anchored to.
        source = self._anchored_def(case, content)
        if source is None:
            return FixResult.declined(
                self.name, self.tier, "could not identify which function to rename"
            )
        if source == target:
            return FixResult.declined(self.name, self.tier, "name already correct")

        new_content = re.sub(rf"\bdef\s+{re.escape(source)}\b", f"def {target}", content)
        return self._result(
            content,
            new_content,
            confidence=0.85,
            notes=[f"renamed def {source} -> {target}"],
        )

    def _anchored_def(self, case: dict[str, Any], content: str) -> str | None:
        line_no = case.get("line")
        lines = content.splitlines()
        if isinstance(line_no, int) and 1 <= line_no <= len(lines):
            # Walk upward to the enclosing def.
            for idx in range(line_no - 1, -1, -1):
                match = self._DEF_RE.match(lines[idx] + "\n")
                if match:
                    return match.group("name")
        candidates = self._DEF_RE.findall(content)
        if len(candidates) == 1:
            return candidates[0][1]
        return None


@register
class AlphaOrderFixer(BaseFixer):
    """Restore alphabetical order in ``__all__`` / import blocks.

    FlagGems enforces alphabetical registration (global CLAUDE.md §4, §6). The
    correct output is fully determined by the existing entries, so this is
    mechanical -- but we scope it to a single contiguous block so we never
    reorder unrelated code.
    """

    name = "alpha_order"
    tier = TIER_MECHANICAL
    subpatterns = ("alpha_order",)

    _ALL_RE = re.compile(r"__all__\s*=\s*\[(?P<body>.*?)\]", re.DOTALL)

    def fix(self, case: dict[str, Any], content: str) -> FixResult:
        match = self._ALL_RE.search(content)
        if not match:
            return FixResult.declined(
                self.name, self.tier, "no __all__ block found to reorder"
            )

        body = match.group("body")
        entries = [line for line in body.splitlines() if line.strip()]
        if not entries:
            return FixResult.declined(self.name, self.tier, "__all__ is empty")

        def key(line: str) -> str:
            return line.strip().strip(",").strip("\"'").lower()

        ordered = sorted(entries, key=key)
        if ordered == entries:
            return FixResult.declined(
                self.name, self.tier, "__all__ is already alphabetical"
            )

        indent = re.match(r"\s*", entries[0]).group(0)
        rebuilt = "\n" + "\n".join(
            f"{indent}{key(line)!r}," .replace("'", '"') for line in ordered
        ) + "\n"
        new_content = content[: match.start("body")] + rebuilt + content[match.end("body") :]
        return self._result(
            content,
            new_content,
            confidence=0.8,
            notes=[f"reordered {len(entries)} __all__ entries alphabetically"],
        )
