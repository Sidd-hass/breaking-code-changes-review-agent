import pytest
from src.models import AssessmentReport, Verdict, RiskSeverity, RiskCategory, BreakingIssue, RolloutStep
from src.github.html_report import generate_html_report


def test_generate_html_report():
    report = AssessmentReport(
        summary="Found 1 critical issue in database migration.",
        verdict=Verdict.BLOCK,
        overall_risk_score=90,
        highest_severity=RiskSeverity.CRITICAL,
        breaking_issues=[
            BreakingIssue(
                id="BRK-001",
                title="Dropped column",
                category=RiskCategory.DATABASE_MIGRATION_HAZARD,
                severity=RiskSeverity.CRITICAL,
                file_path="migrations/001.sql",
                description="Column dropped without deprecation",
                production_failure_scenario="Active pods crash on SELECT",
                recommended_fix="Use Expand and Contract pattern",
            )
        ],
        safe_rollout_plan=[
            RolloutStep(phase="Phase 1", action="Pre-deploy column migration", is_mandatory=True)
        ],
        suggested_tests=["Test rollback script"],
        compatibility_matrix={"database_schema": "HAZARD"},
    )

    html = generate_html_report(report, pr_title="Test PR", commit_sha="abcdef123")
    assert "<!DOCTYPE html>" in html
    assert "prod-guard" in html
    assert "BLOCK" in html
    assert "BRK-001" in html
    assert "Dropped column" in html
    assert "Expand and Contract" in html
