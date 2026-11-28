import pytest
from src.models import (
    AssessmentReport,
    Verdict,
    RiskSeverity,
    RiskCategory,
    BreakingIssue,
    RolloutStep,
    ChangedFile,
    PRContext,
)


def test_assessment_report_valid():
    report = AssessmentReport(
        summary="Test summary",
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
                description="Dropped email column",
                production_failure_scenario="V1 instances crash on SELECT",
                recommended_fix="Use Expand and Contract pattern",
            )
        ],
        safe_rollout_plan=[
            RolloutStep(phase="Phase 1", action="Pre-deploy", is_mandatory=True)
        ],
    )

    assert report.verdict == Verdict.BLOCK
    assert report.overall_risk_score == 90
    assert len(report.breaking_issues) == 1
    assert report.breaking_issues[0].id == "BRK-001"

    # Test JSON serialization and round-trip
    data_json = report.model_dump_json()
    reloaded = AssessmentReport.model_validate_json(data_json)
    assert reloaded.highest_severity == RiskSeverity.CRITICAL
