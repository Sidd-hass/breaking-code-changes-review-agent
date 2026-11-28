import pytest
from src.models import AssessmentReport, Verdict, RiskSeverity, RiskCategory, BreakingIssue, RolloutStep
from src.github.formatter import format_markdown_comment


def test_format_markdown_comment():
    report = AssessmentReport(
        summary="A critical breaking database migration was detected.",
        verdict=Verdict.BLOCK,
        overall_risk_score=95,
        highest_severity=RiskSeverity.CRITICAL,
        breaking_issues=[
            BreakingIssue(
                id="BRK-001",
                title="Dropped Column in Orders Table",
                category=RiskCategory.DATABASE_MIGRATION_HAZARD,
                severity=RiskSeverity.CRITICAL,
                file_path="migrations/001.sql",
                line_range="L3",
                code_snippet="ALTER TABLE orders DROP COLUMN user_email;",
                description="Column dropped without prior deprecation phase.",
                production_failure_scenario="V1 pods will crash when querying user_email during rolling deploy.",
                recommended_fix="Follow Expand and Contract pattern.",
            )
        ],
        safe_rollout_plan=[
            RolloutStep(phase="Phase 1", action="Deploy code ignoring column", is_mandatory=True)
        ],
        suggested_tests=["Test rollback script against staging database."],
        compatibility_matrix={"database_schema": "HAZARD"},
    )

    md = format_markdown_comment(report, commit_sha="abc1234")
    assert "<!-- prod-guard-report-anchor -->" in md
    assert "Production%20Safety-BLOCKED" in md
    assert "BRK-001" in md
    assert "Dropped Column in Orders Table" in md
    assert "Live Production Failure Scenario" in md
    assert "Safe Zero-Downtime Rollout Guidance" in md
