# Scenario 1: Pytest Mark Alignment

## Problem

Test file has pytest marks that don't match the actual operator being tested.

## Real Example: PR #3699

**Review Comment:**
```
kernel name is not aligned
kernel name is special_modified_bessel_k0
mark name is special_modified_bessel_k0_out

kernel should be torch.ops.aten.special_modified_bessel_k0.out
```

**Before:**
```python
@pytest.mark.special_modified_bessel_k0_out  # ❌ Wrong
def test_special_modified_bessel_k0():
    bench = base.UnaryPointwiseBenchmark(
        op_name="special_modified_bessel_k0",
        torch_op=torch.special.modified_bessel_k0,
        ...
    )
```

**After:**
```python
@pytest.mark.special_modified_bessel_k0      # ✅ Correct
def test_special_modified_bessel_k0():
    bench = base.UnaryPointwiseBenchmark(
        op_name="special_modified_bessel_k0",
        torch_op=torch.special.modified_bessel_k0,
        ...
    )
```

## Step-by-Step Fix

### 1. Parse the Review Comment

```python
case = {
    "subpattern": "mark_alignment",
    "body": """kernel name is not aligned
kernel name is special_modified_bessel_k0
mark name is special_modified_bessel_k0_out

kernel should be torch.ops.aten.special_modified_bessel_k0.out""",
    "path": "tests/test_special_modified_bessel_k0.py",
    "line": 5
}
```

### 2. Apply MarkAlignmentFixer

```python
from fixers import select

with open(case["path"]) as f:
    content = f.read()

fixer = select(case)
print(f"Selected: {fixer.name}")  # mark_alignment

result = fixer.fix(case, content)
```

### 3. Check Result

```python
assert result.applied == True
assert result.confidence == 0.9
assert "renamed mark special_modified_bessel_k0_out → special_modified_bessel_k0" in result.notes[0]
```

### 4. Preview Diff

```diff
-@pytest.mark.special_modified_bessel_k0_out
+@pytest.mark.special_modified_bessel_k0
 def test_special_modified_bessel_k0():
```

## How It Works

The fixer extracts the correct kernel name from multiple formats:

1. **Inline backticks**: `` `kernel_name` ``
2. **Structured format**: `kernel name is XXX`
3. **Decorator format**: `@pytest.mark.XXX`
4. **Suggestion format**: `use XXX` or `should be XXX`

Key improvements (2026-08-11):
- Uses line anchors `^...$` to avoid matching negation sentences
- Filters out common false positives (not, torch, aligned, etc.)
- Handles multi-line comment bodies correctly

## Common Variations

### Variation 1: Simple Suggestion

**Comment:**
```
The mark should be `fmax` not `fmax_out`
```

**Extraction:** `fmax` (from backticks)

### Variation 2: Decorator Format

**Comment:**
```
Please use @pytest.mark.softmax instead
```

**Extraction:** `softmax` (from decorator)

### Variation 3: ATen Format

**Comment:**
```
kernel should be torch.ops.aten.cummin.default
```

**Extraction:** `cummin` (from ATen path, strip .default)

## Edge Cases

### Not Applied When:

1. **Ambiguous**: Multiple possible kernel names in comment
2. **No marks found**: Test file doesn't use `@pytest.mark`
3. **Already correct**: Current mark matches extracted name
4. **Stopword detected**: Extracted name is common word (not, use, mark, etc.)

### Example: Declined Fix

```python
case = {
    "body": "The test should not use this pattern",  # "not" is stopword
    "path": "tests/test_foo.py"
}

result = fixer.fix(case, content)
assert result.applied == False
assert "stopword" in result.reason.lower()
```

## Integration with CI

```bash
# In pre-commit hook or CI
python -c "
from fixers import select
import sys

case = {
    'subpattern': 'mark_alignment',
    'body': sys.argv[1],
    'path': sys.argv[2]
}

with open(case['path']) as f:
    content = f.read()

result = select(case).fix(case, content)

if result.applied:
    with open(case['path'], 'w') as f:
        f.write(result.new_content)
    print(f'✅ Fixed: {result.notes}')
    sys.exit(0)
else:
    print(f'⚠️  Manual review needed: {result.reason}')
    sys.exit(1)
" "$COMMENT_BODY" "$FILE_PATH"
```

## Performance Metrics

From corpus replay (30 cases):
- **Applied:** 4 cases (13.3%)
- **Precision:** 100% (no false positives)
- **Average confidence:** 0.9

## Related Fixers

- **TestNamingFixer**: Fixes test function names (not marks)
- **OperatorRegistrationFixer**: Ensures operators.yaml entries exist
