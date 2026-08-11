# Troubleshooting Guide

Common issues and solutions when using the FlagGems Review Autofix pipeline.

---

## Installation & Setup

### Issue: "Module 'fixers' not found"

**Symptom:**
```
ModuleNotFoundError: No module named 'fixers'
```

**Cause:** Not running from correct directory or Python path not set

**Solution:**
```bash
cd /share-evpfs/kychen/kernelgen_workspace/flaggems-review-autofix
export PYTHONPATH=$PWD:$PYTHONPATH
python your_script.py
```

---

### Issue: "Cannot find corpus file"

**Symptom:**
```
FileNotFoundError: corpus/replay-cases.jsonl
```

**Cause:** Corpus file not in expected location

**Solution:**
```bash
# Check corpus location
ls corpus/replay-cases.jsonl

# Or provide explicit path
python script.py --corpus /path/to/corpus/replay-cases.jsonl
```

---

## Fixer Selection

### Issue: "JudgementProposalFixer always selected"

**Symptom:** All cases route to judgement fixer instead of specific fixers

**Cause:** Subpattern not matching any registered fixer

**Solution:**
1. Check case subpattern:
```python
print(case.get("subpattern"))
```

2. List available fixers and their subpatterns:
```python
from fixers import registry
for fixer in registry():
    print(f"{fixer.name}: {fixer.subpatterns}")
```

3. Verify subpattern is in L2 taxonomy:
```python
# Valid L2 categories
valid = [
    "mark_alignment",
    "operator_registration_discovery",
    "dead_code_debug_artifact",
    "naming_style_format",
    # ... see CLAUDE.md for full list
]
```

---

### Issue: "Wrong fixer selected for my case"

**Symptom:** Fixer doesn't match the problem

**Cause:** Subpattern ambiguous or incorrectly classified

**Solution:**
1. Override fixer selection:
```python
from fixers.mechanical import MarkAlignmentFixer

# Instead of select(case)
fixer = MarkAlignmentFixer()
result = fixer.fix(case, content)
```

2. Reclassify the case:
```python
case["subpattern"] = "mark_alignment"  # Correct subpattern
fixer = select(case)
```

---

## MarkAlignmentFixer

### Issue: "Declined: stopword detected"

**Symptom:**
```
FixResult(applied=False, reason="extracted name 'not' is a stopword")
```

**Cause:** Comment body contains common words that match extraction patterns

**Solution:**
1. Provide explicit kernel name with backticks:
```
The mark should be `cummin` not `cummin_out`
```

2. Check extracted name:
```python
import re
body = case["body"]
match = re.search(r'`([a-z_][a-z0-9_]*)`', body)
if match:
    print(f"Extracted: {match.group(1)}")
```

---

### Issue: "No marks found in content"

**Symptom:**
```
FixResult(applied=False, reason="no @pytest.mark found")
```

**Cause:** File doesn't contain pytest marks

**Solution:**
1. Verify file is a test file:
```bash
grep -n "@pytest.mark" tests/test_foo.py
```

2. Check if marks use different format:
```python
# Standard format expected
@pytest.mark.operator_name
def test_...():
    pass
```

---

### Issue: "Mark already correct"

**Symptom:**
```
FixResult(applied=False, reason="mark already correct")
```

**Cause:** Current mark matches extracted target

**Solution:** This is expected behavior - no fix needed. Mark the comment as resolved.

---

## OperatorRegistrationFixer

### Issue: "No operator name extracted"

**Symptom:**
```
FixResult(applied=False, reason="no valid operator name extracted")
```

**Cause:** Comment body doesn't match extraction patterns

**Solution:**
1. Use explicit operator name with backticks:
```
You need to add `softmax` to __all__
```

2. Check extraction patterns:
```python
patterns = [
    r'`([a-z_][a-z0-9_]*)`',           # backticks
    r'\badd\s+([a-z_][a-z0-9_]*)\s+to', # "add X to"
    r'([a-z_][a-z0-9_]*)\s+is\s+missing', # "X is missing"
    # ... see fixer_catalog.md for all patterns
]
```

---

### Issue: "File type not recognized"

**Symptom:**
```
FixResult(applied=False, reason="file type not recognized")
```

**Cause:** File path doesn't match expected patterns

**Solution:**
1. Verify file path:
```python
# Expected paths
"src/flag_gems/ops/__init__.py"      # ops init
"src/flag_gems/__init__.py"          # registry
"conf/operators.yaml"                # YAML (not yet supported)
```

2. Provide correct path in case:
```python
case["path"] = "src/flag_gems/ops/__init__.py"
```

---

### Issue: "AST parse failed after insertion"

**Symptom:**
```
SyntaxError: invalid syntax
```

**Cause:** File has syntax errors or insertion broke syntax

**Solution:**
1. Check original file syntax:
```python
import ast
ast.parse(content)  # Should not raise
```

2. Review the insertion:
```python
# Debug the fixer
result = fixer.fix(case, content)
print(result.new_content)

# Try parsing
ast.parse(result.new_content)
```

---

### Issue: "Operator already present"

**Symptom:**
```
FixResult(applied=False, reason="cummin already present in __all__")
```

**Cause:** Operator is already registered

**Solution:** This is expected - no fix needed. Verify the registration is correct and mark comment as resolved.

---

## DeadCodeFixer

### Issue: "No diff_hunk provided"

**Symptom:**
```
FixResult(applied=False, reason="no diff_hunk in case")
```

**Cause:** Case missing diff_hunk field

**Solution:**
1. Provide diff_hunk from GitHub API:
```python
case["diff_hunk"] = comment["diff_hunk"]
```

2. Generate diff manually:
```bash
git diff HEAD~1 HEAD -- path/to/file.py
```

---

### Issue: "Target not found in content"

**Symptom:**
```
FixResult(applied=False, reason="target line not found")
```

**Cause:** File content doesn't match diff

**Solution:**
1. Verify file is at correct commit:
```bash
git log -1 --oneline path/to/file.py
```

2. Check whitespace differences:
```python
# Exact match required
target = "import unused_module"
assert target in content
```

---

### Issue: "Unsafe pattern detected"

**Symptom:**
```
FixResult(applied=False, reason="unsafe pattern - cannot remove")
```

**Cause:** Target line matches dangerous pattern (function def, class, etc.)

**Solution:** Manual removal required. DeadCodeFixer only handles simple single-line statements for safety.

---

### Issue: "Applied 0 cases in corpus"

**Symptom:** Fixer works in unit tests but 0% applied in corpus

**Cause:** Most corpus cases are new files (`@@ -0,0 +1,xxx @@`)

**Solution:**
- Phase 1: Expected behavior, DeadCodeFixer handles existing files only
- Phase 2: Will add full-file AST analysis

---

## Batch Processing

### Issue: "Some files skipped"

**Symptom:**
```
Skipped: 5, Reason: file not found
```

**Cause:** File paths in corpus don't match actual repository structure

**Solution:**
1. Check file existence:
```python
from pathlib import Path
for case in cases:
    path = Path(case["path"])
    if not path.exists():
        print(f"Missing: {path}")
```

2. Update corpus with correct paths or checkout correct commit

---

### Issue: "Fixes conflict with each other"

**Symptom:** Applying multiple fixes to same file produces invalid result

**Cause:** Multiple comments affect overlapping lines

**Solution:**
1. Apply fixes sequentially with validation:
```python
content = original
for case in sorted_cases:
    result = fixer.fix(case, content)
    if result.applied:
        # Validate before continuing
        try:
            ast.parse(result.new_content)
            content = result.new_content
        except SyntaxError:
            print(f"Skipping conflicting fix: {case}")
```

2. Or apply fixes manually for conflicting cases

---

### Issue: "Low confidence fixes auto-applied"

**Symptom:** Unwanted changes from low-confidence fixes

**Cause:** No confidence threshold set

**Solution:**
```python
MIN_CONFIDENCE = 0.85

for case in cases:
    result = fixer.fix(case, content)
    if result.applied and result.confidence >= MIN_CONFIDENCE:
        # Apply
        file_path.write_text(result.new_content)
    else:
        print(f"Skipped low-confidence: {result.confidence}")
```

---

## Git Integration

### Issue: "Cannot create branch"

**Symptom:**
```
fatal: A branch named 'autofix/pr-2383' already exists
```

**Cause:** Branch already exists from previous run

**Solution:**
```bash
# Delete old branch
git branch -D autofix/pr-2383

# Or use unique name
git checkout -b autofix/pr-2383-$(date +%s)
```

---

### Issue: "Nothing to commit"

**Symptom:**
```
nothing to commit, working tree clean
```

**Cause:** No fixes were actually applied

**Solution:**
1. Check if fixes were declined:
```python
applied = [r for r in results if r["applied"]]
print(f"Applied: {len(applied)}")
```

2. Verify files were modified:
```bash
git status
git diff
```

---

### Issue: "Merge conflicts after rebase"

**Symptom:** Conflicts when rebasing autofix branch

**Cause:** Base branch changed after fixes applied

**Solution:**
```bash
# Regenerate fixes on latest base
git checkout master
git pull
git branch -D autofix/pr-2383
python -m scripts.review_pipeline fix --pr 2383 --repo-dir <worktree>
```

---

## Performance

### Issue: "Processing very slow"

**Symptom:** Batch processing takes minutes for small PR

**Cause:** File I/O or heavy regex operations

**Solution:**
1. Cache file contents:
```python
file_cache = {}
for case in cases:
    path = case["path"]
    if path not in file_cache:
        file_cache[path] = Path(path).read_text()
    
    content = file_cache[path]
    result = fixer.fix(case, content)
```

2. Use parallel processing for independent fixes:
```python
from concurrent.futures import ThreadPoolExecutor

def process_case(case):
    # ... fix logic
    return result

with ThreadPoolExecutor(max_workers=4) as executor:
    results = list(executor.map(process_case, cases))
```

---

## Testing

### Issue: "Unit tests pass but corpus fails"

**Symptom:** All unit tests pass but corpus replay shows errors

**Cause:** Real-world cases more complex than unit tests

**Solution:**
1. Extract failing corpus case:
```python
failing_case = cases[42]  # The one that failed
print(json.dumps(failing_case, indent=2))
```

2. Add as unit test:
```python
def test_real_case_42():
    """Regression test for corpus case #42."""
    case = {...}  # Copy from above
    result = fixer.fix(case, content)
    assert result.applied
```

---

### Issue: "False positives in testing"

**Symptom:** Fixer applies incorrectly in some cases

**Cause:** Extraction logic too permissive

**Solution:**
1. Add negative test cases:
```python
def test_should_not_apply():
    """Test cases that should be declined."""
    cases = [
        {"body": "kernel name is not aligned"},  # stopword
        {"body": "something else entirely"},     # irrelevant
    ]
    for case in cases:
        result = fixer.fix(case, content)
        assert not result.applied
```

2. Tighten extraction patterns with more constraints

---

## Debugging

### Enable Debug Logging

```python
import logging

logging.basicConfig(level=logging.DEBUG)
logger = logging.getLogger("fixers")
logger.setLevel(logging.DEBUG)
```

### Inspect Fixer Behavior

```python
def debug_fix(fixer, case, content):
    """Debug a fixer step by step."""
    print(f"Case: {case}")
    print(f"Fixer: {fixer.name} ({fixer.tier})")
    
    result = fixer.fix(case, content)
    
    print(f"Applied: {result.applied}")
    print(f"Reason: {result.reason}")
    print(f"Confidence: {result.confidence}")
    print(f"Notes: {result.notes}")
    
    if result.applied:
        import difflib
        diff = difflib.unified_diff(
            content.splitlines(keepends=True),
            result.new_content.splitlines(keepends=True)
        )
        print("Diff:")
        print("".join(diff))
    
    return result
```

### Validate Fix Result

```python
def validate_result(result, original):
    """Validate that fix didn't break anything."""
    if not result.applied:
        return True
    
    # Check syntax
    try:
        import ast
        ast.parse(result.new_content)
    except SyntaxError as e:
        print(f"❌ Syntax error: {e}")
        return False
    
    # Check no accidental deletions
    original_lines = len(original.splitlines())
    new_lines = len(result.new_content.splitlines())
    
    if new_lines < original_lines * 0.5:  # Lost more than 50%
        print(f"⚠️  Warning: Lines reduced from {original_lines} to {new_lines}")
        return False
    
    print("✅ Validation passed")
    return True
```

---

## Getting Help

### Check Documentation

1. **Fixer Catalog**: `references/fixer_catalog.md` - Complete fixer reference
2. **Scenarios**: `examples/scenarios/` - Real-world examples
3. **API Usage**: `examples/api_usage.py` - Code examples

### File an Issue

If you encounter a bug:

1. Minimal reproduction case:
```python
case = {
    "subpattern": "mark_alignment",
    "body": "...",
    "path": "..."
}
content = "..."

fixer = select(case)
result = fixer.fix(case, content)
# Expected: ...
# Actual: ...
```

2. Environment info:
```bash
python --version
git log -1 --oneline
```

3. Corpus case ID (if applicable):
```python
case.get("case_id", "unknown")
```

### Contact

- **Project**: `/share-evpfs/kychen/kernelgen_workspace/flaggems-review-autofix`
- **Documentation**: This directory
- **Related project**: FlagGems review analysis at `flaggems-review-analysis/`
