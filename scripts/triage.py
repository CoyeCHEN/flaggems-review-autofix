"""Decide which review comments this pipeline is allowed to touch.

The scope is one specific quadrant from the L3 taxonomy: comments that need no
operator expertise *and* can be automatically fixed. Everything else is reported
and handed back, because the failure mode we care about is not "we fixed too
little" -- it is confidently patching something that needed an operator expert.

Three guards keep the boundary honest:

  1. quadrant     ``needs_operator_expert`` L2s are refused outright, even when a
                  fixer would happily claim the subpattern.
  2. ambiguity    the taxonomy marks several L2s as ambiguous pairs (registration
                  completeness vs strategy, and so on). A comment landing on one
                  of those is downgraded to a proposal rather than auto-applied,
                  because the automatable half and the expert half share a label.
  3. tier         judgement-tier fixers never write, by construction.

Guard 2 is about a *label* being ambiguous, so two things dissolve it. A
```suggestion``` block does: the reviewer already wrote the replacement text, so
there is no inference left to be ambiguous about. A per-case human annotation
also does, and more directly: guard 2 exists precisely because nobody
adjudicated this comment, and an annotation is that adjudication. Note the
asymmetry with ``cross_quadrant`` above -- there a suggestion block does *not*
help, because what is in dispute is whether an expert is needed at all.
"""

from __future__ import annotations

import json
import re
import sys
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

SKILL_ROOT = Path(__file__).resolve().parent.parent
TAXONOMY_PATH = SKILL_ROOT / "data" / "taxonomy.json"

if str(SKILL_ROOT) not in sys.path:
    sys.path.insert(0, str(SKILL_ROOT))

from fixers import TIER_JUDGEMENT, TIER_MECHANICAL, select  # noqa: E402

SUGGESTION_RE = re.compile(r"```suggestion\n(.*?)```", re.DOTALL)

ACTION_APPLY = "auto_apply"
ACTION_PROPOSAL = "proposal"
ACTION_EXPERT = "needs_operator_expert"
ACTION_UNROUTED = "unrouted"


@dataclass
class Verdict:
    case_id: str
    path: str | None
    url: str | None
    reviewer: str | None
    l2: str | None
    quadrant: str
    subpattern: str
    fixer: str | None
    tier: str | None
    action: str
    rationale: str
    excerpt: str = ""

    def to_dict(self) -> dict[str, Any]:
        return dict(self.__dict__)


@dataclass
class TriageReport:
    verdicts: list[Verdict] = field(default_factory=list)

    def bucket(self, action: str) -> list[Verdict]:
        return [v for v in self.verdicts if v.action == action]

    def to_dict(self) -> dict[str, Any]:
        counts = Counter(v.action for v in self.verdicts)
        return {
            "total": len(self.verdicts),
            "by_action": dict(counts),
            "by_quadrant": dict(Counter(v.quadrant for v in self.verdicts)),
            "cases": [v.to_dict() for v in self.verdicts],
        }


class Taxonomy:
    """The L2 -> quadrant contract, snapshotted from the l3-annotation skill."""

    def __init__(self, path: Path = TAXONOMY_PATH) -> None:
        doc = json.loads(path.read_text(encoding="utf-8"))
        self._l2: dict[str, dict[str, Any]] = doc["l2"]
        self.source: str = doc.get("source", str(path))

    def quadrant(self, l2: str | None) -> str:
        if not l2:
            # An unlabelled live comment is not evidence of safety. Treat it as
            # unknown, which routes to proposal rather than auto-apply.
            return "unknown"
        entry = self._l2.get(l2)
        return entry["quadrant"] if entry else "unknown"

    def is_ambiguous(self, l2: str | None) -> bool:
        entry = self._l2.get(l2 or "", {})
        return bool(entry.get("ambiguous") or entry.get("cross_quadrant"))

    def is_cross_quadrant(self, l2: str | None) -> bool:
        """True when the 84-case annotation put this label in >1 quadrant.

        Eleven labels do. For those, ``quadrant`` is only the observed majority and
        must not be treated as a decision -- a ```suggestion``` block cannot buy an
        auto-apply the way it can for a merely ambiguous label, because here the
        disagreement is about whether an expert is needed at all.
        """
        return bool(self._l2.get(l2 or "", {}).get("cross_quadrant"))

    def observed(self, l2: str | None) -> dict[str, int]:
        return dict(self._l2.get(l2 or "", {}).get("observed") or {})

    def ambiguity(self, l2: str | None) -> str | None:
        return self._l2.get(l2 or "", {}).get("ambiguity")

    def cn(self, l2: str | None) -> str | None:
        return self._l2.get(l2 or "", {}).get("cn")


def _annotated_quadrant(case: dict[str, Any]) -> str | None:
    """The quadrant a human assigned to *this comment*, if one did.

    The L2 label does not determine the quadrant. The annotation CSV proves it:
    ``benchmark_regression_evidence`` covers both "please attach the benchmark
    output" (automatable) and "0.222x regression with no root cause identified"
    (needs an operator expert). Nine of 84 annotated cases disagree with their own
    label's majority quadrant.

    So when a case carries a per-case annotation, that annotation wins. The
    label-level snapshot in ``taxonomy.json`` is only a fallback for cases nobody
    has adjudicated -- which is every comment fetched live from GitHub.
    """
    annotation = case.get("annotation")
    if not isinstance(annotation, dict):
        return None
    expert = str(annotation.get("needs_expert") or "").strip()
    verifiable = str(annotation.get("verifiable") or "").strip()
    if expert in ("是", "yes", "true", "Y"):
        # Per the annotation rules: once expertise is required, "verifiable" is moot.
        return "needs_operator_expert"
    if expert in ("否", "no", "false", "N"):
        if verifiable in ("是", "yes", "true", "Y"):
            return "automatable"
        if verifiable in ("否", "no", "false", "N"):
            return "human_non_expert"
    return None


def classify(case: dict[str, Any], taxonomy: Taxonomy) -> Verdict:
    body = case.get("body") or ""
    l2 = case.get("l2")
    annotated = _annotated_quadrant(case)
    quadrant = annotated or taxonomy.quadrant(l2)
    fixer = select(case)
    excerpt = " ".join(body.split())[:110]

    base = dict(
        case_id=str(case.get("case_id") or case.get("comment_id") or ""),
        path=case.get("path"),
        url=case.get("url"),
        reviewer=case.get("reviewer") or case.get("author"),
        l2=l2,
        quadrant=quadrant,
        subpattern=case.get("subpattern") or "",
        fixer=fixer.name if fixer else None,
        tier=fixer.tier if fixer else None,
        excerpt=excerpt,
    )

    if quadrant == "needs_operator_expert":
        source = (
            "annotated on this comment"
            if annotated
            else f"L2 {l2!r} ({taxonomy.cn(l2)})"
        )
        return Verdict(
            **base,
            action=ACTION_EXPERT,
            rationale=(
                f"{source} requires operator expertise; "
                "out of scope for automatic repair regardless of fixer coverage"
            ),
        )

    if fixer is None:
        return Verdict(
            **base,
            action=ACTION_UNROUTED,
            rationale="no fixer claims this subpattern; handed back for manual work",
        )

    if fixer.tier == TIER_JUDGEMENT:
        return Verdict(
            **base,
            action=ACTION_PROPOSAL,
            rationale="judgement tier: deciding whether to change anything is the hard part",
        )

    if annotated is None and taxonomy.is_cross_quadrant(l2):
        # A suggestion block does not rescue this case the way it does a merely
        # ambiguous one: what is in dispute here is whether an operator expert is
        # needed at all, and the reviewer's proposed edit says nothing about that.
        observed = taxonomy.observed(l2)
        return Verdict(
            **base,
            action=ACTION_PROPOSAL,
            rationale=(
                f"L2 {l2!r} spans multiple quadrants in the annotation "
                f"({', '.join(f'{k}:{v}' for k, v in sorted(observed.items()))}); "
                "no per-case annotation to resolve it, so this is a proposal"
            ),
        )

    has_suggestion = bool(SUGGESTION_RE.search(body))
    if annotated is None and taxonomy.is_ambiguous(l2) and not has_suggestion:
        return Verdict(
            **base,
            action=ACTION_PROPOSAL,
            rationale=(
                f"L2 {l2!r} is an ambiguous pair -- {taxonomy.ambiguity(l2)}; "
                "downgraded to a proposal because the automatable and expert halves "
                "share this label"
            ),
        )

    if quadrant == "human_non_expert":
        return Verdict(
            **base,
            action=ACTION_PROPOSAL,
            rationale=(
                f"L2 {l2!r} ({taxonomy.cn(l2)}) is detectable but not auto-fixable; "
                "a patch here would be a guess"
            ),
        )

    if quadrant == "unknown":
        return Verdict(
            **base,
            action=ACTION_PROPOSAL,
            rationale=(
                "no L2 label available, so the quadrant is unproven; "
                + (
                    "the reviewer supplied an exact suggestion, which is still worth "
                    "showing as a proposal"
                    if has_suggestion
                    else "routing on body keywords alone is not sufficient evidence"
                )
            ),
        )

    return Verdict(
        **base,
        action=ACTION_APPLY,
        rationale=(
            f"automatable quadrant, {fixer.tier} tier"
            + (", reviewer supplied the exact replacement" if has_suggestion else "")
        ),
    )


def triage(
    cases: list[dict[str, Any]],
    *,
    taxonomy: Taxonomy | None = None,
    mechanical_only: bool = False,
) -> TriageReport:
    tax = taxonomy or Taxonomy()
    report = TriageReport()
    for case in cases:
        verdict = classify(case, tax)
        if (
            mechanical_only
            and verdict.action == ACTION_APPLY
            and verdict.tier != TIER_MECHANICAL
        ):
            verdict.action = ACTION_PROPOSAL
            verdict.rationale = (
                "--mechanical-only restricts auto-apply to the highest-confidence tier"
            )
        report.verdicts.append(verdict)
    return report
