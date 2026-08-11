"""Tests for the borrowed-gate contract and the GPU gate wiring.

The gate primitives are imported from ``existing_impl_pipeline``, which owns them.
Importing private functions across skills is a real coupling risk, so these tests
exist to turn silent drift into a loud failure: if upstream renames a parameter,
the contract check must break here rather than in the middle of a GPU run, where
the symptom would be a gate that quietly stopped running.

The GPU rounds themselves are not exercised (they need a free H20 and ~20 minutes);
what is exercised is the orchestration around them -- ordering, fail-closed
behaviour, and the guards that must fire before any card is touched.
"""

from __future__ import annotations

import inspect
from pathlib import Path

import pytest

from scripts import gates
from scripts.gpu_gates import GpuReport, RoundResult, run_gpu_gates


def test_contract_holds_against_the_current_upstream() -> None:
    """Called at import time too; asserted here so it shows up as a test."""
    gates.assert_contract()


def test_every_borrowed_function_is_still_callable() -> None:
    for name in (
        "run_pytest_gate",
        "run_full_gpu_gate",
        "run_current_master_preview_gate",
        "assert_baseline_parity",
        "parse_junit",
    ):
        assert callable(getattr(gates, name)), name


def test_pytest_gate_still_accepts_the_quick_cpu_arguments() -> None:
    """R3/R4 pass --ref=cpu --quick through extra_args; that path must exist."""
    params = inspect.signature(gates.run_pytest_gate).parameters
    assert "extra_args" in params
    assert "require_zero_skips" in params
    assert "allow_test_failures" in params


def test_pytest_gate_enforces_repo_binding_env() -> None:
    """§10A.2.1 #8: the gate must pin flag_gems to the worktree under test.

    Read from the source rather than by running it: this is the check that makes
    all other test evidence trustworthy, so its absence has to be detectable
    without a GPU.
    """
    source = inspect.getsource(gates.run_pytest_gate)
    assert "FG_OUR_SRC" in source
    assert "FG_EXPECTED_FLAG_GEMS" in source
    assert "CUDA_VISIBLE_DEVICES" in source


def test_full_gpu_gate_uses_a_locked_base_worktree() -> None:
    """Baseline parity must compare against a pinned SHA, not the working tree."""
    source = inspect.getsource(gates.run_full_gpu_gate)
    assert "worktree" in source
    assert "base_sha" in source
    assert "_assert_baseline_parity" in source


def test_parse_junit_rejects_an_empty_report(tmp_path: Path) -> None:
    """Zero collected tests is a failure, not a pass: it proves nothing."""
    junit = tmp_path / "empty.xml"
    junit.write_text(
        '<testsuite name="pytest" tests="0" failures="0" errors="0" skipped="0"/>',
        encoding="utf-8",
    )
    with pytest.raises(gates.PipelineError):
        gates.parse_junit(junit)


def test_parse_junit_rejects_skips_when_zero_skips_required(tmp_path: Path) -> None:
    junit = tmp_path / "skipped.xml"
    junit.write_text(
        '<testsuite name="pytest" tests="3" failures="0" errors="0" skipped="1"/>',
        encoding="utf-8",
    )
    with pytest.raises(gates.PipelineError):
        gates.parse_junit(junit, require_zero_skips=True)
    # Tolerated on the whole-file rounds, where upstream skips are not ours.
    summary = gates.parse_junit(junit, require_zero_skips=False)
    assert summary.skipped == 1


def test_parse_junit_rejects_failures(tmp_path: Path) -> None:
    junit = tmp_path / "failed.xml"
    junit.write_text(
        '<testsuite name="pytest" tests="3" failures="1" errors="0" skipped="0"/>',
        encoding="utf-8",
    )
    with pytest.raises(gates.PipelineError):
        gates.parse_junit(junit)


def test_baseline_parity_rejects_a_lost_test(tmp_path: Path) -> None:
    """Collecting fewer tests than the base is how a fix hides a break."""
    candidate = tmp_path / "cand.xml"
    baseline = tmp_path / "base.xml"
    candidate.write_text(
        '<testsuite tests="1" failures="0" errors="0" skipped="0">'
        '<testcase classname="tests/test_div.py" name="test_a"/></testsuite>',
        encoding="utf-8",
    )
    baseline.write_text(
        '<testsuite tests="2" failures="0" errors="0" skipped="0">'
        '<testcase classname="tests/test_div.py" name="test_a"/>'
        '<testcase classname="tests/test_div.py" name="test_b"/></testsuite>',
        encoding="utf-8",
    )
    with pytest.raises(gates.PipelineError):
        gates.assert_baseline_parity(
            candidate,
            baseline,
            gates.TestSummary(tests=1, failures=0, errors=0, skipped=0),
            gates.TestSummary(tests=2, failures=0, errors=0, skipped=0),
        )


def test_baseline_parity_rejects_a_new_skip(tmp_path: Path) -> None:
    candidate = tmp_path / "cand.xml"
    baseline = tmp_path / "base.xml"
    candidate.write_text(
        '<testsuite tests="1" failures="0" errors="0" skipped="1">'
        '<testcase classname="t" name="a"><skipped/></testcase></testsuite>',
        encoding="utf-8",
    )
    baseline.write_text(
        '<testsuite tests="1" failures="0" errors="0" skipped="0">'
        '<testcase classname="t" name="a"/></testsuite>',
        encoding="utf-8",
    )
    with pytest.raises(gates.PipelineError):
        gates.assert_baseline_parity(
            candidate,
            baseline,
            gates.TestSummary(tests=1, failures=0, errors=0, skipped=1),
            gates.TestSummary(tests=1, failures=0, errors=0, skipped=0),
        )


def test_baseline_parity_accepts_a_pre_existing_upstream_failure(tmp_path: Path) -> None:
    """The legitimate escape hatch: same failure, same message, on both sides."""
    payload = (
        '<testsuite tests="1" failures="1" errors="0" skipped="0">'
        '<testcase classname="t" name="a"><failure message="boom"/></testcase>'
        "</testsuite>"
    )
    candidate = tmp_path / "cand.xml"
    baseline = tmp_path / "base.xml"
    candidate.write_text(payload, encoding="utf-8")
    baseline.write_text(payload, encoding="utf-8")
    summary = gates.TestSummary(tests=1, failures=1, errors=0, skipped=0)
    gates.assert_baseline_parity(candidate, baseline, summary, summary)


# ------------------------------------------------------- orchestration


def test_gpu_gates_fail_closed_without_targets(tmp_path: Path) -> None:
    """No inferrable test means unverified, and unverified must never pass."""
    report = run_gpu_gates(
        tmp_path,
        nodeids=[],
        test_files=[],
        benchmark_files=[],
        changed_files=["src/flag_gems/ops/divide.py"],
        base_sha="HEAD",
        master_ref="upstream/master",
        artifacts=tmp_path / "artifacts",
        gpu="0",
    )
    assert not report.passed
    assert report.rounds[0].name == "targets"
    assert "fails closed" in report.rounds[0].detail


def test_gpu_gates_check_repo_binding_before_spending_gpu_time(tmp_path: Path) -> None:
    """A misdirected flag_gems import invalidates everything downstream (§10A.2.1 #8)."""
    report = run_gpu_gates(
        tmp_path,
        nodeids=["tests/test_div.py::test_accuracy_divide"],
        test_files=["tests/test_div.py"],
        benchmark_files=[],
        changed_files=["src/flag_gems/ops/divide.py"],
        base_sha="HEAD",
        master_ref="upstream/master",
        artifacts=tmp_path / "artifacts",
        gpu="0",
        python="/nonexistent/python",
    )
    assert not report.passed
    assert report.rounds[-1].name == "repo_binding"
    # It stopped here: no pytest round was attempted.
    assert not any(r.name.startswith("R") for r in report.rounds)


def test_report_passes_only_when_blocking_rounds_pass() -> None:
    report = GpuReport()
    report.add(RoundResult("R1/target_gpu", True, "clean"))
    report.add(RoundResult("R5/benchmark", False, "slow", blocking=False))
    assert report.passed, "a non-blocking round must not fail the gate"
    report.add(RoundResult("R3/target_quick_cpu", False, "boom"))
    assert not report.passed
