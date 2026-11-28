"""Data models and schemas for prod-guard evaluation."""

from enum import Enum
from typing import List, Optional, Dict
from pydantic import BaseModel, Field


class RiskSeverity(str, Enum):
    CRITICAL = "CRITICAL"
    HIGH = "HIGH"
    MEDIUM = "MEDIUM"
    LOW = "LOW"
    NEGLIGIBLE = "NEGLIGIBLE"


class RiskCategory(str, Enum):
    API_CONTRACT_BREAK = "API_CONTRACT_BREAK"
    DATABASE_MIGRATION_HAZARD = "DATABASE_MIGRATION_HAZARD"
    ROLLING_DEPLOYMENT_RACE = "ROLLING_DEPLOYMENT_RACE"
    CONFIG_OR_ENV_MISSING = "CONFIG_OR_ENV_MISSING"
    STATE_OR_QUEUE_DESYNC = "STATE_OR_QUEUE_DESYNC"
    RESOURCE_OR_PERFORMANCE = "RESOURCE_OR_PERFORMANCE"
    GENERAL_REGRESSION = "GENERAL_REGRESSION"


class Verdict(str, Enum):
    PASS = "PASS"
    WARN = "WARN"
    BLOCK = "BLOCK"


class BreakingIssue(BaseModel):
    """Detailed information on a specific breaking change or hazard."""
    id: str = Field(description="Unique short identifier, e.g. BRK-001")
    title: str = Field(description="Concise summary of the risk")
    category: RiskCategory = Field(description="Risk category classification")
    severity: RiskSeverity = Field(description="Severity assessment")
    file_path: str = Field(description="Path to the file containing the risk")
    line_range: Optional[str] = Field(default=None, description="e.g. 'L45-L62' or 'L120'")
    code_snippet: Optional[str] = Field(default=None, description="Problematic diff or code snippet")
    description: str = Field(description="In-depth explanation of what changed")
    production_failure_scenario: str = Field(
        description="Concrete explanation of how and when this breaks in a live production environment (e.g. during rolling deployment, under traffic, or on container start)"
    )
    recommended_fix: str = Field(
        description="Actionable remediation, code changes, or zero-downtime rollout pattern (e.g. Expand and Contract)"
    )


class RolloutStep(BaseModel):
    phase: str = Field(description="e.g. 'Phase 1: Pre-Deploy', 'Phase 2: Rolling Deploy', 'Phase 3: Post-Deploy'")
    action: str = Field(description="Required operational action")
    is_mandatory: bool = Field(default=True, description="Whether skipping this causes an outage")


class AssessmentReport(BaseModel):
    """Full structured evaluation returned by the AI agent."""
    summary: str = Field(description="High-level assessment summary in 2-4 sentences")
    verdict: Verdict = Field(description="Final verdict: PASS, WARN, or BLOCK")
    overall_risk_score: int = Field(ge=0, le=100, description="Risk score from 0 (completely safe) to 100 (critical outage)")
    highest_severity: RiskSeverity = Field(description="Highest severity among identified risks")
    breaking_issues: List[BreakingIssue] = Field(default_factory=list, description="List of detected production breaking hazards")
    safe_rollout_plan: List[RolloutStep] = Field(
        default_factory=list,
        description="Step-by-step zero-downtime deployment guidance if applicable"
    )
    suggested_tests: List[str] = Field(
        default_factory=list,
        description="Recommended integration, migration, or load tests to verify before deploy"
    )
    compatibility_matrix: Dict[str, str] = Field(
        default_factory=dict,
        description="Dict summarizing compatibility status across: API Clients, Database Schema, In-Flight Tasks, Rolling Pods"
    )


class ChangedFile(BaseModel):
    path: str
    status: str = "modified"  # added, modified, deleted, renamed
    additions: int = 0
    deletions: int = 0
    patch: Optional[str] = None
    file_category: Optional[str] = None  # migration, api, config, business_logic, test


class PRContext(BaseModel):
    """Context gathered about the Pull Request."""
    pr_number: Optional[int] = None
    title: str = "Local or Manual Diff"
    description: Optional[str] = ""
    author: Optional[str] = "developer"
    base_branch: str = "main"
    head_branch: str = "feature"
    changed_files: List[ChangedFile] = Field(default_factory=list)
    raw_diff: str = ""
    total_additions: int = 0
    total_deletions: int = 0
