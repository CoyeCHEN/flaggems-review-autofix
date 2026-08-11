"""Unit tests for OperatorRegistrationFixer.

Tests based on real corpus cases from PR review comments.
"""

import pytest
from fixers.registration import OperatorRegistrationFixer


@pytest.fixture
def fixer():
    return OperatorRegistrationFixer()


class TestOperatorRegistrationFixer:
    """Test operator registration fixes based on real PR review comments."""

    def test_ops_init_single_missing(self, fixer):
        """Add single missing operator to __all__."""
        case = {
            "subpattern": "operator_registration",
            "body": "新增算子 `foo` 未从 ops package 导出",
            "path": "src/flag_gems/ops/__init__.py",
        }
        content = """__all__ = [
    "add",
    "div",
    "mul",
]
"""
        result = fixer.fix(case, content)

        assert result.applied
        assert result.confidence == 0.85
        assert '"foo"' in result.new_content
        assert result.new_content.count('"foo"') == 1
        # Should be alphabetically sorted
        lines = result.new_content.split('\n')
        all_items = [line.strip().strip('",') for line in lines if '"' in line]
        assert all_items == sorted(all_items)

    def test_ops_init_multiple_missing(self, fixer):
        """Add multiple missing operators to __all__."""
        case = {
            "subpattern": "operator_registration",
            "body": "新增算子 `bar` 和 `baz` 未导出",
            "path": "src/flag_gems/ops/__init__.py",
        }
        content = """__all__ = [
    "add",
]
"""
        result = fixer.fix(case, content)

        assert result.applied
        assert '"bar"' in result.new_content
        assert '"baz"' in result.new_content
        assert "added to __all__: bar, baz" in result.notes[0]

    def test_ops_init_already_exists(self, fixer):
        """Decline when operator already in __all__."""
        case = {
            "subpattern": "operator_registration",
            "body": "算子 `add` 未导出",
            "path": "src/flag_gems/ops/__init__.py",
        }
        content = """__all__ = [
    "add",
    "div",
]
"""
        result = fixer.fix(case, content)

        assert not result.applied
        assert "already in __all__" in result.reason

    def test_ops_init_preserves_format(self, fixer):
        """Preserve multi-line format with proper indentation."""
        case = {
            "subpattern": "operator_registration",
            "body": "算子 `foo` 缺失",
            "path": "src/flag_gems/ops/__init__.py",
        }
        content = """__all__ = [
    "add",
    "div",
]
"""
        result = fixer.fix(case, content)

        assert result.applied
        # Check indentation preserved (4 spaces)
        assert '    "foo",' in result.new_content
        # Check bracket alignment
        assert result.new_content.strip().endswith("]")

    def test_registry_full_config(self, fixer):
        """Add missing operator to _FULL_CONFIG tuple."""
        case = {
            "subpattern": "operator_registration",
            "body": "算子 `foo` 在 _FULL_CONFIG 中缺失",
            "path": "src/flag_gems/__init__.py",
        }
        content = """_FULL_CONFIG = (
    ("add.Tensor", add),
    ("div.Tensor", div),
)
"""
        result = fixer.fix(case, content)

        assert result.applied
        assert result.confidence == 0.80
        assert '"foo.Tensor"' in result.new_content
        assert "added to _FULL_CONFIG: foo" in result.notes[0]

    def test_registry_already_exists(self, fixer):
        """Decline when operator already in _FULL_CONFIG."""
        case = {
            "subpattern": "operator_registration",
            "body": "算子 `add` 缺失",
            "path": "src/flag_gems/__init__.py",
        }
        content = """_FULL_CONFIG = (
    ("add.Tensor", add),
)
"""
        result = fixer.fix(case, content)

        assert not result.applied
        assert "already in _FULL_CONFIG" in result.reason

    def test_cannot_extract_operator_name(self, fixer):
        """Decline when cannot extract operator name from comment."""
        case = {
            "subpattern": "operator_registration",
            "body": "新增算子未注册",
            "path": "src/flag_gems/ops/__init__.py",
        }
        content = """__all__ = ["add"]
"""
        result = fixer.fix(case, content)

        assert not result.applied
        assert "could not identify which operator" in result.reason

    def test_too_many_candidates(self, fixer):
        """Decline when too many operator candidates (ambiguous)."""
        case = {
            "subpattern": "operator_registration",
            "body": "算子 `foo`, `bar`, `baz`, `qux` 需要注册",
            "path": "src/flag_gems/ops/__init__.py",
        }
        content = """__all__ = ["add"]
"""
        result = fixer.fix(case, content)

        assert not result.applied
        assert "too many operator candidates" in result.reason

    def test_file_type_unknown(self, fixer):
        """Decline when file type not recognized."""
        case = {
            "subpattern": "operator_registration",
            "body": "算子 `foo` 缺失",
            "path": "src/flag_gems/ops/foo.py",
        }
        content = """def foo(x):
    return x
"""
        result = fixer.fix(case, content)

        assert not result.applied
        assert "file type not recognized" in result.reason

    def test_yaml_registration(self, fixer):
        """YAML registration currently declined (not yet implemented)."""
        case = {
            "subpattern": "yaml_registration",
            "body": "算子 `foo` 在 operators.yaml 中缺失",
            "path": "conf/operators.yaml",
        }
        content = """- id: add
  for: [add.Tensor]
"""
        result = fixer.fix(case, content)

        assert not result.applied
        # YAML synthesis not yet implemented
        assert "YAML synthesis not yet implemented" in result.reason or "not a list" in result.reason
