# Quick Start Guide

## Installation

The skill is designed to work within the FlagGems development environment:

```bash
# Working directory
cd /share-evpfs/kychen/kernelgen_workspace/flaggems-review-autofix

# Python environment (already configured)
export PYTHON=/share-evpfs/tj/micromamba/envs/vllm_tree/bin/python
```

## Basic Usage

### 1. Fix a Single Review Comment

```python
from fixers import select

# Parse a review comment
case = {
    "subpattern": "mark_alignment",
    "body": "The mark should be `fmax` not `fmax_out`",
    "path": "tests/test_fmax.py"
}

# Read the file
with open(case["path"]) as f:
    content = f.read()

# Select appropriate fixer
fixer = select(case)
print(f"Using fixer: {fixer.name} ({fixer.tier})")

# Apply fix
result = fixer.fix(case, content)

# Check result
if result.applied:
    print(f"✅ Fixed with confidence {result.confidence}")
    print(f"Notes: {result.notes}")
    
    # Write back (in production, use dry-run first)
    with open(case["path"], "w") as f:
        f.write(result.new_content)
else:
    print(f"❌ Not applied: {result.reason}")
```

### 2. List Available Fixers

```python
from fixers import registry

print("Available Fixers:\n")
for fixer in registry():
    print(f"  {fixer.name:30s} {fixer.tier:12s} {fixer.subpatterns}")
```

Output:
```
Available Fixers:

  github_suggestion              mechanical   ('github_suggestion',)
  mark_alignment                 mechanical   ('mark_alignment',)
  operator_registration          mechanical   ('operator_registration_discovery',)
  dead_code                      mechanical   ('dead_code_debug_artifact',)
  logger_prefix                  mechanical   ('naming_style_format',)
  test_naming                    mechanical   ('case_design_parameterization',)
  alpha_order                    mechanical   ('metadata_dependency_lock',)
  device_api                     contextual   ('dispatch_backend_chip',)
  import_export                  contextual   ('build_import_dependency',)
```

### 3. Dry-Run Mode (Recommended)

Always preview changes before applying:

```python
from fixers import select

case = {...}
with open(case["path"]) as f:
    original = f.read()

fixer = select(case)
result = fixer.fix(case, original)

if result.applied:
    # Show diff
    import difflib
    diff = difflib.unified_diff(
        original.splitlines(keepends=True),
        result.new_content.splitlines(keepends=True),
        fromfile=case["path"],
        tofile=case["path"]
    )
    print("".join(diff))
    
    # Ask for confirmation
    confirm = input("Apply this fix? [y/N] ")
    if confirm.lower() == "y":
        with open(case["path"], "w") as f:
            f.write(result.new_content)
```

### 4. Batch Process Multiple Comments

```python
from fixers import select
import json

# Load review comments from corpus
with open("corpus/replay-cases.jsonl") as f:
    cases = [json.loads(line) for line in f]

# Filter by PR
pr_cases = [c for c in cases if c["pr"] == 2383]

# Process each
results = []
for case in pr_cases:
    with open(case["path"]) as f:
        content = f.read()
    
    fixer = select(case)
    result = fixer.fix(case, content)
    
    results.append({
        "case_id": case.get("case_id", "unknown"),
        "fixer": result.fixer,
        "applied": result.applied,
        "confidence": result.confidence,
        "notes": result.notes
    })

# Summary
applied = sum(1 for r in results if r["applied"])
print(f"Applied {applied}/{len(results)} fixes")
```

## Next Steps

- **Scenarios**: See `examples/scenarios/` for specific use cases
- **API Reference**: See `references/fixer_catalog.md` for detailed documentation
- **Troubleshooting**: See `references/troubleshooting.md` for common issues
