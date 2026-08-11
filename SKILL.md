---
name: flaggems-review-autofix
description: End-to-end fixing of FlagGems PR review comments for the "no operator expertise needed AND automatically fixable" quadrant (41 of 84 annotated cases). Triages comments against the L3 taxonomy plus per-case human annotations from --cases-csv, applies a fix, then verifies it through the full §10A.2.1 gate set (8 static gates + 5 CI-parity pytest rounds + master preview + remote read-back). Dry-run by default; never publishes without --execute.
version: 2.1.0
triggers:
  - review comment
  - autofix
  - PR 修复
  - review 自动修复
  - 修复 review comment
  - 批量修复 PR
  - quick-cpu
  - baseline parity
whenToUse: |
  Use when a FlagGems PR has review comments that need to be fixed AND the fix
  needs to be verified before it is pushed.

  Triggers: "修复 review comment", "autofix PR <n>", "批量修复", "PR 被 review 了怎么改",
  "改完怎么验证", "quick-cpu 过不过".

  Covers: triage against the four-quadrant taxonomy (37 L2 labels, two-layer
  cross-quadrant guard, per-case annotation override), applying the fix with 10
  fixers, the full local CI-parity verification, the submission package, and the
  reply draft.

  Does NOT cover: comments that need operator expertise (numerical precision,
  algorithm choice, performance strategy, API semantics). Those come back as
  written proposals for a human to decide, never as edits on disk.
---

# FlagGems Review Autofix

从 PR review comment 到「已验证的修复」的完整链路。修复只是一半，**门禁才是交付物**——
PR #5373 恰好通过了「改完跑一遍 pytest」这个标准，然后 CI 挂了。

## 0. 先读这一节：这个 skill 的边界

只有落在 **「可自动修复 ∧ 不需要算子专家」** 象限的 comment 才会被写到磁盘。
象限判定来自 `data/taxonomy.json`（快照自 `flaggems-review-l3-annotation` 的四象限规则）：
37 个 L2 标签，多数象限为 17 可自动化 / 10 需算子专家 / 10 人工非专家。
84 案例标注样本的实际分布是 41 (48.8%) / 25 (29.8%) / 18 (21.4%)。

| 分诊结果 | 含义 | 动作 |
|---|---|---|
| `auto_apply` | 可自动修复象限 + 命中 fixer | 改文件，进门禁 |
| `proposal` | 可自动修复象限但 fixer 不确定，或 L2 歧义/跨象限 | 只出文字方案，不改文件 |
| `needs_operator_expert` | 需算子专家象限 | 只出方案 + 专家转交说明 |
| `unlabelled` | 没有 L2 标签 | 出方案（仅凭 body 关键词路由不构成充分证据） |

**象限检查发生在 fixer 选择之前。** 一条长得像 logger 格式问题、实际在讲数值精度的 comment，
不会因为正则匹配上就被自动改掉。

### 0.1 【关键】L2 标签不能决定象限

84 案例标注里，**37 个标签中有 11 个横跨多个象限**。所以 `taxonomy.json` 里每个标签的
`quadrant` 只是「观测到的多数」，跨象限的标签额外带 `cross_quadrant: true` 和原始
`observed` 计数。典型例子：`benchmark_regression_evidence` 同时覆盖
「请把 benchmark 输出贴上来」（可自动化）和「0.222x 回退且未定位根因」（需专家）。

因此判定是两层的：

- **跨象限标签绝不因标签本身进 `auto_apply`**。而且与普通歧义不同，
  ```suggestion``` 块**救不了**它——争议点是「到底要不要专家」，reviewer 写的替换文本
  对此不构成任何证据。
- **逐条人工标注压过以上两层**。歧义/跨象限守卫存在的理由正是「没人裁决过这条」，
  而标注就是那个裁决。用 `--cases-csv <l3-annotation csv>` 喂进来，
  CSV 行按 `#discussion_r<id>` anchor 与 live comment 关联。

`--cases-csv` **实际上是必需的，不是可选项**：GitHub 直接抓下来的 comment 不带 L2 标签，
纯 live 跑法永远到不了 `auto_apply`（已在 PR #5178 / #5174 上实测确认）。
41 条可自动化里只有 18 条带 inline anchor，才是可打补丁的靶子。

## 1. 三条命令

```bash
cd /share-evpfs/kychen/.claude/skills/flaggems-review-autofix
export githubapi=<已在环境里>   # token 只从 env 读，绝不出现在命令行/日志/manifest

PY=/share-evpfs/tj/micromamba/envs/vllm_tree/bin/python
CSV=/share-evpfs/kychen/kernelgen_workspace/flaggems-review-analysis/bulk-2026-08-06/l3-annotation-84-samples.csv

# 1) 分诊：只读，不碰 GPU，不改文件。先看清有几条能自动修
$PY -m scripts.review_pipeline triage --pr 4913 --cases-csv $CSV

# 2) 修复 + 全套门禁。--gpu 省略则自动挑空闲卡（挑不到就报错，不抢别人的卡）
$PY -m scripts.review_pipeline fix --pr 4913 --cases-csv $CSV --repo-dir <worktree> --gpu 3

# 3) 提交包：默认 dry-run，只打印将要发生什么
$PY -m scripts.review_pipeline submit --pr 4913 --repo-dir <worktree>
$PY -m scripts.review_pipeline submit --pr 4913 --repo-dir <worktree> --execute  # 需用户明确批准
```

`fix` 的产物在 `--artifacts-dir`（默认 `artifacts/review`）：
`review-manifest.yaml`（审计记录）、各轮 JUnit XML 与日志、`fix_report.md`（中文报告）、
`reply.md`（回帖草稿）。`submit --execute` 之后还会多一个 `remote_verification.json`。

## 2. 门禁：8 静态 + 5 CI-parity + 1 preview

静态门禁（`scripts/cheap_gates.py`，秒级，先跑先挡；GPU 轮次之前全部必须通过）：

| 门禁 | 挡什么 |
|---|---|
| `scope/exact` | diff 必须恰好是本次修复声明的文件 |
| `scope/infra` | 不许碰 `.github/workflows/**`、`pyproject.toml`、`setup.sh` 等全局文件 |
| `scope/attribution` | 每个改动 hunk 必须由某条 comment 认领；顺手夹带的改动会被拦下 |
| `scope/test_deletion` | 不许删测试函数（允许 `test_x` → `test_x_` 这类 reviewer 要求的改名） |
| `syntax` | Python 编译 + YAML 解析 |
| `yaml/order` | `operators.yaml` 字母序（未改动该文件时非阻断通过） |
| `pre-commit` | `pre-commit run --files <改动文件>`；hooks 原地重排后复跑一次仍需干净 |
| `message/attribution` | 无 AI 署名（`Co-authored-by` / `Generated with` 会让 CLA CI 失败） |

（表里 8 行是 8 个 gate 名，其中 `pre-commit` 与 `message/attribution` 合计构成"提交卫生"部分。）

GPU 门禁（`scripts/gpu_gates.py`，**严格串行**，全部复用 `existing_impl_pipeline` 的原语）：

| 轮次 | 内容 | 判据 |
|---|---|---|
| R0 | repo binding 探针 | `flag_gems.__file__` 必须在本 worktree 内，否则本轮全部证据作废 |
| R1 | 目标 nodeid @ GPU | 0 failure / 0 error / **0 skip** |
| R2 | 整份 changed test file @ GPU | 失败时自动在锁定 base SHA 的干净 worktree 复跑，做 baseline parity |
| R3 | 目标 nodeid `--ref=cpu --quick` | 0 skip（#5373 的 `device="cuda"` 硬编码就死在这一轮） |
| R4 | 整份 test file `--ref=cpu --quick` | 0 failure / 0 error |
| R5 | benchmark `--level core -s` | 数据如实记录，speedup 低只 warning |
| R6 | 对当前 master 的 preview | 只有 `candidate_regression` 阻断；`conflict` / `upstream_regression` 如实报告不阻断（rebase 是人的决定） |

`--no-gpu` 只跑静态门禁，产物会被标记为 **不可提交**，`submit` 会拒绝。

## 3. 为什么不直接扩展 existing_impl_pipeline.py

它的结构门禁按「新增算子入口」设计：要求 diff 恰好 6 个文件（`:341-350`）、
要求 manifest 每一项映射到一个真实存在的 ATen overload（`:407`）、
`_is_subsequence`（`:379`）禁止任何删除。而一条 review 修复通常只改 1 个文件、
不注册任何算子、有时正是要删掉一段死代码——三条都天生违反。

所以做法是**导入而不是继承**：`scripts/gates.py` 是唯一的耦合点，
把 `_run_pytest_gate` / `_run_full_gpu_gate` / `_run_current_master_preview_gate` /
`_assert_baseline_parity` / `_parse_junit` 借过来，并在 import 时做签名契约检查——
上游改了参数名就立刻 ImportError，而不是安静地少跑一道门禁。
规则只有一份实现，两种流水线形态。

## 4. 提交（§10B Git Data API）

github.com 的 git-over-HTTPS/SSH 被 DPI 阻断，所以走 blob → tree → commit → ref 的 REST 路径。
`submit` 的前置条件，缺一不可：

1. manifest 里 `gates.cheap.passed` 与 `gates.gpu.passed` 都为真
2. PR head 没有在 `fix` 之后移动过
3. 用户明确批准（`--execute`）

更新已有 PR 时 commit 取 **双父节点** `[pr_head, master]` 且 `force: false` 快进（§10A.2.1 #6）；
发布后独立反查 head / parents / PR files / 每个 blob / body / CI，写入 `remote_verification.json`（#7）。

## 5. 诚实条款

门禁全绿证明的是「这个修复没有弄坏别的东西」，**不证明 reviewer 的要求被满足了**。
后者需要人读一眼。报告里会原样写出这句话，不粉饰。

## 6. Fixers

10 个已实现 fixer，三层置信度。`auto_apply` 只走 mechanical/contextual 两层；
`judgement` 层永不自动落盘，只产出方案。

| Tier | Fixer | Corpus 案例 |
|---|---|---|
| Mechanical (0.8–0.95) | `github_suggestion` | 153 |
| | `mark_alignment` | 30 |
| | `logger_prefix` | 22 |
| | `test_naming` | 27 |
| | `alpha_order` | 3 |
| | `dead_code` | 35 |
| | `operator_registration` | 112 |
| | `license_header` | corpus 统计之后新增 |
| Contextual (0.7–0.85) | `import_export` | 23 |
| | `device_api` | 4 |
| Judgement | `judgement_proposal`（catch-all，只出文字） | — |

`license_header` 是为 PR #4913 补的：41 条可自动化案例里唯一 OPEN + inline 的靶子，
两条 comment 原文就是 "add Copyright"，此前落到 `unrouted:unlabelled`。
它**不硬编码 header**——仓库里有两种在用写法
（`# Copyright 2026 FlagOS Contributors` ×364、`# Copyright 2026, The FlagOS Contributors.` ×128），
所以从同目录 sibling `.py` 复制那一段；没有 sibling 带 header 就 decline。
自己挑一种写法等于 fixer 自创约定。

Corpus 口径：792 条 replay case，precision ~95%，recall ~11%，路由覆盖 409/792。
最大缺口是 `unrouted:naming_style_format`（106 条）——瓶颈在**分类/路由**，不在缺 fixer。
详见 `references/fixer_catalog.md`。

## 7. 硬约束（继承全局 CLAUDE.md）

- ❌ 不删测试、不 `@skip` 绕过、不放宽 rtol/atol、不硬编码 shape/seed
- ❌ 不改 reference 实现和测试基线；不改上游已有函数
- ❌ 不 `git add -A` / `git add .`
- ❌ commit message / PR body 无任何 AI 署名
- ❌ 跑 GPU 前必须 `nvidia-smi` 确认空闲；抢不到卡就停下来问，不换卡硬上
- ✅ token 只从 `--token-env`（默认 `githubapi`）读，不落日志/manifest/PR

## 8. 自测

```bash
/share-evpfs/tj/micromamba/envs/vllm_tree/bin/python -m pytest tests/ -q   # 109 passed
```

其中 `tests/test_pipeline_e2e.py` 覆盖全链路（不碰网络和 GPU）：
分诊 → fixer → hunk 认领 → 静态门禁 → manifest → 报告，
并断言专家象限不会碰 worktree、夹带改动会被拦、门禁没过时 `submit` 会拒绝。

## 9. 文档

- `references/validation.md` — 门禁细节与 JUnit 判读
- `references/fixer_catalog.md` — 每个 fixer 的判据与已知限制
- `references/github_api.md` — Git Data API 传输
- `references/troubleshooting.md` — 常见失败与根因
- `data/taxonomy.json` — 四象限数据契约
