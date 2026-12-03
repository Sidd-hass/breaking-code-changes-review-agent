import json

from src.analyzer.fix_advisor import FixAdvisor
from src.analyzer.nemotron_client import NemotronClient
from src.analyzer.reviewer import Reviewer, redact_lines
from src.config import Settings
from src.context_enricher import scan_heuristic_hazards
from src.diff_lines import added_lines_by_file
from src.git_diff import parse_unified_diff
from src.github.client import GitHubClient, format_inline_comment
from src.github.formatter import format_markdown_comment
from src.models import FindingKind, PRContext, RiskSeverity, ScanFinding, Verdict
from src.repo_config import GateConfig, RepoConfig
from src.scanners.sarif import load_sarif_dir, number_findings, parse_sarif
from src.scanners.scope import filter_findings

DIFF = """diff --git a/app.py b/app.py
index 1111111..2222222 100644
--- a/app.py
+++ b/app.py
@@ -1,2 +1,5 @@
 import os
+import subprocess
+TOKEN = "ghp_abcdefabcdefabcdefabcdefabcdefabcdef"
+subprocess.call(cmd, shell=True)
 x = 1
diff --git a/requirements.txt b/requirements.txt
index 3333333..4444444 100644
--- a/requirements.txt
+++ b/requirements.txt
@@ -1 +1,2 @@
 flask==2.0.0
+pyyaml==5.3
"""


def sarif_run(tool, rules, results):
    return {"version": "2.1.0", "runs": [{"tool": {"driver": {"name": tool, "rules": rules}}, "results": results}]}


def result(rule_id, uri, line, message, level="error"):
    return {
        "ruleId": rule_id,
        "level": level,
        "message": {"text": message},
        "locations": [{"physicalLocation": {"artifactLocation": {"uri": uri}, "region": {"startLine": line}}}],
    }


SEMGREP = sarif_run(
    "Semgrep OSS",
    [
        {"id": "py.shell-true", "shortDescription": {"text": "Semgrep Finding: py.shell-true"},
         "properties": {"tags": ["security", "CWE-78"]}},
        {"id": "py.dangerous-subprocess", "shortDescription": {"text": "Semgrep Finding: py.dangerous-subprocess"},
         "properties": {"tags": ["security"]}},
        {"id": "py.unused", "shortDescription": {"text": "Semgrep Finding: py.unused"}, "properties": {"tags": []}},
        {"id": "py.old-code", "shortDescription": {"text": "Semgrep Finding: py.old-code"},
         "properties": {"tags": ["security"]}},
    ],
    [
        result("py.shell-true", "/src/app.py", 4,
               "Found subprocess with shell=True. This is dangerous. Use shell=False instead."),
        result("py.dangerous-subprocess", "app.py", 4, "User data reaches subprocess. Ensure input is allow-listed.",
               level="warning"),
        result("py.unused", "app.py", 2, "Unused import 'subprocess'.", level="note"),
        result("py.old-code", "app.py", 1, "Pre-existing issue on an unchanged line."),
    ],
)

TRIVY = sarif_run(
    "Trivy",
    [
        {"id": "CVE-2020-1747", "shortDescription": {"text": "PyYAML: arbitrary command execution"},
         "properties": {"security-severity": "9.8", "tags": ["vulnerability", "security", "CRITICAL"]}},
        {"id": "CVE-2020-14343", "shortDescription": {"text": "PyYAML: incomplete fix"},
         "properties": {"security-severity": "9.8", "tags": ["vulnerability", "security", "CRITICAL"]}},
    ],
    [
        result("CVE-2020-1747", "requirements.txt", 2,
               "Package: pyyaml\nInstalled Version: 5.3\nVulnerability CVE-2020-1747\nSeverity: CRITICAL\nFixed Version: 5.3.1"),
        result("CVE-2020-14343", "requirements.txt", 2,
               "Package: pyyaml\nInstalled Version: 5.3\nVulnerability CVE-2020-14343\nSeverity: CRITICAL\nFixed Version: 5.4"),
    ],
)

GITLEAKS = sarif_run(
    "gitleaks",
    [{"id": "github-pat", "shortDescription": {"text": "GitHub Personal Access Token"}}],
    [result("github-pat", "app.py", 3, "github-pat has detected secret for file app.py.")],
)


def write_sarif(tmp_path):
    for name, doc in (("semgrep", SEMGREP), ("trivy", TRIVY), ("gitleaks", GITLEAKS)):
        (tmp_path / f"{name}.sarif").write_text(json.dumps(doc), encoding="utf-8")
    return str(tmp_path)


def test_parse_and_group(tmp_path):
    findings = load_sarif_dir(write_sarif(tmp_path))
    kinds = {f.kind for f in findings}
    assert kinds == {FindingKind.SECURITY, FindingKind.QUALITY, FindingKind.VULNERABILITY, FindingKind.SECRET}

    # two rules on app.py:4 collapse into one finding, the container prefix is stripped
    line4 = [f for f in findings if f.file_path == "app.py" and f.line == 4]
    assert len(line4) == 1
    assert "py.dangerous-subprocess" in line4[0].description
    assert line4[0].title == "Found subprocess with shell=True"
    assert "shell=False" in line4[0].fix

    # two CVEs in one package -> one finding with one upgrade target covering both
    vulns = [f for f in findings if f.kind == FindingKind.VULNERABILITY]
    assert len(vulns) == 1
    assert vulns[0].severity == RiskSeverity.CRITICAL
    assert vulns[0].fixed_version == "5.4"
    assert "`5.4`" in vulns[0].fix

    secret = next(f for f in findings if f.kind == FindingKind.SECRET)
    assert secret.severity == RiskSeverity.CRITICAL
    assert "rotate" in secret.fix


def test_number_findings_continues_ids():
    a = ScanFinding(id="QUAL-001", kind=FindingKind.QUALITY, source="semgrep", severity=RiskSeverity.LOW,
                    title="a", file_path="x")
    b = ScanFinding(id="", kind=FindingKind.QUALITY, source="ai", severity=RiskSeverity.HIGH, title="b", file_path="x")
    ids = {f.id for f in number_findings([a, b])}
    assert ids == {"QUAL-001", "QUAL-002"}


def test_scope_changed_lines(tmp_path):
    findings = load_sarif_dir(write_sarif(tmp_path))
    added = added_lines_by_file(DIFF)
    assert added == {"app.py": {2, 3, 4}, "requirements.txt": {2}}

    kept = filter_findings(findings, ["app.py", "requirements.txt"], added, ignore_paths=["*.txt"])
    lines = {(f.file_path, f.line) for f in kept}
    assert ("app.py", 1) not in lines           # pre-existing issue on unchanged line dropped
    assert ("app.py", 4) in lines
    assert ("requirements.txt", 2) in lines     # ignore_paths never hides a CVE
    assert any(f.kind == FindingKind.SECRET for f in kept)

    everything = filter_findings(findings, [], {}, ignore_paths=[], scope="all")
    assert len(everything) == len(findings)


def test_heuristics_only_added_lines_with_location():
    diff = """diff --git a/m.sql b/m.sql
--- a/m.sql
+++ b/m.sql
@@ -1,2 +1,2 @@
-ALTER TABLE t DROP COLUMN old_removed_line;
+ALTER TABLE t ADD COLUMN a INT NOT NULL DEFAULT 0;
+ALTER TABLE t ADD COLUMN b INT NOT NULL;
"""
    hits = scan_heuristic_hazards(diff)
    assert len(hits) == 1
    assert hits[0]["file_path"] == "m.sql" and hits[0]["line"] == 2


def test_redact_secret_lines():
    out = redact_lines(DIFF, {("app.py", 3)})
    assert "ghp_" not in out
    assert "+[REDACTED" in out
    assert "+subprocess.call(cmd, shell=True)" in out


def test_gates():
    gates = GateConfig()
    assert gates.blocks("SECRET", "LOW")
    assert gates.blocks("SECURITY", "HIGH") and not gates.blocks("SECURITY", "MEDIUM")
    assert not gates.blocks("QUALITY", "CRITICAL")
    assert GateConfig(quality="MEDIUM").blocks("QUALITY", "HIGH")


def _context():
    files = parse_unified_diff(DIFF)
    return PRContext(title="t", description="[ALLOW-BREAKING-CHANGE]", changed_files=files, raw_diff=DIFF)


def test_reviewer_blocks_on_secret_despite_override(tmp_path):
    settings = Settings(nvidia_api_key="mock")
    reviewer = Reviewer(settings=settings, repo_config=RepoConfig())
    report = reviewer.review_pr(_context(), mock=True, scan_findings=load_sarif_dir(write_sarif(tmp_path)))
    assert report.verdict == Verdict.BLOCK
    assert report.highest_severity == RiskSeverity.CRITICAL
    assert any(f.kind == FindingKind.SECRET for f in report.scan_findings)
    md = format_markdown_comment(report, "abc1234", reviewer.repo_config.gates)
    assert "Leaked Secrets" in md and "How to fix" in md


def test_reviewer_warns_when_gates_relaxed(tmp_path):
    cfg = RepoConfig(gates=GateConfig(secret="NONE", security="NONE", vulnerability="NONE"))
    reviewer = Reviewer(settings=Settings(nvidia_api_key="mock"), repo_config=cfg)
    report = reviewer.review_pr(_context(), mock=True, scan_findings=load_sarif_dir(write_sarif(tmp_path)))
    assert report.verdict == Verdict.WARN


class StubClient(NemotronClient):
    def __init__(self, payload):
        super().__init__(Settings(nvidia_api_key="stub"))
        self.payload = payload
        self.prompts = []

    def call_nvidia_api(self, system_prompt, user_prompt):
        self.prompts.append(user_prompt)
        return "```json\n" + json.dumps(self.payload) + "\n```"


def test_fix_advisor_merges_and_validates():
    finding = ScanFinding(id="SEC-001", kind=FindingKind.SECURITY, source="semgrep", severity=RiskSeverity.HIGH,
                          title="shell", file_path="app.py", line=4, end_line=4, description="d")
    stub = StubClient({
        "fixes": [{"id": "SEC-001", "explanation": "cmd is user input", "fix": "drop shell=True",
                   "suggested_code": "subprocess.call([cmd])"}],
        "quality_issues": [
            {"title": "real", "severity": "MEDIUM", "file_path": "app.py", "line": 2, "end_line": 2,
             "description": "x", "fix": "y", "suggested_code": "import subprocess  # noqa"},
            {"title": "unchanged line", "severity": "LOW", "file_path": "app.py", "line": 1,
             "description": "x", "fix": "y", "suggested_code": "z"},
            {"title": "hallucinated", "severity": "HIGH", "file_path": "nope.py", "line": 1, "description": "x"},
        ],
    })
    quality = FixAdvisor(stub).advise([finding], DIFF, added_lines_by_file(DIFF))
    assert finding.fix == "drop shell=True" and finding.suggested_code == "subprocess.call([cmd])"
    assert "cmd is user input" in finding.description
    titles = {q.title: q for q in quality}
    assert set(titles) == {"real", "unchanged line"}
    assert titles["unchanged line"].line is None and titles["unchanged line"].suggested_code is None
    assert "<untrusted>" in stub.prompts[0]


def test_inline_comments_only_on_added_lines(monkeypatch):
    posted = {}

    class FakeResponse:
        def __init__(self, status, data=None):
            self.status_code, self._data, self.text = status, data, ""

        def json(self):
            return self._data

    class FakeClient:
        def __init__(self, *a, **k):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def get(self, url, params=None):
            return FakeResponse(200, [])

        def post(self, url, json=None):
            posted["body"] = json
            return FakeResponse(200, {})

    monkeypatch.setattr("src.github.client.httpx.Client", FakeClient)
    gh = GitHubClient(token="t", repository="o/r")
    mk = lambda **kw: ScanFinding(source="semgrep", severity=RiskSeverity.HIGH, title="t", file_path="app.py", **kw)
    findings = [
        mk(id="SEC-001", kind=FindingKind.SECURITY, line=4, suggested_code="fixed()"),
        mk(id="SEC-002", kind=FindingKind.SECURITY, line=1),          # unchanged line
        mk(id="SECRET-001", kind=FindingKind.SECRET, line=3),         # never quoted inline
    ]
    n = gh.post_inline_findings(7, "deadbeef", findings, added_lines_by_file(DIFF))
    assert n == 1
    comment = posted["body"]["comments"][0]
    assert comment["line"] == 4 and comment["side"] == "RIGHT"
    assert "```suggestion\nfixed()\n```" in comment["body"]
    assert format_inline_comment(findings[0]).startswith("<!-- prod-guard:")


def test_code_context_stays_inside_workspace(tmp_path, monkeypatch):
    from src.analyzer.fix_advisor import read_code_context, safe_workspace_path

    (tmp_path / "app.py").write_text("a\nb\nc\n", encoding="utf-8")
    outside = tmp_path.parent / "outside-secret.txt"
    outside.write_text("secret\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    assert "b" in read_code_context("app.py", 2, 2)
    assert safe_workspace_path("../outside-secret.txt") is None
    assert safe_workspace_path(str(outside)) is None
    assert read_code_context("/etc/passwd", 1, 1) == ""


def test_review_diff_limits_and_ignores():
    from src.analyzer.reviewer import build_review_diff

    files = parse_unified_diff(DIFF)
    small = build_review_diff(files, 50)
    assert "truncated at 50" in small and "Not reviewed" in small
    assert len(small) < 400

    reviewer = Reviewer(settings=Settings(nvidia_api_key="mock"), repo_config=RepoConfig(ignore_paths=["*"]))
    ctx = PRContext(title="t", changed_files=parse_unified_diff(DIFF), raw_diff=DIFF)
    reviewer.review_pr(ctx, mock=True)
    assert ctx.raw_diff == ""  # every file ignored -> nothing reviewed or uploaded


def test_failed_scanners_are_not_a_clean_scan(tmp_path):
    from src.scanners.sarif import load_scanner_status

    (tmp_path / "scanner-status.txt").write_text("gitleaks=ok\nsemgrep=failed\n", encoding="utf-8")
    warnings = load_scanner_status(str(tmp_path))
    assert warnings == ["semgrep failed"]
    reviewer = Reviewer(settings=Settings(nvidia_api_key="mock"), repo_config=RepoConfig())
    ctx = PRContext(title="t", changed_files=[], raw_diff="+x = 1")
    report = reviewer.review_pr(ctx, mock=True, scan_findings=[], scan_warnings=warnings)
    assert report.verdict == Verdict.WARN
    md = format_markdown_comment(report)
    assert "Not fully scanned" in md and "No new security issues" not in md


def test_retry_on_overloaded(monkeypatch):
    from src.analyzer import nemotron_client as nc

    calls = []

    def flaky(self, s, u):
        calls.append(1)
        if len(calls) < 3:
            raise nc.RetryableAPIError("503 overloaded")
        return "ok"

    monkeypatch.setattr(nc.NemotronClient, "_call_once", flaky)
    monkeypatch.setattr(nc.time, "sleep", lambda s: None)
    assert nc.NemotronClient(Settings(nvidia_api_key="k")).call_nvidia_api("s", "u") == "ok"
    assert len(calls) == 3


def test_semgrep_secret_rules_are_secrets():
    doc = sarif_run(
        "Semgrep OSS",
        [{"id": "generic.secrets.security.detected-generic-api-key.detected-generic-api-key",
          "shortDescription": {"text": "Semgrep Finding: generic api key"}, "properties": {"tags": ["security"]}},
         {"id": "python.lang.security.audit.secretary-pattern", "properties": {"tags": ["security"]}}],
        [result("generic.secrets.security.detected-generic-api-key.detected-generic-api-key", "p.py", 3, "Generic API Key detected"),
         result("python.lang.security.audit.secretary-pattern", "p.py", 5, "Not a secret rule.")],
    )
    kinds = [f.kind for f in parse_sarif(doc)]
    assert kinds == [FindingKind.SECRET, FindingKind.SECURITY]
