"""Markdown formatter for GitHub PR comments and CLI display."""

from ..models import AssessmentReport, Verdict, RiskSeverity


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


def format_markdown_comment(report: AssessmentReport, commit_sha: str = "") -> str:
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

    lines.extend([
        "---",
        "_Evaluated by [prod-guard](https://github.com) powered by **NVIDIA Nemotron**._",
    ])

    return "\n".join(lines)
