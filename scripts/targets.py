"""Infer which tests prove a review fix correct.

``existing_impl_pipeline`` reads ``test_nodeid`` straight from a hand-written
manifest. A review fix has no manifest, so the targets have to be derived from
the diff. Getting this wrong is dangerous in one specific direction: inferring
*too few* nodeids makes the gate green while proving nothing. So every path that
cannot be resolved is reported, and an empty result is a hard failure upstream in
``gpu_gates.run_gpu_gates`` rather than a silent skip.

Rules, by the kind of file the fix touched:

  tests/test_x.py        run the functions whose bodies the diff touched; the
                         whole file is R2/R4's job
  benchmark/test_x.py    goes to the benchmark round, never the accuracy round
  src/.../ops/x.py       find tests marked ``@pytest.mark.x``; fall back to
                         tests/test_x.py by name
  conf/operators.yaml    map changed ids to marks, then to test functions
  .../__init__.py        map changed exported symbols to marks
"""

from __future__ import annotations

import ast
import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, Sequence

_HUNK_RE = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@")
_YAML_ID_RE = re.compile(r"^[+-]\s*- id:\s*([A-Za-z_][A-Za-z0-9_]*)")
_INIT_SYMBOL_RE = re.compile(r"^[+-].*?[\"']([a-z_][a-z0-9_.]*)[\"']")


@dataclass
class Targets:
    nodeids: list[str] = field(default_factory=list)
    test_files: list[str] = field(default_factory=list)
    benchmark_files: list[str] = field(default_factory=list)
    unresolved: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, list[str]]:
        return {
            "nodeids": self.nodeids,
            "test_files": self.test_files,
            "benchmark_files": self.benchmark_files,
            "unresolved": self.unresolved,
        }


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=repo, capture_output=True, text=True, timeout=120
    ).stdout


def changed_line_ranges(repo: Path, base: str, path: str) -> list[tuple[int, int]]:
    """Post-image line ranges the diff touched, for mapping back onto functions."""
    ranges: list[tuple[int, int]] = []
    diff = _git(repo, "diff", "--unified=0", base, "--", path)
    for line in diff.splitlines():
        match = _HUNK_RE.match(line)
        if not match:
            continue
        start = int(match.group(1))
        length = 1 if match.group(2) is None else int(match.group(2))
        ranges.append((start, start + max(length, 1) - 1))
    return ranges


def functions_covering(source: str, ranges: Sequence[tuple[int, int]]) -> list[str]:
    """Top-level ``test_*`` functions whose body overlaps any changed range.

    Class-nested tests are qualified as ``Class::func`` so the nodeid stays valid.
    """
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return []
    hits: list[str] = []

    def _visit(node: ast.AST, prefix: str) -> None:
        for child in getattr(node, "body", []):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                if not child.name.startswith("test_"):
                    continue
                lo = min(
                    [child.lineno] + [d.lineno for d in child.decorator_list]
                )
                hi = getattr(child, "end_lineno", child.lineno) or child.lineno
                if any(lo <= r_hi and hi >= r_lo for r_lo, r_hi in ranges):
                    hits.append(f"{prefix}{child.name}")
            elif isinstance(child, ast.ClassDef):
                _visit(child, f"{prefix}{child.name}::")

    _visit(tree, "")
    return hits


def _marks_in_file(source: str) -> dict[str, list[str]]:
    """mark name -> qualified test names carrying it.

    Walks the tree by hand rather than with ``ast.walk`` so a class-nested test
    keeps its ``Class::func`` prefix. A bare name would produce a nodeid pytest
    cannot collect, and an uncollectable nodeid means the gate runs zero tests
    while reporting success.
    """
    marks: dict[str, list[str]] = {}
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return marks

    def _record(node: ast.FunctionDef | ast.AsyncFunctionDef, qualname: str) -> None:
        for deco in node.decorator_list:
            target = deco.func if isinstance(deco, ast.Call) else deco
            parts: list[str] = []
            while isinstance(target, ast.Attribute):
                parts.append(target.attr)
                target = target.value
            if not (isinstance(target, ast.Name) and target.id == "pytest"):
                continue
            parts.reverse()
            if len(parts) == 2 and parts[0] == "mark":
                marks.setdefault(parts[1], []).append(qualname)

    def _visit(node: ast.AST, prefix: str) -> None:
        for child in getattr(node, "body", []):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                if child.name.startswith("test_"):
                    _record(child, f"{prefix}{child.name}")
            elif isinstance(child, ast.ClassDef):
                _visit(child, f"{prefix}{child.name}::")

    _visit(tree, "")
    return marks


def _mark_to_nodeids(repo: Path, mark: str) -> list[str]:
    """Find test functions bearing ``@pytest.mark.<mark>``, preferring test_<mark>.py."""
    tests_dir = repo / "tests"
    if not tests_dir.is_dir():
        return []
    preferred = [
        tests_dir / f"test_{mark}.py",
        tests_dir / f"test_{mark.lstrip('_')}.py",
    ]
    candidates = [p for p in preferred if p.exists()]
    if not candidates:
        # A mark often lives in a family file (divide's mark is in test_div.py),
        # so fall back to a scan rather than giving up.
        candidates = sorted(tests_dir.glob("test_*.py"))
    for path in candidates:
        marks = _marks_in_file(path.read_text(encoding="utf-8", errors="replace"))
        if mark in marks:
            rel = path.relative_to(repo).as_posix()
            return [f"{rel}::{name}" for name in marks[mark]]
    return []


def _op_stem_candidates(path: str) -> list[str]:
    stem = Path(path).stem
    return [stem, stem.lstrip("_")]


def infer_targets(
    repo: Path,
    changed_files: Iterable[str],
    base: str,
    *,
    extra_marks: Iterable[str] = (),
) -> Targets:
    """Map a diff to the pytest targets that prove it.

    ``extra_marks`` lets the caller add marks it knows about from the review
    comments themselves (a mark-alignment fix renames a mark, so the post-fix
    name is the one to run).
    """
    result = Targets()
    nodeids: set[str] = set()
    test_files: set[str] = set()
    bench_files: set[str] = set()
    marks: set[str] = set(extra_marks)

    for rel in sorted(changed_files):
        path = repo / rel

        if rel.startswith("benchmark/"):
            bench_files.add(rel)
            continue

        if rel.startswith("tests/"):
            test_files.add(rel)
            if path.exists():
                ranges = changed_line_ranges(repo, base, rel)
                found = functions_covering(
                    path.read_text(encoding="utf-8", errors="replace"), ranges
                )
                nodeids.update(f"{rel}::{name}" for name in found)
                if not found:
                    result.unresolved.append(
                        f"{rel}: diff touched no test function body"
                    )
            continue

        if rel == "conf/operators.yaml":
            diff = _git(repo, "diff", base, "--", rel)
            ids = {
                m.group(1)
                for m in (_YAML_ID_RE.match(line) for line in diff.splitlines())
                if m
            }
            if ids:
                marks.update(ids)
            else:
                result.unresolved.append(f"{rel}: no operator id changed in the diff")
            continue

        if rel.endswith("__init__.py"):
            diff = _git(repo, "diff", base, "--", rel)
            symbols = {
                m.group(1)
                for m in (_INIT_SYMBOL_RE.match(line) for line in diff.splitlines())
                if m
            }
            # Registration tuples read ("aten_key", func); both halves are useful
            # mark candidates, so keep the bare name of each.
            marks.update(s.split(".")[0] for s in symbols)
            continue

        if rel.startswith("src/flag_gems/"):
            marks.update(_op_stem_candidates(rel))
            continue

        result.unresolved.append(f"{rel}: no target-inference rule matches this path")

    for mark in sorted(marks):
        found = _mark_to_nodeids(repo, mark)
        if found:
            nodeids.update(found)
            test_files.update(nodeid.split("::")[0] for nodeid in found)
        else:
            result.unresolved.append(f"mark {mark!r}: no test function carries it")

    # A benchmark-only diff still needs an accuracy round: performance evidence
    # does not prove the operator is right.
    if bench_files and not nodeids:
        for bench in sorted(bench_files):
            for stem in _op_stem_candidates(bench.split("/", 1)[-1].removeprefix("test_")):
                found = _mark_to_nodeids(repo, stem)
                if found:
                    nodeids.update(found)
                    test_files.update(n.split("::")[0] for n in found)
                    break

    result.nodeids = sorted(nodeids)
    result.test_files = sorted(test_files)
    result.benchmark_files = sorted(bench_files)
    return result
