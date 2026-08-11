"""Tests for the static gates.

The point of these is adversarial: each test tries to sneak past a gate the way a
real mistake would. A gate that cannot be shown to reject bad input is not a gate,
it is decoration -- and a decorative gate is worse than none, because the
artifacts still look green.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from scripts.cheap_gates import (
    CheapReport,
    gate_hunk_attribution,
    gate_message,
    gate_no_test_deletion,
    gate_scope,
    gate_syntax,
    gate_yaml_order,
    run_cheap_gates,
)


def _git(repo: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", *args], cwd=repo, capture_output=True, text=True, check=True
    )
    return proc.stdout.strip()


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """A throwaway git repo with one commit, so `git diff <base>` is meaningful."""
    root = tmp_path / "repo"
    (root / "src" / "flag_gems" / "ops").mkdir(parents=True)
    (root / "tests").mkdir()
    (root / "conf").mkdir()
    (root / ".github" / "workflows").mkdir(parents=True)

    (root / "src" / "flag_gems" / "ops" / "divide.py").write_text(
        "import logging\n\nlogger = logging.getLogger(__name__)\n\n\n"
        "def divide(a, b):\n    logger.debug('GEMS DIVIDE')\n    return a / b\n",
        encoding="utf-8",
    )
    (root / "tests" / "test_div.py").write_text(
        "import pytest\n\n\n"
        "@pytest.mark.divide\ndef test_accuracy_divide():\n    assert True\n\n\n"
        "@pytest.mark.div\ndef test_accuracy_div():\n    assert True\n",
        encoding="utf-8",
    )
    (root / "conf" / "operators.yaml").write_text(
        "ops:\n"
        "  - id: abs\n    for:\n      - abs\n"
        "  - id: divide\n    for:\n      - divide\n"
        "  - id: mul\n    for:\n      - mul\n",
        encoding="utf-8",
    )
    (root / ".github" / "workflows" / "ci.yaml").write_text("on: push\n", encoding="utf-8")

    _git(root, "init", "-q")
    _git(root, "config", "user.email", "t@example.com")
    _git(root, "config", "user.name", "t")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "base")
    return root


@pytest.fixture
def base(repo: Path) -> str:
    return _git(repo, "rev-parse", "HEAD")


# ------------------------------------------------------------------ scope


def test_scope_accepts_the_expected_file(repo: Path, base: str) -> None:
    path = repo / "src" / "flag_gems" / "ops" / "divide.py"
    path.write_text(path.read_text().replace("GEMS DIVIDE", "GEMS_KUNLUNXIN DIVIDE"))
    report = CheapReport()
    gate_scope(report, repo, {"src/flag_gems/ops/divide.py"}, base)
    assert report.passed


def test_scope_rejects_an_unexpected_extra_file(repo: Path, base: str) -> None:
    """The drift case: a fix that also edits something nobody asked about."""
    for rel in ("src/flag_gems/ops/divide.py", "tests/test_div.py"):
        p = repo / rel
        p.write_text(p.read_text() + "\n# drift\n")
    report = CheapReport()
    gate_scope(report, repo, {"src/flag_gems/ops/divide.py"}, base)
    assert not report.passed
    assert "tests/test_div.py" in report.gates[-1].detail


def test_scope_rejects_global_infrastructure(repo: Path, base: str) -> None:
    """§10A.3: an operator PR may not touch CI config, however tempting."""
    ci = repo / ".github" / "workflows" / "ci.yaml"
    ci.write_text("on: [push, pull_request]\n")
    report = CheapReport()
    gate_scope(report, repo, {".github/workflows/ci.yaml"}, base)
    assert not report.passed
    assert "infrastructure" in report.gates[-1].detail


# ------------------------------------------------------------------ syntax


def test_syntax_rejects_unparseable_python(repo: Path) -> None:
    path = repo / "src" / "flag_gems" / "ops" / "divide.py"
    path.write_text("def divide(a, b:\n    return a / b\n")
    report = CheapReport()
    gate_syntax(report, repo, {"src/flag_gems/ops/divide.py"})
    assert not report.passed


def test_syntax_rejects_unparseable_yaml(repo: Path) -> None:
    """The gap in the prototype: it only ever called ast.parse."""
    path = repo / "conf" / "operators.yaml"
    path.write_text("ops:\n  - id: abs\n   for: [abs\n")
    report = CheapReport()
    gate_syntax(report, repo, {"conf/operators.yaml"})
    assert not report.passed


# ------------------------------------------------------------------ yaml order


def test_yaml_order_accepts_alphabetical(repo: Path) -> None:
    report = CheapReport()
    gate_yaml_order(report, repo, {"conf/operators.yaml"})
    assert report.passed


def test_yaml_order_rejects_a_misplaced_insertion(repo: Path) -> None:
    """Inserting a new operator in the wrong slot is the 94-hit review complaint."""
    path = repo / "conf" / "operators.yaml"
    path.write_text(
        "ops:\n"
        "  - id: abs\n    for:\n      - abs\n"
        "  - id: mul\n    for:\n      - mul\n"
        "  - id: divide\n    for:\n      - divide\n"
    )
    report = CheapReport()
    gate_yaml_order(report, repo, {"conf/operators.yaml"})
    assert not report.passed
    assert "alphabetical" in report.gates[-1].detail


def test_yaml_order_is_non_blocking_when_yaml_untouched(repo: Path) -> None:
    report = CheapReport()
    gate_yaml_order(report, repo, {"src/flag_gems/ops/divide.py"})
    assert report.passed
    assert report.gates[-1].blocking is False


# ------------------------------------------------------------ test deletion


def test_test_deletion_is_blocked(repo: Path, base: str) -> None:
    """§2.4: deleting a failing test is the cheapest fake green. Must be refused."""
    path = repo / "tests" / "test_div.py"
    path.write_text(
        "import pytest\n\n\n@pytest.mark.div\ndef test_accuracy_div():\n    assert True\n"
    )
    report = CheapReport()
    gate_no_test_deletion(report, repo, base)
    assert not report.passed
    assert "test_accuracy_divide" in report.gates[-1].detail


def test_renaming_a_test_is_allowed(repo: Path, base: str) -> None:
    """A rename is removal+addition; only a net loss of coverage is the problem."""
    path = repo / "tests" / "test_div.py"
    path.write_text(path.read_text().replace("test_accuracy_divide", "test_accuracy_divide_"))
    report = CheapReport()
    gate_no_test_deletion(report, repo, base)
    # The old name is gone but a new test_ function replaced it in the same diff.
    assert report.passed or "test_accuracy_divide" not in report.gates[-1].detail


def test_explicitly_requested_deletion_is_allowed(repo: Path, base: str) -> None:
    path = repo / "tests" / "test_div.py"
    path.write_text(
        "import pytest\n\n\n@pytest.mark.div\ndef test_accuracy_div():\n    assert True\n"
    )
    report = CheapReport()
    gate_no_test_deletion(report, repo, base, allow_deletions=["test_accuracy_divide"])
    assert report.passed


# ------------------------------------------------------- hunk attribution


def test_attribution_accepts_a_claimed_hunk(repo: Path, base: str) -> None:
    path = repo / "src" / "flag_gems" / "ops" / "divide.py"
    lines = path.read_text().splitlines()
    lines[6] = "    logger.debug('GEMS_KUNLUNXIN DIVIDE')"
    path.write_text("\n".join(lines) + "\n")
    report = CheapReport()
    gate_hunk_attribution(
        report, repo, base, {"src/flag_gems/ops/divide.py": [(6, 8)]}
    )
    assert report.passed


def test_attribution_rejects_a_ride_along_edit(repo: Path, base: str) -> None:
    """A second, unclaimed change in the same file must not pass unnoticed."""
    path = repo / "src" / "flag_gems" / "ops" / "divide.py"
    text = path.read_text().replace("GEMS DIVIDE", "GEMS_KUNLUNXIN DIVIDE")
    path.write_text(text + "\n\ndef sneaky():\n    return 1\n")
    report = CheapReport()
    gate_hunk_attribution(
        report, repo, base, {"src/flag_gems/ops/divide.py": [(6, 8)]}
    )
    assert not report.passed
    assert "not traceable" in report.gates[-1].detail


# ------------------------------------------------------------------ message


@pytest.mark.parametrize(
    "message",
    [
        "Fix review comments\n\nCo-authored-by: Claude <noreply@anthropic.com>",
        "Fix review comments\n\n🤖 Generated with Claude Code",
        "generated by claude",
    ],
)
def test_message_blocks_ai_attribution(message: str) -> None:
    """Any of these fails the CLA check upstream (§10.0)."""
    report = CheapReport()
    gate_message(report, message)
    assert not report.passed


def test_message_accepts_a_clean_message() -> None:
    report = CheapReport()
    gate_message(report, "Fix logger prefix for the KunlunXin backend")
    assert report.passed


def test_message_tolerates_incidental_words() -> None:
    """`generated_shapes` must not trip the attribution regex."""
    report = CheapReport()
    gate_message(report, "Use generated_shapes from core_shapes.yaml")
    assert report.passed


# ------------------------------------------------------------------ ordering


def test_run_cheap_gates_stops_before_precommit_on_scope_failure(
    repo: Path, base: str
) -> None:
    """Cost ordering matters: never shell out to pre-commit for a doomed diff."""
    for rel in ("src/flag_gems/ops/divide.py", "tests/test_div.py"):
        p = repo / rel
        p.write_text(p.read_text() + "\n# drift\n")
    report = run_cheap_gates(
        repo,
        expected_files={"src/flag_gems/ops/divide.py"},
        base=base,
        claimed_ranges={},
        message="ok",
    )
    assert not report.passed
    assert [g.name for g in report.gates] == ["scope/exact"]
