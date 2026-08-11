# Verification reference

What each gate actually checks, how to read its artifact, and what a failure
means. Everything here is implemented in `scripts/cheap_gates.py`,
`scripts/gpu_gates.py`, and `scripts/gates.py` — if this document and the code
disagree, the code is right and this document is a bug.

---

## Order of operations

```
triage  ──▶ quadrant check ──▶ fixer ──▶ patch on disk
                                            │
              static gates (seconds) ◀───────┘
                    │ all must pass
                    ▼
              R0 repo-binding probe
                    │
              R1 ─ R2 ─ R3 ─ R4 ─ R5 ─ R6     (strictly serial)
                    │
              manifest + report + reply draft
                    │
              submit (dry-run) ──▶ submit --execute ──▶ remote read-back
```

Static gates run first because they cost seconds and catch the failures that
would otherwise be discovered twenty minutes into a GPU round.

The GPU rounds are serial on purpose. Two pytest processes on one card produce
timing noise that makes R5's numbers meaningless, and a concurrent run can mask a
real OOM as a flake.

---

## Static gates

### `scope/exact`
`git diff --name-only <base>` must equal the set of files the fix claims. Both a
missing file (the fixer said it patched something it did not) and an extra file (a
stray edit) fail.

### `scope/infra`
Blocks `.github/workflows/**`, `pyproject.toml`, `setup.py`, `setup.sh`,
`.pre-commit-config.yaml`, and similar global files. An operator PR that touches
CI configuration is rejected by reviewers on sight; a review-fix PR has even less
reason to.

### `scope/attribution`
Every changed line range must fall inside a range claimed by some applied fix.
Ranges come from `difflib` over the before/after content of each patched file, so
a fix cannot claim more than it changed.

This is the gate that catches the ride-along: a genuine fix plus an unrelated
"while I'm here" edit in the same file. Without it the unrelated edit inherits the
fix's justification and the green gates that come with it.

A pure deletion has zero post-image lines. `_changed_ranges` still emits a range
covering the deletion point, otherwise deleting dead code would be unattributable
by construction.

### `scope/test_deletion`
Compares the `test_*` function names present at base against those present now. A
name that disappears fails — **except** when a new name is a prefix-relative of the
old one. `test_accuracy_divide` → `test_accuracy_divide_` is exactly the
inplace-suffix rename reviewers ask for (PR #3417), and blocking it would make the
gate an obstacle to the fix it is supposed to protect.

Genuine removals still fail. If a reviewer explicitly asks for a test to be
deleted, pass it through `allow_test_deletions=(...)` so the exception is recorded
in the manifest rather than hidden in a code change.

### `syntax`
`compile()` for `.py`, `yaml.safe_load` for `.yaml`. Catches the class of failure
where a patch anchored to the wrong line produces a file that no longer parses —
which is what a misplaced verbatim `suggestion` block does.

### `yaml/order`
`operators.yaml` ids must be alphabetical. Non-blocking pass when the file was not
touched. This is among the most common mechanical review comments in the corpus,
so it is cheaper to gate than to be told.

### `pre-commit`
`pre-commit run --files <changed files>`. Many hooks reformat in place and exit
non-zero on the first pass, so a failure triggers exactly one re-run; clean on the
second pass counts as a pass, with the reformatting recorded. Still failing on the
second pass is a real failure.

### `message/attribution`
Rejects `Co-authored-by`, `Generated with`, and similar markers in the commit
message. Not a style preference: it fails the CLA CI check, so the PR cannot merge.

---

## R0: repo binding

Before any test result is allowed to mean anything, a subprocess prints
`flag_gems.__file__` and it must resolve inside the worktree under test.

This exists because `import flag_gems` in this shared environment can resolve to a
different checkout — someone else's editable install can win over
`pythonpath = src` depending on invocation. When that happens the tests pass, the
report is green, and none of it describes the code being reviewed. §10A.2.1 #8
makes this a hard stop: if the probe points elsewhere, every test result from the
round is void.

The probe runs with the same interpreter the gates will use. A missing or broken
interpreter fails the gate rather than raising out of the pipeline — a crash
mid-run is easy to mistake for an environment hiccup and retry past.

All pytest rounds go through `_run_pytest_gate`, which sets `FG_OUR_SRC` and
`FG_EXPECTED_FLAG_GEMS` in the child environment. The prototype's `verify.py`
built its env as `dict(os.environ, CUDA_VISIBLE_DEVICES=gpu)` and therefore had no
protection at all; that was this project's P0 bug.

---

## R1–R6

| Round | Command shape | Pass condition |
|---|---|---|
| R1 | target nodeids, GPU | 0 failure, 0 error, **0 skip** |
| R2 | whole changed test file, GPU | 0 failure/error, or baseline parity |
| R3 | target nodeids, `--ref=cpu --quick` | 0 failure, 0 error, **0 skip** |
| R4 | whole changed test file, `--ref=cpu --quick` | 0 failure, 0 error |
| R5 | whole changed benchmark file, `--level core -s` | runs to completion |
| R6 | preview against current master | no `candidate_regression` |

### Why 0 skip is required on the target rounds
A skip is the most common way a test silently stops testing. A dtype guard that
quietly skips fp16, a `pytest.mark.skipif` on a device predicate that is false in
this environment — both report green while covering nothing. On the target nodeids
specifically, a skip means the thing the reviewer asked about was not exercised.

Full-file rounds tolerate pre-existing skips, because the file may legitimately
skip cases unrelated to this fix. What they do not tolerate is a *new* skip; that
is what baseline parity checks.

### Why R3 exists as its own round
CI runs `test-op.sh` with `--ref=cpu --quick`. Under that mode
`accuracy_utils.to_cpu()` asserts the reference tensor is on CPU, so a test with a
hardcoded `device="cuda"` fails there and only there. PR #5373 passed its GPU round
and failed CI on exactly this. A GPU-only verification cannot see it.

### R2 baseline parity
When the full-file GPU round fails, the failure may belong to the base commit
rather than to the fix. `_run_full_gpu_gate` creates a detached worktree at the
locked base SHA (`git worktree add --detach <tmp> <base_sha>`) and runs the same
file there. Parity passes only when all three hold:

- no nodeid present at base is missing in the candidate
- no test that ran at base is skipped in the candidate
- no failure is new, and no existing failure changed shape

Locking to the base SHA rather than to `master` matters: if the comparison drifts
to whatever master is today, an upstream regression landing between the two runs
gets attributed to the fix.

### R5 benchmark
Runs the changed benchmark file with `--level core -s`. Numbers are recorded as
measured. A low speedup produces a warning, not a block — a review fix is usually
not a performance change, and suppressing an honest number to keep a gate green is
the failure mode this whole pipeline exists to prevent. `torch.randn` inputs are
N(0,1), so roughly 99.7% of samples fall in [-3, 3] and the measurement says
nothing about edge or extreme values. Report the distribution alongside the number.

### R6 master preview
Applies the changed files onto current master in a scratch worktree and reruns, to
see whether the PR will still be green after the maintainer merges. The outcome is
one of:

| `attribution` | Meaning | Blocks? |
|---|---|---|
| `no-op` | nothing to preview | no |
| `clean` | passes on current master | no |
| `conflict` | the files do not apply cleanly | no — a rebase is a human decision |
| `upstream_regression` | master itself is broken here | no |
| `candidate_regression` | the fix breaks on current master | **yes** |

Only the last is the fix's fault. Reporting the other two as blocking would turn
every upstream hiccup into a false alarm and train people to ignore the gate.

---

## Reading the artifacts

```
artifacts/review/
├── review-manifest.yaml     # the audit record: PR, triage, fixes, gate results
├── fix_report.md            # Chinese summary, safe to paste into a handoff
├── reply.md                 # draft reply for the PR thread
├── r1_target_gpu.{xml,log}  # JUnit + captured output per round
├── r3_target_quick_cpu.{xml,log}
├── r4_<test_file_slug>.{xml,log}
├── r5_<bench_file_slug>.{xml,log}
├── r2_<test_file_slug>/     # R2, including its locked-base rerun
├── r6_master_preview/       # R6 scratch worktree artifacts
└── remote_verification.json # only after submit --execute
```

`review-manifest.yaml` is an **output** record — what was done and what it proved.
This is the opposite direction from `existing_impl_pipeline.py`'s manifest, which
is an **input** contract declaring what a submission intends to add. Do not feed
one to the other.

To check a round by hand:

```bash
python - <<'PY'
import xml.etree.ElementTree as ET
root = ET.parse("artifacts/review/r3_target_quick_cpu.xml").getroot()
suite = root if root.tag == "testsuite" else root.find("testsuite")
print(dict(suite.attrib))      # tests / failures / errors / skipped
PY
```

`skipped > 0` on R1 or R3 is a failure even if `failures == 0`.

---

## Submission preconditions

`submit` refuses unless all three hold. Each corresponds to a way a green local run
can still publish something wrong:

1. **both gate sets passed** — `--no-gpu` runs cannot be submitted; a static-only
   run has not tested anything
2. **the PR head has not moved** — if the author or a maintainer pushed since `fix`
   ran, the verification describes a different tree
3. **explicit `--execute`** — dry-run is the default, and the user's approval is
   required per the project's global constraints

After publishing, head / parents / PR file list / each blob's content / body / CI
status are read back through independent API calls into `remote_verification.json`.
The transport's own success output is not accepted as evidence that the right bytes
landed (§10A.2.1 #7).

When updating an existing PR the commit takes two parents, `[pr_head, master]`,
pushed with `force: false` so the ref only fast-forwards. Copying master's tree
without recording master as a parent produces a diff full of unrelated upstream
changes; that shape is forbidden (§10A.2.1 #6).

---

## What the gates do not prove

They prove the fix did not break anything reachable from the changed files. They do
not prove the reviewer's request was satisfied — a syntactically valid, fully-green
patch can still answer the wrong question. That check is a human reading the diff
against the comment, and the report says so instead of letting green marks imply
more than they mean.
