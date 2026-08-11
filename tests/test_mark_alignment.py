"""Unit tests for MarkAlignmentFixer.

Tests based on real corpus cases from PR review comments.
"""

import pytest
from fixers.mark_alignment import MarkAlignmentFixer


@pytest.fixture
def fixer():
    return MarkAlignmentFixer()


class TestMarkAlignmentFixer:
    """Test mark alignment fixes based on real PR review comments."""

    def test_pr3522_use_pattern(self, fixer):
        """PR#3522: 'use fmax_out pls' pattern."""
        case = {
            "subpattern": "mark_alignment",
            "body": "incorrect mark name, use fmax_out pls",
            "path": "tests/test_fmax.py",
        }
        content = """import pytest
import torch

@pytest.mark.fmax
def test_fmax_out():
    pass
"""
        result = fixer.fix(case, content)

        assert result.applied
        assert result.confidence == 0.9
        assert "@pytest.mark.fmax_out" in result.new_content
        assert "@pytest.mark.fmax\n" not in result.new_content
        assert "renamed mark fmax → fmax_out" in result.notes[0]

    def test_pr3699_kernel_is_pattern(self, fixer):
        """PR#3699: 'kernel is xxx, mark is yyy' pattern."""
        case = {
            "subpattern": "mark_alignment",
            "body": "kernel name is not aligned; kernel is special_modified_bessel_k0, mark is special_modified_bessel_k0_out",
            "path": "tests/test_special.py",
        }
        content = """@pytest.mark.special_modified_bessel_k0_out
def test_special_modified_bessel_k0():
    result = flag_gems.special_modified_bessel_k0(x)
"""
        result = fixer.fix(case, content)

        assert result.applied
        assert "@pytest.mark.special_modified_bessel_k0\n" in result.new_content
        assert "special_modified_bessel_k0_out" not in result.new_content

    def test_pr4306_decorator_in_comment(self, fixer):
        """PR#4306: Full decorator syntax in comment."""
        case = {
            "subpattern": "mark_alignment",
            "body": "This has to be @pytest.mark.lt_scalar_, or else we will conclude that lt_scalar_ is missing",
            "path": "tests/test_comparison.py",
        }
        content = """@pytest.mark.lt
def test_lt_scalar_():
    pass
"""
        result = fixer.fix(case, content)

        assert result.applied
        assert "@pytest.mark.lt_scalar_" in result.new_content
        assert result.notes[0] == "renamed mark lt → lt_scalar_ (1 occurrences)"

    def test_multiple_marks_in_file(self, fixer):
        """When file has multiple marks, pick the most similar one."""
        case = {
            "subpattern": "mark_alignment",
            "body": "use add_scalar pls",
            "path": "tests/test_arithmetic.py",
        }
        content = """@pytest.mark.add
def test_add():
    pass

@pytest.mark.add_tensor
def test_add_tensor():
    pass

@pytest.mark.add_
def test_add_scalar():
    # This mark should be add_scalar, not add_
    pass
"""
        result = fixer.fix(case, content)

        assert result.applied
        # Should replace 'add_' (most similar to 'add_scalar') with 'add_scalar'
        assert "@pytest.mark.add_scalar" in result.new_content
        assert result.new_content.count("@pytest.mark.add_scalar") == 1

    def test_already_correct(self, fixer):
        """When mark already matches, decline the fix."""
        case = {
            "subpattern": "mark_alignment",
            "body": "use fmax_out pls",
            "path": "tests/test_fmax.py",
        }
        content = """@pytest.mark.fmax_out
def test_fmax_out():
    pass
"""
        result = fixer.fix(case, content)

        assert not result.applied
        assert "already correct" in result.reason

    def test_no_marks_in_file(self, fixer):
        """When file has no pytest marks, decline."""
        case = {
            "subpattern": "mark_alignment",
            "body": "use foo pls",
            "path": "tests/test_foo.py",
        }
        content = """import torch

def test_foo():
    pass
"""
        result = fixer.fix(case, content)

        assert not result.applied
        assert "no pytest marks found" in result.reason

    def test_cannot_extract_correct_name(self, fixer):
        """When reviewer comment doesn't contain extractable name, decline."""
        case = {
            "subpattern": "mark_alignment",
            "body": "The mark name is wrong",
            "path": "tests/test_foo.py",
        }
        content = """@pytest.mark.foo
def test_foo():
    pass
"""
        result = fixer.fix(case, content)

        assert not result.applied
        assert "could not extract the correct mark name" in result.reason

    def test_backtick_quoted_name(self, fixer):
        """Pattern with backtick-quoted mark name."""
        case = {
            "subpattern": "mark_alignment",
            "body": "the mark should be `div_scalar` not div",
            "path": "tests/test_div.py",
        }
        content = """@pytest.mark.div
def test_div_scalar():
    pass
"""
        result = fixer.fix(case, content)

        assert result.applied
        assert "@pytest.mark.div_scalar" in result.new_content

    def test_should_be_pattern(self, fixer):
        """Pattern with 'should be xxx'."""
        case = {
            "subpattern": "mark_alignment",
            "body": "mark should be greater_equal not greater",
            "path": "tests/test_comparison.py",
        }
        content = """@pytest.mark.greater
def test_greater_equal():
    pass
"""
        result = fixer.fix(case, content)

        assert result.applied
        assert "@pytest.mark.greater_equal" in result.new_content
