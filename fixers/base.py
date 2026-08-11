"""Fixer contract for review-comment auto-repair.

Design note (why a registry of narrow fixers rather than one LLM prompt):
the 792-case replay corpus splits into three confidence tiers, and they need
different handling. Collapsing them into one path is what makes an auto-fix
pipeline untrustworthy -- a deterministic rename and a judgement call about
dead code cannot share the same accept/reject bar.

  TIER_MECHANICAL  the reviewer supplied the exact replacement, or the rule is
                   a lookup with no free variables. Accept on a clean patch.
  TIER_CONTEXTUAL  the fix is inferable from the file but needs the surrounding
                   code read correctly. Requires the verification gate to pass.
  TIER_JUDGEMENT   deciding *whether* to change anything is the hard part
                   (e.g. "this branch is dead code" -- is it really?).
                   Never auto-applied; emitted as a proposal for a human.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Protocol

TIER_MECHANICAL = "mechanical"
TIER_CONTEXTUAL = "contextual"
TIER_JUDGEMENT = "judgement"

TIER_ORDER = (TIER_MECHANICAL, TIER_CONTEXTUAL, TIER_JUDGEMENT)


@dataclass
class FixResult:
    """Outcome of one fixer against one review comment.

    ``applied`` False with ``reason`` set is a normal, expected outcome: a fixer
    declining a case it cannot handle is correct behaviour, not an error. Only
    ``error`` indicates the fixer itself misbehaved.
    """

    fixer: str
    tier: str
    applied: bool
    new_content: str | None = None
    reason: str | None = None
    error: str | None = None
    confidence: float = 0.0
    notes: list[str] = field(default_factory=list)

    @classmethod
    def declined(cls, fixer: str, tier: str, reason: str) -> "FixResult":
        return cls(fixer=fixer, tier=tier, applied=False, reason=reason)

    @classmethod
    def failed(cls, fixer: str, tier: str, error: str) -> "FixResult":
        return cls(fixer=fixer, tier=tier, applied=False, error=error)


class Fixer(Protocol):
    name: str
    tier: str
    subpatterns: tuple[str, ...]

    def handles(self, case: dict[str, Any]) -> bool: ...

    def fix(self, case: dict[str, Any], content: str) -> FixResult: ...


_REGISTRY: list[Fixer] = []


def register(fixer_cls: type) -> type:
    """Class decorator: instantiate once and add to the registry.

    Fixers are stateless, so a single shared instance per class is correct and
    keeps ``registry()`` returning ready-to-call objects.
    """
    _REGISTRY.append(fixer_cls())
    return fixer_cls


def registry() -> tuple[Fixer, ...]:
    """Fixers ordered by tier, so the most trustworthy handler wins a case."""
    return tuple(sorted(_REGISTRY, key=lambda f: TIER_ORDER.index(f.tier)))


def select(case: dict[str, Any]) -> Fixer | None:
    for fixer in registry():
        if fixer.handles(case):
            return fixer
    return None


class BaseFixer:
    """Shared plumbing: subpattern gate plus a guard against no-op patches."""

    name = "base"
    tier = TIER_CONTEXTUAL
    subpatterns: tuple[str, ...] = ()

    def handles(self, case: dict[str, Any]) -> bool:
        return case.get("subpattern") in self.subpatterns

    def _result(self, content: str, new_content: str, confidence: float,
                notes: list[str] | None = None) -> FixResult:
        if new_content == content:
            return FixResult.declined(
                self.name, self.tier, "patch would be a no-op; nothing to change"
            )
        return FixResult(
            fixer=self.name,
            tier=self.tier,
            applied=True,
            new_content=new_content,
            confidence=confidence,
            notes=notes or [],
        )
