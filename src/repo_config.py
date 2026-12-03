"""Repository configuration parser (.prod-guard.yml)."""

import os
import fnmatch
from typing import List, Dict, Optional
import logging
import yaml
from pydantic import BaseModel, Field

logger = logging.getLogger(__name__)


class RepoRules(BaseModel):
    require_rollback_plan: bool = Field(default=False, description="Require a rollback plan in PR description")
    allow_override_token: bool = Field(default=True, description="Allow bypassing block via PR description token")
    override_token: str = Field(default="[ALLOW-BREAKING-CHANGE]", description="Token in PR body to downgrade BLOCK to WARN")


SEVERITY_RANK = {"NEGLIGIBLE": 0, "LOW": 1, "MEDIUM": 2, "HIGH": 3, "CRITICAL": 4}


class GateConfig(BaseModel):
    """Lowest severity of each finding type that fails the check. "NONE" = report only, never block."""
    security: str = "HIGH"
    vulnerability: str = "CRITICAL"
    secret: str = "LOW"
    quality: str = "NONE"

    def blocks(self, kind: str, severity: str) -> bool:
        threshold = getattr(self, kind.lower(), "NONE").upper()
        if threshold not in SEVERITY_RANK:
            return False
        return SEVERITY_RANK.get(severity.upper(), 0) >= SEVERITY_RANK[threshold]


class ScanConfig(BaseModel):
    """Security / vulnerability / secret / quality scanning options."""
    # changed_lines: only findings on lines the PR adds (dependency CVEs: manifests the PR changes)
    # changed_files: anything in a file the PR touches
    # all: everything the scanners find in the repo
    scope: str = "changed_lines"
    ai_fix_suggestions: bool = True   # ask the model for an explanation + code fix per finding
    ai_quality_review: bool = True    # ask the model for bugs / maintainability issues in the diff
    max_ai_findings: int = 25         # cap on findings sent to the model for fix suggestions
    inline_comments: bool = True      # post findings as review comments on the PR lines
    max_inline_comments: int = 30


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
    gates: GateConfig = Field(default_factory=GateConfig)
    scan: ScanConfig = Field(default_factory=ScanConfig)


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
                logger.warning(f"Ignoring invalid {filename} ({e}); using default settings.")
    return RepoConfig()


def is_path_ignored(file_path: str, ignore_patterns: List[str]) -> bool:
    """Check if a file path matches any glob ignore pattern."""
    normalized = file_path.replace("\\", "/")
    for pattern in ignore_patterns:
        norm_pattern = pattern.replace("\\", "/")
        if fnmatch.fnmatch(normalized, norm_pattern) or fnmatch.fnmatch(os.path.basename(normalized), norm_pattern):
            return True
    return False
