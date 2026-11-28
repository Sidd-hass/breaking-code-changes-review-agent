"""Repository configuration parser (.prod-guard.yml)."""

import os
import fnmatch
from typing import List, Dict, Optional
import yaml
from pydantic import BaseModel, Field


class RepoRules(BaseModel):
    require_rollback_plan: bool = Field(default=False, description="Require a rollback plan in PR description")
    allow_override_token: bool = Field(default=True, description="Allow bypassing block via PR description token")
    override_token: str = Field(default="[ALLOW-BREAKING-CHANGE]", description="Token in PR body to downgrade BLOCK to WARN")


class RepoConfig(BaseModel):
    version: str = "1.0"
    ignore_paths: List[str] = Field(
        default_factory=lambda: [
            "docs/**",
            "tests/**",
            "__tests__/**",
            "*.md",
            "*.txt",
            ".github/**",
            ".vscode/**",
            ".idea/**",
        ]
    )
    rules: RepoRules = Field(default_factory=RepoRules)
    category_thresholds: Dict[str, str] = Field(default_factory=dict)


def load_repo_config(root_dir: Optional[str] = None) -> RepoConfig:
    """Load .prod-guard.yml or .prod-guard.yaml from the project root if it exists."""
    target_dir = root_dir or os.getcwd()
    for filename in (".prod-guard.yml", ".prod-guard.yaml"):
        config_path = os.path.join(target_dir, filename)
        if os.path.exists(config_path):
            try:
                with open(config_path, "r", encoding="utf-8") as f:
                    data = yaml.safe_load(f) or {}
                return RepoConfig.model_validate(data)
            except Exception as e:
                # Fallback to default config on parse error
                pass
    return RepoConfig()


def is_path_ignored(file_path: str, ignore_patterns: List[str]) -> bool:
    """Check if a file path matches any glob ignore pattern."""
    normalized = file_path.replace("\\", "/")
    for pattern in ignore_patterns:
        norm_pattern = pattern.replace("\\", "/")
        if fnmatch.fnmatch(normalized, norm_pattern) or fnmatch.fnmatch(os.path.basename(normalized), norm_pattern):
            return True
    return False
