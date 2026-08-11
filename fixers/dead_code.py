"""Tier-1 fixer: dead code removal (unused imports, variables, unreachable branches).

From 35 corpus cases, the most common defect patterns are:
  - Unused imports, variables, constants, functions
  - Unreachable code branches
  - Debug artifacts (print statements, commented code)
  - Unnecessary `if __name__ == "__main__":` blocks

Examples from corpus:
  - PR#2167: "Useless function?"
  - PR#2172: "If it is not used, can remove."
  - PR#3079: "remove `if __name__ == "__main__":`"
  - PR#4309: "Remove this debug code"
  - PR#3893: "`_num_pid_m` is computed but never used"

Strategy:
  1. Detect removal intent from reviewer comment ("remove", "delete", "useless", "dead code")
  2. If diff_hunk available, identify the exact lines to remove
  3. For simple cases (single line, clear pattern), remove directly
  4. For complex cases (multi-line functions, need AST analysis), decline
"""

from __future__ import annotations

import re
from typing import Any

from .base import TIER_MECHANICAL, BaseFixer, FixResult, register


@register
class DeadCodeFixer(BaseFixer):
    """Remove dead code based on explicit reviewer instructions."""

    name = "dead_code"
    tier = TIER_MECHANICAL
    subpatterns = ("dead_code_debug_artifact", "unrouted:dead_code")

    # Removal intent keywords
    _REMOVAL_INTENT = re.compile(
        r"\b(remove|delete|useless|dead\s+code|no\s+need|not\s+used|never\s+used|unnecessary|computed\s+but\s+never\s+used)\b",
        re.IGNORECASE,
    )

    # Specific patterns we can safely remove
    _SAFE_REMOVAL_PATTERNS = [
        # if __name__ == "__main__":
        (r'^\s*if\s+__name__\s*==\s*["\']__main__["\']\s*:\s*$', "if __name__ == '__main__' block"),
        # Single-line imports
        (r'^\s*(?:from\s+[\w.]+\s+)?import\s+[\w., ]+\s*$', "import statement"),
        # Single-line assignments to unused variables
        (r'^\s*[a-z_]\w*\s*=\s*.+$', "variable assignment"),
        # Empty lines
        (r'^\s*$', "empty line"),
        # Comments
        (r'^\s*#.*$', "comment line"),
    ]

    def fix(self, case: dict[str, Any], content: str) -> FixResult:
        """Remove dead code if removal intent is clear."""
        body = case.get("body") or ""
        diff_hunk = case.get("diff_hunk") or ""

        # Step 1: Check for removal intent
        if not self._REMOVAL_INTENT.search(body):
            return FixResult.declined(
                self.name,
                self.tier,
                "no clear removal intent in comment",
            )

        # Step 2: Try to identify what to remove from diff_hunk
        if not diff_hunk:
            return FixResult.declined(
                self.name,
                self.tier,
                "no diff_hunk available to identify target lines",
            )

        # Extract lines marked with '+' in diff (newly added, reviewer wants removed)
        added_lines = []
        for line in diff_hunk.split('\n'):
            if line.startswith('+') and not line.startswith('+++'):
                # Strip the '+' prefix
                clean_line = line[1:]
                added_lines.append(clean_line)

        if not added_lines:
            return FixResult.declined(
                self.name,
                self.tier,
                "no added lines found in diff_hunk",
            )

        # Step 3: Check if added lines match safe removal patterns
        removal_info = []
        for line in added_lines:
            matched = False
            for pattern, desc in self._SAFE_REMOVAL_PATTERNS:
                if re.match(pattern, line):
                    removal_info.append((line, desc))
                    matched = True
                    break

            if not matched:
                # If any line doesn't match safe patterns, decline
                return FixResult.declined(
                    self.name,
                    self.tier,
                    f"line not in safe removal patterns: {line[:50]}",
                )

        # Step 4: Remove all matched lines from content
        new_content = content
        removed_count = 0

        for line_to_remove, desc in removal_info:
            # Simple line-by-line removal
            lines = new_content.split('\n')
            new_lines = []
            removed_this_round = 0

            for line in lines:
                # Exact match or match after stripping whitespace
                if line == line_to_remove or line.strip() == line_to_remove.strip():
                    removed_this_round += 1
                    removed_count += 1
                    continue
                new_lines.append(line)

            new_content = '\n'.join(new_lines)

            if removed_this_round == 0:
                # Line not found in content, might already be removed or pattern mismatch
                return FixResult.declined(
                    self.name,
                    self.tier,
                    f"target line not found in content: {line_to_remove[:50]}",
                )

        if new_content == content:
            return FixResult.declined(
                self.name,
                self.tier,
                "no changes made after removal attempt",
            )

        return self._result(
            content,
            new_content,
            confidence=0.80,
            notes=[f"removed {removed_count} dead code line(s)"],
        )
