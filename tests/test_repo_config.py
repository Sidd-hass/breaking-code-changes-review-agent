import pytest
from src.repo_config import is_path_ignored, RepoConfig


def test_is_path_ignored():
    patterns = ["docs/**", "tests/**", "*.md"]
    assert is_path_ignored("docs/guide.html", patterns) is True
    assert is_path_ignored("tests/test_app.py", patterns) is True
    assert is_path_ignored("README.md", patterns) is True
    assert is_path_ignored("src/api/routes.py", patterns) is False
    assert is_path_ignored("migrations/001.sql", patterns) is False
