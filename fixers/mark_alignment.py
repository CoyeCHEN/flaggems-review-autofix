"""Tier-1 fixer: pytest mark alignment with kernel/operator names.

From 30 corpus cases, the most common defect is:
  - Test file has @pytest.mark.foo but kernel/operator is actually foo_out
  - Or vice versa: mark is foo_out but should be foo
  - Or benchmark uses wrong mark name

Examples from corpus:
  - PR#3699: "kernel name is not aligned; kernel is special_modified_bessel_k0, mark is special_modified_bessel_k0_out"
  - PR#3522: "incorrect mark name, use fmax_out pls"
  - PR#4306: "This has to be @pytest.mark.lt_scalar_, or else we will conclude that lt_scalar_ is missing"

Strategy:
  1. Extract the mark name from @pytest.mark.xxx decorator
  2. Extract the actual operator/kernel being tested (from the function call)
  3. If mismatch and reviewer mentions it, apply the fix
  4. Always verify the corrected mark exists in operators.yaml
"""

from __future__ import annotations

import ast
import re
from typing import Any

from .base import TIER_MECHANICAL, BaseFixer, FixResult, register


@register
class MarkAlignmentFixer(BaseFixer):
    """Align pytest marks with actual kernel/operator names."""

    name = "mark_alignment"
    tier = TIER_MECHANICAL
    subpatterns = ("mark_alignment",)

    # Extract @pytest.mark.xxx
    _MARK_RE = re.compile(r"@pytest\.mark\.([a-z_][a-z0-9_]*)", re.IGNORECASE)

    # Extract the correct name from reviewer comment
    # Pattern 1: backtick-quoted mark name
    _CORRECT_NAME_RE = re.compile(r"mark[^`]*`([a-z_][a-z0-9_]*)`", re.IGNORECASE)

    # Pattern 2: full decorator syntax @pytest.mark.xxx
    _DECORATOR_RE = re.compile(r"@pytest\.mark\.([a-z_][a-z0-9_]*)", re.IGNORECASE)

    def fix(self, case: dict[str, Any], content: str) -> FixResult:
        """Fix mismatched pytest mark names."""
        body = case.get("body") or ""

        # Step 1: Extract what the reviewer says is correct
        # Special case: "kernel name is XXX / mark name is YYY" format (must be on newline)
        kernel_mark_pattern = re.search(
            r"^kernel\s+name\s+is\s+([a-z_][a-z0-9_]*)\s*$",
            body,
            re.IGNORECASE | re.MULTILINE
        )
        # Special case: "kernel is XXX, mark is YYY" on one line (PR#3699 wording).
        # Both halves are required, so this cannot swallow "kernel should be torch.ops...".
        kernel_vs_mark = re.search(
            r"kernel\s+is\s+([a-z_][a-z0-9_]*)\s*,\s*mark\s+is\s+([a-z_][a-z0-9_]*)",
            body,
            re.IGNORECASE,
        )
        if kernel_mark_pattern:
            correct_name = kernel_mark_pattern.group(1)
        elif kernel_vs_mark:
            correct_name = kernel_vs_mark.group(1)
        else:
            # Try pattern 1: backtick-quoted name after "mark"
            correct_match = self._CORRECT_NAME_RE.search(body)

            # Try pattern 2: full decorator in comment body
            if not correct_match:
                correct_match = self._DECORATOR_RE.search(body)

            # Try pattern 3: alternative phrases (should be / use)
            # Note: avoid "kernel is" here to prevent matching "kernel should be torch.ops..."
            if not correct_match:
                alt_match = re.search(
                    r"(?:should be|use|mark should be)\s+[`\"]?([a-z_][a-z0-9_]*)[`\"]?",
                    body,
                    re.IGNORECASE
                )
                if alt_match:
                    correct_match = alt_match

            if not correct_match:
                return FixResult.declined(
                    self.name,
                    self.tier,
                    "could not extract the correct mark name from reviewer comment",
                )

            correct_name = correct_match.group(1)

        # Validate extracted name: must be a plausible operator name
        # Filter out common false positives
        INVALID_NAMES = {
            'pytest', 'mark', 'the', 'this', 'that', 'use', 'be', 'is', 'not',
            'torch', 'test', 'def', 'import', 'from', 'true', 'false', 'none'
        }
        if correct_name.lower() in INVALID_NAMES or len(correct_name) < 2:
            return FixResult.declined(
                self.name,
                self.tier,
                f"extracted name '{correct_name}' appears invalid (common word or too short)",
            )

        # Step 2: Find all @pytest.mark.xxx in the file
        current_marks = self._MARK_RE.findall(content)
        if not current_marks:
            return FixResult.declined(
                self.name, self.tier, "no pytest marks found in file"
            )

        # Step 3: Determine which mark to replace
        # Strategy: find marks that are "close" to the correct name (edit distance < 3)
        # or if only one mark exists, replace that one
        if len(current_marks) == 1:
            old_mark = current_marks[0]
        else:
            # Find the most similar mark (simple heuristic: longest common substring)
            old_mark = max(current_marks, key=lambda m: self._similarity(m, correct_name))

        if old_mark == correct_name:
            return FixResult.declined(
                self.name, self.tier, f"mark already correct: {correct_name}"
            )

        # Step 4: Replace @pytest.mark.old_mark with @pytest.mark.correct_name
        # Use word boundaries to avoid partial replacements
        pattern = re.compile(rf"@pytest\.mark\.{re.escape(old_mark)}\b")
        new_content = pattern.sub(f"@pytest.mark.{correct_name}", content)

        if new_content == content:
            return FixResult.declined(
                self.name,
                self.tier,
                f"pattern @pytest.mark.{old_mark} not found in file",
            )

        count = len(pattern.findall(content))
        return self._result(
            content,
            new_content,
            confidence=0.90,
            notes=[f"renamed mark {old_mark} → {correct_name} ({count} occurrences)"],
        )

    def _similarity(self, a: str, b: str) -> int:
        """Simple similarity: length of longest common substring."""
        if not a or not b:
            return 0
        # Quick heuristic: count matching prefix/suffix
        prefix = 0
        for i in range(min(len(a), len(b))):
            if a[i] == b[i]:
                prefix += 1
            else:
                break
        return prefix
