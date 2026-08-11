# FlagGems Review Autofix

From a PR review comment to a *verified* fix. The fix is the easy half; the gate
set is what this repository is actually for.

PR #5373 was patched, had its tests run once, and still failed CI on a hardcoded
`device="cuda"` — the failure only shows up under `--ref=cpu --quick`. So the
pipeline here runs the whole §10A.2.1 gate set from the project's global
`CLAUDE.md`, not one pytest round.

---

## Scope: one quadrant only

Review comments are classified against the L3 taxonomy's four quadrants. Only
**"automatically fixable AND no operator expertise needed"** is ever written to
disk.

| Triage verdict | Meaning | Action |
|---|---|---|
| `auto_apply` | automatable quadrant, a fixer matched | patch the file, run the gates |
| `proposal` | automatable quadrant but the fixer is unsure, or the L2 label is ambiguous/cross-quadrant | text proposal only |
| `needs_operator_expert` | expert quadrant (numerics, algorithm, performance strategy, API semantics) | proposal + expert referral |
| `unlabelled` | no L2 label | proposal (body keywords alone are not sufficient evidence) |

The quadrant check runs **before** fixer selection. A comment that looks like a
logger-format nit but is really about numerical precision cannot be auto-applied.

Data contract: `data/taxonomy.json` — 37 L2 labels, majority quadrants
17 automatable / 10 expert / 10 human-non-expert.

**An L2 label does not determine the quadrant.** 11 of the 37 labels were
observed in more than one quadrant across the 84-case annotation, so each
label's `quadrant` field is only the observed majority and each carries
`cross_quadrant: true` plus its raw `observed` counts.
`benchmark_regression_evidence` covers both "please attach the benchmark output"
(automatable) and "0.222x regression, no root cause identified" (expert).

That gives two layers:

- **cross-quadrant labels never auto-apply on the label alone** — and unlike
  plain ambiguity, a ```suggestion``` block does not rescue them, because what
  is in dispute is whether an expert is needed at all.
- **a per-case human annotation outranks both** — it is the adjudication whose
  absence the guards exist to compensate for. Feed annotations in with
  `--cases-csv <l3-annotation csv>`; rows join to live comments on the
  `#discussion_r<id>` anchor.

`--cases-csv` is required in practice, not optional: comments fetched live from
GitHub carry no L2 label, so a purely live run cannot reach `auto_apply`.
The 84-case annotation splits 41 automatable / 25 expert / 18 human-non-expert;
of the 41, 18 are inline-anchored and therefore patchable.

---

## Usage

```bash
cd /share-evpfs/kychen/.claude/skills/flaggems-review-autofix
PY=/share-evpfs/tj/micromamba/envs/vllm_tree/bin/python
# the token is read from the env var named by --token-env (default: githubapi)
# and never appears on a command line, in a log, or in the manifest

CSV=/share-evpfs/kychen/kernelgen_workspace/flaggems-review-analysis/\
bulk-2026-08-06/l3-annotation-84-samples.csv

# read-only, no GPU
$PY -m scripts.review_pipeline triage --pr 4913 --cases-csv $CSV

# patch + full gate set; omit --gpu to auto-pick an idle card
$PY -m scripts.review_pipeline fix --pr 4913 --cases-csv $CSV --repo-dir <worktree> --gpu 3

# dry-run, then publish only with explicit approval
$PY -m scripts.review_pipeline submit --pr 5373 --repo-dir <worktree>
$PY -m scripts.review_pipeline submit --pr 5373 --repo-dir <worktree> --execute
```

Artifacts land in `--artifacts-dir` (default `artifacts/review`):
`review-manifest.yaml`, the JUnit XML and log for each round, `fix_report.md`
(Chinese), `reply.md`. After `--execute`, also `remote_verification.json`.

`--no-gpu` runs static gates only and marks the result **not submittable**;
`submit` will refuse it.

---

## The gates

### Static (`scripts/cheap_gates.py`) — seconds, run first

| Gate | Blocks |
|---|---|
| `scope/exact` | the diff must be exactly the files this run claims |
| `scope/infra` | `.github/workflows/**`, `pyproject.toml`, `setup.sh`, … |
| `scope/attribution` | every changed hunk must be claimed by some comment |
| `scope/test_deletion` | removing a test function (the `test_x` → `test_x_` rename reviewers ask for is allowed) |
| `syntax` | Python compile + YAML parse |
| `yaml/order` | `operators.yaml` alphabetical (non-blocking pass when untouched) |
| `pre-commit` | `pre-commit run --files <changed>`; re-run once after in-place reformatting, still must be clean |
| `message/attribution` | AI attribution in the commit message (fails the CLA CI) |

### GPU (`scripts/gpu_gates.py`) — strictly serial

| Round | What | Pass condition |
|---|---|---|
| R0 | repo-binding probe | `flag_gems.__file__` inside this worktree, else all evidence is void |
| R1 | target nodeids @ GPU | 0 failure / 0 error / **0 skip** |
| R2 | full changed test file @ GPU | on failure, rerun in a clean worktree at the locked base SHA and require baseline parity |
| R3 | target nodeids `--ref=cpu --quick` | 0 skip — this is the round #5373 died on |
| R4 | full test file `--ref=cpu --quick` | 0 failure / 0 error |
| R5 | benchmark `--level core -s` | recorded as measured; low speedup warns, does not block |
| R6 | preview against current master | only `candidate_regression` blocks; `conflict` / `upstream_regression` are reported (a rebase is a human decision) |

Baseline parity means: no lost nodeids, no new skips, no new or changed failures
versus the same file at the base SHA.

---

## Why not extend `existing_impl_pipeline.py`

Its structural gates are built for *adding an operator entry point*: the diff must
be exactly six files (`:341-350`), every manifest entry must map to a live ATen
overload (`:407`), and `_is_subsequence` (`:379`) forbids deletions. A review fix
usually touches one file, registers nothing, and sometimes exists specifically to
delete dead code — it violates all three by construction.

So the gates are **imported, not inherited**. `scripts/gates.py` is the only
coupling point; it re-exports the primitives and asserts their signatures at
import time, so an upstream rename raises `ImportError` instead of quietly
skipping a gate. One implementation of the rules, two pipeline shapes.

---

## Submission (§10B Git Data API)

git-over-HTTPS and git-over-SSH to github.com are DPI-blocked here, so publishing
goes blob → tree → commit → ref over REST. `submit` preconditions, all required:

1. `gates.cheap.passed` and `gates.gpu.passed` are both true in the manifest
2. the PR head has not moved since `fix` ran
3. explicit `--execute`

Updating an existing PR uses a dual-parent commit `[pr_head, master]` with
`force: false` (§10A.2.1 #6). After publishing, head / parents / PR files / each
blob / body / CI are read back independently into `remote_verification.json` (#7).

---

## Fixers

Ten implemented, three tiers. `auto_apply` only ever uses the mechanical and
contextual tiers; the judgement tier produces text and never touches a file.

| Tier | Fixer | Corpus cases |
|---|---|---|
| Mechanical (0.8–0.95) | `github_suggestion` | 153 |
| | `operator_registration` | 112 |
| | `dead_code` | 35 |
| | `mark_alignment` | 30 |
| | `test_naming` | 27 |
| | `logger_prefix` | 22 |
| | `alpha_order` | 3 |
| | `license_header` | added after the corpus sweep |
| Contextual (0.7–0.85) | `import_export` | 23 |
| | `device_api` | 4 |
| Judgement | `judgement_proposal` (catch-all) | — |

`license_header` exists because the two real comments on PR #4913 — the only
OPEN, inline-anchored case in the 41 — read "add Copyright" and routed to
`unrouted:unlabelled`. It does not hardcode a header: the repository has two
live spellings (`# Copyright 2026 FlagOS Contributors` ×364 and
`# Copyright 2026, The FlagOS Contributors.` ×128), so it copies the block from
a sibling `.py` in the same directory and declines when no sibling has one.
Picking a variant would be the fixer inventing a convention.

Corpus: 792 replay cases, precision ~95%, applied rate ~11%, routed 409/792
(51.6%). The largest single gap is `unrouted:naming_style_format` (106 cases) —
the bottleneck is the classifier/router, not a missing fixer. Adding fixers
without improving routing will not move recall.

Per-fixer criteria and known limits: `references/fixer_catalog.md`.

---

## Tests

```bash
/share-evpfs/tj/micromamba/envs/vllm_tree/bin/python -m pytest tests/ -q   # 109 passed
```

`tests/test_pipeline_e2e.py` covers the full loop with no network and no GPU:
triage → fixer → hunk claiming → static gates → manifest → report. It asserts
that the expert quadrant never touches the worktree, that a ride-along edit is
caught by `scope/attribution`, that one raising fixer does not cost the rest of
the batch, and that `submit` refuses a manifest whose gates did not pass.

---

## Hard constraints (inherited from the project's global `CLAUDE.md`)

- Never delete a test, `@skip` around a failure, loosen `rtol`/`atol`, or hardcode
  a shape or seed to manufacture a pass
- Never modify a reference implementation, a test baseline, or an existing
  upstream function
- Never `git add -A` / `git add .`
- No AI attribution in commit messages or PR bodies
- `nvidia-smi` before any GPU round; if no card is free, stop and ask rather than
  taking one that is in use
- The GitHub token is read only from the env var named by `--token-env` and is
  never logged

---

## The honest limitation

Green gates prove the fix broke nothing. They do not prove the reviewer's request
was satisfied — that still needs a human to read the diff against the comment.
The report states this rather than implying otherwise.

---

## Documentation

- `SKILL.md` — the skill entry point
- `references/validation.md` — gate details and JUnit interpretation
- `references/fixer_catalog.md` — per-fixer criteria
- `references/github_api.md` — Git Data API transport
- `references/troubleshooting.md` — common failures and root causes
- `CHANGELOG.md` — what changed in 2.0.0 and why
