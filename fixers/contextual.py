"""Tier-2 fixers: inferable from the repo, but only with the right context read.

These cover the registration/export/device-API families (mark_alignment 30,
import_export 23, yaml_registration 14, device_api 4). They are *not* auto-
accepted on a clean patch alone -- the verification gate must pass, because an
anchoring mistake here produces code that imports but silently never dispatches
(global CLAUDE.md §7.1 "dead registration").
"""

from __future__ import annotations

import re
from typing import Any

from .base import TIER_CONTEXTUAL, BaseFixer, FixResult, register


@register
class DeviceApiFixer(BaseFixer):
    """Replace NVIDIA-only device checks with the backend-neutral form.

    FlagGems must build on non-NVIDIA chips, so ``is_cuda`` / ``torch.cuda.*``
    in operator code is a portability defect (global CLAUDE.md §6, §10A.4
    "backend 兼容", 112 review comments). The replacement is well-defined, but
    it is contextual rather than mechanical because the surrounding expression
    decides which form applies.
    """

    name = "device_api"
    tier = TIER_CONTEXTUAL
    subpatterns = ("device_api",)

    _PATTERNS = (
        (re.compile(r"\btorch\.cuda\.is_available\(\)"), 'flag_gems.device == "cuda"'),
        (re.compile(r"(?P<obj>\b[\w.]+)\.is_cuda\b"), r'\g<obj>.device.type == "cuda"'),
    )

    def fix(self, case: dict[str, Any], content: str) -> FixResult:
        new_content = content
        notes: list[str] = []
        for pattern, replacement in self._PATTERNS:
            new_content, count = pattern.subn(replacement, new_content)
            if count:
                notes.append(f"{pattern.pattern} -> {replacement} ({count}x)")
        if not notes:
            return FixResult.declined(
                self.name, self.tier, "no NVIDIA-only device check present"
            )
        return self._result(content, new_content, confidence=0.7, notes=notes)


@register
class ImportExportFixer(BaseFixer):
    """Add a missing export to ``__all__`` in an ops ``__init__.py``.

    Corpus pattern: the function exists but was never exported, so the operator
    is unreachable (386 "operator registration missing" comments overall). We
    only act when the reviewer named the symbol and it is genuinely absent --
    and we insert in alphabetical position to avoid a second review round.
    """

    name = "import_export"
    tier = TIER_CONTEXTUAL
    subpatterns = ("import_export",)

    _BACKTICK_RE = re.compile(r"`(?P<name>[A-Za-z_][\w]*)`")
    _ALL_RE = re.compile(r"__all__\s*=\s*\[(?P<body>.*?)\]", re.DOTALL)

    def fix(self, case: dict[str, Any], content: str) -> FixResult:
        if "__all__" not in content:
            return FixResult.declined(
                self.name, self.tier, "file has no __all__ to extend"
            )
        names = self._BACKTICK_RE.findall(case.get("body") or "")
        if not names:
            return FixResult.declined(
                self.name, self.tier, "reviewer did not name the missing symbol"
            )

        match = self._ALL_RE.search(content)
        if not match:
            return FixResult.declined(self.name, self.tier, "__all__ not parseable")
        body = match.group("body")

        missing = [
            name
            for name in dict.fromkeys(names)
            if not re.search(rf'["\']{re.escape(name)}["\']', body)
        ]
        if not missing:
            return FixResult.declined(
                self.name, self.tier, "named symbols are already exported"
            )

        entries = [line for line in body.splitlines() if line.strip()]
        if not entries:
            return FixResult.declined(self.name, self.tier, "__all__ is empty")
        indent = re.match(r"\s*", entries[0]).group(0)

        def sort_key(line: str) -> str:
            return line.strip().strip(",").strip("\"'").lower()

        for name in missing:
            entries.append(f'{indent}"{name}",')
        entries.sort(key=sort_key)

        rebuilt = "\n" + "\n".join(entries) + "\n"
        new_content = (
            content[: match.start("body")] + rebuilt + content[match.end("body") :]
        )
        return self._result(
            content,
            new_content,
            confidence=0.65,
            notes=[f"exported {', '.join(missing)} in alphabetical position"],
        )


# MarkAlignmentFixer moved to mechanical tier (Week 1 Phase 1)
# See fixers/mark_alignment.py
