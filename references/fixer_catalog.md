# Fixer Catalog

Complete reference for all fixers in the autofix pipeline.

---

## Mechanical Tier (High Confidence)

### GitHubSuggestionFixer

**Purpose:** Directly apply GitHub's ```suggestion``` blocks from review comments.

**Subpatterns:** `github_suggestion`

**How it works:**
1. Extracts suggestion blocks from comment body
2. Parses diff-like format
3. Applies line replacements

**Example:**
```markdown
```suggestion
@pytest.mark.fmax
```
```

**Confidence:** 0.95

**Limitations:**
- Only works with properly formatted suggestion blocks
- Cannot handle multi-file suggestions
- Requires exact line matching

**Corpus coverage:** 153 cases (19.3%)

---

### MarkAlignmentFixer

**Purpose:** Align pytest mark names with actual kernel/operator names.

**Subpatterns:** `mark_alignment`

**Extraction patterns:**
1. Backticks: `` `kernel_name` ``
2. Structured: `kernel name is XXX`
3. Decorator: `@pytest.mark.XXX`
4. Suggestion: `use XXX` / `should be XXX`

**Example:**
```python
# Before
@pytest.mark.fmax_out
def test_fmax_accuracy():
    ...

# After
@pytest.mark.fmax
def test_fmax_accuracy():
    ...
```

**Confidence:** 0.9

**Stopwords:** not, use, mark, torch, aligned (filtered out)

**Corpus coverage:** 30 cases, 4 applied (13.3%)

**Key improvements (2026-08-11):**
- Line anchors `^...$` to avoid negation sentences
- Multi-line body parsing with `re.MULTILINE`
- Robust ATen path parsing

---

### OperatorRegistrationFixer

**Purpose:** Synchronize operator registration across three locations:
- `conf/operators.yaml`
- `src/flag_gems/ops/__init__.py` (`__all__`)
- `src/flag_gems/__init__.py` (`_FULL_CONFIG`)

**Subpatterns:** `operator_registration_discovery`

**Extraction patterns:**
1. Backticks: `` `op_name` ``
2. "add X to": `add cummin to __all__`
3. "X is missing": `softmax is missing from yaml`
4. "register X": `register batch_norm`
5. Quoted: `"layer_norm" should be exported`
6. ATen format: `torch.ops.aten.native_batch_norm`
7. Multiple: `add softmax, layer_norm, batch_norm`
8. Underscored: `_softmax operator`

**File type detection:**
- `ops/__init__.py`: Adds to `__all__` list
- `__init__.py`: Adds to `_FULL_CONFIG` tuple as `("op.Tensor", op)`
- `operators.yaml`: **Not yet implemented** (Phase 2)

**Example:**
```python
# Before
__all__ = [
    "abs",
    "add",
    "div",
]

# After (automatically sorted)
__all__ = [
    "abs",
    "add",
    "cummin",  # ← Added
    "div",
]
```

**Confidence:** 0.85

**Limitations:**
- YAML synthesis not implemented (complex)
- Assumes `("op.Tensor", op)` format for `_FULL_CONFIG`
- Cannot handle strategy questions ("should it be registered?")

**Corpus coverage:** 112 cases, 16 applied (14.3%)

---

### DeadCodeFixer

**Purpose:** Remove unused imports, variables, and debug artifacts.

**Subpatterns:** `dead_code_debug_artifact`

**Removal intent keywords:**
- remove, delete, drop
- unused, useless, unnecessary
- dead code, debug artifact

**Safe patterns:**
1. Import: `import X` / `from X import Y`
2. Variable: `VAR = value` (single line)
3. Comment: `# comment`
4. Empty line: blank lines
5. Debug print: `print(...)`

**Example:**
```python
# Before
import torch
import unused_module  # ← Removed
import numpy as np

# After
import torch
import numpy as np
```

**Confidence:** 0.8

**Limitations:**
- Only handles simple single-line removals
- Cannot remove multi-line blocks (if __main__, functions, classes)
- Requires diff_hunk from review comment
- Does not work on new files (`@@ -0,0 +1,xxx @@`)

**Corpus coverage:** 35 cases, 0 applied (0% - mostly new files)

**Phase 2 enhancements:**
- AST-based analysis for true unused detection
- Multi-line block removal
- Full-file scanning for new files

---

### LoggerPrefixFixer

**Purpose:** Standardize logger message prefixes.

**Subpatterns:** `naming_style_format`

**Rules:**
- Main directory: `GEMS <OP>` (uppercase)
- Vendor backends: `GEMS_VENDOR <OP>` (e.g., `GEMS_KUNLUNXIN`)

**Example:**
```python
# Before
logger.debug("gems softmax")  # ❌ Lowercase

# After
logger.debug("GEMS SOFTMAX")  # ✅ Uppercase
```

**Confidence:** 0.9

**Corpus coverage:** 22 cases

---

### TestNamingFixer

**Purpose:** Fix test function naming conventions.

**Subpatterns:** `case_design_parameterization`

**Convention:** `test_<op>_<aspect>()`

**Example:**
```python
# Before
def test_accuracy():  # ❌ Missing operator name
    ...

# After
def test_softmax_accuracy():  # ✅ Includes operator
    ...
```

**Confidence:** 0.85

**Corpus coverage:** 27 cases

---

### AlphaOrderFixer

**Purpose:** Sort `__all__` lists and similar arrays alphabetically.

**Subpatterns:** `metadata_dependency_lock`

**Example:**
```python
# Before
__all__ = ["div", "add", "mul"]  # ❌ Not sorted

# After
__all__ = ["add", "div", "mul"]  # ✅ Sorted
```

**Confidence:** 0.95

**Note:** Only sorts existing items, doesn't add new ones (use OperatorRegistrationFixer for that).

**Corpus coverage:** 3 cases

---

### LicenseHeaderFixer

**Purpose:** Prepend the Apache license header to a file that has none.

**Subpatterns:** `license_header`; also claims `metadata_dependency_lock` when the
body looks header-shaped.

**How it works:**
1. Declines immediately if the file already has a `# Copyright` line — a wrong
   year or wrong entity is a judgement call, not a missing header.
2. Reads sibling `.py` files in the same directory and copies the first
   copyright-through-license block it finds.
3. Inserts after `# Generated by KernelGen` if that marker is on line 1, otherwise
   at the top.

**Why it copies instead of templating:** the repository has two live spellings —
`# Copyright 2026 FlagOS Contributors` (364 files) and
`# Copyright 2026, The FlagOS Contributors.` (128 files). Picking one would be the
fixer inventing a convention that the surrounding directory may not follow. If no
sibling has a header, it declines with
`local convention cannot be established`.

**Confidence:** 0.9

**Origin:** PR #4913. Both comments there read "add Copyright" and routed to
`unrouted:unlabelled` before this fixer existed. It is the only OPEN,
inline-anchored case in the 41-case automatable quadrant, so it is the one PR the
GPU gates can actually be exercised against.

**Corpus coverage:** added after the 792-case corpus sweep; not in those counts.

---

## Contextual Tier (Medium Confidence)

### DeviceApiFixer

**Purpose:** Replace hardcoded `torch.cuda` with backend-agnostic APIs.

**Subpatterns:** `dispatch_backend_chip`

**Replacements:**
- `torch.cuda.is_available()` → `flag_gems.device == "cuda"`
- `x.is_cuda` → `x.device.type == flag_gems.device`
- `torch.cuda.synchronize()` → `flag_gems.synchronize()`

**Example:**
```python
# Before
if torch.cuda.is_available():  # ❌ Hardcoded CUDA
    ...

# After
if flag_gems.device == "cuda":  # ✅ Backend-agnostic
    ...
```

**Confidence:** 0.75

**Limitations:**
- Cannot determine if replacement is semantically correct
- Requires manual verification for complex logic

**Corpus coverage:** 4 cases

---

### ImportExportFixer

**Purpose:** Fix missing imports and exports.

**Subpatterns:** `build_import_dependency`

**Handles:**
1. Missing `from . import foo`
2. Missing `from .foo import bar`
3. Incorrect import paths

**Example:**
```python
# Before
from . import abs, add  # ❌ Missing cummin

# After
from . import abs, add, cummin  # ✅ Added
```

**Confidence:** 0.8

**Corpus coverage:** 23 cases

---

## Judgement Tier (Low Confidence)

### JudgementProposalFixer

**Purpose:** Placeholder for cases requiring human judgement.

**Subpatterns:** All unhandled patterns

**Behavior:** Always declines with reason "requires manual review"

**Confidence:** 0.0

**Use case:** Routes complex cases to human reviewers

---

## Fixer Selection Logic

`fixers/base.py`:

```python
def registry() -> tuple[Fixer, ...]:
    """Fixers ordered by tier, so the most trustworthy handler wins a case."""
    return tuple(sorted(_REGISTRY, key=lambda f: TIER_ORDER.index(f.tier)))


def select(case: dict[str, Any]) -> Fixer | None:
    for fixer in registry():
        if fixer.handles(case):
            return fixer
    return None
```

Each fixer decides for itself in `handles()`; the default implementation in
`BaseFixer` matches on `subpatterns`, and individual fixers widen that with body
checks (`LicenseHeaderFixer` also fires on `metadata_dependency_lock` plus a
header-shaped body). Tier ordering means a mechanical fixer beats a contextual one
for the same case, and `JudgementProposalFixer` is last because it claims
everything.

`select` returning `None` is meaningful: triage reports the case as `unrouted` and
hands it back rather than guessing. Note that selection happens **after** the
quadrant check in `scripts/triage.py`, so a fixer claiming a case is never
sufficient to write it to disk.

---

## Performance Metrics Summary

| Fixer | Tier | Corpus Cases | Applied | Precision | Notes |
|---|---|---|---|---|---|
| GitHubSuggestionFixer | Mechanical | 153 | N/A | ~98% | Direct application |
| MarkAlignmentFixer | Mechanical | 30 | 4 (13.3%) | 100% | L2 too broad |
| OperatorRegistrationFixer | Mechanical | 112 | 16 (14.3%) | ~85% | Many strategy questions |
| DeadCodeFixer | Mechanical | 35 | 0 (0%) | N/A | Mostly new files |
| LoggerPrefixFixer | Mechanical | 22 | N/A | ~95% | - |
| TestNamingFixer | Mechanical | 27 | N/A | ~90% | - |
| AlphaOrderFixer | Mechanical | 3 | N/A | ~95% | - |
| DeviceApiFixer | Contextual | 4 | N/A | ~75% | Needs verification |
| ImportExportFixer | Contextual | 23 | N/A | ~80% | - |
| **Total** | - | **409** | **20** | **~95%** | Precision over recall |

---

## Implementation Checklist

When adding a new fixer:

- [ ] Inherit from `BaseFixer`
- [ ] Use `@register` decorator
- [ ] Define `name`, `tier`, `subpatterns`
- [ ] Implement `fix(case, content) -> FixResult`
- [ ] Use `self._result()` for success
- [ ] Use `FixResult.declined()` for failures
- [ ] Add unit tests (min 5 test cases)
- [ ] Document in this catalog
- [ ] Add example to scenarios/
- [ ] Run corpus replay to verify

---

## Future Enhancements

### Phase 2 Fixers (Week 2)

1. **ParametrizationFixer** (60 cases, 7.6%)
   - Convert duplicate tests to parameterized tests
   - Uses `@pytest.mark.parametrize`

2. **TestCoverageFixer** (48 cases, 6.1%)
   - Add missing test cases (dtype, shape, edge cases)
   - Requires template generation

3. **YAML Synthesis** (OperatorRegistrationFixer completion)
   - Generate full YAML entries with proper format
   - 17 additional cases coverage

4. **Full-File Dead Code** (DeadCodeFixer enhancement)
   - AST-based unused detection
   - Handle new files (`@@ -0,0 +1,xxx @@`)
   - 35 cases unlocked

### Phase 3 Fixers (Week 3+)

5. **BenchmarkFixer** (performance evidence)
6. **ToleranceFixer** (numerical precision)
7. **DocumentationFixer** (docstrings, comments)
8. **EdgeCaseFixer** (boundary conditions)

---

## Related Documentation

- Quick Start: `examples/quickstart.md`
- Scenarios: `examples/scenarios/`
- API Usage: `examples/api_usage.py`
- Troubleshooting: `references/troubleshooting.md`
