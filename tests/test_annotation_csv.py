"""The annotation CSV is the labelled input; these tests keep it consumable.

The failure mode being guarded against is silent: an L2 label present in the CSV
but absent from ``data/taxonomy.json`` resolves to quadrant ``unknown``, which
triage downgrades to a proposal. Nothing errors -- recall just quietly drops. That
is exactly what happened to five labels before 2026-08-11.
"""

from __future__ import annotations

import csv
import json
from pathlib import Path

import pytest

from scripts.triage import Taxonomy, triage

CSV_PATH = Path(
    "/share-evpfs/kychen/kernelgen_workspace/flaggems-review-analysis"
    "/bulk-2026-08-06/l3-annotation-84-samples.csv"
)
TAXONOMY_PATH = Path(__file__).resolve().parents[1] / "data" / "taxonomy.json"

requires_csv = pytest.mark.skipif(
    not CSV_PATH.exists(), reason="annotation CSV not available in this checkout"
)


def _rows() -> list[dict[str, str]]:
    return list(csv.DictReader(CSV_PATH.read_text(encoding="utf-8-sig").splitlines()))


@requires_csv
def test_every_csv_label_is_known_to_the_taxonomy() -> None:
    known = set(json.loads(TAXONOMY_PATH.read_text(encoding="utf-8"))["l2"])
    used = {r["comment类别"].strip() for r in _rows() if r["comment类别"].strip()}
    unknown = sorted(used - known)
    assert not unknown, (
        f"these labels appear in the CSV but not in taxonomy.json, so triage will "
        f"silently downgrade them to proposal: {unknown}"
    )


def _row_quadrant(row: dict[str, str]) -> str:
    expert = row["是否需要算子专家"].strip()
    verifiable = row["是否可验证"].strip()
    if expert == "是":
        return "needs_operator_expert"  # expert wins; verifiable is moot
    return "automatable" if verifiable == "是" else "human_non_expert"


@requires_csv
def test_a_label_that_spans_quadrants_is_flagged_cross_quadrant() -> None:
    """An L2 label does not determine the quadrant, and the snapshot must admit it.

    Eleven of the labels in the 84-case annotation appear in more than one
    quadrant -- ``benchmark_regression_evidence`` covers both "please attach the
    benchmark output" and "0.222x regression with no root cause". For those the
    ``quadrant`` field is only the observed majority, so ``cross_quadrant`` has to
    be set or triage would treat a majority as a decision.
    """
    tax = Taxonomy()
    observed: dict[str, set[str]] = {}
    for row in _rows():
        label = row["comment类别"].strip()
        if label:
            observed.setdefault(label, set()).add(_row_quadrant(row))

    unflagged = sorted(
        label
        for label, quadrants in observed.items()
        if len(quadrants) > 1 and not tax.is_cross_quadrant(label)
    )
    assert not unflagged, (
        f"these labels span quadrants in the annotation but are not flagged "
        f"cross_quadrant, so triage would trust a majority: {unflagged}"
    )

    overflagged = sorted(
        label
        for label, quadrants in observed.items()
        if len(quadrants) == 1 and tax.is_cross_quadrant(label)
    )
    assert not overflagged, (
        f"flagged cross_quadrant but only ever observed in one quadrant, which "
        f"needlessly blocks auto-apply: {overflagged}"
    )


@requires_csv
def test_single_quadrant_labels_match_their_annotation() -> None:
    """Where the label is unambiguous, the snapshot must agree with the humans."""
    tax = Taxonomy()
    observed: dict[str, set[str]] = {}
    for row in _rows():
        label = row["comment类别"].strip()
        if label:
            observed.setdefault(label, set()).add(_row_quadrant(row))

    disagreements = [
        (label, next(iter(quadrants)), tax.quadrant(label))
        for label, quadrants in observed.items()
        if len(quadrants) == 1 and tax.quadrant(label) != next(iter(quadrants))
    ]
    assert not disagreements, disagreements


@requires_csv
def test_the_automatable_quadrant_is_the_only_one_triage_will_apply() -> None:
    """End-to-end over the real annotation: no expert case may reach auto_apply."""
    cases = []
    for i, row in enumerate(_rows()):
        label = row["comment类别"].strip()
        if not label:
            continue
        cases.append(
            {
                "case_id": str(i),
                "l2": label,
                "path": "src/flag_gems/ops/x.py",
                "body": row["comment信息"],
                # Give every case a suggestion block: the strongest possible push
                # towards auto_apply, so the quadrant gate is what is being tested.
                "suggestion": "pass\n",
                "subpattern": "github_suggestion",
                "_expert": row["是否需要算子专家"].strip(),
            }
        )
    report = triage(cases)
    by_id = {v.case_id: v for v in report.verdicts}
    leaked = [
        c["case_id"]
        for c in cases
        if c["_expert"] == "是" and by_id[c["case_id"]].action == "auto_apply"
    ]
    assert not leaked, f"expert cases routed to auto_apply: {leaked}"


@requires_csv
def test_the_csv_still_holds_the_41_case_target_set() -> None:
    """A guard on the premise, not on style.

    The 41/25/18 split is what the downstream pipeline is scoped against. If the
    CSV is regenerated with a different shape, the scope claim in SKILL.md and in
    the review-analysis CLAUDE.md is stale and needs revisiting.
    """
    rows = _rows()
    counts: dict[tuple[str, str], int] = {}
    for row in rows:
        key = (row["是否需要算子专家"].strip(), row["是否可验证"].strip())
        counts[key] = counts.get(key, 0) + 1
    assert len(rows) == 84, len(rows)
    assert counts[("否", "是")] == 41, counts
    assert counts[("是", "否")] == 25, counts
    assert counts[("否", "否")] == 18, counts


@requires_csv
def test_only_inline_anchored_rows_are_patchable() -> None:
    """Records why 41 targets yield 18 runnable ones.

    A ``#issuecomment-`` link is a PR-level comment: no file, no line, nothing to
    patch. Counting those as targets would overstate what the pipeline can do.
    """
    auto = [
        r
        for r in _rows()
        if r["是否需要算子专家"].strip() == "否" and r["是否可验证"].strip() == "是"
    ]
    inline = [r for r in auto if "discussion_r" in r["comments Link"]]
    assert len(auto) == 41
    assert len(inline) == 18, [r["comments Link"] for r in inline]
