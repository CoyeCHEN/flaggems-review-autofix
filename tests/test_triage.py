"""Tests for quadrant triage -- the scope boundary of the whole pipeline.

Recall is not what these protect. The failure that matters is confidently
patching a comment that needed an operator expert: the patch looks plausible, the
gates go green because the code still runs, and a numerical-stability decision has
been made by a regex. So every test here checks a *refusal*.
"""

from __future__ import annotations

import pytest

from scripts.triage import (
    ACTION_APPLY,
    ACTION_EXPERT,
    ACTION_PROPOSAL,
    ACTION_UNROUTED,
    Taxonomy,
    classify,
    triage,
)


@pytest.fixture(scope="module")
def taxonomy() -> Taxonomy:
    return Taxonomy()


def _case(**kw):
    base = {
        "case_id": "1",
        "path": "src/flag_gems/ops/divide.py",
        "body": "",
        "l2": None,
        "subpattern": "unrouted:unlabelled",
    }
    base.update(kw)
    return base


# --------------------------------------------------------------- refusals


@pytest.mark.parametrize(
    "l2",
    [
        "numerical_dtype_precision",
        "algorithm_logic",
        "launch_config_parallelism",
        "redundant_compute_transfer",
        "algorithmic_complexity",
        "memory_access_locality",
        "resource_pressure_occupancy",
        "fallback_unsupported_input",
    ],
)
def test_expert_l2_is_refused_even_with_a_matching_fixer(
    taxonomy: Taxonomy, l2: str
) -> None:
    """The quadrant check runs before fixer selection, on purpose.

    A logger-shaped comment about numerical precision would otherwise be routed
    to LoggerPrefixFixer and auto-applied.
    """
    verdict = classify(
        _case(l2=l2, subpattern="logger_prefix", body="logger should say GEMS"),
        taxonomy,
    )
    assert verdict.action == ACTION_EXPERT


def test_expert_refusal_survives_a_github_suggestion(taxonomy: Taxonomy) -> None:
    """A suggestion block bypasses ambiguity, but never the expert boundary."""
    verdict = classify(
        _case(
            l2="algorithm_logic",
            subpattern="github_suggestion",
            body="use a blocked reduction\n```suggestion\nx = tl.sum(v, axis=0)\n```",
        ),
        taxonomy,
    )
    assert verdict.action == ACTION_EXPERT


@pytest.mark.parametrize(
    "l2",
    [
        "operator_registration_discovery",
        "missing_test_coverage",
        "metadata_dependency_lock",
        "documentation_comments",
        "dispatch_backend_chip",
    ],
)
def test_ambiguous_l2_is_downgraded_to_a_proposal(taxonomy: Taxonomy, l2: str) -> None:
    """These labels cover both an automatable and an expert half."""
    verdict = classify(
        _case(l2=l2, subpattern="yaml_registration", body="registration is incomplete"),
        taxonomy,
    )
    assert verdict.action == ACTION_PROPOSAL
    assert "ambiguous" in verdict.rationale or "quadrants" in verdict.rationale


def test_ambiguity_is_bypassed_when_the_reviewer_wrote_the_replacement(
    taxonomy: Taxonomy,
) -> None:
    """With an exact suggestion there is no inference left to be ambiguous about.

    ``metadata_dependency_lock`` is ambiguous but was only ever observed in one
    quadrant, so a suggestion block resolves it. A cross-quadrant label would not
    be resolved this way -- see the test below.
    """
    verdict = classify(
        _case(
            l2="metadata_dependency_lock",
            subpattern="github_suggestion",
            body="fix it\n```suggestion\n# Copyright 2026\n```",
        ),
        taxonomy,
    )
    assert verdict.action == ACTION_APPLY


@pytest.mark.parametrize(
    "l2",
    [
        "operator_registration_discovery",
        "missing_test_coverage",
        "benchmark_regression_evidence",
        "duplication_reuse",
    ],
)
def test_a_suggestion_block_does_not_rescue_a_cross_quadrant_label(
    taxonomy: Taxonomy, l2: str
) -> None:
    """The 84-case annotation puts these labels in more than one quadrant.

    What is in dispute is whether an operator expert is needed at all, and the
    reviewer's proposed edit says nothing about that. ``duplication_reuse`` covers
    both "delete this identical backend file" and "swish and silu are nearly
    identical, reuse the kernel or justify the split" -- the second is a design
    call no patch can settle.
    """
    verdict = classify(
        _case(
            l2=l2,
            subpattern="github_suggestion",
            body="fix it\n```suggestion\n  - id: divide\n```",
        ),
        taxonomy,
    )
    # Either outcome is acceptable; what matters is that nothing is written to
    # disk. A label whose majority is already the expert quadrant takes the
    # stricter expert path, which is more conservative, not less.
    assert verdict.action in (ACTION_PROPOSAL, ACTION_EXPERT)
    assert verdict.action != ACTION_APPLY


def test_a_per_case_annotation_overrides_the_label_snapshot(
    taxonomy: Taxonomy,
) -> None:
    """A human who adjudicated *this* comment outranks the label-level majority."""
    case = _case(
        l2="missing_test_coverage",
        subpattern="github_suggestion",
        body="add the 3D case\n```suggestion\n(4, 5, 6),\n```",
    )
    case["annotation"] = {"needs_expert": "否", "verifiable": "是"}
    assert classify(case, taxonomy).action == ACTION_APPLY

    case["annotation"] = {"needs_expert": "是", "verifiable": "否"}
    verdict = classify(case, taxonomy)
    assert verdict.action == ACTION_EXPERT
    assert "annotated on this comment" in verdict.rationale


def test_an_annotation_also_dissolves_label_level_ambiguity(
    taxonomy: Taxonomy,
) -> None:
    """Guard 2 exists because nobody adjudicated the comment. An annotation did.

    This is the real PR #4913 shape: ``metadata_dependency_lock`` is an ambiguous
    label, the body is the bare words "add Copyright" with no suggestion block, and
    the annotator marked it not-expert and verifiable. Without this the two live
    cases came back as proposals and the gates could never run on them.
    """
    case = _case(l2="metadata_dependency_lock", subpattern="license_header", body="add Copyright")
    assert classify(case, taxonomy).action == ACTION_PROPOSAL

    case["annotation"] = {"needs_expert": "否", "verifiable": "是"}
    assert classify(case, taxonomy).action == ACTION_APPLY


def test_unlabelled_comment_never_auto_applies(taxonomy: Taxonomy) -> None:
    """No L2 means the quadrant is unproven; keyword routing is not evidence."""
    verdict = classify(
        _case(l2=None, subpattern="logger_prefix", body="logger should say GEMS DIVIDE"),
        taxonomy,
    )
    assert verdict.action == ACTION_PROPOSAL
    assert "unproven" in verdict.rationale


def test_detectable_but_unfixable_l2_is_a_proposal(taxonomy: Taxonomy) -> None:
    """CI failure is detectable; fixing it needs debugging, so it is not in scope."""
    verdict = classify(
        _case(l2="ci_failure_flakiness_repro", subpattern="test_naming", body="CI red"),
        taxonomy,
    )
    assert verdict.action == ACTION_PROPOSAL


def test_unknown_l2_label_does_not_crash_and_does_not_apply(
    taxonomy: Taxonomy,
) -> None:
    verdict = classify(
        _case(l2="some_future_label", subpattern="logger_prefix", body="logger"),
        taxonomy,
    )
    assert verdict.action == ACTION_PROPOSAL


def test_no_fixer_means_unrouted(taxonomy: Taxonomy) -> None:
    verdict = classify(
        _case(l2="naming_style_format", subpattern="subpattern_nobody_handles"),
        taxonomy,
    )
    assert verdict.action == ACTION_UNROUTED


# --------------------------------------------------------------- approvals


@pytest.mark.parametrize(
    ("l2", "subpattern", "body"),
    [
        ("naming_style_format", "logger_prefix", "logger should be GEMS_KUNLUNXIN"),
        ("dead_code_debug_artifact", "dead_code_debug_artifact", "remove the unused import"),
        ("scope_unrelated_change", "logger_prefix", "logger change is unrelated"),
    ],
)
def test_unambiguous_automatable_l2_is_applied(
    taxonomy: Taxonomy, l2: str, subpattern: str, body: str
) -> None:
    verdict = classify(_case(l2=l2, subpattern=subpattern, body=body), taxonomy)
    assert verdict.action == ACTION_APPLY


def test_mechanical_only_downgrades_contextual_tiers() -> None:
    cases = [
        _case(case_id="1", l2="naming_style_format", subpattern="logger_prefix",
              body="logger should be GEMS"),
        _case(case_id="2", l2="dispatch_backend_chip", subpattern="device_api",
              body="do not use is_cuda"),
    ]
    strict = triage(cases, mechanical_only=True)
    assert all(
        v.action != ACTION_APPLY or v.tier == "mechanical" for v in strict.verdicts
    )


def test_report_counts_every_case_exactly_once() -> None:
    cases = [
        _case(case_id="1", l2="naming_style_format", subpattern="logger_prefix", body="logger"),
        _case(case_id="2", l2="algorithm_logic", subpattern="logger_prefix", body="logger"),
        _case(case_id="3", l2="ci_failure_flakiness_repro", subpattern="x", body="ci"),
    ]
    report = triage(cases)
    assert sum(report.to_dict()["by_action"].values()) == 3
    assert len(report.bucket(ACTION_EXPERT)) == 1


def test_every_rationale_is_non_empty() -> None:
    """A refusal without a reason is unusable to whoever picks the comment up."""
    cases = [
        _case(case_id=str(i), l2=l2, subpattern="logger_prefix", body="logger")
        for i, l2 in enumerate(
            ["naming_style_format", "algorithm_logic", "ci_failure_flakiness_repro", None]
        )
    ]
    for verdict in triage(cases).verdicts:
        assert verdict.rationale.strip()
