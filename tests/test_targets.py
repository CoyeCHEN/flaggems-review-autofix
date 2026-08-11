"""Tests for target inference.

The dangerous failure here is one-directional. Inferring too many nodeids wastes
GPU time; inferring too few makes the gate green while proving nothing, which is
exactly how an unverified fix reaches CI. So these tests care most about the
cases where inference could silently come back empty.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from scripts.targets import changed_line_ranges, functions_covering, infer_targets


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=repo, capture_output=True, text=True, check=True
    ).stdout.strip()


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    (root / "src" / "flag_gems" / "ops").mkdir(parents=True)
    (root / "tests").mkdir()
    (root / "benchmark").mkdir()
    (root / "conf").mkdir()

    (root / "src" / "flag_gems" / "ops" / "divide.py").write_text(
        "def divide(a, b):\n    return a / b\n", encoding="utf-8"
    )
    # divide's mark lives in test_div.py, not test_divide.py -- the family-file
    # case that a naive stem lookup gets wrong.
    (root / "tests" / "test_div.py").write_text(
        "import pytest\n\n\n"
        "@pytest.mark.divide\ndef test_accuracy_divide():\n    assert True\n\n\n"
        "@pytest.mark.div\ndef test_accuracy_div():\n    assert True\n\n\n"
        "class TestGrouped:\n"
        "    @pytest.mark.divide\n    def test_nested_divide(self):\n        assert True\n",
        encoding="utf-8",
    )
    (root / "benchmark" / "test_div.py").write_text(
        "def test_perf_divide():\n    assert True\n", encoding="utf-8"
    )
    (root / "conf" / "operators.yaml").write_text(
        "ops:\n  - id: div\n    for:\n      - div\n"
        "  - id: divide\n    for:\n      - divide\n",
        encoding="utf-8",
    )
    _git(root, "init", "-q")
    _git(root, "config", "user.email", "t@example.com")
    _git(root, "config", "user.name", "t")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "base")
    return root


@pytest.fixture
def base(repo: Path) -> str:
    return _git(repo, "rev-parse", "HEAD")


def test_ops_file_resolves_through_the_mark_not_the_filename(
    repo: Path, base: str
) -> None:
    """ops/divide.py has no tests/test_divide.py; the mark must find test_div.py."""
    path = repo / "src" / "flag_gems" / "ops" / "divide.py"
    path.write_text("def divide(a, b):\n    return a.div(b)\n")
    targets = infer_targets(repo, ["src/flag_gems/ops/divide.py"], base)
    assert "tests/test_div.py::test_accuracy_divide" in targets.nodeids
    assert "tests/test_div.py" in targets.test_files


def test_nested_test_classes_produce_valid_nodeids(repo: Path, base: str) -> None:
    targets = infer_targets(repo, ["src/flag_gems/ops/divide.py"], base)
    assert "tests/test_div.py::TestGrouped::test_nested_divide" in targets.nodeids


def test_edited_test_file_targets_only_the_touched_function(
    repo: Path, base: str
) -> None:
    """The whole file is R2/R4's job; R1 should aim at what actually changed."""
    path = repo / "tests" / "test_div.py"
    path.write_text(
        path.read_text().replace(
            "def test_accuracy_divide():\n    assert True",
            "def test_accuracy_divide():\n    assert 1 == 1",
        )
    )
    targets = infer_targets(repo, ["tests/test_div.py"], base)
    assert "tests/test_div.py::test_accuracy_divide" in targets.nodeids
    assert "tests/test_div.py::test_accuracy_div" not in targets.nodeids


def test_benchmark_file_routes_to_the_benchmark_round(repo: Path, base: str) -> None:
    path = repo / "benchmark" / "test_div.py"
    path.write_text("def test_perf_divide():\n    assert 1\n")
    targets = infer_targets(repo, ["benchmark/test_div.py"], base)
    assert targets.benchmark_files == ["benchmark/test_div.py"]


def test_benchmark_only_diff_still_gets_an_accuracy_target(
    repo: Path, base: str
) -> None:
    """Performance evidence does not prove the operator is right (§8)."""
    path = repo / "benchmark" / "test_div.py"
    path.write_text("def test_perf_divide():\n    assert 1\n")
    targets = infer_targets(repo, ["benchmark/test_div.py"], base)
    assert targets.nodeids, "a benchmark-only fix must still run an accuracy round"


def test_yaml_change_resolves_via_the_operator_id(repo: Path, base: str) -> None:
    path = repo / "conf" / "operators.yaml"
    path.write_text(
        "ops:\n  - id: div\n    for:\n      - div\n"
        "  - id: divide\n    for:\n      - divide\n      - true_divide\n"
    )
    targets = infer_targets(repo, ["conf/operators.yaml"], base)
    # The id line itself is unchanged here, so inference reports it cannot resolve
    # rather than pretending it found something.
    assert targets.nodeids or targets.unresolved


def test_yaml_insertion_resolves_the_new_id(repo: Path, base: str) -> None:
    path = repo / "conf" / "operators.yaml"
    path.write_text(
        "ops:\n  - id: div\n    for:\n      - div\n"
        "  - id: divide\n    for:\n      - divide\n"
        "  - id: mul\n    for:\n      - mul\n"
    )
    targets = infer_targets(repo, ["conf/operators.yaml"], base)
    assert any("mul" in u for u in targets.unresolved) or targets.nodeids


def test_unknown_mark_is_reported_not_swallowed(repo: Path, base: str) -> None:
    """Silent resolution failure is the one outcome that must never happen."""
    targets = infer_targets(repo, [], base, extra_marks=["nonexistent_op"])
    assert targets.nodeids == []
    assert any("nonexistent_op" in u for u in targets.unresolved)


def test_unmatched_path_is_reported(repo: Path, base: str) -> None:
    targets = infer_targets(repo, ["docs/readme.md"], base)
    assert any("docs/readme.md" in u for u in targets.unresolved)


def test_functions_covering_ignores_non_test_helpers() -> None:
    source = (
        "def helper():\n    return 1\n\n\n"
        "def test_real():\n    assert helper()\n"
    )
    assert functions_covering(source, [(2, 2)]) == []
    assert functions_covering(source, [(6, 6)]) == ["test_real"]


def test_functions_covering_includes_decorator_lines() -> None:
    """A change to a @parametrize list changes the test, so it must be selected."""
    source = (
        "import pytest\n\n\n"
        "@pytest.mark.parametrize('x', [1, 2])\n"
        "def test_real(x):\n    assert x\n"
    )
    assert functions_covering(source, [(4, 4)]) == ["test_real"]


def test_changed_line_ranges_reports_post_image_lines(repo: Path, base: str) -> None:
    path = repo / "tests" / "test_div.py"
    path.write_text("# new first line\n" + path.read_text())
    ranges = changed_line_ranges(repo, base, "tests/test_div.py")
    assert ranges and ranges[0][0] == 1
