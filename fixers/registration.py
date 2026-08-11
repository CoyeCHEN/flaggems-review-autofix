"""Tier-1 fixer: operator registration completeness and consistency.

This covers the recurring defect class "YAML has it but code does not" or vice
versa. FlagGems enforces three-way sync: operators.yaml ↔ ops/__init__.py ↔
__init__.py _FULL_CONFIG. A broken link means the operator never gets called.

Pattern recognition from 112 corpus cases (L2: operator_registration_discovery):
  - "新增算子未从 backend package 导出"
  - "修改了 yaml 文件但代码逻辑无对应改动"
  - "要么删除 inplace 版本，要么在 operators.yaml 中注册它"
  - "yaml 注册了但 __all__ 没有导出"

Strategy: locate the operator name from the reviewer's comment, then check the
three registration points. If one is missing, synthesize it from the others and
insert it alphabetically. Reject if ambiguous (e.g. multiple candidates).
"""

from __future__ import annotations

import ast
import re
from pathlib import Path
from typing import Any

import yaml

from .base import TIER_MECHANICAL, BaseFixer, FixResult, register


@register
class OperatorRegistrationFixer(BaseFixer):
    """Enforce three-way registration: YAML ↔ ops_init ↔ registry."""

    name = "operator_registration"
    tier = TIER_MECHANICAL
    subpatterns = ("yaml_registration", "unrouted:operator_registration_discovery")

    # Patterns to extract operator names from reviewer comments
    _OP_NAME_RE = re.compile(
        r"`([a-z_][a-z0-9_]*)`"  # backtick-quoted names
        r"|operator[s]?\s+([a-z_][a-z0-9_]*)"  # "operator foo"
        r"|函数\s+([a-z_][a-z0-9_]*)"  # "函数 foo" (Chinese)
        r"|\bregister\s+`?([a-z_][a-z0-9_]*)`?"  # "register foo"
        r"|\bmissing\s+id\s+([a-z_][a-z0-9_]*)\b"  # "missing id foo"
        r"|\bmissing\s+`?([a-z_][a-z0-9_]*)`?"  # "missing foo" / "foo is missing"
        r"|([a-z_][a-z0-9_]*)\s+is\s+missing"  # "foo is missing"
        r"|([a-z_][a-z0-9_]*)\s+is\s+new\s+operator"  # "foo is new operator"
        r"|\bexpose\s+`([a-z_][a-z0-9_]*)`"  # "expose `foo`" (only backtick form)
    )

    def fix(self, case: dict[str, Any], content: str) -> FixResult:
        """Apply registration fix if we can unambiguously identify the operator."""
        path = case.get("path") or ""
        body = case.get("body") or ""

        # Step 1: extract candidate operator names from the comment
        candidates = self._extract_operator_names(body, path)
        if not candidates:
            return FixResult.declined(
                self.name,
                self.tier,
                "could not identify which operator to register from the comment",
            )
        if len(candidates) > 3:
            return FixResult.declined(
                self.name,
                self.tier,
                f"too many operator candidates ({len(candidates)}); needs human judgment",
            )

        # Step 2: determine which registration point this file controls
        file_type = self._classify_file(path)
        if file_type == "unknown":
            return FixResult.declined(
                self.name, self.tier, f"file type not recognized: {path}"
            )

        # Step 3: apply the fix based on file type
        if file_type == "operators_yaml":
            return self._fix_yaml(case, content, candidates)
        elif file_type == "ops_init":
            return self._fix_ops_init(case, content, candidates)
        elif file_type == "registry":
            return self._fix_registry(case, content, candidates)
        else:
            return FixResult.declined(
                self.name, self.tier, f"unsupported file type: {file_type}"
            )

    def _extract_operator_names(self, body: str, path: str) -> list[str]:
        """Extract operator names from reviewer comment and file path."""
        names = set()

        # From backticks and keywords in comment (case-insensitive)
        for match in self._OP_NAME_RE.finditer(body.lower()):
            name = next(g for g in match.groups() if g)
            if self._is_valid_operator_name(name):
                names.add(name)

        # From file path as fallback (e.g., ops/foo.py → foo)
        if not names and "/ops/" in path:
            stem = Path(path).stem
            if self._is_valid_operator_name(stem):
                names.add(stem)

        return sorted(names)

    def _is_valid_operator_name(self, name: str) -> bool:
        """Filter out common false positives."""
        if not name or len(name) < 2:
            return False
        # Exclude common generic words and Python reserved names
        STOPWORDS = {
            "test", "benchmark", "operator", "function", "yaml", "init",
            "config", "import", "export", "file", "code", "this", "that",
            "__init__", "main", "utils", "base", "common", "we", "are", "is",
            "new", "single", "version", "kernels", "missing"
        }
        return name not in STOPWORDS and name.isidentifier()

    def _classify_file(self, path: str) -> str:
        """Determine which registration point this file controls."""
        if path == "conf/operators.yaml":
            return "operators_yaml"
        if path.endswith("ops/__init__.py"):
            return "ops_init"
        if path.endswith("__init__.py") and "ops/__init__.py" not in path:
            return "registry"
        return "unknown"

    def _fix_yaml(
        self, case: dict[str, Any], content: str, candidates: list[str]
    ) -> FixResult:
        """Add missing YAML registration entries."""
        try:
            data = yaml.safe_load(content)
        except yaml.YAMLError as exc:
            return FixResult.failed(self.name, self.tier, f"YAML parse error: {exc}")

        if not isinstance(data, list):
            return FixResult.declined(
                self.name, self.tier, "operators.yaml root is not a list"
            )

        existing_ids = {entry.get("id") for entry in data if isinstance(entry, dict)}
        missing = [op for op in candidates if op not in existing_ids]

        if not missing:
            return FixResult.declined(
                self.name, self.tier, "all candidates already registered in YAML"
            )

        # Synthesize new entries based on existing pattern
        # (This is a simplified version; real implementation needs more sophistication)
        notes = [f"would add YAML entries for: {', '.join(missing)}"]

        # For now, decline rather than risk malformed YAML
        return FixResult.declined(
            self.name,
            self.tier,
            f"YAML synthesis not yet implemented; needs: {missing}",
        )

    def _fix_ops_init(
        self, case: dict[str, Any], content: str, candidates: list[str]
    ) -> FixResult:
        """Add missing exports to ops/__init__.py __all__."""
        try:
            tree = ast.parse(content)
        except SyntaxError as exc:
            return FixResult.failed(
                self.name, self.tier, f"Python syntax error: {exc}"
            )

        # Find __all__ assignment
        all_node = None
        all_lineno = None
        for node in ast.walk(tree):
            if isinstance(node, ast.Assign):
                for target in node.targets:
                    if isinstance(target, ast.Name) and target.id == "__all__":
                        all_node = node
                        all_lineno = node.lineno
                        break

        if all_node is None:
            return FixResult.declined(
                self.name, self.tier, "no __all__ found in ops/__init__.py"
            )

        # Extract current __all__ entries
        if not isinstance(all_node.value, (ast.List, ast.Tuple)):
            return FixResult.declined(
                self.name, self.tier, "__all__ is not a list or tuple literal"
            )

        existing = set()
        for elt in all_node.value.elts:
            if isinstance(elt, ast.Constant):
                existing.add(elt.value)

        missing = [op for op in candidates if op not in existing]
        if not missing:
            return FixResult.declined(
                self.name, self.tier, "all candidates already in __all__"
            )

        # Insert alphabetically
        new_all = sorted(existing | set(missing))

        # Reconstruct __all__ section
        lines = content.splitlines(keepends=True)
        new_content = self._rebuild_all_section(lines, new_all, all_lineno)

        return self._result(
            content,
            new_content,
            confidence=0.85,
            notes=[f"added to __all__: {', '.join(missing)}"],
        )

    def _rebuild_all_section(
        self, lines: list[str], new_all: list[str], lineno: int
    ) -> str:
        """Reconstruct __all__ with new entries, preserving format."""
        # Find the __all__ block (lineno is 1-indexed)
        start_idx = lineno - 1

        # Detect indentation from the __all__ line
        indent = len(lines[start_idx]) - len(lines[start_idx].lstrip())
        base_indent = " " * indent

        # Detect if it's single-line or multi-line
        all_line = lines[start_idx]
        if "[" in all_line and "]" in all_line:
            # Single-line format: __all__ = ["a", "b", "c"]
            items = ", ".join(f'"{op}"' for op in new_all)
            new_line = f'{base_indent}__all__ = [{items}]\n'
            lines[start_idx] = new_line
        else:
            # Multi-line format: __all__ = [\n    "a",\n    "b",\n]
            # Find the closing bracket
            end_idx = start_idx
            bracket_count = all_line.count("[") - all_line.count("]")
            while bracket_count > 0 and end_idx < len(lines) - 1:
                end_idx += 1
                bracket_count += lines[end_idx].count("[") - lines[end_idx].count("]")

            # Reconstruct multi-line format
            item_indent = base_indent + "    "
            new_lines = [f"{base_indent}__all__ = [\n"]
            for op in new_all:
                new_lines.append(f'{item_indent}"{op}",\n')
            new_lines.append(f"{base_indent}]\n")

            # Replace old __all__ block with new one
            lines[start_idx:end_idx+1] = new_lines

        return "".join(lines)

    def _fix_registry(
        self, case: dict[str, Any], content: str, candidates: list[str]
    ) -> FixResult:
        """Add missing entries to _FULL_CONFIG tuple."""
        try:
            tree = ast.parse(content)
        except SyntaxError as exc:
            return FixResult.failed(
                self.name, self.tier, f"Python syntax error: {exc}"
            )

        # Find _FULL_CONFIG assignment
        config_node = None
        config_lineno = None
        for node in ast.walk(tree):
            if isinstance(node, ast.Assign):
                for target in node.targets:
                    if isinstance(target, ast.Name) and target.id == "_FULL_CONFIG":
                        config_node = node
                        config_lineno = node.lineno
                        break

        if config_node is None:
            return FixResult.declined(
                self.name, self.tier, "no _FULL_CONFIG found in __init__.py"
            )

        # Extract current entries (aten_key, function_name) tuples
        if not isinstance(config_node.value, ast.Tuple):
            return FixResult.declined(
                self.name, self.tier, "_FULL_CONFIG is not a tuple literal"
            )

        existing_keys = set()
        for elt in config_node.value.elts:
            if isinstance(elt, ast.Tuple) and len(elt.elts) >= 1:
                if isinstance(elt.elts[0], ast.Constant):
                    existing_keys.add(elt.elts[0].value)

        # Determine which candidates need registration
        # For simplicity, assume aten_key = candidate (e.g., "add" -> "add.Tensor")
        # Real implementation would query operators.yaml for the correct key
        missing = []
        for op in candidates:
            # Simple heuristic: check if any key starts with this operator name
            if not any(key.startswith(f"{op}.") or key == op for key in existing_keys):
                missing.append(op)

        if not missing:
            return FixResult.declined(
                self.name, self.tier, "all candidates already in _FULL_CONFIG"
            )

        # Reconstruct _FULL_CONFIG
        lines = content.splitlines(keepends=True)
        new_content = self._rebuild_config_section(lines, missing, config_lineno)

        return self._result(
            content,
            new_content,
            confidence=0.80,
            notes=[f"added to _FULL_CONFIG: {', '.join(missing)}"],
        )

    def _rebuild_config_section(
        self, lines: list[str], missing: list[str], lineno: int
    ) -> str:
        """Reconstruct _FULL_CONFIG with new entries, preserving format."""
        # Find the _FULL_CONFIG block
        start_idx = lineno - 1

        # Detect indentation
        indent = len(lines[start_idx]) - len(lines[start_idx].lstrip())
        base_indent = " " * indent

        # Find the closing parenthesis
        end_idx = start_idx
        paren_count = lines[start_idx].count("(") - lines[start_idx].count(")")
        while paren_count > 0 and end_idx < len(lines) - 1:
            end_idx += 1
            paren_count += lines[end_idx].count("(") - lines[end_idx].count(")")

        # Extract existing entries
        config_block = "".join(lines[start_idx:end_idx+1])

        # Parse existing tuples (simple regex for pattern matching)
        import re
        tuple_pattern = re.compile(r'\(\s*"([^"]+)"\s*,\s*([^)]+)\s*\)')
        existing_tuples = []
        for match in tuple_pattern.finditer(config_block):
            aten_key = match.group(1)
            func_name = match.group(2).strip()
            existing_tuples.append((aten_key, func_name))

        # Add missing operators (assume aten_key = "op.Tensor" and func_name = "op")
        for op in missing:
            aten_key = f"{op}.Tensor"  # Default assumption
            func_name = op
            existing_tuples.append((aten_key, func_name))

        # Sort alphabetically by aten_key
        existing_tuples.sort(key=lambda x: x[0])

        # Reconstruct _FULL_CONFIG
        item_indent = base_indent + "    "
        new_lines = [f"{base_indent}_FULL_CONFIG = (\n"]
        for aten_key, func_name in existing_tuples:
            new_lines.append(f'{item_indent}("{aten_key}", {func_name}),\n')
        new_lines.append(f"{base_indent})\n")

        # Replace old block
        lines[start_idx:end_idx+1] = new_lines

        return "".join(lines)
