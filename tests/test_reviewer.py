import pytest
from src.config import Settings
from src.models import PRContext, Verdict, RiskSeverity
from src.analyzer.reviewer import Reviewer
from src.git_diff import extract_from_diff_file


def test_reviewer_mock_safe():
    settings = Settings(nvidia_api_key="mock", block_on_breaking=True)
    reviewer = Reviewer(settings=settings)

    context = PRContext(
        title="Safe update",
        description="Non-breaking change",
        changed_files=[],
        raw_diff="""+ def helper(): return True""",
    )

    report = reviewer.review_pr(context, mock=True)
    assert report.verdict == Verdict.PASS
    assert report.overall_risk_score <= 20
    assert len(report.breaking_issues) == 0


def test_reviewer_mock_breaking_db(tmp_path):
    settings = Settings(nvidia_api_key="mock", block_on_breaking=True, fail_on_severity="HIGH")
    reviewer = Reviewer(settings=settings)

    diff_path = tmp_path / "breaking.diff"
    diff_path.write_text(
        "ALTER TABLE users DROP COLUMN phone;\nos.environ['SECRET_KEY']",
        encoding="utf-8",
    )
    context = extract_from_diff_file(str(diff_path))

    report = reviewer.review_pr(context, mock=True)
    assert report.verdict == Verdict.BLOCK
    assert report.overall_risk_score >= 80
    assert len(report.breaking_issues) >= 2
