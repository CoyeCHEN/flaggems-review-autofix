#!/usr/bin/env python
"""PR review comments -> verified fix -> submission package. Dry-run by default.

    python review_pipeline.py triage --pr 5373
    python review_pipeline.py fix    --pr 5373 --repo-dir <worktree> [--gpu N]
    python review_pipeline.py submit --pr 5373 --repo-dir <worktree>   # dry-run
    python review_pipeline.py submit --pr 5373 --repo-dir <worktree> --execute

What this adds over the prototype
---------------------------------
The prototype produced patches and ran one pytest round. That is the half of the
job that does not protect anyone: PR #5373 passed exactly that bar and still
failed CI. So the gate is the deliverable here, and it is the full §10A.2.1 set:
eight static gates, then five CI-parity pytest rounds, then a master preview,
then an independent read-back of whatever was published.

Why not extend ``existing_impl_pipeline.py`` directly: its structural gates
require a diff of exactly six files (:341-350) and every manifest entry to map to
a live ATen overload (:407). A review fix usually edits one file and registers
nothing, so it fails both by construction. We import its gate primitives via
``scripts/gates.py`` -- one implementation of the rules, two pipeline shapes.

Scope boundary: only comments in the "no operator expertise needed AND
automatically fixable" quadrant are ever written to disk. Everything else comes
back as a proposal or an expert referral. See ``scripts/triage.py``.
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import re
import subprocess
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

SKILL_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(SKILL_ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import yaml  # noqa: E402

from fixers import TIER_MECHANICAL, select  # noqa: E402

try:  # package import (tests) or direct script execution
    from .cheap_gates import run_cheap_gates
    from .gates import PipelineError
    from .gpu_gates import DEFAULT_PYTHON, pick_idle_gpu, run_gpu_gates
    from .targets import infer_targets
    from .triage import ACTION_APPLY, SUGGESTION_RE, Taxonomy, triage
except ImportError:  # pragma: no cover - direct `python scripts/review_pipeline.py`
    from cheap_gates import run_cheap_gates
    from gates import PipelineError
    from gpu_gates import DEFAULT_PYTHON, pick_idle_gpu, run_gpu_gates
    from targets import infer_targets
    from triage import ACTION_APPLY, SUGGESTION_RE, Taxonomy, triage

TARGET_REPO = "flagos-ai/FlagGems"
TARGET_BRANCH = "master"


# --------------------------------------------------------------------------- IO


def _gh(path: str, token: str, method: str = "GET", payload: dict | None = None) -> Any:
    """GitHub REST via ``gh api``. Token comes from the env only; never logged."""
    cmd = ["gh", "api", "-X", method, path]
    if payload is not None:
        cmd += ["--input", "-"]
    proc = subprocess.run(
        cmd,
        input=json.dumps(payload) if payload is not None else None,
        capture_output=True,
        text=True,
        env=dict(os.environ, GH_TOKEN=token),
        timeout=120,
    )
    if proc.returncode != 0:
        raise PipelineError(f"gh api {method} {path}: {proc.stderr.strip()[:300]}")
    return json.loads(proc.stdout) if proc.stdout.strip() else {}


def _gh_paged(path: str, token: str, pages: int = 10) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    sep = "&" if "?" in path else "?"
    for page in range(1, pages + 1):
        batch = _gh(f"{path}{sep}per_page=100&page={page}", token)
        if not isinstance(batch, list) or not batch:
            break
        out.extend(batch)
        if len(batch) < 100:
            break
    return out


def _git(repo: Path, *args: str, check: bool = True) -> str:
    proc = subprocess.run(
        ["git", *args], cwd=repo, capture_output=True, text=True, timeout=180
    )
    if check and proc.returncode != 0:
        raise PipelineError(f"git {' '.join(args)}: {proc.stderr.strip()[:300]}")
    return proc.stdout.strip()


def _token(env_name: str) -> str:
    token = os.environ.get(env_name)
    if not token:
        raise PipelineError(
            f"no token in environment variable {env_name!r}; export it and retry"
        )
    return token


# ------------------------------------------------------------------- fetch


def resolved_thread_comment_ids(pr: int, repo: str, token: str) -> set[int]:
    """Comment ids inside resolved review threads.

    REST does not expose resolution, so this needs GraphQL. A resolved thread is
    a settled argument; re-patching it would re-litigate something the reviewer
    already accepted. Failure here is non-fatal -- we lose the filter, not the run.
    """
    owner, name = repo.split("/")
    query = (
        "query($owner:String!,$name:String!,$pr:Int!){repository(owner:$owner,"
        "name:$name){pullRequest(number:$pr){reviewThreads(first:100){nodes{"
        "isResolved comments(first:100){nodes{databaseId}}}}}}}"
    )
    proc = subprocess.run(
        [
            "gh", "api", "graphql",
            "-f", f"query={query}",
            "-F", f"owner={owner}",
            "-F", f"name={name}",
            "-F", f"pr={pr}",
        ],
        capture_output=True,
        text=True,
        env=dict(os.environ, GH_TOKEN=token),
        timeout=120,
    )
    if proc.returncode != 0:
        return set()
    try:
        threads = json.loads(proc.stdout)["data"]["repository"]["pullRequest"][
            "reviewThreads"
        ]["nodes"]
    except (KeyError, TypeError, json.JSONDecodeError):
        return set()
    return {
        comment["databaseId"]
        for thread in threads
        if thread.get("isResolved")
        for comment in (thread.get("comments") or {}).get("nodes", [])
        if comment.get("databaseId")
    }


def fetch_comments(pr: int, repo: str, token: str) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Actionable inline review comments, shaped like corpus cases.

    Dropped: our own replies (not review requests), comments with no file anchor
    (nothing to patch), and resolved threads.
    """
    pr_meta = _gh(f"repos/{repo}/pulls/{pr}", token)
    author = (pr_meta.get("user") or {}).get("login")
    head_sha = (pr_meta.get("head") or {}).get("sha")
    raw = _gh_paged(f"repos/{repo}/pulls/{pr}/comments", token)
    resolved = resolved_thread_comment_ids(pr, repo, token)

    cases: list[dict[str, Any]] = []
    for comment in raw:
        login = (comment.get("user") or {}).get("login")
        if login == author or not comment.get("path"):
            continue
        if comment.get("id") in resolved:
            continue
        body = comment.get("body") or ""
        suggestion = SUGGESTION_RE.search(body)
        cases.append(
            {
                "case_id": str(comment["id"]),
                "pr": pr,
                "url": comment.get("html_url"),
                "path": comment["path"],
                "line": comment.get("line") or comment.get("original_line"),
                "body": body,
                "diff_hunk": comment.get("diff_hunk"),
                "suggestion": suggestion.group(1) if suggestion else None,
                "reviewer": login,
                "anchor_commit": comment.get("original_commit_id") or head_sha,
                # Live comments carry no L2 label. classify_l2 is the l3-annotation
                # skill's job; without it the quadrant is "unknown", which triage
                # routes to proposal rather than auto-apply. Deliberately not
                # guessed here.
                "l2": comment.get("l2"),
                "subpattern": _subpattern(body),
            }
        )
    return pr_meta, cases


def _subpattern(body: str) -> str:
    from build_corpus import classify_subpattern

    return classify_subpattern(body, "unlabelled")


# CSV column -> case field. The annotation CSV is written for humans (Chinese
# headers, UTF-8 BOM), so the mapping lives here rather than in the CSV.
_CSV_COLUMNS = {
    "operator": "算子名",
    "pr": "PR ID",
    "state": "PR状态",
    "link": "comments Link",
    "l2": "comment类别",
    "summary": "comment信息",
    "needs_expert": "是否需要算子专家",
    "verifiable": "是否可验证",
}


def load_annotated_cases(
    csv_path: Path, token: str, *, pr: int | None = None, repo: str = TARGET_REPO
) -> list[dict[str, Any]]:
    """Cases from the L3 annotation CSV, hydrated with the live comment bodies.

    Why this exists: comments fetched straight from GitHub carry no L2 label, and
    triage refuses to auto-apply an unlabelled comment. So a purely live run can
    never reach ``auto_apply`` -- verified on PR #5178/#5174, where the only two
    unresolved comments both fell through to ``proposal`` on ``l2: null``.

    The annotation CSV has the label. It does not have the comment body, the file
    path, or the diff hunk, so each row is joined back to its REST comment by the
    ``#discussion_r<id>`` anchor in its link. Rows without that anchor are PR-level
    comments with nothing to patch and are dropped, with a reason.
    """
    rows = list(
        csv.DictReader(csv_path.read_text(encoding="utf-8-sig").splitlines())
    )
    missing = [c for c in _CSV_COLUMNS.values() if rows and c not in rows[0]]
    if missing:
        raise PipelineError(f"{csv_path} is missing columns: {missing}")

    col = _CSV_COLUMNS
    cases: list[dict[str, Any]] = []
    for row in rows:
        anchor = re.search(r"#discussion_r(\d+)", row[col["link"]] or "")
        if not anchor:
            continue
        row_pr = re.sub(r"\D", "", row[col["pr"]] or "")
        if pr is not None and row_pr != str(pr):
            continue
        comment_id = anchor.group(1)
        try:
            comment = _gh(f"repos/{repo}/pulls/comments/{comment_id}", token)
        except PipelineError:
            # A deleted comment is not an error in the annotation; skip it.
            continue
        if not comment.get("path"):
            continue
        body = comment.get("body") or ""
        suggestion = SUGGESTION_RE.search(body)
        cases.append(
            {
                "case_id": comment_id,
                "pr": int(row_pr) if row_pr else pr,
                "url": comment.get("html_url") or row[col["link"]],
                "path": comment["path"],
                "line": comment.get("line") or comment.get("original_line"),
                "body": body,
                "diff_hunk": comment.get("diff_hunk"),
                "suggestion": suggestion.group(1) if suggestion else None,
                "reviewer": (comment.get("user") or {}).get("login"),
                "anchor_commit": comment.get("original_commit_id"),
                # The whole point of the CSV: a human-adjudicated L2 label.
                "l2": (row[col["l2"]] or "").strip() or None,
                "subpattern": _subpattern(body),
                "annotation": {
                    "operator": row[col["operator"]],
                    "summary": row[col["summary"]],
                    "needs_expert": row[col["needs_expert"]],
                    "verifiable": row[col["verifiable"]],
                    "pr_state": row[col["state"]],
                },
            }
        )
    return cases


# ------------------------------------------------------------------- apply


@dataclass
class AppliedFix:
    case_id: str
    path: str
    url: str | None
    fixer: str
    tier: str
    confidence: float
    notes: list[str] = field(default_factory=list)
    line_ranges: list[tuple[int, int]] = field(default_factory=list)


@dataclass
class ApplyOutcome:
    applied: list[AppliedFix] = field(default_factory=list)
    declined: list[dict[str, Any]] = field(default_factory=list)
    files: list[str] = field(default_factory=list)

    def claimed_ranges(self) -> dict[str, list[tuple[int, int]]]:
        out: dict[str, list[tuple[int, int]]] = {}
        for fix in self.applied:
            out.setdefault(fix.path, []).extend(fix.line_ranges)
        return out

    def to_dict(self) -> dict[str, Any]:
        return {
            "applied": [asdict(f) for f in self.applied],
            "declined": self.declined,
            "files": self.files,
        }


def _changed_ranges(before: str, after: str) -> list[tuple[int, int]]:
    """Post-image line ranges that differ, so each fix can claim its own hunks.

    Without this the hunk-attribution gate cannot tell a requested fix from an
    edit that rode along -- which is the whole point of that gate.
    """
    import difflib

    ranges: list[tuple[int, int]] = []
    matcher = difflib.SequenceMatcher(
        None, before.splitlines(), after.splitlines(), autojunk=False
    )
    for tag, _i1, _i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            continue
        # A deletion has j1 == j2; claim the surrounding line so the hunk that
        # git reports still falls inside a claimed range.
        lo = j1 + 1
        hi = max(j2, j1 + 1)
        ranges.append((max(lo - 1, 1), hi + 1))
    return ranges


def apply_fixes(
    cases: list[dict[str, Any]],
    verdicts: list[Any],
    repo: Path,
) -> ApplyOutcome:
    """Write only the auto_apply verdicts, mechanical tier first.

    Files are re-read for every case so a second fix sees the first one's result.
    When two fixes collide the later one's pattern no longer matches and it is
    recorded as declined -- visible, not silently lost.
    """
    by_id = {str(c.get("case_id")): c for c in cases}
    outcome = ApplyOutcome()
    touched: set[str] = set()

    ordered = sorted(
        (v for v in verdicts if v.action == ACTION_APPLY),
        key=lambda v: 0 if v.tier == TIER_MECHANICAL else 1,
    )

    for verdict in ordered:
        case = by_id.get(verdict.case_id)
        if case is None:
            continue
        fixer = select(case)
        if fixer is None:
            outcome.declined.append(
                {"case_id": verdict.case_id, "path": verdict.path,
                 "reason": "fixer disappeared between triage and apply"}
            )
            continue

        target = repo / case["path"]
        if not target.exists():
            outcome.declined.append(
                {"case_id": verdict.case_id, "path": case["path"],
                 "reason": f"{case['path']} does not exist in the worktree"}
            )
            continue

        before = target.read_text(encoding="utf-8")
        # Some fixers need to look at the tree, not just the one file -- the
        # license-header fixer copies the local spelling from a sibling rather
        # than hardcoding one of the repository's two variants.
        case["_repo"] = str(repo)
        try:
            result = fixer.fix(case, before)
        except Exception as exc:  # a misbehaving fixer must not abort the batch
            outcome.declined.append(
                {"case_id": verdict.case_id, "path": case["path"],
                 "reason": f"fixer {fixer.name} raised {type(exc).__name__}: {exc}"[:300]}
            )
            continue

        if not result.applied or result.new_content is None:
            outcome.declined.append(
                {"case_id": verdict.case_id, "path": case["path"], "fixer": fixer.name,
                 "tier": fixer.tier, "reason": result.reason or result.error or "declined"}
            )
            continue
        if result.new_content == before:
            outcome.declined.append(
                {"case_id": verdict.case_id, "path": case["path"], "fixer": fixer.name,
                 "reason": "patch is a no-op; superseded by an earlier fix"}
            )
            continue

        target.write_text(result.new_content, encoding="utf-8")
        touched.add(case["path"])
        outcome.applied.append(
            AppliedFix(
                case_id=verdict.case_id,
                path=case["path"],
                url=case.get("url"),
                fixer=fixer.name,
                tier=fixer.tier,
                confidence=result.confidence,
                notes=list(result.notes),
                line_ranges=_changed_ranges(before, result.new_content),
            )
        )

    outcome.files = sorted(touched)
    return outcome


# ------------------------------------------------------------------- manifest


def write_manifest(
    path: Path,
    *,
    pr_meta: dict[str, Any],
    repo_name: str,
    gpu: str,
    python: str,
    triage_report: Any,
    outcome: ApplyOutcome,
    targets: Any,
    cheap: Any = None,
    gpu_report: Any = None,
) -> None:
    """An audit record, not an input contract.

    ``existing_impl_pipeline``'s manifest is hand-written and the pipeline checks
    the code against it. This one runs the other way: the pipeline writes what it
    did so a human can check the pipeline. Same file name, opposite direction --
    worth being explicit about, because confusing the two would invite someone to
    hand-edit this and expect it to change behaviour.
    """
    doc = {
        "schema_version": 1,
        "workflow": "review_comment_fix",
        "generated": "by review_pipeline.py -- do not hand-edit",
        "pull_request": {
            "number": pr_meta.get("number"),
            "repo": repo_name,
            "head_sha": (pr_meta.get("head") or {}).get("sha"),
            "head_ref": (pr_meta.get("head") or {}).get("ref"),
            "base_ref": (pr_meta.get("base") or {}).get("ref"),
            "author": (pr_meta.get("user") or {}).get("login"),
            "state": pr_meta.get("state"),
        },
        "environment": {"gpu": gpu, "python": python},
        "triage": triage_report.to_dict(),
        "fixes": outcome.to_dict(),
        "targets": targets.to_dict() if targets else None,
        "gates": {
            "cheap": cheap.to_dict() if cheap else None,
            "gpu": gpu_report.to_dict() if gpu_report else None,
        },
    }
    path.write_text(
        yaml.safe_dump(doc, allow_unicode=True, sort_keys=False), encoding="utf-8"
    )


def build_report(manifest: dict[str, Any]) -> str:
    """Human-readable Chinese report. The audience is a reviewer, not a log parser."""
    pr = manifest["pull_request"]
    triage_d = manifest["triage"]
    fixes = manifest["fixes"]
    gates = manifest.get("gates") or {}
    cheap = gates.get("cheap") or {}
    gpu = gates.get("gpu") or {}

    lines = [
        f"# PR #{pr['number']} review comment 修复报告",
        "",
        f"- 仓库：{pr['repo']}  分支：{pr.get('head_ref')}  head：{(pr.get('head_sha') or '')[:12]}",
        f"- comment 总数：{triage_d['total']}",
        "",
        "## 分流结果",
        "",
        "| 处置 | 数量 | 含义 |",
        "|---|---|---|",
    ]
    meaning = {
        "auto_apply": "可自动化象限，已尝试自动修复",
        "proposal": "需人工决策，只给建议不改代码",
        "needs_operator_expert": "需算子专家判断，本 pipeline 不碰",
        "unrouted": "无 fixer 认领，交回人工",
    }
    for action, count in sorted(triage_d["by_action"].items()):
        lines.append(f"| {action} | {count} | {meaning.get(action, '')} |")

    lines += ["", "## 已应用的修复", ""]
    if fixes["applied"]:
        for item in fixes["applied"]:
            notes = "；".join(item.get("notes") or []) or "已应用"
            lines.append(
                f"- `{item['path']}` ← {item['fixer']}（{item['tier']}，"
                f"置信度 {item['confidence']}）：{notes}"
            )
    else:
        lines.append("（无）")

    if fixes["declined"]:
        lines += ["", "## 未自动修复（如实记录，不掩盖）", ""]
        for item in fixes["declined"]:
            lines.append(f"- `{item.get('path')}`：{item.get('reason')}")

    lines += ["", "## 验证门禁", ""]
    if not cheap and not gpu:
        lines.append("未运行（无文件改动或提前退出）。")
    else:
        lines += ["| 门禁 | 结果 | 说明 |", "|---|---|---|"]
        for gate in cheap.get("gates", []):
            mark = "通过" if gate["passed"] else "**失败**"
            lines.append(f"| {gate['name']} | {mark} | {gate['detail'][:150]} |")
        for rnd in gpu.get("rounds", []):
            mark = "通过" if rnd["passed"] else "**失败**"
            summary = rnd.get("summary") or {}
            detail = (
                f"{summary['tests']} tests, {summary['failures']} failed, "
                f"{summary['errors']} errors, {summary['skipped']} skipped"
                if summary
                else rnd["detail"][:150]
            )
            lines.append(f"| {rnd['name']} | {mark} | {detail} |")
        if gpu.get("baseline_parity_used"):
            lines += [
                "",
                "> 以下文件按 baseline parity 放行（整文件 GPU 有上游既有失败，"
                f"候选未引入新增异常）：{gpu['baseline_parity_used']}",
            ]
        if gpu.get("speedups"):
            vals = gpu["speedups"]
            lines += [
                "",
                f"benchmark 采集到 {len(vals)} 个 speedup，范围 "
                f"{min(vals):.3f}x – {max(vals):.3f}x（输入分布为 torch.randn，"
                "非全值域结论）",
            ]
        if gpu.get("preview_attribution"):
            lines += ["", f"最新 master 叠加归因：{gpu['preview_attribution']}"]

    lines += [
        "",
        "## 结论",
        "",
        (
            "全部阻断门禁通过。"
            if cheap.get("passed") and gpu.get("passed")
            else "**存在未通过的门禁，不得提交。**"
        ),
        "",
        "注：门禁全绿只证明修复没有改坏既有行为，不自动证明 reviewer 的诉求已被满足；"
        "后者仍需人工确认。",
    ]
    return "\n".join(lines)


def build_reply(manifest: dict[str, Any]) -> str:
    """Reply draft for the PR thread. Honest about what was not fixed."""
    fixes = manifest["fixes"]
    gpu = (manifest.get("gates") or {}).get("gpu") or {}
    lines = ["Addressed the review comments as follows.", ""]
    if fixes["applied"]:
        lines.append("**Fixed**")
        for item in fixes["applied"]:
            notes = "; ".join(item.get("notes") or []) or "applied"
            lines.append(f"- `{item['path']}`: {notes}")
        lines.append("")
    pending = [
        v
        for v in manifest["triage"]["cases"]
        if v["action"] in ("proposal", "needs_operator_expert", "unrouted")
    ]
    if pending:
        lines.append("**Not auto-applied (needs a human decision)**")
        for item in pending:
            lines.append(f"- `{item.get('path')}`: {item['rationale']}")
        lines.append("")
    rounds = [r["name"] for r in gpu.get("rounds", []) if r["passed"]]
    if rounds:
        lines.append(
            "Verified locally: " + ", ".join(rounds) + "; pre-commit clean."
        )
    return "\n".join(lines)


# ------------------------------------------------------------------- commands


def _collect_cases(
    args: argparse.Namespace, token: str
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """PR metadata plus the cases to work on, from the CSV when one is given.

    ``--cases-csv`` is the labelled path and the only one that can reach
    ``auto_apply``; the live path is left as the default because it is what a
    fresh review actually looks like.
    """
    pr_meta = _gh(f"repos/{args.repo}/pulls/{args.pr}", token)
    if getattr(args, "cases_csv", ""):
        cases = load_annotated_cases(
            Path(args.cases_csv), token, pr=args.pr, repo=args.repo
        )
        return pr_meta, cases
    return fetch_comments(args.pr, args.repo, token)


def cmd_triage(args: argparse.Namespace) -> int:
    token = _token(args.token_env)
    _pr_meta, cases = _collect_cases(args, token)
    report = triage(cases, mechanical_only=args.mechanical_only)
    print(json.dumps(report.to_dict(), ensure_ascii=False, indent=2))
    if not cases:
        print(f"\nPR #{args.pr}: 无可处理的 inline review comment。", file=sys.stderr)
    return 0


def cmd_fix(args: argparse.Namespace) -> int:
    token = _token(args.token_env)
    repo = Path(args.repo_dir).resolve()
    if not (repo / ".git").exists():
        raise PipelineError(f"{repo} is not a git repository or worktree")
    artifacts = Path(args.artifacts_dir).resolve()
    artifacts.mkdir(parents=True, exist_ok=True)

    pr_meta, cases = _collect_cases(args, token)
    if pr_meta.get("state") != "open":
        raise PipelineError(
            f"PR #{args.pr} is {pr_meta.get('state')}; refusing to patch a closed PR"
        )
    if not cases:
        print(f"PR #{args.pr}: 无可处理的 comment，无需修复。")
        return 0

    report = triage(cases, taxonomy=Taxonomy(), mechanical_only=args.mechanical_only)
    outcome = apply_fixes(cases, report.verdicts, repo)

    base = args.base or pr_meta["head"]["sha"]
    targets = infer_targets(repo, outcome.files, base) if outcome.files else None

    cheap = gpu_report = None
    if outcome.files:
        message = args.message or f"Fix review comments for PR #{args.pr}"
        cheap = run_cheap_gates(
            repo,
            expected_files=set(outcome.files),
            base=base,
            claimed_ranges=outcome.claimed_ranges(),
            message=message,
        )
        if cheap.passed and not args.no_gpu:
            gpu = args.gpu or pick_idle_gpu()
            gpu_report = run_gpu_gates(
                repo,
                nodeids=targets.nodeids,
                test_files=targets.test_files,
                benchmark_files=targets.benchmark_files,
                changed_files=outcome.files,
                base_sha=base,
                master_ref=args.master_ref,
                artifacts=artifacts / "gpu",
                gpu=gpu,
                python=args.python,
            )
    else:
        print("没有文件被修改，无需验证。", file=sys.stderr)

    manifest_path = artifacts / "review-manifest.yaml"
    write_manifest(
        manifest_path,
        pr_meta=pr_meta,
        repo_name=args.repo,
        gpu=args.gpu or "unset",
        python=args.python,
        triage_report=report,
        outcome=outcome,
        targets=targets,
        cheap=cheap,
        gpu_report=gpu_report,
    )
    manifest = yaml.safe_load(manifest_path.read_text(encoding="utf-8"))
    (artifacts / "fix_report.md").write_text(build_report(manifest), encoding="utf-8")
    (artifacts / "reply.md").write_text(build_reply(manifest), encoding="utf-8")

    print(build_report(manifest))
    print(f"\nartifacts: {artifacts}", file=sys.stderr)

    blocked = (cheap is not None and not cheap.passed) or (
        gpu_report is not None and not gpu_report.passed
    )
    return 1 if blocked else 0


def cmd_submit(args: argparse.Namespace) -> int:
    """Push verified fixes onto the PR branch. Needs --execute and a clean gate."""
    token = _token(args.token_env)
    artifacts = Path(args.artifacts_dir).resolve()
    manifest_path = artifacts / "review-manifest.yaml"
    if not manifest_path.exists():
        raise PipelineError("run `fix` first; no review-manifest.yaml to submit")
    manifest = yaml.safe_load(manifest_path.read_text(encoding="utf-8"))

    files = manifest["fixes"]["files"]
    if not files:
        print("无改动可提交。")
        return 0

    gates_d = manifest.get("gates") or {}
    cheap_ok = (gates_d.get("cheap") or {}).get("passed")
    gpu_ok = (gates_d.get("gpu") or {}).get("passed")
    if not (cheap_ok and gpu_ok):
        raise PipelineError(
            "refusing to submit: not every blocking gate passed. Per CLAUDE.md §10A.3 "
            "the gates may not be bypassed -- fix the failures or handle the comment "
            "by hand."
        )

    if not args.execute:
        print(
            json.dumps(
                {
                    "mode": "dry-run",
                    "would_push_files": files,
                    "target": f"{args.repo} PR #{manifest['pull_request']['number']}",
                    "branch": manifest["pull_request"]["head_ref"],
                    "note": "用户明确批准后再加 --execute",
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0

    from github_git_data import GitHubGitDataTransport

    repo = Path(args.repo_dir).resolve()
    pr_number = manifest["pull_request"]["number"]
    live = _gh(f"repos/{args.repo}/pulls/{pr_number}", token)
    head = live["head"]
    if head["sha"] != manifest["pull_request"]["head_sha"]:
        raise PipelineError(
            f"PR head moved since verification ({manifest['pull_request']['head_sha'][:12]} "
            f"-> {head['sha'][:12]}); re-run `fix` so the evidence matches what is pushed"
        )

    transport = GitHubGitDataTransport(token)
    commit_sha = transport.publish_files(
        repo_dir=repo,
        file_paths=files,
        target_repo=args.repo,
        fork_repo=head["repo"]["full_name"],
        base_sha=head["sha"],
        branch=head["ref"],
        commit_message=args.message or f"Fix review comments for PR #{pr_number}",
        update_existing_branch=True,
        expected_current_head=head["sha"],
    )

    # Independent read-back: §10A.2.1 #7 -- never trust the publish call's own
    # word about what landed.
    after = _gh(f"repos/{args.repo}/pulls/{pr_number}", token)
    remote_files = sorted(
        f["filename"] for f in _gh_paged(f"repos/{args.repo}/pulls/{pr_number}/files", token)
    )
    verification = {
        "pushed_commit": commit_sha,
        "branch": head["ref"],
        "head_after": after["head"]["sha"],
        "head_matches": after["head"]["sha"] == commit_sha,
        "pr_files": remote_files,
        "expected_files_present": all(f in remote_files for f in files),
    }
    (artifacts / "remote_verification.json").write_text(
        json.dumps(verification, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(json.dumps(verification, ensure_ascii=False, indent=2))
    if not (verification["head_matches"] and verification["expected_files_present"]):
        raise PipelineError(
            "remote read-back disagrees with what we intended to publish; inspect "
            f"{artifacts / 'remote_verification.json'}"
        )
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    sub = parser.add_subparsers(dest="command", required=True)

    for name, handler in (
        ("triage", cmd_triage),
        ("fix", cmd_fix),
        ("submit", cmd_submit),
    ):
        p = sub.add_parser(name)
        p.add_argument("--pr", type=int, required=True)
        p.add_argument("--repo", default=TARGET_REPO)
        p.add_argument("--token-env", default="githubapi")
        p.add_argument("--mechanical-only", action="store_true")
        if name in ("triage", "fix"):
            p.add_argument(
                "--cases-csv",
                default="",
                help="L3 annotation CSV; supplies the L2 labels that live "
                "comments lack, and is the only path that can reach auto_apply",
            )
        p.set_defaults(handler=handler)
        if name in ("fix", "submit"):
            p.add_argument("--repo-dir", required=True)
            p.add_argument("--artifacts-dir", default="artifacts/review")
            p.add_argument("--message", default="")
        if name == "fix":
            p.add_argument("--base", default="", help="default: the PR head SHA")
            p.add_argument("--master-ref", default="upstream/master")
            p.add_argument("--gpu", default="", help="default: first idle card")
            p.add_argument("--python", default=DEFAULT_PYTHON)
            p.add_argument(
                "--no-gpu",
                action="store_true",
                help="static gates only; the result is NOT submittable",
            )
        if name == "submit":
            p.add_argument(
                "--execute",
                action="store_true",
                help="perform the remote write; requires prior human approval",
            )
    return parser


def main() -> None:
    args = build_parser().parse_args()
    try:
        raise SystemExit(args.handler(args))
    except PipelineError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        raise SystemExit(2)


if __name__ == "__main__":
    main()
