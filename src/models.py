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


class FindingKind(str, Enum):
    SECURITY = "SECURITY"            # SAST: injection, XSS, insecure crypto, IaC misconfig...
    VULNERABILITY = "VULNERABILITY"  # known CVE in a dependency
    SECRET = "SECRET"                # leaked credential / key
    QUALITY = "QUALITY"              # bugs, maintainability, error handling


class ScanFinding(BaseModel):
    """A security, vulnerability, secret or code-quality finding with fix guidance."""
    id: str = Field(description="Unique short identifier, e.g. SEC-001")
    kind: FindingKind
    source: str = Field(description="Tool that produced it: semgrep, trivy, gitleaks, ai")
    rule_id: Optional[str] = None
    severity: RiskSeverity
    title: str
    file_path: str
    line: Optional[int] = None
    end_line: Optional[int] = None
    description: str = ""
    fix: str = Field(default="", description="How to fix it, in plain language")
    suggested_code: Optional[str] = Field(
        default=None, description="Replacement code for the flagged lines, used as a GitHub suggestion"
    )
    references: List[str] = Field(default_factory=list)
    # Dependency vulnerabilities only
    package: Optional[str] = None
    installed_version: Optional[str] = None
    fixed_version: Optional[str] = None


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
    scan_findings: List[ScanFinding] = Field(
        default_factory=list,
        description="Security, dependency vulnerability, secret and code-quality findings",
    )
    scan_warnings: List[str] = Field(
        default_factory=list,
        description="Scanners that failed or did not run, so an empty result is not mistaken for a clean scan",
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
