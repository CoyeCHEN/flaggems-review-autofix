"""Tier-3: cases we deliberately refuse to auto-apply.

This module exists to make refusal explicit and auditable rather than letting
these cases fall through as "unrouted". Roughly 40% of the replay corpus lands
here, and reporting them as proposals is the honest outcome -- an auto-fix
pipeline that quietly rewrites them is the failure mode maintainers already
rejected (see PR #4217's "fake Triton kernel" and PR #5370's bypass).

What makes a case judgement-tier: deciding *whether* a change is warranted is
the hard part, not writing it. "This scalar branch is dead code" requires
proving unreachability; "reuse the existing test_mhca helper" requires knowing
whether the helper's semantics match.
"""

from __future__ import annotations

from typing import Any

from .base import TIER_JUDGEMENT, BaseFixer, FixResult, register

# Rationale per family, surfaced in the report so a reviewer knows why it
# stopped here instead of seeing a bare "unsupported".
JUDGEMENT_REASONS = {
    "dead_code_debug_artifact": (
        "removing a branch requires proving it is unreachable; a wrong call "
        "silently drops a code path"
    ),
    "duplication_reuse": (
        "reusing an existing helper requires confirming its semantics match, "
        "not just that the names look similar"
    ),
    "case_design_parameterization": (
        "restructuring test parametrisation changes coverage; needs a human to "
        "confirm the matrix is still complete"
    ),
    "missing_test_coverage": (
        "writing a new test case is generative work; an auto-written test that "
        "passes vacuously is worse than none"
    ),
    "oracle_tolerance_reference": (
        "tolerance and reference choices are numerical judgement; global "
        "CLAUDE.md §2 forbids loosening tolerances"
    ),
    "scope_unrelated_change": (
        "deciding which hunks are out of scope requires knowing the author's "
        "intent for the PR"
    ),
    "documentation_comments": (
        "whether prose is accurate and meaningful is not checkable statically"
    ),
    "validation_error_handling": (
        "the correct validation predicate depends on the operator's contract"
    ),
    "shape_stride_layout": (
        "contiguity assumptions require knowing the kernel's memory access pattern"
    ),
    "memory_safety_lifetime": (
        "adding a bounds mask changes kernel semantics; needs operator knowledge"
    ),
    "boundary_edge_case": (
        "choosing the right edge values requires knowing the operator's domain"
    ),
    "benchmark_regression_evidence": (
        "producing performance evidence requires running benchmarks, not editing files"
    ),
    "followup_defer_scope": (
        "linking a skip to an issue requires knowing which issue tracks it"
    ),
    "metadata_dependency_lock": (
        "version and copyright claims are policy decisions"
    ),
    "operator_registration_discovery": (
        "registration *strategy* (should this be a variant, a helper, or its own "
        "id?) is a design call; only completeness gaps are mechanical"
    ),
    "naming_style_format": (
        "the reviewer did not state the target name, so any rename would be a guess"
    ),
    "dispatch_backend_chip": (
        "whether an operator can run on a given chip depends on hardware capability"
    ),
    "build_import_dependency": (
        "module placement (ops/ vs fused/) is an architectural decision"
    ),
}


@register
class JudgementProposalFixer(BaseFixer):
    """Catch every ``unrouted:*`` case and emit a reasoned proposal, never a patch."""

    name = "judgement_proposal"
    tier = TIER_JUDGEMENT
    subpatterns = ()

    # Subpatterns that routing recognises but no fixer implements. These must
    # land here rather than falling through as "unhandled": an unclaimed case is
    # invisible in the report, and silence about a review comment is the one
    # outcome we cannot allow.
    _UNIMPLEMENTED = ("yaml_registration", "alpha_order_yaml")

    def handles(self, case: dict[str, Any]) -> bool:
        sub = str(case.get("subpattern", ""))
        if sub.startswith("unrouted:"):
            return True
        return sub in self._UNIMPLEMENTED

    def fix(self, case: dict[str, Any], content: str) -> FixResult:
        sub = str(case.get("subpattern", ""))
        l2 = sub.removeprefix("unrouted:")
        if sub in self._UNIMPLEMENTED:
            reason = (
                "editing operators.yaml safely requires knowing the operator's "
                "registration strategy; no automatic rule covers it yet"
            )
        else:
            reason = JUDGEMENT_REASONS.get(
                l2, "no deterministic rule covers this comment family"
            )
        return FixResult(
            fixer=self.name,
            tier=TIER_JUDGEMENT,
            applied=False,
            reason=f"routed to human review ({l2}): {reason}",
            confidence=0.0,
            notes=["proposal only; pipeline must not auto-apply this family"],
        )
