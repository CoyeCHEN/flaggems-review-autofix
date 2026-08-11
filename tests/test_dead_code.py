"""Unit tests for DeadCodeFixer."""

import pytest

from fixers.dead_code import DeadCodeFixer


class TestDeadCodeFixer:
    """Test cases for dead code removal."""

    def setup_method(self):
        """Initialize fixer instance."""
        self.fixer = DeadCodeFixer()

    def test_remove_single_import(self):
        """Remove unused import statement."""
        case = {
            "body": "Remove this import, it's not used",
            "diff_hunk": "+import unused_module\n",
        }
        content = "import torch\nimport unused_module\nimport flag_gems\n"

        result = self.fixer.fix(case, content)

        assert result.applied
        assert result.confidence == 0.80
        assert "import unused_module" not in result.new_content
        assert "import torch" in result.new_content
        assert "import flag_gems" in result.new_content

    def test_remove_if_main_block(self):
        """Remove if __name__ == '__main__': block."""
        case = {
            "body": 'remove `if __name__ == "__main__":`',
            "diff_hunk": '+if __name__ == "__main__":\n',
        }
        content = 'def foo():\n    pass\n\nif __name__ == "__main__":\n    foo()\n'

        result = self.fixer.fix(case, content)

        assert result.applied
        assert result.confidence == 0.80
        assert 'if __name__ == "__main__":' not in result.new_content
        assert "def foo():" in result.new_content

    def test_remove_unused_variable(self):
        """Remove unused variable assignment."""
        case = {
            "body": "_num_pid_m is computed but never used",
            "diff_hunk": "+    _num_pid_m = tl.program_id(0)\n",
        }
        content = "def kernel():\n    _num_pid_m = tl.program_id(0)\n    x = tl.load(ptr)\n"

        result = self.fixer.fix(case, content)

        assert result.applied
        assert "_num_pid_m" not in result.new_content
        assert "x = tl.load(ptr)" in result.new_content

    def test_remove_comment(self):
        """Remove unnecessary comment."""
        case = {
            "body": "Remove this debug comment",
            "diff_hunk": "+    # DEBUG: this is for testing\n",
        }
        content = "def foo():\n    # DEBUG: this is for testing\n    return 42\n"

        result = self.fixer.fix(case, content)

        assert result.applied
        assert "DEBUG" not in result.new_content
        assert "return 42" in result.new_content

    def test_remove_empty_line(self):
        """Remove unnecessary empty line."""
        case = {
            "body": "Remove this empty line",
            "diff_hunk": "+\n",
        }
        content = "def foo():\n    pass\n\n\ndef bar():\n    pass\n"

        result = self.fixer.fix(case, content)

        assert result.applied
        # Should remove one empty line
        assert result.new_content.count('\n\n') < content.count('\n\n')

    def test_no_removal_intent(self):
        """Decline when comment doesn't indicate removal."""
        case = {
            "body": "This function looks good",
            "diff_hunk": "+import foo\n",
        }
        content = "import foo\n"

        result = self.fixer.fix(case, content)

        assert not result.applied
        assert "no clear removal intent" in result.reason

    def test_no_diff_hunk(self):
        """Decline when diff_hunk is missing."""
        case = {
            "body": "Remove this dead code",
            "diff_hunk": "",
        }
        content = "import foo\n"

        result = self.fixer.fix(case, content)

        assert not result.applied
        assert "no diff_hunk" in result.reason

    def test_unsafe_pattern(self):
        """Decline when pattern is not in safe removal list."""
        case = {
            "body": "Remove this useless function",
            "diff_hunk": "+def useless_func():\n+    return 42\n",
        }
        content = "def useless_func():\n    return 42\n"

        result = self.fixer.fix(case, content)

        assert not result.applied
        assert "not in safe removal patterns" in result.reason

    def test_line_not_found(self):
        """Decline when target line not in content."""
        case = {
            "body": "Remove this import",
            "diff_hunk": "+import nonexistent\n",
        }
        content = "import torch\nimport flag_gems\n"

        result = self.fixer.fix(case, content)

        assert not result.applied
        assert "not found in content" in result.reason

    def test_multiple_lines_removal(self):
        """Remove multiple lines at once."""
        case = {
            "body": "Remove these unused imports and empty line",
            "diff_hunk": "+import unused1\n+import unused2\n+\n",
        }
        content = "import torch\nimport unused1\nimport unused2\n\nimport flag_gems\n"

        result = self.fixer.fix(case, content)

        assert result.applied
        assert "unused1" not in result.new_content
        assert "unused2" not in result.new_content
        assert "import torch" in result.new_content
        assert "import flag_gems" in result.new_content
        assert "removed 4 dead code line(s)" in result.notes[0]
