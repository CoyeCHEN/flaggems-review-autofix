"""The five CI-parity rounds from global CLAUDE.md §10A.2.1, plus master preview.

The prototype ``verify.py`` ran one pytest round and called it verified. That is
what let PR #5373 through: it passed on GPU and failed CI, because CI also runs
``--ref=cpu --quick``, where a hardcoded ``device="cuda"`` makes
``accuracy_utils.to_cpu()``'s ``assert ref.device == cpu`` fail. One GPU round
cannot see that class of bug at all. §10A.2.1 requires all five:

  R1 target nodeids @ GPU                  0 failures, 0 errors, 0 skips
  R2 whole changed test file @ GPU          0 failures/errors, or baseline parity
  R3 target nodeids @ --ref=cpu --quick     0 failures, 0 errors, 0 skips
  R4 whole changed test file @ quick-CPU    0 failures/errors
  R5 whole changed benchmark file           speedup collected; low is not a block

R2's fallback is the subtle one: if the whole file fails on a pre-existing
upstream problem unrelated to our fix, blocking would make the gate impossible
to satisfy. So it re-runs the same file in a throwaway worktree pinned to the
base SHA and passes only when the candidate introduced no new failure, lost no
test, and added no skip. That logic lives in
``existing_impl_pipeline._run_full_gpu_gate`` and is imported, not rewritten --
it is the hardest thing in the pipeline to get right.

R6 (master preview) is not in the five but matters more for review fixes than for
new registrations: a PR under review has usually been open for a while, so master
has moved. It replays the patch onto current master HEAD and attributes any
failure to upstream drift or to us.
"""

from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Sequence

try:  # package import (tests) or direct script execution
    from .gates import (
        PipelineError,
        PreviewResult,
        TestSummary,
        run_current_master_preview_gate,
        run_full_gpu_gate,
        run_pytest_gate,
    )
except ImportError:  # pragma: no cover - direct `python scripts/gpu_gates.py`
    from gates import (
        PipelineError,
        PreviewResult,
        TestSummary,
        run_current_master_preview_gate,
        run_full_gpu_gate,
        run_pytest_gate,
    )

DEFAULT_PYTHON = "/share-evpfs/tj/micromamba/envs/vllm_tree/bin/python"

# "  33%  |  1.234  " style rows are parsed by gen_pr_description; here we only
# need to know whether any speedup was reported at all.
_SPEEDUP_RE = re.compile(r"speedup[^0-9]{0,12}([0-9]+\.[0-9]+)", re.IGNORECASE)


@dataclass
class RoundResult:
    name: str
    passed: bool
    detail: str
    blocking: bool = True
    summary: dict[str, int] | None = None
    artifact: str | None = None


@dataclass
class GpuReport:
    rounds: list[RoundResult] = field(default_factory=list)
    speedups: list[float] = field(default_factory=list)
    baseline_parity_used: list[str] = field(default_factory=list)
    preview_attribution: str | None = None

    @property
    def passed(self) -> bool:
        return all(r.passed for r in self.rounds if r.blocking)

    def add(self, result: RoundResult) -> None:
        self.rounds.append(result)

    def to_dict(self) -> dict[str, Any]:
        return {
            "passed": self.passed,
            "baseline_parity_used": self.baseline_parity_used,
            "preview_attribution": self.preview_attribution,
            "speedups": self.speedups,
            "rounds": [
                {
                    "name": r.name,
                    "passed": r.passed,
                    "blocking": r.blocking,
                    "detail": r.detail,
                    "summary": r.summary,
                    "artifact": r.artifact,
                }
                for r in self.rounds
            ],
        }


def _summary_dict(summary: TestSummary) -> dict[str, int]:
    return {
        "tests": summary.tests,
        "failures": summary.failures,
        "errors": summary.errors,
        "skipped": summary.skipped,
    }


def pick_idle_gpu(threshold_mib: int = 4096, util_threshold: int = 20) -> str:
    """Return the index of a genuinely idle GPU, or raise.

    Global CLAUDE.md §1.1 is explicit: never take a card someone else is using,
    and if none is free, stop and ask rather than picking one anyway. So this
    raises instead of falling back to GPU 0.
    """
    query = subprocess.run(
        [
            "nvidia-smi",
            "--query-gpu=index,memory.used,utilization.gpu",
            "--format=csv,noheader,nounits",
        ],
        capture_output=True,
        text=True,
        timeout=60,
    )
    if query.returncode != 0:
        raise PipelineError(f"nvidia-smi failed: {query.stderr.strip()[:200]}")
    for line in query.stdout.splitlines():
        parts = [p.strip() for p in line.split(",")]
        if len(parts) < 3:
            continue
        index, used, util = parts[0], int(parts[1]), int(parts[2])
        if used < threshold_mib and util < util_threshold:
            return index
    raise PipelineError(
        "no idle GPU found (all cards busy). Per CLAUDE.md §1.1 the run stops "
        "here rather than competing for someone else's card; pass --gpu "
        "explicitly if you know a card is free."
    )


def assert_repo_binding(repo: Path, python: str) -> str:
    """Prove ``import flag_gems`` resolves inside *this* worktree (§10A.2.1 #8).

    A shared environment can carry an editable install pointing at somebody
    else's checkout. When that happens every test still passes -- against their
    code -- and the evidence is worthless. Checked once up front so a whole GPU
    run is not wasted.
    """
    try:
        probe = subprocess.run(
            [python, "-c", "import flag_gems, sys; sys.stdout.write(flag_gems.__file__)"],
            cwd=repo,
            capture_output=True,
            text=True,
            env={
                "PATH": "/usr/bin:/bin",
                "PYTHONPATH": str(repo / "src"),
                "FG_OUR_SRC": str(repo / "src"),
                "FG_EXPECTED_FLAG_GEMS": str(repo / "src" / "flag_gems"),
            },
            timeout=300,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        # A missing interpreter or an unusable cwd must surface as a failed gate,
        # not as a traceback that takes the whole pipeline down mid-run.
        raise PipelineError(
            f"cannot run the flag_gems import probe with {python!r}: {exc}"
        ) from exc
    if probe.returncode != 0:
        raise PipelineError(
            "cannot import flag_gems from the worktree: "
            f"{(probe.stderr or '').strip()[-400:]}"
        )
    resolved = probe.stdout.strip()
    expected = str((repo / "src" / "flag_gems").resolve())
    if not resolved.startswith(expected):
        raise PipelineError(
            f"flag_gems resolved to {resolved}, outside {expected}. Per §10A.2.1 #8 "
            "all test evidence from this worktree is invalid; stopping."
        )
    return resolved


def _round(
    report: GpuReport,
    name: str,
    fn,
    *,
    blocking: bool = True,
    artifact: Path | None = None,
) -> TestSummary | None:
    """Run one gate, converting PipelineError into a recorded failure."""
    try:
        summary = fn()
    except PipelineError as exc:
        report.add(
            RoundResult(
                name=name,
                passed=False,
                detail=str(exc)[:900],
                blocking=blocking,
                artifact=str(artifact) if artifact else None,
            )
        )
        return None
    if isinstance(summary, tuple):
        summary = summary[0]
    report.add(
        RoundResult(
            name=name,
            passed=True,
            detail="clean",
            blocking=blocking,
            summary=_summary_dict(summary) if isinstance(summary, TestSummary) else None,
            artifact=str(artifact) if artifact else None,
        )
    )
    return summary if isinstance(summary, TestSummary) else None


def run_gpu_gates(
    repo: Path,
    *,
    nodeids: Sequence[str],
    test_files: Sequence[str],
    benchmark_files: Sequence[str],
    changed_files: Sequence[str],
    base_sha: str,
    master_ref: str,
    artifacts: Path,
    gpu: str,
    python: str = DEFAULT_PYTHON,
    runner: str | None = None,
    skip_preview: bool = False,
) -> GpuReport:
    """R1-R6, strictly serial.

    Serial is not laziness: benchmark rounds must not share a card with anything
    else or the numbers are meaningless, and a failure in an early round makes the
    later ones moot.
    """
    artifacts.mkdir(parents=True, exist_ok=True)
    report = GpuReport()

    if not nodeids:
        report.add(
            RoundResult(
                name="targets",
                passed=False,
                detail=(
                    "no target nodeid could be inferred. A fix with no behavioural "
                    "check is unverified, and skipping tests is forbidden (§10A.3), "
                    "so the gate fails closed."
                ),
            )
        )
        return report

    try:
        resolved = assert_repo_binding(repo, python)
    except PipelineError as exc:
        report.add(RoundResult(name="repo_binding", passed=False, detail=str(exc)[:600]))
        return report
    report.add(
        RoundResult(name="repo_binding", passed=True, detail=f"flag_gems -> {resolved}")
    )

    # R1: target nodeids on GPU, zero skips. This is the round that proves our fix
    # is actually exercised rather than collected and skipped.
    junit = artifacts / "r1_target_gpu.xml"
    _round(
        report,
        "R1/target_gpu",
        lambda: run_pytest_gate(
            repo=repo,
            nodeids=list(nodeids),
            junit=junit,
            log=artifacts / "r1_target_gpu.log",
            python=python,
            runner=runner,
            gpu=gpu,
            benchmark=False,
            gate_name="target nodeid GPU test",
            require_zero_skips=True,
        ),
        artifact=junit,
    )
    if not report.passed:
        return report

    # R2: whole changed test file on GPU, with locked-base parity as the escape
    # hatch for pre-existing upstream failures.
    for test_file in test_files:
        slug = test_file.replace("/", "_")
        sub = artifacts / f"r2_{slug}"
        sub.mkdir(parents=True, exist_ok=True)

        def _full(tf: str = test_file, dest: Path = sub):
            candidate, baseline = run_full_gpu_gate(
                repo=repo,
                test_file=tf,
                base_sha=base_sha,
                artifact_dir=dest,
                python=python,
                runner=runner,
                gpu=gpu,
            )
            if baseline is not None:
                report.baseline_parity_used.append(tf)
            return candidate

        _round(report, f"R2/full_gpu:{test_file}", _full, artifact=sub)
        if not report.passed:
            return report

    # R3: target nodeids under CI's own reference mode. The round PR #5373 lacked.
    junit = artifacts / "r3_target_quick_cpu.xml"
    _round(
        report,
        "R3/target_quick_cpu",
        lambda: run_pytest_gate(
            repo=repo,
            nodeids=list(nodeids),
            junit=junit,
            log=artifacts / "r3_target_quick_cpu.log",
            python=python,
            runner=runner,
            gpu=gpu,
            benchmark=False,
            gate_name="target nodeid quick-CPU test",
            extra_args=["--ref=cpu", "--quick"],
            require_zero_skips=True,
        ),
        artifact=junit,
    )
    if not report.passed:
        return report

    # R4: whole file under quick-CPU. Upstream skips are tolerated here (the file
    # is not ours), failures are not.
    for test_file in test_files:
        slug = test_file.replace("/", "_")
        junit = artifacts / f"r4_{slug}.xml"
        _round(
            report,
            f"R4/full_quick_cpu:{test_file}",
            lambda tf=test_file, j=junit, s=slug: run_pytest_gate(
                repo=repo,
                nodeids=[tf],
                junit=j,
                log=artifacts / f"r4_{s}.log",
                python=python,
                runner=runner,
                gpu=gpu,
                benchmark=False,
                gate_name=f"complete changed test file quick-CPU test ({tf})",
                extra_args=["--ref=cpu", "--quick"],
                require_zero_skips=False,
            ),
            artifact=junit,
        )
        if not report.passed:
            return report

    # R5: benchmark. Non-blocking on speed (§8: low speedup is a warning, not a
    # defect) but blocking on execution: "benchmark missing" is the 4th most
    # common review complaint, and a comment asking for performance evidence can
    # only be answered by real numbers.
    for bench_file in benchmark_files:
        slug = bench_file.replace("/", "_")
        junit = artifacts / f"r5_{slug}.xml"
        log = artifacts / f"r5_{slug}.log"
        result = _round(
            report,
            f"R5/benchmark:{bench_file}",
            lambda bf=bench_file, j=junit, lg=log: run_pytest_gate(
                repo=repo,
                nodeids=[bf],
                junit=j,
                log=lg,
                python=python,
                runner=runner,
                gpu=gpu,
                benchmark=True,
                gate_name=f"complete changed benchmark file ({bf})",
                require_zero_skips=False,
            ),
            artifact=junit,
        )
        if result is not None and log.exists():
            report.speedups.extend(
                float(m.group(1))
                for m in _SPEEDUP_RE.finditer(log.read_text(encoding="utf-8", errors="replace"))
            )
        if not report.passed:
            return report

    # R6: does the patch still hold on current master? Review fixes sit on PR
    # branches that may be weeks behind.
    if not skip_preview and test_files:
        preview_dir = artifacts / "r6_master_preview"
        preview_dir.mkdir(parents=True, exist_ok=True)
        try:
            preview: PreviewResult = run_current_master_preview_gate(
                repo=repo,
                test_file=test_files[0],
                changed_files=list(changed_files),
                base_sha=base_sha,
                master_ref=master_ref,
                artifact_dir=preview_dir,
                python=python,
                runner=runner,
                gpu=gpu,
            )
        except PipelineError as exc:
            report.add(
                RoundResult(
                    name="R6/master_preview",
                    passed=False,
                    detail=str(exc)[:900],
                    blocking=False,
                    artifact=str(preview_dir),
                )
            )
        else:
            report.preview_attribution = preview.attribution
            # candidate_regression is ours and blocks. conflict / upstream
            # regression are real information but call for a rebase decision by a
            # human, not an automatic block.
            blocking = preview.attribution == "candidate_regression"
            report.add(
                RoundResult(
                    name="R6/master_preview",
                    passed=preview.attribution
                    not in ("candidate_regression", "conflict"),
                    detail=(
                        f"attribution={preview.attribution}"
                        + (
                            f", conflicts={list(preview.conflict_files)}"
                            if preview.conflict_files
                            else ""
                        )
                    ),
                    blocking=blocking,
                    artifact=str(preview_dir),
                )
            )

    return report
