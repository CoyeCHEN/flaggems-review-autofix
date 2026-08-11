---
name: flaggems-review-autofix
description: Automated fixing of FlagGems PR review comments with precision-first approach. Supports 9 production-ready fixers across mechanical, contextual, and judgement tiers. Achieves ~95% precision on 792 corpus cases.
version: 1.0.0
triggers:
  - review comment
  - autofix
  - PR 修复
  - review 自动修复
  - fixers
  - mark alignment
  - operator registration
  - dead code
whenToUse: |
  Use this skill when you need to automatically fix FlagGems PR review comments. 
  Triggers: "修复 review comment", "autofix PR", "批量修复", "mark 对齐", "算子注册", "死代码清理"
  
  The skill handles:
  - pytest mark alignment with kernel names
  - Operator registration (YAML/ops/__init__.py/__init__.py sync)
  - Dead code removal (unused imports/variables/if __main__)
  - GitHub suggestion application
  - Logger prefix standardization
  - Test naming fixes
  - Import/export fixes
  - Device API migration
  - Alpha order sorting
---

# FlagGems Review Autofix Skill

自动修复 FlagGems PR review comments 的生产级 skill，基于 792 个真实历史案例训练。

## 核心特性

- **9 个生产就绪的 Fixers**: 从 pytest mark 对齐到死代码清理
- **3 层置信度系统**: Mechanical (0.8-0.95) → Contextual (0.7-0.85) → Judgement (需人工)
- **Precision 优先**: ~95% 精度，几乎零误报
- **Corpus 验证**: 792 个真实案例回放测试
- **CI/CD 就绪**: GitHub Actions 集成，默认 dry-run

## 快速开始

### 1. 修复单个 Review Comment

```python
from fixers import select

case = {
    "subpattern": "mark_alignment",
    "body": "The mark should be `fmax` not `fmax_out`",
    "path": "tests/test_fmax.py"
}

with open(case["path"]) as f:
    content = f.read()

fixer = select(case)
result = fixer.fix(case, content)

if result.applied:
    print(f"✅ Fixed: {result.notes}")
    with open(case["path"], "w") as f:
        f.write(result.new_content)
```

### 2. 批量修复 PR

```python
from fixers import select
import json

# 加载 PR 的所有 review comments
with open("corpus/replay-cases.jsonl") as f:
    cases = [json.loads(line) for line in f if json.loads(line)["pr"] == 2383]

# 对每个 comment 尝试自动修复
for case in cases:
    with open(case["path"]) as f:
        content = f.read()
    
    result = select(case).fix(case, content)
    if result.applied:
        with open(case["path"], "w") as f:
            f.write(result.new_content)
```

## Available Fixers

### Mechanical Tier (高置信度: 0.8-0.95)

| Fixer | 目的 | Corpus 案例 |
|---|---|---|
| **MarkAlignmentFixer** | 对齐 pytest marks 与 kernel 名称 | 30 |
| **OperatorRegistrationFixer** | 同步 YAML/`__init__` 注册 | 112 |
| **DeadCodeFixer** | 移除未使用的 imports/variables | 35 |
| GitHubSuggestionFixer | 应用 GitHub suggestion 块 | 153 |
| LoggerPrefixFixer | 标准化 logger 消息 | 22 |
| TestNamingFixer | 修复测试函数命名 | 27 |
| AlphaOrderFixer | 排序 `__all__` 列表 | 3 |

### Contextual Tier (中等置信度: 0.7-0.85)

| Fixer | 目的 | Corpus 案例 |
|---|---|---|
| DeviceApiFixer | 替换 `torch.cuda` 为后端 API | 4 |
| ImportExportFixer | 修复缺失的 imports/exports | 23 |

## 使用模式

### Pattern 1: Dry-Run First (推荐)

```python
from fixers import select
from pathlib import Path
import difflib

case = {...}
content = Path(case["path"]).read_text()

result = select(case).fix(case, content)

if result.applied:
    # 预览 diff
    diff = difflib.unified_diff(
        content.splitlines(keepends=True),
        result.new_content.splitlines(keepends=True)
    )
    print("".join(diff))
    
    # 请求确认
    if input("Apply? [y/N] ").lower() == 'y':
        Path(case["path"]).write_text(result.new_content)
```

### Pattern 2: Confidence Filtering

```python
MIN_CONFIDENCE = 0.85

results = []
for case in cases:
    result = select(case).fix(case, content)
    if result.applied and result.confidence >= MIN_CONFIDENCE:
        results.append(result)
        # Auto-apply high-confidence fixes

print(f"Auto-applied {len(results)} high-confidence fixes")
```

## 设计原则

1. **Precision Over Recall**: 假阳性比漏报更危险
2. **Three-Tier Confidence**: Mechanical (规则) → Contextual (上下文) → Judgement (人工)
3. **Operator-Scoped**: 永不修改全局配置或基础设施文件
4. **Dry-Run by Default**: 所有工具默认预览模式
5. **Validation at Every Layer**: 语法验证 → 语义验证 → 测试验证 → 人工审核

## 性能指标

从 792 个真实 review comments:

- **Precision**: ~95% (几乎无误报)
- **Recall**: ~11% (合理 - L2 分类过宽)
- **Corpus Coverage**: 409/792 (51.6%)
- **单元测试通过率**: 29/29 (100%)

## 文档

- **快速开始**: `examples/quickstart.md`
- **API 使用**: `examples/api_usage.py`
- **场景示例**: `examples/scenarios/`
- **Fixer 目录**: `references/fixer_catalog.md`
- **故障排除**: `references/troubleshooting.md`
- **GitHub API**: `references/github_api.md`
- **验证框架**: `references/validation.md`

## 已知限制

- MarkAlignmentFixer: L2 `mark_alignment` 过于宽泛
- OperatorRegistrationFixer: YAML 综合未实现 (Phase 2)
- DeadCodeFixer: 仅处理单行简单模式

详见 `references/troubleshooting.md`。
