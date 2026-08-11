"""Gate primitives borrowed from flaggems-pr-submit, re-exported under stable names.

Why this indirection exists
---------------------------
Global CLAUDE.md §10A.2.1 defines the CI-parity gate semantics: four pytest
rounds (target GPU / full-file GPU / target quick-CPU / full-file quick-CPU),
plus a benchmark round, plus baseline parity against a locked base SHA, plus the
``FG_OUR_SRC``/``FG_EXPECTED_FLAG_GEMS`` repo-binding guard from §10A.2.1 #8.

``existing_impl_pipeline.py`` already implements all of that, correctly, and it
is the authoritative implementation. Re-implementing it here would give the
project two versions of a safety-critical rule that would silently drift apart
-- the exact failure mode that produced the #5373 CI failure.

So this module imports those functions and nothing else. It deliberately does
*not* import ``validate_manifest``/``run_pipeline``: those enforce a six-file
diff (existing_impl_pipeline.py:341-350) and require every manifest entry to map
to a live ATen overload (:407). A review fix usually edits one file and
registers no operator, so it fails those two gates by construction. We reuse the
gate primitives, not the pipeline shape.

The functions we need are underscore-prefixed in the source, i.e. private. That
is a real coupling risk, so ``assert_contract()`` pins their signatures and is
called at import time: if upstream renames or re-orders a parameter, this module
fails loudly at import instead of silently skipping a gate.
"""

from __future__ import annotations

import inspect
import sys
from pathlib import Path

PR_SUBMIT_SCRIPTS = Path(
    "/share-evpfs/kychen/.claude/skills/flaggems-pr-submit/scripts"
)

if str(PR_SUBMIT_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(PR_SUBMIT_SCRIPTS))

from existing_impl_pipeline import (  # noqa: E402
    PipelineError,
    PreviewResult,
    TestSummary,
    _assert_baseline_parity,
    _junit_cases_and_skips,
    _junit_problems,
    _parse_junit,
    _run_current_master_preview_gate,
    _run_full_gpu_gate,
    _run_pytest_gate,
)

# Public aliases. Call these, never the underscore originals, so there is exactly
# one place to fix if upstream changes.
run_pytest_gate = _run_pytest_gate
run_full_gpu_gate = _run_full_gpu_gate
run_current_master_preview_gate = _run_current_master_preview_gate
assert_baseline_parity = _assert_baseline_parity
parse_junit = _parse_junit
junit_problems = _junit_problems
junit_cases_and_skips = _junit_cases_and_skips

__all__ = [
    "PipelineError",
    "PreviewResult",
    "TestSummary",
    "assert_baseline_parity",
    "assert_contract",
    "junit_cases_and_skips",
    "junit_problems",
    "parse_junit",
    "run_current_master_preview_gate",
    "run_full_gpu_gate",
    "run_pytest_gate",
]

# Parameters we actually pass. A subset check, not equality: upstream adding an
# optional parameter is fine, removing one we rely on is not.
_REQUIRED_PARAMS: dict[str, set[str]] = {
    "run_pytest_gate": {
        "repo",
        "nodeids",
        "junit",
        "log",
        "python",
        "runner",
        "gpu",
        "benchmark",
        "gate_name",
        "extra_args",
        "require_zero_skips",
        "allow_test_failures",
    },
    "run_full_gpu_gate": {
        "repo",
        "test_file",
        "base_sha",
        "artifact_dir",
        "python",
        "runner",
        "gpu",
    },
    "run_current_master_preview_gate": {
        "repo",
        "test_file",
        "changed_files",
        "base_sha",
        "master_ref",
        "artifact_dir",
        "python",
        "runner",
        "gpu",
    },
}

_REQUIRED_FIELDS: dict[str, set[str]] = {
    "TestSummary": {"tests", "failures", "errors", "skipped"},
    "PreviewResult": {"attribution", "conflict_files"},
}


def assert_contract() -> None:
    """Fail at import time if the borrowed gate API drifted.

    A gate that quietly stops running is worse than a gate that never existed,
    because the artifacts still look green. This turns drift into an ImportError.
    """
    for name, required in _REQUIRED_PARAMS.items():
        func = globals()[name]
        actual = set(inspect.signature(func).parameters)
        missing = required - actual
        if missing:
            raise ImportError(
                f"existing_impl_pipeline.{func.__name__} lost parameters "
                f"{sorted(missing)}; the review-autofix gates rely on them. "
                "Reconcile scripts/gates.py before trusting any gate result."
            )

    for name, required in _REQUIRED_FIELDS.items():
        cls = globals()[name]
        actual = set(getattr(cls, "__dataclass_fields__", {}))
        missing = required - actual
        if missing:
            raise ImportError(
                f"existing_impl_pipeline.{name} lost fields {sorted(missing)}; "
                "reconcile scripts/gates.py."
            )


assert_contract()
