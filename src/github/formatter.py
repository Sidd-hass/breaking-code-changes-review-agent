"""Markdown formatter for GitHub PR comments and CLI display."""

from typing import List, Optional

from ..models import AssessmentReport, FindingKind, ScanFinding, Verdict, RiskSeverity
from ..repo_config import GateConfig


def get_verdict_badge(verdict: Verdict) -> str:
    if verdict == Verdict.PASS:
        return "![Verdict: PASS](https://img.shields.io/badge/Production%20Safety-PASS-brightgreen?style=for-the-badge&logo=checkmarx)"
    elif verdict == Verdict.WARN:
        return "![Verdict: WARN](https://img.shields.io/badge/Production%20Safety-WARNING-yellow?style=for-the-badge&logo=alert)"
    else:
        return "![Verdict: BLOCK](https://img.shields.io/badge/Production%20Safety-BLOCKED-red?style=for-the-badge&logo=shield)"


def get_severity_badge(severity: RiskSeverity) -> str:
    colors = {
        RiskSeverity.CRITICAL: "critical",
        RiskSeverity.HIGH: "red",
        RiskSeverity.MEDIUM: "orange",
        RiskSeverity.LOW: "yellow",
        RiskSeverity.NEGLIGIBLE: "blue",
    }
    color = colors.get(severity, "lightgrey")
    return f"`{severity.value}`"


def format_markdown_comment(
    report: AssessmentReport, commit_sha: str = "", gates: Optional[GateConfig] = None
) -> str:
    """Format AssessmentReport into a rich GitHub Pull Request comment."""
    badge = get_verdict_badge(report.verdict)
    commit_str = f" for commit `{commit_sha[:7]}`" if commit_sha else ""

    lines = [
        "<!-- prod-guard-report-anchor -->",
        f"## 🛡️ prod-guard: Production Breaking-Change Assessment{commit_str}",
        "",
        f"{badge} &nbsp; **Risk Score:** `{report.overall_risk_score}/100` &nbsp; **Highest Severity:** `{report.highest_severity.value}`",
        "",
        f"> **Assessment Summary:** {report.summary}",
        "",
        "---",
    ]

    # Compatibility Matrix Table
    if report.compatibility_matrix:
        lines.extend([
            "### 🔄 Live Production Compatibility Matrix",
            "",
            "| Dimension | Status | Description |",
            "| :--- | :--- | :--- |",
        ])
        for dim, status in report.compatibility_matrix.items():
            formatted_dim = dim.replace("_", " ").title()
            icon = "✅" if status in ("COMPATIBLE", "SAFE") else "⚠️" if "WARN" in status or "REQUIRES" in status else "❌"
            lines.append(f"| **{formatted_dim}** | {icon} `{status}` | Evaluated against running prod instances |")
        lines.append("")

    # Breaking Issues Section
    if report.breaking_issues:
        lines.extend([
            f"### 🚨 Detected Production Hazards ({len(report.breaking_issues)})",
            "",
        ])

        for issue in report.breaking_issues:
            sev_icon = "🔴" if issue.severity in (RiskSeverity.CRITICAL, RiskSeverity.HIGH) else "🟡"
            loc = f"`{issue.file_path}`" + (f" ({issue.line_range})" if issue.line_range else "")
            lines.extend([
                f"<details open>",
                f"<summary>{sev_icon} <b>[{issue.id}] {issue.title}</b> — {get_severity_badge(issue.severity)}</summary>",
                "",
                f"- **Location:** {loc}",
                f"- **Category:** `{issue.category.value}`",
                f"- **Problem:** {issue.description}",
                "",
                f"> **💥 Live Production Failure Scenario:**  ",
                f"> {issue.production_failure_scenario}",
                "",
            ])

            if issue.code_snippet:
                lines.extend([
                    "```diff",
                    issue.code_snippet.strip(),
                    "```",
                    "",
                ])

            lines.extend([
                f"**🛠️ Remediation / Zero-Downtime Fix:**  ",
                f"{issue.recommended_fix}",
                "",
                "</details>",
                "",
            ])
    else:
        lines.extend([
            "### ✅ Zero Breaking Changes Detected",
            "This Pull Request introduces no backward-incompatible database migrations, breaking API contract changes, or missing configuration invariants.",
            "",
        ])

    # Safe Rollout Plan
    if report.safe_rollout_plan:
        lines.extend([
            "### 🚀 Safe Zero-Downtime Rollout Guidance",
            "",
        ])
        for step in report.safe_rollout_plan:
            req_tag = "**[MANDATORY]**" if step.is_mandatory else "[Optional]"
            lines.append(f"- {req_tag} **{step.phase}**: {step.action}")
        lines.append("")

    # Suggested Tests
    if report.suggested_tests:
        lines.extend([
            "### 🧪 Recommended Pre-Merge Tests",
            "",
        ])
        for test in report.suggested_tests:
            lines.append(f"- [ ] {test}")
        lines.append("")

    lines.extend(format_scan_findings(report.scan_findings, gates, report.scan_warnings))

    lines.extend([
        "---",
        "_Evaluated by [prod-guard](https://github.com/Sidd-hass/breaking-code-changes-review-agent): "
        "breaking changes, Semgrep (code security), Trivy (dependencies & IaC), Gitleaks (secrets) and AI code review._",
    ])

    body = "\n".join(lines)
    if len(body) > MAX_COMMENT_CHARS:
        body = body[: MAX_COMMENT_CHARS - 300] + (
            "\n\n</details>\n\n> ⚠️ Report truncated (GitHub comment size limit). "
            "See the workflow run summary or the `prod-guard-report` artifact for every finding."
        )
    return body


MAX_COMMENT_CHARS = 60000

KIND_SECTIONS = [
    (FindingKind.SECRET, "🔑 Leaked Secrets"),
    (FindingKind.SECURITY, "🔒 Security Issues"),
    (FindingKind.VULNERABILITY, "📦 Vulnerable Dependencies"),
    (FindingKind.QUALITY, "🧹 Code Quality"),
]

SEVERITY_ICON = {
    RiskSeverity.CRITICAL: "🔴",
    RiskSeverity.HIGH: "🔴",
    RiskSeverity.MEDIUM: "🟠",
    RiskSeverity.LOW: "🟡",
    RiskSeverity.NEGLIGIBLE: "⚪",
}


def _fence(code: str, lang: str = "") -> str:
    fence = "````" if "```" in code else "```"
    return f"{fence}{lang}\n{code.rstrip()}\n{fence}"


def format_scan_findings(
    findings: List[ScanFinding], gates: Optional[GateConfig] = None, warnings: Optional[List[str]] = None
) -> List[str]:
    """Render security / vulnerability / secret / quality findings with fix guidance."""
    header = ["### 🔒 Security, Dependencies, Secrets & Code Quality", ""]
    if warnings:
        header.extend([
            "> ⚠️ **Not fully scanned:** " + "; ".join(warnings)
            + ". Issues those scanners would find are not in this report.",
            "",
        ])
    if not findings:
        if warnings:
            return header + ["No findings from the checks that did run.", ""]
        return header + [
            "✅ No new security issues, vulnerable dependencies, leaked secrets or code-quality problems found in the changed code.",
            "",
        ]

    out: List[str] = header + [
        "| Check | Findings | Blocking |",
        "| :--- | :---: | :---: |",
    ]
    for kind, label in KIND_SECTIONS:
        group = [f for f in findings if f.kind == kind]
        blocking = sum(1 for f in group if gates and gates.blocks(kind.value, f.severity.value))
        out.append(f"| {label} | {len(group)} | {'❌ ' + str(blocking) if blocking else '—'} |")
    out.append("")

    for kind, label in KIND_SECTIONS:
        group = [f for f in findings if f.kind == kind]
        if not group:
            continue
        out.extend([f"#### {label} ({len(group)})", ""])
        for f in group:
            blocks = bool(gates and gates.blocks(kind.value, f.severity.value))
            loc = f"`{f.file_path}`" + (f" line {f.line}" if f.line else "")
            open_attr = " open" if f.severity in (RiskSeverity.CRITICAL, RiskSeverity.HIGH) else ""
            out.extend([
                f"<details{open_attr}>",
                f"<summary>{SEVERITY_ICON.get(f.severity, '⚪')} <b>[{f.id}] {f.title}</b> — `{f.severity.value}`"
                + (" · blocks merge" if blocks else "") + "</summary>",
                "",
                f"- **Location:** {loc}",
                f"- **Found by:** `{f.source}`" + (f" · rule `{f.rule_id}`" if f.rule_id else ""),
            ])
            if f.description:
                out.extend(["", f.description.strip()])
            if f.fix:
                out.extend(["", "**🛠️ How to fix:**", "", f.fix.strip()])
            if f.suggested_code:
                out.extend(["", "**Suggested code:**", "", _fence(f.suggested_code)])
            if f.references:
                out.extend(["", "References: " + ", ".join(f"[link]({r})" for r in f.references[:3])])
            out.extend(["", "</details>", ""])
    return out
