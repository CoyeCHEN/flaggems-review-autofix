"""Static gates that run before any GPU time is spent.

Ordering is by cost, not by importance: a patch that does not parse cannot be
right, and finding that out costs milliseconds instead of the ~20 minutes the
five pytest rounds take. Every gate here is blocking.

Four of these mirror gates that already existed in the prototype ``verify.py``
(scope / syntax / pre-commit / message). Three are new and close gaps that the
prototype would have let through:

  G2b yaml_order   ``operators.yaml`` is ~10k lines and the registration fixer
                   edits it. §10A.3 requires alphabetical order, and yaml sort
                   problems are the 7th most common review complaint (94 hits in
                   the review PDF). ``ast.parse`` obviously cannot see this.
  G1b attribution  every diff hunk must trace back to a review comment. Without
                   this the pipeline would launder "while I was in there" edits,
                   which is precisely what ``scope_unrelated_change`` comments
                   complain about.
  G1c test_deletion deleting a failing test is the cheapest way to make a gate
                   go green, and global CLAUDE.md §2.4 forbids it outright. A
                   test function may be added or renamed, never removed, unless a
                   comment explicitly asked for the removal.
"""

from __future__ import annotations

import ast
import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

import yaml

# Global infrastructure a review fix must never touch (§10A.3: operator-scoped
# diffs only).
FORBIDDEN_PREFIXES = (
    ".github/",
    "pyproject.toml",
    "setup.py",
    "setup.sh",
    "requirements",
    "conf/config.yaml",
)

# Fails the CLA check upstream (§10.0). Kept narrower than a general "ai" match
# so that a legitimate mention of, say, `generated_shapes` does not trip it.
AI_ATTRIBUTION_RE = re.compile(
    r"co[-\s]?authored[-\s]?by|generated[-\s]?(?:by|with)\s+\S*(?:claude|copilot|gpt|ai)"
    r"|🤖",
    re.IGNORECASE,
)

# "@@ -a,b +c,d @@"
_HUNK_RE = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@")

_REMOVAL_RE = re.compile(r"^-\s*def\s+(test_[A-Za-z0-9_]+)")
_ADDITION_RE = re.compile(r"^\+\s*def\s+(test_[A-Za-z0-9_]+)")


@dataclass
class GateResult:
    name: str
    passed: bool
    detail: str
    blocking: bool = True


@dataclass
class CheapReport:
    gates: list[GateResult] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        return all(g.passed for g in self.gates if g.blocking)

    def add(self, name: str, passed: bool, detail: str, blocking: bool = True) -> None:
        self.gates.append(GateResult(name, passed, detail, blocking))

    def to_dict(self) -> dict[str, Any]:
        return {
            "passed": self.passed,
            "gates": [
                {
                    "name": g.name,
                    "passed": g.passed,
                    "blocking": g.blocking,
                    "detail": g.detail,
                }
                for g in self.gates
            ],
        }


def _run(cmd: list[str], cwd: Path, timeout: int = 600) -> subprocess.CompletedProcess:
    return subprocess.run(
        cmd, cwd=cwd, capture_output=True, text=True, timeout=timeout
    )


def _git(repo: Path, *args: str) -> str:
    return _run(["git", *args], repo).stdout


def gate_scope(
    report: CheapReport, repo: Path, expected: set[str], base: str
) -> None:
    """The diff must be exactly the files the comments pointed at -- no drift.

    Narrower than the six-file rule in existing_impl_pipeline.py:341 on purpose:
    same intent (operator-scoped diff), different shape, because a review fix
    has no fixed file count.
    """
    changed = {
        line for line in _git(repo, "diff", "--name-only", base, "--").splitlines() if line
    }
    untracked = {
        line
        for line in _git(repo, "ls-files", "--others", "--exclude-standard").splitlines()
        if line
    }
    actual = changed | untracked

    forbidden = sorted(
        p for p in actual if any(p.startswith(f) for f in FORBIDDEN_PREFIXES)
    )
    if forbidden:
        report.add("scope/infra", False, f"touches global infrastructure: {forbidden}")
        return

    extra = sorted(actual - expected)
    missing = sorted(expected - actual)
    if extra or missing:
        report.add(
            "scope/exact",
            False,
            f"diff drifted from the comments' files; extra={extra}, missing={missing}",
        )
        return
    report.add("scope/exact", True, f"diff is exactly {sorted(actual)}")


def gate_hunk_attribution(
    report: CheapReport,
    repo: Path,
    base: str,
    claimed: dict[str, list[tuple[int, int]]],
) -> None:
    """Every changed hunk must be claimed by some applied fix.

    ``claimed`` maps a path to the post-image line ranges the fixers say they
    touched. A hunk nobody claims is an unattributed edit: it may be harmless,
    but it is exactly what a ``scope_unrelated_change`` review comment objects
    to, and it must not ride along under the cover of a green gate.
    """
    orphans: list[str] = []
    for path in sorted(claimed):
        diff = _git(repo, "diff", "--unified=0", base, "--", path)
        ranges = claimed.get(path, [])
        for line in diff.splitlines():
            match = _HUNK_RE.match(line)
            if not match:
                continue
            start = int(match.group(1))
            length = 1 if match.group(2) is None else int(match.group(2))
            end = start + max(length, 1) - 1
            if not any(start <= hi and end >= lo for lo, hi in ranges):
                orphans.append(f"{path}:{start}-{end}")
    if orphans:
        report.add(
            "scope/attribution",
            False,
            "hunks not traceable to any review comment: " + ", ".join(orphans[:12]),
        )
    else:
        report.add(
            "scope/attribution", True, "every hunk traces to an applied review fix"
        )


def gate_no_test_deletion(
    report: CheapReport, repo: Path, base: str, allow_deletions: Iterable[str] = ()
) -> None:
    """Removing a test is the cheapest way to fake a green gate. §2.4 forbids it."""
    allowed = set(allow_deletions)
    removed: list[str] = []
    diff = _git(repo, "diff", base, "--", "tests/", "benchmark/")
    added = {m.group(1) for m in (_ADDITION_RE.match(l) for l in diff.splitlines()) if m}
    for line in diff.splitlines():
        match = _REMOVAL_RE.match(line)
        if not match:
            continue
        name = match.group(1)
        if name in allowed:
            continue
        # A rename shows up as removal + addition. Exact-match is too strict:
        # renaming test_x to test_x_ is what reviewers ask for on inplace
        # operators (PR #3417), so treat a prefix relationship as a rename and a
        # removal with no related addition as a genuine loss of coverage.
        if any(new == name or new.startswith(name) or name.startswith(new) for new in added):
            continue
        removed.append(name)
    if removed:
        report.add(
            "scope/test_deletion",
            False,
            f"test functions removed without an explicit request: {sorted(set(removed))}",
        )
    else:
        report.add("scope/test_deletion", True, "no test function was removed")


def gate_syntax(report: CheapReport, repo: Path, files: set[str]) -> None:
    """Python must parse and YAML must load. The prototype checked only Python."""
    broken: list[str] = []
    checked = 0
    for rel in sorted(files):
        path = repo / rel
        if not path.exists():
            continue
        text = path.read_text(encoding="utf-8")
        if path.suffix == ".py":
            checked += 1
            try:
                ast.parse(text)
            except SyntaxError as exc:
                broken.append(f"{rel}:{exc.lineno}: {exc.msg}")
        elif path.suffix in (".yaml", ".yml"):
            checked += 1
            try:
                yaml.safe_load(text)
            except yaml.YAMLError as exc:
                broken.append(f"{rel}: {str(exc)[:200]}")
    if broken:
        report.add("syntax", False, "; ".join(broken))
    else:
        report.add("syntax", True, f"{checked} patched file(s) parse")


def gate_yaml_order(report: CheapReport, repo: Path, files: set[str]) -> None:
    """``operators.yaml`` entries must stay alphabetical by id (§10A.3).

    Only checks the ids the diff touched plus their neighbours would be cheaper,
    but the whole-file check is milliseconds and catches pre-existing disorder we
    would otherwise be blamed for.
    """
    rel = "conf/operators.yaml"
    if rel not in files:
        report.add("yaml/order", True, "operators.yaml untouched", blocking=False)
        return
    path = repo / rel
    try:
        doc = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        report.add("yaml/order", False, f"cannot load {rel}: {str(exc)[:200]}")
        return
    ops = (doc or {}).get("ops") or []
    ids = [entry.get("id", "") for entry in ops if isinstance(entry, dict)]
    out_of_order = [
        f"{prev!r} > {cur!r}"
        for prev, cur in zip(ids, ids[1:])
        if prev.lower() > cur.lower()
    ]
    if out_of_order:
        report.add(
            "yaml/order",
            False,
            f"{rel} ids not alphabetical: " + "; ".join(out_of_order[:8]),
        )
    else:
        report.add("yaml/order", True, f"{len(ids)} operators.yaml ids alphabetical")


def gate_precommit(report: CheapReport, repo: Path, files: set[str]) -> None:
    """Run the repo's own hooks, so formatting matches what CI expects.

    Hooks that reformat in place exit non-zero on the first pass and leave a
    valid tree, so convergence -- not the first exit code -- is the signal.
    """
    present = sorted(f for f in files if (repo / f).exists())
    if not present:
        report.add("pre-commit", False, "no patched file exists to check")
        return
    first = _run(["pre-commit", "run", "--files", *present], repo)
    if first.returncode == 0:
        report.add("pre-commit", True, "hooks clean on first pass")
        return
    second = _run(["pre-commit", "run", "--files", *present], repo)
    if second.returncode == 0:
        report.add("pre-commit", True, "hooks reformatted in place; clean on re-run")
    else:
        tail = (second.stdout + second.stderr).strip()[-900:]
        report.add("pre-commit", False, f"hooks still failing: {tail}")


def gate_message(report: CheapReport, message: str) -> None:
    """Block AI attribution, which fails the CLA check upstream (§10.0)."""
    hit = AI_ATTRIBUTION_RE.search(message or "")
    if hit:
        report.add("message/attribution", False, f"contains {hit.group(0)!r}")
    else:
        report.add("message/attribution", True, "no AI attribution")


def run_cheap_gates(
    repo: Path,
    *,
    expected_files: set[str],
    base: str,
    claimed_ranges: dict[str, list[tuple[int, int]]],
    message: str,
    allow_test_deletions: Iterable[str] = (),
) -> CheapReport:
    """All static gates, cheapest first, stopping at the first blocking failure."""
    report = CheapReport()
    gate_scope(report, repo, expected_files, base)
    if not report.passed:
        return report
    gate_syntax(report, repo, expected_files)
    if not report.passed:
        return report
    gate_yaml_order(report, repo, expected_files)
    gate_no_test_deletion(report, repo, base, allow_test_deletions)
    gate_hunk_attribution(report, repo, base, claimed_ranges)
    gate_message(report, message)
    if not report.passed:
        return report
    gate_precommit(report, repo, expected_files)
    return report
