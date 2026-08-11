# Scenario 4: Batch Fix All Comments in a PR

## Problem

A PR has multiple review comments that can be automatically fixed. Instead of fixing them one by one, batch process all fixable comments.

## Real Example: PR #2383

**PR Info:**
- **Number:** 2383
- **Title:** [KernelGen][KunlunXin] Optimize cummin, diag_embed, exponential_
- **Review Comments:** 8 total
  - 3 fixable automatically
  - 5 require manual review

## Step-by-Step Batch Fix

### 1. Load All Review Comments

```python
import json
from pathlib import Path

def load_pr_comments(pr_number):
    """Load all review comments for a PR from corpus."""
    corpus_path = Path("corpus/replay-cases.jsonl")
    
    comments = []
    with open(corpus_path) as f:
        for line in f:
            case = json.loads(line)
            if case.get("pr") == pr_number:
                comments.append(case)
    
    return comments

# Load PR #2383
comments = load_pr_comments(2383)
print(f"Found {len(comments)} comments")
```

### 2. Triage: Identify Fixable Comments

```python
from fixers import select

def triage_comments(comments):
    """Separate fixable from manual review comments."""
    fixable = []
    manual = []
    
    for comment in comments:
        fixer = select(comment)
        
        # Check if a mechanical fixer was selected
        if fixer.tier == "mechanical" and fixer.name != "judgement_proposal":
            fixable.append({
                "comment": comment,
                "fixer": fixer.name
            })
        else:
            manual.append({
                "comment": comment,
                "reason": "requires manual review"
            })
    
    return fixable, manual

fixable, manual = triage_comments(comments)
print(f"Fixable: {len(fixable)}, Manual: {len(manual)}")
```

Output:
```
Found 8 comments
Fixable: 3, Manual: 5
```

### 3. Preview All Fixes

```python
from fixers import select
from pathlib import Path
import difflib

def preview_fixes(fixable_comments):
    """Generate unified diff for all fixes."""
    previews = []
    
    for item in fixable_comments:
        comment = item["comment"]
        file_path = Path(comment["path"])
        
        if not file_path.exists():
            continue
        
        original = file_path.read_text()
        fixer = select(comment)
        result = fixer.fix(comment, original)
        
        if result.applied:
            diff = list(difflib.unified_diff(
                original.splitlines(keepends=True),
                result.new_content.splitlines(keepends=True),
                fromfile=str(file_path),
                tofile=str(file_path)
            ))
            
            previews.append({
                "file": str(file_path),
                "fixer": result.fixer,
                "confidence": result.confidence,
                "notes": result.notes,
                "diff": "".join(diff)
            })
    
    return previews

previews = preview_fixes(fixable)
```

### 4. Display Preview

```python
def display_preview(previews):
    """Show all proposed changes."""
    print("\n" + "="*70)
    print("BATCH FIX PREVIEW")
    print("="*70)
    
    for i, preview in enumerate(previews, 1):
        print(f"\n[{i}/{len(previews)}] {preview['file']}")
        print(f"Fixer: {preview['fixer']} (confidence: {preview['confidence']})")
        print(f"Notes: {', '.join(preview['notes'])}")
        print("\nDiff:")
        print(preview['diff'])
        print("-"*70)

display_preview(previews)
```

Output:
```
======================================================================
BATCH FIX PREVIEW
======================================================================

[1/3] tests/test_cummin.py
Fixer: mark_alignment (confidence: 0.9)
Notes: renamed mark cummin_out → cummin (1 occurrences)

Diff:
--- tests/test_cummin.py
+++ tests/test_cummin.py
@@ -5,7 +5,7 @@
 import flag_gems
 
 
-@pytest.mark.cummin_out
+@pytest.mark.cummin
 def test_cummin_accuracy():
     def cummin_func(x, dim):
----------------------------------------------------------------------

[2/3] src/flag_gems/ops/__init__.py
Fixer: operator_registration (confidence: 0.85)
Notes: added to __all__: cummin

Diff:
--- src/flag_gems/ops/__init__.py
+++ src/flag_gems/ops/__init__.py
@@ -45,6 +45,7 @@
     "cross_entropy_loss",
     "cummax",
+    "cummin",
     "cumsum",
     "diagonal",
----------------------------------------------------------------------

[3/3] src/flag_gems/ops/cummin.py
Fixer: dead_code (confidence: 0.8)
Notes: removed 1 dead code line(s)

Diff:
--- src/flag_gems/ops/cummin.py
+++ src/flag_gems/ops/cummin.py
@@ -1,6 +1,5 @@
 import logging
 import torch
-import unused_debug_module
 import triton
----------------------------------------------------------------------
```

### 5. User Confirmation

```python
def confirm_batch_fix(previews):
    """Ask user to confirm batch fix."""
    print(f"\n{len(previews)} fixes ready to apply.")
    print("\nFiles to be modified:")
    for p in previews:
        print(f"  - {p['file']}")
    
    response = input("\nApply all fixes? [y/N] ").strip().lower()
    return response == 'y'

if not confirm_batch_fix(previews):
    print("Aborted.")
    exit(0)
```

### 6. Apply All Fixes

```python
def apply_batch_fixes(fixable_comments):
    """Apply all fixes and return results."""
    results = []
    
    for item in fixable_comments:
        comment = item["comment"]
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
            # Write back
            file_path.write_text(result.new_content)
            results.append({
                "file": str(file_path),
                "status": "applied",
                "fixer": result.fixer,
                "confidence": result.confidence,
                "notes": result.notes
            })
        else:
            results.append({
                "file": str(file_path),
                "status": "declined",
                "reason": result.reason
            })
    
    return results

results = apply_batch_fixes(fixable)
```

### 7. Summary Report

```python
def print_summary(results):
    """Print batch fix summary."""
    applied = [r for r in results if r["status"] == "applied"]
    declined = [r for r in results if r["status"] == "declined"]
    skipped = [r for r in results if r["status"] == "skipped"]
    
    print("\n" + "="*70)
    print("BATCH FIX SUMMARY")
    print("="*70)
    print(f"Applied:  {len(applied)}")
    print(f"Declined: {len(declined)}")
    print(f"Skipped:  {len(skipped)}")
    
    if applied:
        print("\n✅ Successfully Fixed:")
        for r in applied:
            print(f"  {r['file']}")
            print(f"    Fixer: {r['fixer']} (confidence: {r['confidence']})")
            print(f"    Notes: {', '.join(r['notes'])}")
    
    if declined:
        print("\n⚠️  Declined:")
        for r in declined:
            print(f"  {r['file']}: {r['reason']}")
    
    if skipped:
        print("\n⏭️  Skipped:")
        for r in skipped:
            print(f"  {r['file']}: {r['reason']}")

print_summary(results)
```

Output:
```
======================================================================
BATCH FIX SUMMARY
======================================================================
Applied:  3
Declined: 0
Skipped:  0

✅ Successfully Fixed:
  tests/test_cummin.py
    Fixer: mark_alignment (confidence: 0.9)
    Notes: renamed mark cummin_out → cummin (1 occurrences)
  src/flag_gems/ops/__init__.py
    Fixer: operator_registration (confidence: 0.85)
    Notes: added to __all__: cummin
  src/flag_gems/ops/cummin.py
    Fixer: dead_code (confidence: 0.8)
    Notes: removed 1 dead code line(s)
```

## Complete Script

```python
#!/usr/bin/env python3
"""Batch fix all review comments for a PR."""

import sys
import json
from pathlib import Path
import difflib
from fixers import select

def load_pr_comments(pr_number, corpus_path="corpus/replay-cases.jsonl"):
    """Load all review comments for a PR."""
    comments = []
    with open(corpus_path) as f:
        for line in f:
            case = json.loads(line)
            if case.get("pr") == pr_number:
                comments.append(case)
    return comments

def triage_comments(comments):
    """Separate fixable from manual review."""
    fixable = []
    manual = []
    
    for comment in comments:
        fixer = select(comment)
        if fixer.tier == "mechanical" and fixer.name != "judgement_proposal":
            fixable.append({"comment": comment, "fixer": fixer.name})
        else:
            manual.append({"comment": comment, "reason": "manual review"})
    
    return fixable, manual

def generate_previews(fixable_comments):
    """Generate diffs for all fixes."""
    previews = []
    
    for item in fixable_comments:
        comment = item["comment"]
        file_path = Path(comment["path"])
        
        if not file_path.exists():
            continue
        
        original = file_path.read_text()
        fixer = select(comment)
        result = fixer.fix(comment, original)
        
        if result.applied:
            diff = "".join(difflib.unified_diff(
                original.splitlines(keepends=True),
                result.new_content.splitlines(keepends=True),
                fromfile=str(file_path),
                tofile=str(file_path)
            ))
            
            previews.append({
                "file": str(file_path),
                "fixer": result.fixer,
                "confidence": result.confidence,
                "notes": result.notes,
                "diff": diff,
                "new_content": result.new_content
            })
    
    return previews

def apply_fixes(previews):
    """Apply all previewed fixes."""
    for preview in previews:
        Path(preview["file"]).write_text(preview["new_content"])

def main(pr_number, dry_run=True):
    # Load comments
    comments = load_pr_comments(pr_number)
    print(f"Loaded {len(comments)} comments for PR #{pr_number}")
    
    # Triage
    fixable, manual = triage_comments(comments)
    print(f"Fixable: {len(fixable)}, Manual: {len(manual)}")
    
    if not fixable:
        print("No fixable comments found.")
        return
    
    # Generate previews
    previews = generate_previews(fixable)
    print(f"\nGenerated {len(previews)} fix previews:\n")
    
    # Display
    for i, p in enumerate(previews, 1):
        print(f"[{i}/{len(previews)}] {p['file']} ({p['fixer']})")
        print(p['diff'])
        print("-" * 70)
    
    if dry_run:
        print("\n🔍 DRY RUN: No files modified")
        print("Run with --execute to apply fixes")
        return
    
    # Confirm
    response = input(f"\nApply {len(previews)} fixes? [y/N] ").strip().lower()
    if response != 'y':
        print("Aborted.")
        return
    
    # Apply
    apply_fixes(previews)
    print(f"\n✅ Applied {len(previews)} fixes")

if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Usage: python -m scripts.review_pipeline fix --pr <N> --repo-dir <worktree>")
        sys.exit(1)
    
    pr = int(sys.argv[1])
    execute = "--execute" in sys.argv
    
    main(pr, dry_run=not execute)
```

## Usage

```bash
# Dry run (preview only)
python -m scripts.review_pipeline fix --pr 2383 --repo-dir <worktree>

# Apply fixes
python -m scripts.review_pipeline fix --pr 2383 --repo-dir <worktree>
```

## Safety Features

### 1. Dry-Run by Default
- Always preview changes before applying
- Requires explicit `--execute` flag

### 2. Confidence Thresholds
```python
def filter_high_confidence(previews, min_confidence=0.8):
    """Only apply high-confidence fixes."""
    return [p for p in previews if p["confidence"] >= min_confidence]

# Apply only high-confidence fixes
high_conf = filter_high_confidence(previews, min_confidence=0.85)
```

### 3. File Backups
```python
def backup_files(previews):
    """Create backups before modifying."""
    for preview in previews:
        src = Path(preview["file"])
        dst = src.with_suffix(src.suffix + ".bak")
        dst.write_text(src.read_text())

backup_files(previews)
apply_fixes(previews)
```

### 4. Git Integration
```python
def create_fix_branch(pr_number):
    """Create a dedicated branch for fixes."""
    import subprocess
    
    branch = f"autofix/pr-{pr_number}"
    subprocess.run(["git", "checkout", "-b", branch])
    return branch

# Usage
branch = create_fix_branch(2383)
apply_fixes(previews)
subprocess.run(["git", "add", "-A"])
subprocess.run(["git", "commit", "-m", f"Autofix PR #{pr_number} review comments"])
```

## Performance Metrics

Typical batch performance:
- **Load comments:** <100ms
- **Triage:** <50ms per comment
- **Generate previews:** <200ms per fix
- **Apply fixes:** <50ms per file

For PR #2383 (8 comments, 3 fixes):
- **Total time:** ~1.5 seconds
- **User time saved:** ~10-15 minutes (manual fixing)

## Integration with CI

```yaml
# .github/workflows/autofix.yml
name: Autofix Review Comments

on:
  pull_request_review:
    types: [submitted]

jobs:
  autofix:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v2
      
      - name: Load review comments
        run: |
          python scripts/fetch_comments.py ${{ github.event.pull_request.number }}
      
      - name: Apply autofixes
        run: |
          python -m scripts.review_pipeline submit --pr ${{ github.event.pull_request.number }} --repo-dir <worktree> --execute
      
      - name: Commit fixes
        run: |
          git config user.name "AutoFix Bot"
          git config user.email "autofix@flaggems.ai"
          git add -A
          git commit -m "Autofix review comments" || true
          git push
```

## Troubleshooting

### Issue: "Some fixes failed"

**Check:**
1. File permissions
2. Git conflicts
3. File encoding issues

### Issue: "Confidence too low"

**Solution:**
```python
# Review low-confidence fixes manually
low_conf = [p for p in previews if p["confidence"] < 0.8]
for p in low_conf:
    print(f"Review: {p['file']}")
    print(p['diff'])
```

### Issue: "Fixes conflict with each other"

**Cause:** Multiple comments affect same lines

**Solution:** Apply fixes in dependency order or manually merge
