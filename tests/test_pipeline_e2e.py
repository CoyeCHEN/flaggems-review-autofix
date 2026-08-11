"""End-to-end tests for the fix loop, with no network and no GPU.

These cover the wiring that unit tests miss: does a triage verdict actually reach
the right fixer, does the applied patch get its line ranges claimed so the
attribution gate can see them, does the manifest come out loadable, and -- most
importantly -- does ``submit`` refuse to publish when a gate failed.

GitHub is not stubbed out; ``apply_fixes`` and the report/manifest builders are
called directly with corpus-shaped cases, which is what ``fetch_comments`` would
have produced.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
import yaml

from scripts.cheap_gates import run_cheap_gates
from scripts.review_pipeline import (
    _changed_ranges,
    apply_fixes,
    build_reply,
    build_report,
    write_manifest,
)
from scripts.targets import infer_targets
from scripts.triage import triage


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=repo, capture_output=True, text=True, check=True
    ).stdout.strip()


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    (root / "src" / "flag_gems" / "ops").mkdir(parents=True)
    (root / "tests").mkdir()
    (root / "src" / "flag_gems" / "ops" / "divide.py").write_text(
        "import logging\n\nlogger = logging.getLogger(__name__)\n\n\n"
        "def divide(a, b):\n"
        "    logger.debug('GEMS DIVIDE')\n"
        "    return a / b\n",
        encoding="utf-8",
    )
    (root / "tests" / "test_div.py").write_text(
        "import pytest\n\n\n"
        "@pytest.mark.divide\ndef test_accuracy_divide():\n    assert True\n",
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


def _suggestion_case(**kw):
    case = {
        "case_id": "9001",
        "pr": 5373,
        "url": "https://github.com/flagos-ai/FlagGems/pull/5373#discussion_r9001",
        "path": "src/flag_gems/ops/divide.py",
        "line": 7,
        "reviewer": "someone-else",
        "l2": "naming_style_format",
        "subpattern": "github_suggestion",
        "body": (
            "the KunlunXin backend needs its own prefix\n"
            "```suggestion\n"
            "    logger.debug('GEMS_KUNLUNXIN DIVIDE')\n"
            "```"
        ),
        "suggestion": "    logger.debug('GEMS_KUNLUNXIN DIVIDE')\n",
        "diff_hunk": (
            "@@ -5,2 +5,3 @@\n def divide(a, b):\n"
            "+    logger.debug('GEMS DIVIDE')"
        ),
    }
    case.update(kw)
    return case


def test_a_suggestion_comment_flows_from_triage_to_a_patched_file(
    repo: Path,
) -> None:
    cases = [_suggestion_case()]
    report = triage(cases)
    assert report.verdicts[0].action == "auto_apply"

    outcome = apply_fixes(cases, report.verdicts, repo)
    assert outcome.files == ["src/flag_gems/ops/divide.py"], outcome.declined
    text = (repo / "src" / "flag_gems" / "ops" / "divide.py").read_text()
    assert "GEMS_KUNLUNXIN DIVIDE" in text


def test_an_applied_fix_claims_its_hunks_so_attribution_passes(
    repo: Path, base: str
) -> None:
    cases = [_suggestion_case()]
    verdicts = triage(cases).verdicts
    outcome = apply_fixes(cases, verdicts, repo)
    assert outcome.applied

    gates = run_cheap_gates(
        repo,
        expected_files=set(outcome.files),
        base=base,
        claimed_ranges=outcome.claimed_ranges(),
        message="Fix logger prefix for the KunlunXin backend",
        allow_test_deletions=(),
    )
    attribution = [g for g in gates.gates if g.name == "scope/attribution"]
    assert attribution and attribution[0].passed, gates.to_dict()


def test_an_unclaimed_edit_alongside_a_real_fix_is_caught(
    repo: Path, base: str
) -> None:
    """The ride-along case, end to end: the pipeline must not launder it."""
    cases = [_suggestion_case()]
    outcome = apply_fixes(cases, triage(cases).verdicts, repo)
    target = repo / "src" / "flag_gems" / "ops" / "divide.py"
    target.write_text(target.read_text() + "\n\ndef unrelated():\n    return 0\n")

    gates = run_cheap_gates(
        repo,
        expected_files=set(outcome.files),
        base=base,
        claimed_ranges=outcome.claimed_ranges(),
        message="ok",
    )
    assert not gates.passed
    assert any(
        g.name == "scope/attribution" and not g.passed for g in gates.gates
    ), gates.to_dict()


def test_expert_comments_never_touch_the_worktree(repo: Path) -> None:
    before = (repo / "src" / "flag_gems" / "ops" / "divide.py").read_text()
    cases = [
        _suggestion_case(
            case_id="9002",
            l2="numerical_dtype_precision",
            body="fp16 accumulation is unstable here\n```suggestion\n    return a / b\n```",
        )
    ]
    report = triage(cases)
    assert report.verdicts[0].action == "needs_operator_expert"
    outcome = apply_fixes(cases, report.verdicts, repo)
    assert outcome.files == []
    assert (repo / "src" / "flag_gems" / "ops" / "divide.py").read_text() == before


def test_a_fixer_that_raises_does_not_abort_the_batch(repo: Path) -> None:
    """One bad case must not cost the other fixes in the same run."""
    good = _suggestion_case()
    broken = _suggestion_case(case_id="9003", path="does/not/exist.py")
    cases = [broken, good]
    outcome = apply_fixes(cases, triage(cases).verdicts, repo)
    assert outcome.files == ["src/flag_gems/ops/divide.py"]
    assert any("does not exist" in d["reason"] for d in outcome.declined)


def test_manifest_round_trips_and_the_report_names_every_bucket(
    repo: Path, base: str, tmp_path: Path
) -> None:
    cases = [
        _suggestion_case(),
        _suggestion_case(case_id="9004", l2="algorithm_logic", subpattern="logger_prefix"),
        _suggestion_case(case_id="9005", l2=None, subpattern="logger_prefix"),
    ]
    report = triage(cases)
    outcome = apply_fixes(cases, report.verdicts, repo)
    targets = infer_targets(repo, outcome.files, base)
    gates = run_cheap_gates(
        repo,
        expected_files=set(outcome.files),
        base=base,
        claimed_ranges=outcome.claimed_ranges(),
        message="Fix logger prefix",
    )

    manifest_path = tmp_path / "review-manifest.yaml"
    write_manifest(
        manifest_path,
        pr_meta={
            "number": 5373,
            "head": {"sha": "a" * 40, "ref": "pr/view_as_complex"},
            "base": {"ref": "master"},
            "user": {"login": "CoyeCHEN"},
            "state": "open",
        },
        repo_name="flagos-ai/FlagGems",
        gpu="3",
        python="/usr/bin/python3",
        triage_report=report,
        outcome=outcome,
        targets=targets,
        cheap=gates,
    )
    manifest = yaml.safe_load(manifest_path.read_text(encoding="utf-8"))
    assert manifest["workflow"] == "review_comment_fix"
    assert manifest["pull_request"]["number"] == 5373
    assert manifest["targets"]["nodeids"]

    text = build_report(manifest)
    assert "needs_operator_expert" in text
    assert "算子专家" in text
    # The honesty clause: gates green does not mean the reviewer is satisfied.
    assert "不自动证明" in text

    reply = build_reply(manifest)
    assert "Not auto-applied" in reply


def test_report_says_blocked_when_a_gate_failed(
    repo: Path, base: str, tmp_path: Path
) -> None:
    cases = [_suggestion_case()]
    report = triage(cases)
    outcome = apply_fixes(cases, report.verdicts, repo)
    target = repo / "src" / "flag_gems" / "ops" / "divide.py"
    target.write_text(target.read_text() + "\n# unclaimed\n")
    gates = run_cheap_gates(
        repo,
        expected_files=set(outcome.files),
        base=base,
        claimed_ranges=outcome.claimed_ranges(),
        message="ok",
    )
    manifest_path = tmp_path / "m.yaml"
    write_manifest(
        manifest_path,
        pr_meta={"number": 1, "head": {"sha": "b" * 40, "ref": "x"},
                 "base": {"ref": "master"}, "user": {"login": "u"}, "state": "open"},
        repo_name="flagos-ai/FlagGems",
        gpu="3",
        python="/usr/bin/python3",
        triage_report=report,
        outcome=outcome,
        targets=None,
        cheap=gates,
    )
    manifest = yaml.safe_load(manifest_path.read_text(encoding="utf-8"))
    assert "不得提交" in build_report(manifest)


def test_submit_refuses_a_manifest_whose_gates_did_not_pass(tmp_path: Path) -> None:
    """The gate cannot be bypassed by running submit anyway (§10A.3)."""
    from scripts.review_pipeline import PipelineError, build_parser, cmd_submit

    artifacts = tmp_path / "artifacts"
    artifacts.mkdir()
    (artifacts / "review-manifest.yaml").write_text(
        yaml.safe_dump(
            {
                "pull_request": {"number": 5373, "head_sha": "c" * 40, "head_ref": "x"},
                "fixes": {"files": ["src/flag_gems/ops/divide.py"],
                          "applied": [], "declined": []},
                "triage": {"total": 0, "by_action": {}, "cases": []},
                "gates": {"cheap": {"passed": True}, "gpu": {"passed": False}},
            }
        ),
        encoding="utf-8",
    )
    args = build_parser().parse_args(
        [
            "submit",
            "--pr", "5373",
            "--repo-dir", str(tmp_path),
            "--artifacts-dir", str(artifacts),
        ]
    )
    import os

    os.environ.setdefault("githubapi", "placeholder-not-a-real-token")
    with pytest.raises(PipelineError, match="refusing to submit"):
        cmd_submit(args)


def test_a_left_side_anchored_suggestion_is_declined_not_misplaced(
    repo: Path,
) -> None:
    """A comment on a deleted line has no post-image target.

    Falling back to the preceding context line would overwrite a line the
    reviewer never marked -- here it would clobber the ``def divide`` signature
    with an indented logger call and break the file.
    """
    before = (repo / "src" / "flag_gems" / "ops" / "divide.py").read_text()
    cases = [
        _suggestion_case(
            diff_hunk=(
                "@@ -5,3 +5,3 @@\n def divide(a, b):\n"
                "-    logger.debug('GEMS DIVIDE')"
            ),
            line=None,
        )
    ]
    outcome = apply_fixes(cases, triage(cases).verdicts, repo)
    assert outcome.files == []
    assert any("anchor" in d["reason"] for d in outcome.declined), outcome.declined
    assert (repo / "src" / "flag_gems" / "ops" / "divide.py").read_text() == before


def test_changed_ranges_covers_a_pure_deletion() -> None:
    """A deleted line has zero post-image length; the claim must still cover it."""
    before = "a\nb\nc\n"
    after = "a\nc\n"
    ranges = _changed_ranges(before, after)
    assert ranges
    lo, hi = ranges[0]
    assert lo <= 2 <= hi
