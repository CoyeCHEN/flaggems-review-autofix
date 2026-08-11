# Scenario 3: Dead Code Removal

## Problem

Code contains unused imports, variables, constants, or debug blocks that should be removed.

## Real Example: Typical Issues

### Issue 1: Unused Import

**Review Comment:**
```
remove unused import 'unused_module'
```

**Before:**
```python
import logging
import torch
import triton
import unused_module           # ❌ Dead code
import numpy as np
from flag_gems.runtime import torch_device_fn

logger = logging.getLogger(__name__)
```

**After:**
```python
import logging
import torch
import triton
import numpy as np
from flag_gems.runtime import torch_device_fn

logger = logging.getLogger(__name__)
```

### Issue 2: Unused Variable

**Review Comment:**
```
remove unused variable 'unused_var'
```

**Before:**
```python
def softmax(input, dim=-1):
    logger.debug("GEMS SOFTMAX")
    unused_var = 100           # ❌ Dead code
    return torch.nn.functional.softmax(input, dim=dim)
```

**After:**
```python
def softmax(input, dim=-1):
    logger.debug("GEMS SOFTMAX")
    return torch.nn.functional.softmax(input, dim=dim)
```

### Issue 3: Debug Block

**Review Comment:**
```
remove debug code in if __main__ block
```

**Before:**
```python
def softmax(input, dim=-1):
    return torch.nn.functional.softmax(input, dim=dim)


if __name__ == "__main__":    # ❌ Debug code
    x = torch.randn(10, 10)
    print(softmax(x))
```

**After:**
```python
def softmax(input, dim=-1):
    return torch.nn.functional.softmax(input, dim=dim)
```

## Step-by-Step Fix

### 1. Parse the Review Comment

```python
case = {
    "subpattern": "dead_code_debug_artifact",
    "body": "remove unused import 'unused_module'",
    "path": "src/flag_gems/ops/softmax.py",
    "diff_hunk": """@@ -1,6 +1,5 @@
 import logging
 import torch
-import unused_module
 import numpy as np
"""
}
```

### 2. Apply DeadCodeFixer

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
assert result.confidence == 0.8
assert "removed 1 dead code line(s)" in result.notes[0]
```

### 4. Verify Content

```python
# Original line should be gone
assert "import unused_module" not in result.new_content

# Other imports preserved
assert "import torch" in result.new_content
assert "import numpy" in result.new_content
```

## How It Works

### Step 1: Detect Removal Intent

Keywords that trigger dead code detection:
- `remove`, `delete`, `drop`
- `unused`, `useless`, `unnecessary`
- `dead code`, `debug artifact`

```python
removal_intent = any(kw in comment.lower() for kw in [
    "remove", "delete", "unused", "useless", "dead"
])
```

### Step 2: Extract Target from Diff

The fixer looks for lines marked with `+` in the diff hunk (additions that should be removed):

```python
diff_hunk = """@@ -1,6 +1,5 @@
 import logging
 import torch
+import unused_module    # ← This line
 import numpy as np
"""

# Extracts: "import unused_module"
```

### Step 3: Match Safe Patterns

Only removes lines matching safe patterns:

1. **Import statements**: `import X` or `from X import Y`
2. **Simple assignments**: `VAR = value` (single line)
3. **Comments**: `# comment text`
4. **Empty lines**: Blank lines
5. **Debug prints**: `print(...)` (single line)

```python
SAFE_PATTERNS = [
    r"^\s*import\s+\w+",
    r"^\s*from\s+[\w.]+\s+import\s+",
    r"^\s*\w+\s*=\s*.+$",
    r"^\s*#.*$",
    r"^\s*$",
    r"^\s*print\(",
]
```

### Step 4: Remove Matching Lines

```python
lines = content.splitlines(keepends=True)
new_lines = [line for line in lines if not matches_target(line)]
new_content = "".join(new_lines)
```

## Supported Patterns

### Pattern 1: Simple Import

```python
import unused_module  # ✅ Can remove
```

### Pattern 2: From Import

```python
from unused_package import UnusedClass  # ✅ Can remove
```

### Pattern 3: Variable Assignment

```python
UNUSED_CONSTANT = 42  # ✅ Can remove
unused_var = 100      # ✅ Can remove
```

### Pattern 4: Debug Print

```python
print("Debug:", x)    # ✅ Can remove
```

### Pattern 5: Comment Line

```python
# TODO: remove this  # ✅ Can remove
```

### Pattern 6: Empty Line

```python

                       # ✅ Can remove
```

## Current Limitations

### ❌ Not Supported (Phase 1)

**Multi-line blocks**:
```python
if __name__ == "__main__":
    x = torch.randn(10, 10)    # ❌ Cannot remove block
    print(softmax(x))
```

**Reason:** Requires full AST analysis to detect block boundaries

**Workaround:** Manually remove or wait for Phase 2

**Complex expressions**:
```python
result = (
    long_function_call(arg1, arg2)  # ❌ Cannot remove multi-line
    .chain()
    .more()
)
```

**Reason:** Single-line pattern matching only

**Class/function definitions**:
```python
class UnusedClass:     # ❌ Cannot remove
    pass
```

**Reason:** Safety constraint (avoid accidental deletion)

## Edge Cases

### Case 1: No Diff Hunk

```python
case = {
    "body": "remove unused import",
    "diff_hunk": None  # ← No diff provided
}

result = fixer.fix(case, content)
assert result.applied == False
assert "no diff_hunk" in result.reason
```

### Case 2: Unsafe Pattern

```python
# Comment mentions removing a function definition
case = {
    "body": "remove unused function foo",
    "diff_hunk": "+def foo():\n+    pass"
}

result = fixer.fix(case, content)
assert result.applied == False
assert "unsafe pattern" in result.reason
```

### Case 3: Target Not Found

```python
case = {
    "body": "remove import xyz",
    "diff_hunk": "+import xyz"
}

# But "import xyz" doesn't exist in file
result = fixer.fix(case, content)
assert result.applied == False
assert "not found in content" in result.reason
```

## Batch Processing

```python
def remove_all_dead_code(pr_comments, file_path):
    """Remove all dead code in a file based on review comments."""
    
    content = Path(file_path).read_text()
    modified = False
    
    for comment in pr_comments:
        if comment.get("l2") != "dead_code_debug_artifact":
            continue
        
        case = {
            "subpattern": "dead_code_debug_artifact",
            "body": comment["body"],
            "path": file_path,
            "diff_hunk": comment.get("diff_hunk")
        }
        
        fixer = select(case)
        result = fixer.fix(case, content)
        
        if result.applied:
            content = result.new_content
            modified = True
            print(f"✅ {result.notes}")
    
    if modified:
        Path(file_path).write_text(content)
        return True
    return False
```

## Integration with Static Analysis

Combine with tools like `pylint` or `flake8`:

```bash
#!/bin/bash
# detect_unused.sh

# Find unused imports
pylint --disable=all --enable=unused-import src/ > unused.txt

# Convert to fixer format
python -c "
import sys
import re

for line in open('unused.txt'):
    match = re.search(r'Unused import (\w+)', line)
    if match:
        module = match.group(1)
        print(f'remove unused import {module}')
"
```

## Performance Metrics

From corpus replay (35 cases):
- **Applied:** 0 cases (0%)
- **Reason:** Most cases are `@@ -0,0 +1,xxx @@` (new files)
- **Unit tests:** 10/10 passed ✅

**Why 0% on corpus?**
- Dead code issues usually appear in file additions (`+++ new file`)
- Phase 1 only handles simple line removals in existing files
- Phase 2 will add full-file AST analysis

## Testing

```python
def test_remove_unused_import():
    """Test basic unused import removal."""
    content = """import torch
import unused_module
import numpy as np
"""
    
    case = {
        "body": "remove unused import 'unused_module'",
        "diff_hunk": "+import unused_module",
        "subpattern": "dead_code_debug_artifact"
    }
    
    fixer = DeadCodeFixer()
    result = fixer.fix(case, content)
    
    assert result.applied
    assert "import unused_module" not in result.new_content
    assert "import torch" in result.new_content
    assert "import numpy" in result.new_content
```

## Phase 2 Enhancements

Planned improvements:
1. **AST-based analysis**: Detect truly unused names
2. **Block removal**: Handle if __main__ blocks properly
3. **Full-file scanning**: Work on new files (`@@ -0,0 +1,xxx @@`)
4. **Auto-detection**: Find dead code without explicit comment

## Related Tools

- **autoflake**: Removes unused imports automatically
- **pylint**: Detects unused variables
- **vulture**: Finds dead code

These can be integrated as pre-processors to generate fix cases.

## Troubleshooting

### Issue: "Pattern not matched"

**Symptom:** Fixer declines even though target exists

**Cause:** Target line doesn't match safe patterns

**Solution:** Check if line is:
- Multi-line expression
- Function/class definition
- Complex statement

Use manual removal for complex cases.

### Issue: "Target not found"

**Symptom:** Diff shows line but fixer can't find it

**Cause:** Whitespace differences or file already modified

**Solution:** Ensure file content matches diff context

### Issue: "No diff_hunk"

**Symptom:** Comment has no diff information

**Cause:** GitHub API didn't provide diff_hunk field

**Solution:** Provide diff_hunk explicitly or use Git to generate it:
```bash
git diff HEAD~1 HEAD -- path/to/file.py
```
