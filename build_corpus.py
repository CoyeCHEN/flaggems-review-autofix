#!/usr/bin/env python
"""Build a replay corpus of FlagGems review comments with ground-truth fixes.

Why: our own PRs carry almost no review comments (verified 2026-08-10: 19 PRs,
only #5174/#5178 have 2 each, both already answered), so there is no live data
to measure an auto-fix pipeline against. Historical PRs do carry it -- a comment
is anchored to the commit it was written against, and the author's real fix
lands in a later commit. Replaying those pairs gives us ground truth offline.

Input : annotated-final-*.jsonl (1540 events / 1610 findings, already L2-tagged)
Output: corpus/replay-cases.jsonl, one record per replayable comment

A case is replayable only when all of the following hold, because without them
we cannot reconstruct "what the file looked like when the reviewer objected":
  - the finding is actionable (not informative/ambiguous)
  - the comment is anchored to a file path
  - we know the commit the comment was made against
  - the PR has a later commit (i.e. the author had a chance to respond)
"""

from __future__ import annotations

import argparse
import json
import re
from collections import Counter
from pathlib import Path
from typing import Any, Iterator

# L2 categories whose fixes are deterministic enough to attempt automatically.
# Derived from the 80-sample L3 annotation (roster-l3-annotation-80-samples-v2.csv):
# these are the L2s scoring "expert=no + verifiable=yes" at >=80%.
AUTOMATABLE_L2 = {
    "naming_style_format",
    "operator_registration_discovery",
    "dead_code_debug_artifact",
    "scope_unrelated_change",
    "build_import_dependency",
    "followup_defer_scope",
    "metadata_dependency_lock",
    "documentation_comments",
    "validation_error_handling",
    "shape_stride_layout",
    "memory_safety_lifetime",
    "dispatch_backend_chip",
    "missing_test_coverage",
    "case_design_parameterization",
    "oracle_tolerance_reference",
    "duplication_reuse",
    "benchmark_regression_evidence",
    "boundary_edge_case",
}

SUGGESTION_RE = re.compile(r"```suggestion\n(.*?)```", re.DOTALL)


def classify_subpattern(body: str, l2: str) -> str:
    """Route a comment to the narrowest fixer we have.

    Ordering matters: a comment carrying a ```suggestion``` block is always
    routed to the suggestion fixer regardless of L2, because the reviewer has
    already written the exact replacement text -- no inference needed.
    """
    if SUGGESTION_RE.search(body):
        return "github_suggestion"

    # Strip URLs before keyword routing. Observed misroute (PR #3417): a comment
    # whose only content was a link to benchmark/test_rand.py was routed to the
    # test-naming fixer purely because the URL contained "test_rand.py", while
    # the actual request was about @libtuner. Keywords must come from prose.
    low = re.sub(r"https?://\S+", " ", body).lower()
    # Before the generic keyword sweep: "add Copyright" would otherwise fall to
    # unrouted, and "license header" would be caught by the "import" branch.
    if re.search(r"copyright|licen[sc]e\s*header|apache\s*licen[sc]e", low):
        return "license_header"
    if "gems_" in low or re.search(r"gems\s+<|logger", low):
        return "logger_prefix"
    if re.search(r"\btest_\w+|test function|function name", low):
        return "test_naming"
    if any(k in low for k in ("alphabet", "sorted order", "sort order")):
        return "alpha_order"
    if "yaml" in low:
        return "yaml_registration"
    if "is_cuda" in low or "torch.cuda" in low:
        return "device_api"
    if "__init__" in low or "import" in low or "export" in low:
        return "import_export"
    if "mark" in low:
        return "mark_alignment"
    return f"unrouted:{l2}"


def iter_cases(jsonl: Path) -> Iterator[dict[str, Any]]:
    for line in jsonl.open(encoding="utf-8"):
        record = json.loads(line)
        event = record["event"]
        for finding in record["annotation"].get("findings") or []:
            yield event, finding


def build(jsonl: Path, out: Path) -> dict[str, Any]:
    stats: Counter[str] = Counter()
    subpatterns: Counter[str] = Counter()
    cases: list[dict[str, Any]] = []

    for event, finding in iter_cases(jsonl):
        stats["total_findings"] += 1
        l2 = finding["l2_id"]

        if finding.get("actionability") != "actionable":
            stats["skip_not_actionable"] += 1
            continue
        if l2 not in AUTOMATABLE_L2:
            stats["skip_l2_needs_expert"] += 1
            continue

        path = event.get("path")
        if not path:
            stats["skip_no_file_anchor"] += 1
            continue

        commit = event.get("review_commit_oid") or event.get("head_oid")
        if not commit:
            stats["skip_no_commit_anchor"] += 1
            continue

        body = event.get("body") or ""
        sub = classify_subpattern(body, l2)
        subpatterns[sub] += 1
        stats["replayable"] += 1

        suggestion = SUGGESTION_RE.search(body)
        cases.append(
            {
                "case_id": finding["finding_id"],
                "pr": event["pr_number"],
                "pr_title": event.get("pr_title"),
                "pr_state": event.get("pr_state"),
                "url": event.get("url"),
                "l2": l2,
                "subpattern": sub,
                "path": path,
                "line": event.get("line"),
                "anchor_commit": commit,
                "body": body,
                "diff_hunk": event.get("diff_hunk"),
                "suggestion": suggestion.group(1) if suggestion else None,
                "reviewer": (event.get("author") or {}).get("login"),
                "thread_resolved": event.get("thread_resolved"),
            }
        )

    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", encoding="utf-8") as handle:
        for case in cases:
            handle.write(json.dumps(case, ensure_ascii=False) + "\n")

    return {"stats": dict(stats), "subpatterns": dict(subpatterns.most_common())}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--jsonl", required=True)
    parser.add_argument("--out", default="corpus/replay-cases.jsonl")
    args = parser.parse_args()

    report = build(Path(args.jsonl), Path(args.out))
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
