"""Machine-readable report formats for CI systems: SARIF and GitLab Code Quality."""

import hashlib
import json
import re
from typing import Dict, List

from .models import AssessmentReport, RiskSeverity

SARIF_LEVEL = {
    RiskSeverity.CRITICAL: "error",
    RiskSeverity.HIGH: "error",
    RiskSeverity.MEDIUM: "warning",
    RiskSeverity.LOW: "note",
    RiskSeverity.NEGLIGIBLE: "note",
}
SECURITY_SEVERITY = {"CRITICAL": "9.5", "HIGH": "7.5", "MEDIUM": "5.0", "LOW": "2.0", "NEGLIGIBLE": "0.5"}
GITLAB_SEVERITY = {"CRITICAL": "critical", "HIGH": "major", "MEDIUM": "minor", "LOW": "info", "NEGLIGIBLE": "info"}


def _rows(report: AssessmentReport) -> List[Dict]:
    """Breaking issues and scanner findings as one flat list."""
    rows = []
    for i in report.breaking_issues:
        line = re.match(r"L(\d+)", i.line_range or "")
        rows.append({
            "id": i.id, "rule": f"breaking/{i.category.value.lower()}", "title": i.title,
            "severity": i.severity, "path": i.file_path, "line": int(line.group(1)) if line else None,
            "message": f"{i.description}\n\nFailure scenario: {i.production_failure_scenario}\n\nFix: {i.recommended_fix}",
        })
    for f in report.scan_findings:
        rows.append({
            "id": f.id, "rule": f"{f.kind.value.lower()}/{f.rule_id or f.source}", "title": f.title,
            "severity": f.severity, "path": f.file_path, "line": f.line,
            "message": f"{f.description}\n\nFix: {f.fix}" if f.fix else f.description,
        })
    return [r for r in rows if r["path"] and r["path"] not in ("N/A", "See diff")]


def to_sarif(report: AssessmentReport, version: str) -> Dict:
    rows = _rows(report)
    rules = {}
    results = []
    for r in rows:
        rules.setdefault(r["rule"], {
            "id": r["rule"],
            "shortDescription": {"text": r["title"][:200]},
            "properties": {"security-severity": SECURITY_SEVERITY[r["severity"].value]},
        })
        region = {"startLine": r["line"]} if r["line"] else {"startLine": 1}
        results.append({
            "ruleId": r["rule"],
            "level": SARIF_LEVEL[r["severity"]],
            "message": {"text": f"[{r['id']}] {r['title']}\n\n{r['message']}"[:4000]},
            "locations": [{"physicalLocation": {"artifactLocation": {"uri": r["path"]}, "region": region}}],
        })
    return {
        "$schema": "https://json.schemastore.org/sarif-2.1.0.json",
        "version": "2.1.0",
        "runs": [{
            "tool": {"driver": {
                "name": "prod-guard", "version": version,
                "informationUri": "https://github.com/Sidd-hass/breaking-code-changes-review-agent",
                "rules": list(rules.values()),
            }},
            "results": results,
        }],
    }


def to_gitlab_code_quality(report: AssessmentReport) -> List[Dict]:
    """GitLab Code Quality format: shown in the merge request widget and diff."""
    issues = []
    seen: Dict[str, int] = {}
    for r in _rows(report):
        # Stable across runs (no IDs or line numbers, which shift), but distinct for repeated
        # identical findings in one file via an occurrence counter
        key = f"{r['rule']}|{r['path']}|{r['title']}"
        seen[key] = seen.get(key, 0) + 1
        fingerprint = hashlib.sha256(f"{key}|{seen[key]}".encode("utf-8")).hexdigest()
        issues.append({
            "description": f"[{r['id']}] {r['title']}",
            "check_name": r["rule"],
            "fingerprint": fingerprint,
            "severity": GITLAB_SEVERITY[r["severity"].value],
            "location": {"path": r["path"], "lines": {"begin": r["line"] or 1}},
        })
    return issues


def write_json(path: str, data) -> None:
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
