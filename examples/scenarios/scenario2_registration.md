# Scenario 2: Operator Registration

## Problem

New operator is implemented but missing from one or more registration points:
- `conf/operators.yaml`
- `src/flag_gems/ops/__init__.py` (`__all__`)
- `src/flag_gems/__init__.py` (`_FULL_CONFIG`)

## Real Example: PR #2383

**Review Comment:**
```
You need to add `cummin` to the ops/__init__.py
```

**File:** `src/flag_gems/ops/__init__.py`

**Before:**
```python
__all__ = [
    "abs",
    "add",
    "cummax",
    "div",
    "mul",
    "sub",
]
```

**After:**
```python
__all__ = [
    "abs",
    "add",
    "cummax",
    "cummin",    # ✅ Auto-inserted in alphabetical order
    "div",
    "mul",
    "sub",
]
```

## Step-by-Step Fix

### 1. Parse the Review Comment

```python
case = {
    "subpattern": "operator_registration_discovery",
    "body": "You need to add `cummin` to the ops/__init__.py",
    "path": "src/flag_gems/ops/__init__.py"
}
```

### 2. Apply OperatorRegistrationFixer

```python
from fixers import select

with open(case["path"]) as f:
    content = f.read()

fixer = select(case)
result = fixer.fix(case, content)
```

### 3. Check Result

```python
assert result.applied == True
assert result.confidence == 0.85
assert "added to __all__: cummin" in result.notes[0]
```

### 4. Verify Alphabetical Order

The fixer automatically maintains alphabetical order:

```python
import ast

tree = ast.parse(result.new_content)
all_node = [n.value for n in tree.body if isinstance(n, ast.Assign) 
            and any(t.id == "__all__" for t in n.targets)][0]
ops = [elt.s for elt in all_node.elts]

# Check sorted
assert ops == sorted(ops)
```

## Operator Name Extraction

The fixer uses 8 regex patterns to extract operator names from comments:

### Pattern 1: Backticks
```
You need to add `softmax` to __all__
```
→ Extracts: `softmax`

### Pattern 2: "add X to"
```
Please add cummin to the ops/__init__.py
```
→ Extracts: `cummin`

### Pattern 3: "X is missing"
```
layer_norm is missing from operators.yaml
```
→ Extracts: `layer_norm`

### Pattern 4: "register X"
```
You should register batch_norm in the config
```
→ Extracts: `batch_norm`

### Pattern 5: Quoted
```
"group_norm" should be exported
```
→ Extracts: `group_norm`

### Pattern 6: ATen Format
```
torch.ops.aten.native_batch_norm needs registration
```
→ Extracts: `native_batch_norm`

### Pattern 7: Multiple Operators
```
Add softmax, layer_norm, and batch_norm to __all__
```
→ Extracts: `softmax`, `layer_norm`, `batch_norm`

### Pattern 8: Underscored
```
The _softmax operator is not registered
```
→ Extracts: `_softmax`

## File Type Detection

The fixer automatically detects which registration file to fix:

### 1. ops/__init__.py

```python
# Detects __all__ list
__all__ = ["abs", "add", ...]

# Inserts in sorted position
```

### 2. __init__.py (registry)

```python
# Detects _FULL_CONFIG tuple
_FULL_CONFIG = (
    ("abs.default", abs),
    ("add.Tensor", add),
    ...
)

# Inserts as ("op.Tensor", op) in sorted position
```

### 3. operators.yaml (Not Yet Implemented)

```yaml
operators:
  - id: cummin
    for:
      - cummin.default
    stages:
      alpha: '5.4'
    labels:
      - aten
      - KernelGen
```

**Status:** Phase 2 feature (YAML synthesis is complex)

## Multiple Operators in One PR

**Comment:**
```
Add softmax, layer_norm to the registry
```

**Result:**
```python
# Both inserted in alphabetical order
_FULL_CONFIG = (
    ...
    ("layer_norm.default", layer_norm),
    ...
    ("softmax.default", softmax),
    ...
)
```

## Edge Cases

### Case 1: Already Registered

```python
case = {"body": "Add abs to __all__", ...}
# abs already in __all__

result = fixer.fix(case, content)
assert result.applied == False
assert "already present" in result.reason
```

### Case 2: Invalid Operator Name

```python
case = {"body": "Add 123invalid to __all__", ...}

result = fixer.fix(case, content)
assert result.applied == False
assert "no valid operator" in result.reason
```

### Case 3: Ambiguous Location

```python
# File is neither ops/__init__.py nor __init__.py
case = {"path": "src/flag_gems/utils.py", ...}

result = fixer.fix(case, content)
assert result.applied == False
assert "not recognized" in result.reason
```

## Validation

The fixer performs AST parsing to ensure:
1. Syntax remains valid after insertion
2. Alphabetical order is maintained
3. No duplicates are introduced

```python
def validate_fix(original, fixed):
    # Parse both
    ast.parse(original)  # Should not raise
    ast.parse(fixed)     # Should not raise
    
    # Extract __all__
    tree = ast.parse(fixed)
    all_node = find_all_node(tree)
    ops = extract_ops(all_node)
    
    # Check properties
    assert ops == sorted(ops)  # Alphabetical
    assert len(ops) == len(set(ops))  # No duplicates
```

## Integration Example

```python
#!/usr/bin/env python3
"""Auto-fix missing operator registrations in a PR."""

import sys
from pathlib import Path
from fixers import select

def fix_registration_issues(pr_number, review_comments):
    """Fix all registration issues for a PR."""
    fixes_applied = []
    
    for comment in review_comments:
        if "operator_registration" not in comment.get("l2", ""):
            continue
        
        case = {
            "subpattern": "operator_registration_discovery",
            "body": comment["body"],
            "path": comment["path"]
        }
        
        file_path = Path(case["path"])
        if not file_path.exists():
            continue
        
        content = file_path.read_text()
        fixer = select(case)
        result = fixer.fix(case, content)
        
        if result.applied:
            file_path.write_text(result.new_content)
            fixes_applied.append({
                "file": case["path"],
                "notes": result.notes
            })
    
    return fixes_applied

if __name__ == "__main__":
    pr = int(sys.argv[1])
    comments = load_review_comments(pr)
    fixes = fix_registration_issues(pr, comments)
    
    print(f"Applied {len(fixes)} registration fixes")
    for fix in fixes:
        print(f"  {fix['file']}: {fix['notes']}")
```

## Performance Metrics

From corpus replay (112 cases):
- **Applied:** 16 cases (14.3%)
- **Precision:** ~85% (some false positives on strategy questions)
- **Average confidence:** 0.85

Low recall is expected because many "registration" comments are actually:
- **Strategy questions**: "Should fused ops be registered separately?"
- **Design decisions**: "Is this a variant or new operator?"
- **Missing implementation**: Operator doesn't exist yet

## Related Fixers

- **ImportExportFixer**: Fixes `from . import foo` statements
- **AlphaOrderFixer**: Sorts existing lists (doesn't add items)

## Troubleshooting

### Issue: "No operator name extracted"

**Cause:** Comment body doesn't match any extraction patterns

**Solution:** Add the operator name with backticks:
```
You need to add `my_operator` to __all__
```

### Issue: "AST parse failed"

**Cause:** File has syntax errors before fixing

**Solution:** Fix syntax errors first, then apply fixer

### Issue: "Wrong file type"

**Cause:** Path doesn't match ops/__init__.py or __init__.py patterns

**Solution:** Ensure the comment references the correct file path
