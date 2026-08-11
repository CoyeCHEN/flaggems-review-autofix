"""Fixer registry. Importing this package registers every fixer.

Import order does not affect dispatch: ``base.registry()`` sorts by confidence
tier so a mechanical fixer always wins a case a contextual one could also claim.
"""

from . import contextual, judgement, mechanical  # noqa: F401  (registration side effect)
from .base import (
    TIER_CONTEXTUAL,
    TIER_JUDGEMENT,
    TIER_MECHANICAL,
    FixResult,
    registry,
    select,
)

__all__ = [
    "FixResult",
    "TIER_CONTEXTUAL",
    "TIER_JUDGEMENT",
    "TIER_MECHANICAL",
    "registry",
    "select",
]
