import json

from src.ci.platform import detect_platform
from src.config import Settings
from src.exporters import to_gitlab_code_quality, to_sarif
from src.models import (
    AssessmentReport, BreakingIssue, FindingKind, RiskCategory, RiskSeverity, ScanFinding, Verdict,
)


def test_detect_gitlab():
    p = detect_platform({
        "GITLAB_CI": "true", "CI_MERGE_REQUEST_IID": "12", "CI_MERGE_REQUEST_TARGET_BRANCH_NAME": "develop",
        "CI_MERGE_REQUEST_TITLE": "t", "CI_API_V4_URL": "https://gl/api/v4", "CI_PROJECT_ID": "5",
    })
    assert (p.name, p.pr_number, p.base_branch, p.title) == ("gitlab", 12, "develop", "t")
    assert p.extra["project_id"] == "5"


def test_detect_azure_jenkins_bitbucket_and_override():
    azure = detect_platform({"TF_BUILD": "True", "SYSTEM_PULLREQUEST_TARGETBRANCH": "refs/heads/main",
                             "SYSTEM_PULLREQUEST_PULLREQUESTID": "3"})
    assert (azure.name, azure.base_branch, azure.pr_number) == ("azure", "main", 3)
    jenkins = detect_platform({"JENKINS_URL": "http://j", "CHANGE_TARGET": "release", "CHANGE_ID": "9"})
    assert (jenkins.name, jenkins.base_branch, jenkins.pr_number) == ("jenkins", "release", 9)
    bb = detect_platform({"BITBUCKET_BUILD_NUMBER": "1", "BITBUCKET_PR_DESTINATION_BRANCH": "main"})
    assert (bb.name, bb.base_branch, bb.pr_number) == ("bitbucket", "main", None)
    local = detect_platform({"PROD_GUARD_BASE_BRANCH": "trunk"})
    assert (local.name, local.base_branch) == ("local", "trunk")


def test_detect_github(tmp_path):
    event = tmp_path / "event.json"
    event.write_text(json.dumps({"pull_request": {"number": 4, "title": "x", "body": None,
                                                  "base": {"ref": "main"}, "head": {"sha": "abc"}}}))
    p = detect_platform({"GITHUB_ACTIONS": "true", "GITHUB_EVENT_PATH": str(event)})
    assert (p.name, p.pr_number, p.base_branch, p.head_sha, p.description) == ("github", 4, "main", "abc", "")


def _report():
    return AssessmentReport(
        summary="s", verdict=Verdict.BLOCK, overall_risk_score=90, highest_severity=RiskSeverity.CRITICAL,
        breaking_issues=[BreakingIssue(
            id="BRK-001", title="Dropped column", category=RiskCategory.DATABASE_MIGRATION_HAZARD,
            severity=RiskSeverity.CRITICAL, file_path="m.sql", line_range="L3", description="d",
            production_failure_scenario="p", recommended_fix="f")],
        scan_findings=[
            ScanFinding(id="SEC-001", kind=FindingKind.SECURITY, source="semgrep", rule_id="py.shell",
                        severity=RiskSeverity.HIGH, title="shell", file_path="app.py", line=7, fix="no shell"),
            ScanFinding(id="QUAL-001", kind=FindingKind.QUALITY, source="ai", severity=RiskSeverity.LOW,
                        title="nit", file_path="N/A"),
        ],
    )


def test_sarif_export():
    sarif = to_sarif(_report(), "1.3.0")
    results = sarif["runs"][0]["results"]
    assert len(results) == 2  # file-less finding dropped
    assert results[0]["locations"][0]["physicalLocation"]["region"]["startLine"] == 3
    assert {r["level"] for r in results} == {"error"}
    assert sarif["runs"][0]["tool"]["driver"]["version"] == "1.3.0"


def test_gitlab_code_quality_export():
    issues = to_gitlab_code_quality(_report())
    assert [i["severity"] for i in issues] == ["critical", "major"]
    assert issues[1]["location"] == {"path": "app.py", "lines": {"begin": 7}}
    assert len({i["fingerprint"] for i in issues}) == 2


def test_llm_settings_provider_agnostic(monkeypatch):
    for var in ("LLM_API_KEY", "LLM_BASE_URL", "LLM_MODEL", "LLM_REASONING_EFFORT",
                "NVIDIA_API_KEY", "NVIDIA_BASE_URL", "NVIDIA_MODEL", "NVIDIA_REASONING_EFFORT", "OPENAI_API_KEY"):
        monkeypatch.delenv(var, raising=False)
    default = Settings()
    assert default.nvidia_base_url.startswith("https://integrate.api.nvidia.com") and default.reasoning_effort == "low"

    monkeypatch.setenv("NVIDIA_API_KEY", "old")
    monkeypatch.setenv("LLM_API_KEY", "new")
    monkeypatch.setenv("LLM_BASE_URL", "https://api.openai.com/v1")
    monkeypatch.setenv("LLM_MODEL", "gpt-4.1")
    monkeypatch.setenv("NVIDIA_MODEL", "")  # empty = unset, as Actions passes it
    s = Settings()
    assert (s.nvidia_api_key, s.nvidia_model) == ("new", "gpt-4.1")
    assert s.reasoning_effort == ""  # not sent to non-NVIDIA providers unless asked
    monkeypatch.setenv("LLM_REASONING_EFFORT", "medium")
    assert Settings().reasoning_effort == "medium"
