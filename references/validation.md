# Validation Framework

Testing and validation strategies for the autofix pipeline.

---

## Validation Layers

The autofix pipeline uses multiple validation layers to ensure safety and correctness:

```
1. Syntax Validation   ← Python AST parse
2. Semantic Validation ← Operator name existence
3. Test Validation     ← Run tests after fix
4. Human Review        ← Final approval before commit
```

---

## Layer 1: Syntax Validation

### Python AST Parsing

Every fix must produce syntactically valid Python:

```python
import ast

def validate_syntax(content: str) -> tuple[bool, str]:
    """Validate Python syntax."""
    try:
        ast.parse(content)
        return True, "OK"
    except SyntaxError as e:
        return False, f"Line {e.lineno}: {e.msg}"

# Example usage
result = fixer.fix(case, original)
if result.applied:
    is_valid, error = validate_syntax(result.new_content)
    if not is_valid:
        print(f"❌ Syntax error: {error}")
        # Rollback or report
```

### YAML Validation

For `operators.yaml` modifications:

```python
import yaml

def validate_yaml(content: str) -> tuple[bool, str]:
    """Validate YAML syntax."""
    try:
        yaml.safe_load(content)
        return True, "OK"
    except yaml.YAMLError as e:
        return False, str(e)
```

---

## Layer 2: Semantic Validation

### Registration Consistency

Verify three-way registration consistency:

```python
def validate_registration(repo_dir: Path, op_name: str) -> dict:
    """Check operator registration across all files."""
    
    issues = []
    
    # Check operators.yaml
    yaml_path = repo_dir / "conf/operators.yaml"
    if not has_yaml_entry(yaml_path, op_name):
        issues.append("Missing from operators.yaml")
    
    # Check ops/__init__.py
    ops_init = repo_dir / "src/flag_gems/ops/__init__.py"
    if not has_all_export(ops_init, op_name):
        issues.append("Missing from ops/__init__.py __all__")
    
    # Check __init__.py
    registry_init = repo_dir / "src/flag_gems/__init__.py"
    if not has_full_config_entry(registry_init, op_name):
        issues.append("Missing from __init__.py _FULL_CONFIG")
    
    return {
        "operator": op_name,
        "consistent": len(issues) == 0,
        "issues": issues
    }

# Example
result = validate_registration(Path("."), "cummin")
if not result["consistent"]:
    print(f"⚠️ Registration issues: {result['issues']}")
```

### Alphabetical Order

```python
def validate_alphabetical_order(content: str, node_name: str) -> bool:
    """Check if __all__ or similar list is sorted."""
    tree = ast.parse(content)
    
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id == node_name:
                    if isinstance(node.value, ast.List):
                        items = [elt.s for elt in node.value.elts]
                        return items == sorted(items)
    
    return True

# Example
is_sorted = validate_alphabetical_order(content, "__all__")
if not is_sorted:
    print("❌ __all__ not in alphabetical order")
```

### No Duplicates

```python
def validate_no_duplicates(content: str, node_name: str) -> tuple[bool, list]:
    """Check for duplicate entries in __all__."""
    tree = ast.parse(content)
    
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id == node_name:
                    if isinstance(node.value, ast.List):
                        items = [elt.s for elt in node.value.elts]
                        duplicates = [x for x in items if items.count(x) > 1]
                        return len(duplicates) == 0, list(set(duplicates))
    
    return True, []

# Example
is_unique, dupes = validate_no_duplicates(content, "__all__")
if not is_unique:
    print(f"❌ Duplicate entries: {dupes}")
```

---

## Layer 3: Test Validation

### Run Affected Tests

After applying a fix, run relevant tests:

```python
import subprocess

def run_tests(test_file: Path, markers: list[str] = None) -> dict:
    """Run pytest on specific file/markers."""
    
    cmd = ["pytest", str(test_file), "-v"]
    
    if markers:
        cmd.extend(["-m", " or ".join(markers)])
    
    result = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        timeout=300
    )
    
    return {
        "passed": result.returncode == 0,
        "stdout": result.stdout,
        "stderr": result.stderr,
        "returncode": result.returncode
    }

# Example
test_result = run_tests(
    Path("tests/test_cummin.py"),
    markers=["cummin"]
)

if not test_result["passed"]:
    print("❌ Tests failed after fix")
    print(test_result["stderr"])
```

### Differential Testing

Compare test results before and after fix:

```python
def differential_test(file_path: Path, original: str, fixed: str) -> dict:
    """Run tests on both versions and compare."""
    
    # Save original
    backup = file_path.with_suffix(".bak")
    file_path.rename(backup)
    
    try:
        # Test original
        backup.rename(file_path)
        original_result = run_tests(file_path)
        
        # Test fixed
        file_path.write_text(fixed)
        fixed_result = run_tests(file_path)
        
        # Restore original
        file_path.write_text(original)
        
        return {
            "regression": (
                original_result["passed"] and 
                not fixed_result["passed"]
            ),
            "improvement": (
                not original_result["passed"] and
                fixed_result["passed"]
            ),
            "neutral": (
                original_result["passed"] == fixed_result["passed"]
            )
        }
    
    finally:
        if backup.exists():
            backup.unlink()
```

---

## Layer 4: Human Review

### Generate Review Checklist

```python
def generate_review_checklist(fix_result: FixResult, case: dict) -> str:
    """Generate human review checklist."""
    
    checklist = f"""
# Review Checklist for {case.get('case_id', 'unknown')}

## Fix Information
- Fixer: {fix_result.fixer} ({fix_result.tier})
- Confidence: {fix_result.confidence}
- Notes: {', '.join(fix_result.notes)}

## Validation Checks
- [ ] Syntax is valid
- [ ] Semantic meaning preserved
- [ ] Tests pass
- [ ] No unintended side effects

## Code Review
- [ ] Fix addresses the review comment
- [ ] No duplicate or conflicting changes
- [ ] Alphabetical order maintained (if applicable)
- [ ] No hardcoded values introduced

## Diff Review
```diff
{generate_diff(original, fix_result.new_content)}
```

## Approval
- [ ] Approve and commit
- [ ] Request changes
- [ ] Decline (manual fix needed)
"""
    return checklist
```

### Interactive Review

```python
def interactive_review(fixes: list[dict]) -> list[dict]:
    """Interactive review of multiple fixes."""
    
    approved = []
    
    for i, fix in enumerate(fixes, 1):
        print(f"\n{'='*70}")
        print(f"Fix {i}/{len(fixes)}: {fix['file']}")
        print(f"Fixer: {fix['fixer']} (confidence: {fix['confidence']})")
        print(f"Notes: {', '.join(fix['notes'])}")
        print(f"\nDiff:")
        print(fix['diff'])
        print(f"{'='*70}")
        
        while True:
            choice = input("Action [a]pprove / [s]kip / [q]uit: ").lower()
            
            if choice == 'a':
                approved.append(fix)
                break
            elif choice == 's':
                print("Skipped")
                break
            elif choice == 'q':
                print(f"Quit. Approved {len(approved)}/{i-1} fixes.")
                return approved
    
    print(f"\nApproved {len(approved)}/{len(fixes)} fixes")
    return approved
```

---

## Validation Pipeline

### Complete Validation Function

```python
def validate_fix(
    original: str,
    result: FixResult,
    case: dict,
    test_file: Path = None
) -> dict:
    """Run all validation layers."""
    
    validation = {
        "syntax": False,
        "semantic": False,
        "tests": False,
        "issues": []
    }
    
    # Layer 1: Syntax
    is_valid, error = validate_syntax(result.new_content)
    validation["syntax"] = is_valid
    if not is_valid:
        validation["issues"].append(f"Syntax: {error}")
        return validation  # Fatal, stop here
    
    # Layer 2: Semantic
    # Check alphabetical order
    if "__all__" in result.new_content:
        if not validate_alphabetical_order(result.new_content, "__all__"):
            validation["issues"].append("Semantic: __all__ not sorted")
        else:
            validation["semantic"] = True
    
    # Check duplicates
    is_unique, dupes = validate_no_duplicates(result.new_content, "__all__")
    if not is_unique:
        validation["issues"].append(f"Semantic: Duplicates {dupes}")
    
    # Layer 3: Tests (optional)
    if test_file and test_file.exists():
        test_result = run_tests(test_file)
        validation["tests"] = test_result["passed"]
        if not test_result["passed"]:
            validation["issues"].append("Tests: Some tests failed")
    
    return validation

# Example usage
result = fixer.fix(case, original)

if result.applied:
    validation = validate_fix(
        original,
        result,
        case,
        test_file=Path("tests/test_cummin.py")
    )
    
    if validation["syntax"] and validation["semantic"]:
        print("✅ Validation passed")
        if validation["tests"]:
            print("✅ Tests passed")
        else:
            print("⚠️  Tests not run or failed")
    else:
        print(f"❌ Validation failed: {validation['issues']}")
```

---

## Regression Testing

### Corpus Replay

Validate against historical cases:

```python
def corpus_replay(corpus_path: Path, fixer_name: str = None) -> dict:
    """Replay corpus to detect regressions."""
    
    import json
    
    cases = []
    with open(corpus_path) as f:
        for line in f:
            cases.append(json.loads(line))
    
    if fixer_name:
        # Filter by fixer
        cases = [c for c in cases if c.get("fixer") == fixer_name]
    
    results = {
        "total": len(cases),
        "applied": 0,
        "declined": 0,
        "errors": 0,
        "regressions": []
    }
    
    for case in cases:
        try:
            file_path = Path(case["path"])
            if not file_path.exists():
                continue
            
            content = file_path.read_text()
            fixer = select(case)
            result = fixer.fix(case, content)
            
            if result.applied:
                results["applied"] += 1
                
                # Check if previously passed
                if case.get("expected_applied") == False:
                    results["regressions"].append({
                        "case_id": case.get("case_id"),
                        "reason": "Now applied, was declined before"
                    })
            else:
                results["declined"] += 1
                
                # Check if previously applied
                if case.get("expected_applied") == True:
                    results["regressions"].append({
                        "case_id": case.get("case_id"),
                        "reason": "Now declined, was applied before"
                    })
        
        except Exception as e:
            results["errors"] += 1
            print(f"Error on {case.get('case_id')}: {e}")
    
    return results

# Example
results = corpus_replay(Path("corpus/replay-cases.jsonl"))
print(f"Applied: {results['applied']}/{results['total']}")
print(f"Regressions: {len(results['regressions'])}")
```

---

## Continuous Validation

### Pre-commit Hook

```bash
#!/bin/bash
# .git/hooks/pre-commit

# Run validation before commit
python -c "
from validation import validate_staged_fixes
import sys

issues = validate_staged_fixes()
if issues:
    print('❌ Validation failed:')
    for issue in issues:
        print(f'  - {issue}')
    sys.exit(1)

print('✅ Validation passed')
"
```

### CI Integration

```yaml
# .github/workflows/validate.yml
name: Validate Autofixes

on: [push, pull_request]

jobs:
  validate:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v2
      
      - name: Setup Python
        uses: actions/setup-python@v2
        with:
          python-version: '3.9'
      
      - name: Validate syntax
        run: python -m validation.syntax_check src/
      
      - name: Validate registration
        run: python -m validation.registration_check
      
      - name: Run tests
        run: pytest tests/ -v
```

---

## Metrics and Reporting

### Validation Report

```python
def generate_validation_report(validation_results: list) -> str:
    """Generate validation report."""
    
    total = len(validation_results)
    passed = sum(1 for r in validation_results if r["syntax"] and r["semantic"])
    
    report = f"""
# Validation Report

## Summary
- Total fixes: {total}
- Passed validation: {passed} ({passed/total*100:.1f}%)
- Failed validation: {total - passed}

## Issues by Category
"""
    
    # Count issues by category
    issues_by_cat = {}
    for result in validation_results:
        for issue in result.get("issues", []):
            cat = issue.split(":")[0]
            issues_by_cat[cat] = issues_by_cat.get(cat, 0) + 1
    
    for cat, count in sorted(issues_by_cat.items(), key=lambda x: -x[1]):
        report += f"- {cat}: {count}\n"
    
    return report
```

---

## Best Practices

1. **Validate early**: Check syntax before semantic validation
2. **Use multiple layers**: Don't rely on single validation method
3. **Test incrementally**: Run tests after each fix, not batch
4. **Keep rollback**: Always maintain ability to undo changes
5. **Log everything**: Track all validation results for analysis
6. **Automate regression**: Run corpus replay on every change

---

## Related Documentation

- Fixer Catalog: `references/fixer_catalog.md`
- Troubleshooting: `references/troubleshooting.md`
- API Usage: `examples/api_usage.py`
