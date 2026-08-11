#!/usr/bin/env python3
"""
FlagGems Review Autofix API Usage Examples

Demonstrates various ways to use the autofix pipeline:
1. Command-line usage
2. Python API usage
3. Custom fixer implementation
4. CI/CD integration
"""

# ============================================================================
# Example 1: Basic Command-Line Usage
# ============================================================================

"""
# Fix a single review comment
python -m fixers.cli fix \
    --comment "The mark should be \`fmax\` not \`fmax_out\`" \
    --path tests/test_fmax.py \
    --subpattern mark_alignment

# Batch fix all comments in a PR
python -m fixers.cli batch \
    --pr 2383 \
    --corpus corpus/replay-cases.jsonl \
    --dry-run

# Apply fixes (without --dry-run)
python -m fixers.cli batch --pr 2383 --execute
"""


# ============================================================================
# Example 2: Python API - Single Fix
# ============================================================================

from fixers import select
from pathlib import Path


def example_single_fix():
    """Fix a single review comment using Python API."""

    # Define the case
    case = {
        "subpattern": "mark_alignment",
        "body": "The mark should be `fmax` not `fmax_out`",
        "path": "tests/test_fmax.py",
        "line": 5
    }

    # Read file
    file_path = Path(case["path"])
    content = file_path.read_text()

    # Select fixer
    fixer = select(case)
    print(f"Selected fixer: {fixer.name} ({fixer.tier})")

    # Apply fix
    result = fixer.fix(case, content)

    # Handle result
    if result.applied:
        print(f"✅ Applied with confidence {result.confidence}")
        print(f"Notes: {result.notes}")

        # Preview diff
        import difflib
        diff = difflib.unified_diff(
            content.splitlines(keepends=True),
            result.new_content.splitlines(keepends=True),
            fromfile=str(file_path),
            tofile=str(file_path)
        )
        print("\nDiff:")
        print("".join(diff))

        # Write back (in production, ask for confirmation)
        # file_path.write_text(result.new_content)
    else:
        print(f"❌ Not applied: {result.reason}")


# ============================================================================
# Example 3: Python API - Batch Processing
# ============================================================================

import json
from typing import List, Dict


def example_batch_processing(pr_number: int, corpus_path: str = "corpus/replay-cases.jsonl"):
    """Process all review comments for a PR."""

    # Load comments
    comments = []
    with open(corpus_path) as f:
        for line in f:
            case = json.loads(line)
            if case.get("pr") == pr_number:
                comments.append(case)

    print(f"Loaded {len(comments)} comments for PR #{pr_number}")

    # Process each comment
    results = []
    for comment in comments:
        file_path = Path(comment["path"])

        if not file_path.exists():
            results.append({
                "file": str(file_path),
                "status": "skipped",
                "reason": "file not found"
            })
            continue

        content = file_path.read_text()
        fixer = select(comment)
        result = fixer.fix(comment, content)

        if result.applied:
            # Save to temp file for review
            temp_path = file_path.with_suffix(".autofix")
            temp_path.write_text(result.new_content)

            results.append({
                "file": str(file_path),
                "status": "fixed",
                "fixer": result.fixer,
                "confidence": result.confidence,
                "notes": result.notes
            })
        else:
            results.append({
                "file": str(file_path),
                "status": "declined",
                "fixer": fixer.name,
                "reason": result.reason
            })

    # Print summary
    fixed = [r for r in results if r["status"] == "fixed"]
    declined = [r for r in results if r["status"] == "declined"]
    skipped = [r for r in results if r["status"] == "skipped"]

    print(f"\nResults:")
    print(f"  Fixed:    {len(fixed)}")
    print(f"  Declined: {len(declined)}")
    print(f"  Skipped:  {len(skipped)}")

    return results


# ============================================================================
# Example 4: Custom Fixer Implementation
# ============================================================================

from fixers.base import BaseFixer, FixResult, register, TIER_MECHANICAL
import re


@register
class CustomLoggerFixer(BaseFixer):
    """Example: Fix logger naming conventions."""

    name = "custom_logger"
    tier = TIER_MECHANICAL
    subpatterns = ("naming_style_format",)

    def fix(self, case: dict, content: str) -> FixResult:
        """Fix logger variable names to follow convention."""

        # Check if comment mentions logger
        body = case.get("body", "").lower()
        if "logger" not in body:
            return FixResult.declined(self.name, self.tier, "not about logger")

        # Find incorrect logger patterns
        # Bad: log, logger_, my_logger
        # Good: logger

        pattern = r'\b(log|logger_|my_logger)\s*=\s*logging\.getLogger'
        matches = list(re.finditer(pattern, content))

        if not matches:
            return FixResult.declined(self.name, self.tier, "no incorrect logger names found")

        # Replace with standard name
        new_content = content
        for match in reversed(matches):  # Reverse to preserve indices
            old_name = match.group(1)
            start, end = match.span(1)
            new_content = new_content[:start] + "logger" + new_content[end:]

        return self._result(
            content,
            new_content,
            confidence=0.85,
            notes=[f"renamed {len(matches)} logger variable(s) to 'logger'"]
        )


def example_custom_fixer():
    """Use a custom fixer."""

    content = """import logging

log = logging.getLogger(__name__)  # ❌ Should be 'logger'

def foo():
    log.debug("test")
"""

    case = {
        "subpattern": "naming_style_format",
        "body": "Logger variable should be named 'logger' not 'log'"
    }

    fixer = CustomLoggerFixer()
    result = fixer.fix(case, content)

    if result.applied:
        print("Fixed logger naming:")
        print(result.new_content)


# ============================================================================
# Example 5: Confidence-Based Filtering
# ============================================================================

def example_confidence_filtering(pr_number: int, min_confidence: float = 0.85):
    """Only apply high-confidence fixes."""

    results = example_batch_processing(pr_number)

    # Filter by confidence
    high_confidence = [
        r for r in results
        if r["status"] == "fixed" and r["confidence"] >= min_confidence
    ]

    print(f"\nHigh-confidence fixes ({min_confidence}+): {len(high_confidence)}")

    for result in high_confidence:
        print(f"  {result['file']} ({result['fixer']}): {result['confidence']}")

        # Auto-apply high-confidence fixes
        file_path = Path(result['file'])
        autofix_path = file_path.with_suffix(".autofix")

        if autofix_path.exists():
            file_path.write_text(autofix_path.read_text())
            autofix_path.unlink()
            print(f"    ✅ Applied")


# ============================================================================
# Example 6: Git Integration
# ============================================================================

import subprocess


def example_git_integration(pr_number: int):
    """Create a git branch and commit autofixes."""

    # Create branch
    branch_name = f"autofix/pr-{pr_number}"
    subprocess.run(["git", "checkout", "-b", branch_name], check=True)

    # Apply fixes
    results = example_batch_processing(pr_number)
    fixed = [r for r in results if r["status"] == "fixed"]

    if not fixed:
        print("No fixes to apply")
        subprocess.run(["git", "checkout", "-"], check=True)
        return

    # Apply all fixes
    for result in fixed:
        file_path = Path(result['file'])
        autofix_path = file_path.with_suffix(".autofix")

        if autofix_path.exists():
            file_path.write_text(autofix_path.read_text())
            autofix_path.unlink()

    # Git commit
    subprocess.run(["git", "add", "-A"], check=True)

    commit_msg = f"""Autofix PR #{pr_number} review comments

Fixed {len(fixed)} issue(s):
""" + "\n".join(f"- {r['file']}: {r['notes'][0]}" for r in fixed)

    subprocess.run(["git", "commit", "-m", commit_msg], check=True)

    print(f"\n✅ Created branch '{branch_name}' with {len(fixed)} fixes")
    print("Review the changes and push if satisfied:")
    print(f"  git diff origin/master")
    print(f"  git push origin {branch_name}")


# ============================================================================
# Example 7: CI/CD Integration
# ============================================================================

def example_ci_integration():
    """Example CI script for GitHub Actions."""

    ci_script = """
name: Autofix Review Comments

on:
  pull_request_review:
    types: [submitted]

jobs:
  autofix:
    runs-on: ubuntu-latest

    steps:
      - name: Checkout code
        uses: actions/checkout@v2
        with:
          ref: ${{ github.event.pull_request.head.ref }}

      - name: Setup Python
        uses: actions/setup-python@v2
        with:
          python-version: '3.9'

      - name: Install dependencies
        run: |
          pip install -r requirements.txt

      - name: Fetch review comments
        env:
          GH_TOKEN: ${{ secrets.GITHUB_TOKEN }}
        run: |
          python scripts/fetch_comments.py ${{ github.event.pull_request.number }}

      - name: Apply autofixes
        run: |
          python -m scripts.review_pipeline submit --pr ${{ github.event.pull_request.number }} --repo-dir <worktree> --execute

      - name: Check for changes
        id: changes
        run: |
          if git diff --quiet; then
            echo "has_changes=false" >> $GITHUB_OUTPUT
          else
            echo "has_changes=true" >> $GITHUB_OUTPUT
          fi

      - name: Commit and push
        if: steps.changes.outputs.has_changes == 'true'
        run: |
          git config user.name "AutoFix Bot"
          git config user.email "autofix@flaggems.ai"
          git add -A
          git commit -m "Autofix review comments"
          git push

      - name: Comment on PR
        if: steps.changes.outputs.has_changes == 'true'
        uses: actions/github-script@v6
        with:
          script: |
            github.rest.issues.createComment({
              issue_number: context.issue.number,
              owner: context.repo.owner,
              repo: context.repo.repo,
              body: '✅ Autofixes applied. Please review the changes.'
            })
"""

    print("Example CI configuration:")
    print(ci_script)


# ============================================================================
# Example 8: Error Handling and Logging
# ============================================================================

import logging


def example_robust_processing(pr_number: int):
    """Process with proper error handling and logging."""

    # Setup logging
    logging.basicConfig(
        level=logging.INFO,
        format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
    )
    logger = logging.getLogger(__name__)

    try:
        # Load comments
        logger.info(f"Loading comments for PR #{pr_number}")
        with open("corpus/replay-cases.jsonl") as f:
            comments = [json.loads(line) for line in f if json.loads(line).get("pr") == pr_number]

        logger.info(f"Found {len(comments)} comments")

        # Process each
        results = []
        for i, comment in enumerate(comments, 1):
            try:
                logger.info(f"Processing comment {i}/{len(comments)}: {comment.get('path')}")

                file_path = Path(comment["path"])
                if not file_path.exists():
                    logger.warning(f"File not found: {file_path}")
                    continue

                content = file_path.read_text()
                fixer = select(comment)
                result = fixer.fix(comment, content)

                if result.applied:
                    logger.info(f"Applied {result.fixer}: {result.notes}")
                    results.append(result)
                else:
                    logger.debug(f"Declined: {result.reason}")

            except Exception as e:
                logger.error(f"Error processing comment: {e}", exc_info=True)
                continue

        logger.info(f"Completed: {len(results)} fixes applied")
        return results

    except Exception as e:
        logger.critical(f"Fatal error: {e}", exc_info=True)
        raise


# ============================================================================
# Main
# ============================================================================

if __name__ == "__main__":
    print("FlagGems Review Autofix API Examples")
    print("=" * 70)

    # Run examples
    print("\n1. Single fix example:")
    # example_single_fix()

    print("\n2. Batch processing example:")
    # example_batch_processing(2383)

    print("\n3. Custom fixer example:")
    # example_custom_fixer()

    print("\n4. Confidence filtering example:")
    # example_confidence_filtering(2383, min_confidence=0.85)

    print("\n5. Git integration example:")
    # example_git_integration(2383)

    print("\n6. CI integration example:")
    example_ci_integration()

    print("\n7. Robust processing example:")
    # example_robust_processing(2383)

    print("\n" + "=" * 70)
    print("Uncomment specific examples to run them")
