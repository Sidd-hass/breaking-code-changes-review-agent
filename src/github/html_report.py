"""Standalone HTML report for prod-guard results.

Everything that comes from the PR, the scanners or the model is HTML-escaped: PR titles,
diffs and model output are untrusted and the report is opened in a browser.
"""

from datetime import datetime, timezone
from html import escape
from typing import List

from ..models import AssessmentReport, FindingKind, RiskSeverity, ScanFinding, Verdict

KIND_LABELS = [
    (FindingKind.SECRET, "🔑 Leaked Secrets"),
    (FindingKind.SECURITY, "🔒 Security Issues"),
    (FindingKind.VULNERABILITY, "📦 Vulnerable Dependencies"),
    (FindingKind.QUALITY, "🧹 Code Quality"),
]


def _e(value) -> str:
    return escape(str(value or ""), quote=True)


def _severity_classes(severity: RiskSeverity) -> str:
    if severity in (RiskSeverity.CRITICAL, RiskSeverity.HIGH):
        return "text-red-500 border-red-500/30 bg-red-500/10"
    if severity == RiskSeverity.MEDIUM:
        return "text-amber-500 border-amber-500/30 bg-amber-500/10"
    return "text-gray-400 border-gray-600/40 bg-gray-700/20"


def _paragraphs(text: str) -> str:
    return "<br>".join(_e(line) for line in (text or "").strip().splitlines())


def _finding_card(f: ScanFinding) -> str:
    loc = _e(f.file_path) + (f":{f.line}" if f.line else "")
    code = (
        f'<pre class="mt-3 bg-gray-950 rounded-lg p-3 border border-gray-800 text-xs overflow-x-auto text-emerald-300"><code>{_e(f.suggested_code)}</code></pre>'
        if f.suggested_code else ""
    )
    fix = (
        f"""<div class="mt-3 bg-emerald-950/20 border border-emerald-900/30 rounded-lg p-3.5">
              <div class="text-xs font-semibold uppercase tracking-wider text-emerald-400 mb-1">🛠️ How to fix</div>
              <p class="text-sm text-emerald-200/90 leading-relaxed">{_paragraphs(f.fix)}</p>{code}
            </div>"""
        if f.fix or code else ""
    )
    return f"""
        <div class="p-5 bg-gray-900 border border-gray-800 rounded-xl mb-3">
            <div class="flex flex-wrap items-center gap-2 mb-2">
                <span class="px-2 py-0.5 text-xs font-semibold rounded-md border {_severity_classes(f.severity)}">{_e(f.severity.value)}</span>
                <span class="text-xs font-mono text-cyan-400 bg-cyan-950/60 px-2 py-0.5 rounded border border-cyan-800/40">{_e(f.id)}</span>
                <h3 class="text-sm font-bold text-gray-100">{_e(f.title)}</h3>
            </div>
            <div class="text-xs text-gray-400 font-mono mb-2">{loc} · {_e(f.source)}{' · ' + _e(f.rule_id) if f.rule_id else ''}</div>
            <p class="text-sm text-gray-300">{_paragraphs(f.description)}</p>
            {fix}
        </div>"""


def _findings_section(findings: List[ScanFinding], warnings: List[str]) -> str:
    warn_html = (
        f'<div class="p-4 mb-4 rounded-xl border border-amber-800/50 bg-amber-950/30 text-sm text-amber-200">⚠️ Not fully scanned: {_e("; ".join(warnings))}</div>'
        if warnings else ""
    )
    if not findings:
        body = '<div class="p-6 text-center bg-gray-900 border border-gray-800 rounded-xl text-sm text-gray-300">No security, dependency, secret or code-quality findings in the changed code.</div>'
        return warn_html + body
    parts = [warn_html]
    for kind, label in KIND_LABELS:
        group = [f for f in findings if f.kind == kind]
        if group:
            parts.append(f'<h3 class="text-sm font-bold text-gray-200 mt-4 mb-2">{label} ({len(group)})</h3>')
            parts.extend(_finding_card(f) for f in group)
    return "".join(parts)


def generate_html_report(report: AssessmentReport, pr_title: str = "", commit_sha: str = "") -> str:
    """Generate a self-contained, responsive HTML report."""
    verdict_colors = {
        Verdict.PASS: {"badge": "bg-emerald-100 text-emerald-800", "text": "text-emerald-500"},
        Verdict.WARN: {"badge": "bg-amber-100 text-amber-800", "text": "text-amber-500"},
        Verdict.BLOCK: {"badge": "bg-rose-100 text-rose-800", "text": "text-rose-500"},
    }
    v_style = verdict_colors.get(report.verdict, verdict_colors[Verdict.WARN])
    generated_at = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")

    issues_html = ""
    for issue in report.breaking_issues:
        snippet = (
            f'<pre class="mt-3 bg-gray-950 rounded-lg p-3 border border-gray-800 text-xs overflow-x-auto text-gray-300"><code>{_e(issue.code_snippet)}</code></pre>'
            if issue.code_snippet else ""
        )
        issues_html += f"""
        <div class="p-6 bg-gray-900 border border-gray-800 rounded-xl mb-4">
            <div class="flex flex-wrap items-center justify-between gap-2 mb-3">
                <div class="flex items-center gap-3">
                    <span class="px-2.5 py-1 text-xs font-semibold rounded-md border {_severity_classes(issue.severity)}">{_e(issue.severity.value)}</span>
                    <span class="text-xs font-mono text-cyan-400 bg-cyan-950/60 px-2 py-0.5 rounded border border-cyan-800/40">{_e(issue.id)}</span>
                    <h3 class="text-base font-bold text-gray-100">{_e(issue.title)}</h3>
                </div>
                <span class="text-xs text-gray-400 font-mono">{_e(issue.file_path)} {_e(issue.line_range)}</span>
            </div>
            <p class="text-sm text-gray-300 mb-3">{_paragraphs(issue.description)}</p>
            <div class="bg-rose-950/30 border border-rose-900/40 rounded-lg p-3.5 mb-3">
                <div class="text-xs font-semibold uppercase tracking-wider text-rose-400 mb-1">💥 Live Production Failure Scenario</div>
                <p class="text-sm text-rose-200/90 leading-relaxed">{_paragraphs(issue.production_failure_scenario)}</p>
            </div>
            {snippet}
            <div class="mt-3 bg-emerald-950/20 border border-emerald-900/30 rounded-lg p-3.5">
                <div class="text-xs font-semibold uppercase tracking-wider text-emerald-400 mb-1">🛠️ Remediation / Zero-Downtime Fix</div>
                <p class="text-sm text-emerald-200/90 leading-relaxed">{_paragraphs(issue.recommended_fix)}</p>
            </div>
        </div>"""

    matrix_html = ""
    for dim, status in report.compatibility_matrix.items():
        is_safe = status in ("SAFE", "COMPATIBLE")
        icon = "✅" if is_safe else "⚠️" if "WARN" in status or "REQUIRES" in status else "❌"
        badge = "bg-emerald-950 text-emerald-400 border-emerald-800" if is_safe else "bg-rose-950 text-rose-400 border-rose-800"
        matrix_html += f"""
        <tr class="border-b border-gray-800">
            <td class="py-3 px-4 text-sm font-medium text-gray-200">{_e(dim.replace('_', ' ').title())}</td>
            <td class="py-3 px-4"><span class="px-2.5 py-0.5 rounded text-xs font-mono border {badge}">{icon} {_e(status)}</span></td>
        </tr>"""

    rollout_html = ""
    for step in report.safe_rollout_plan:
        tag_color = "bg-rose-950 text-rose-400 border-rose-800" if step.is_mandatory else "bg-gray-800 text-gray-400 border-gray-700"
        rollout_html += f"""
        <li class="flex items-start gap-3 py-2 border-b border-gray-800 last:border-0">
            <span class="px-2 py-0.5 text-[10px] font-mono font-semibold rounded border {tag_color} shrink-0 mt-0.5">{'MANDATORY' if step.is_mandatory else 'OPTIONAL'}</span>
            <div><span class="font-semibold text-gray-200 text-sm">{_e(step.phase)}:</span>
            <span class="text-gray-300 text-sm ml-1">{_e(step.action)}</span></div>
        </li>"""

    no_hazards = """
        <div class="p-8 text-center bg-gray-900 border border-gray-800 rounded-xl">
            <div class="text-3xl mb-2">🎉</div>
            <div class="font-bold text-gray-200">Zero Breaking Hazards Detected</div>
            <div class="text-sm text-gray-400 mt-1">Changes are backward-compatible and safe for zero-downtime deployment.</div>
        </div>"""

    return f"""<!DOCTYPE html>
<html lang="en" class="dark">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>prod-guard report</title>
    <script src="https://cdn.tailwindcss.com"></script>
    <style>
        body {{ font-family: ui-sans-serif, system-ui, sans-serif; }}
        code, pre, .font-mono {{ font-family: ui-monospace, SFMono-Regular, Menlo, monospace; }}
    </style>
</head>
<body class="bg-gray-950 text-gray-100 min-h-screen py-10 px-4 sm:px-6 lg:px-8">
    <div class="max-w-5xl mx-auto space-y-6">
        <header class="flex flex-col sm:flex-row sm:items-center justify-between gap-4 border-b border-gray-800 pb-6">
            <div>
                <h1 class="text-xl font-bold tracking-tight text-white">🛡️ prod-guard</h1>
                <p class="text-xs text-gray-400">Breaking changes · security · dependencies · secrets · code quality</p>
            </div>
            <div class="text-right text-xs text-gray-400 font-mono">
                <div>Generated: {generated_at}</div>
                {f'<div class="text-gray-500">Commit: {_e(commit_sha[:8])}</div>' if commit_sha else ''}
            </div>
        </header>

        <div class="rounded-2xl border border-gray-800 bg-gray-900/80 p-6 sm:p-8">
            <div class="flex flex-col md:flex-row md:items-center justify-between gap-6">
                <div class="space-y-2">
                    <div class="flex items-center gap-3">
                        <span class="text-xs font-semibold uppercase tracking-wider text-gray-400">Final Verdict</span>
                        <span class="px-3 py-1 rounded-full text-xs font-bold tracking-wider uppercase {v_style['badge']}">{_e(report.verdict.value)}</span>
                    </div>
                    <h2 class="text-lg font-bold text-gray-100">{_e(pr_title) or "Pull Request Assessment"}</h2>
                    <p class="text-sm text-gray-300 max-w-2xl leading-relaxed">{_e(report.summary)}</p>
                </div>
                <div class="flex items-center gap-6 shrink-0">
                    <div class="text-center">
                        <div class="text-3xl font-extrabold {v_style['text']}">{report.overall_risk_score}</div>
                        <div class="text-[11px] uppercase tracking-wider text-gray-400 font-semibold">Risk Score</div>
                    </div>
                    <div class="text-center">
                        <div class="text-3xl font-extrabold text-gray-100">{len(report.breaking_issues)}</div>
                        <div class="text-[11px] uppercase tracking-wider text-gray-400 font-semibold">Hazards</div>
                    </div>
                    <div class="text-center">
                        <div class="text-3xl font-extrabold text-gray-100">{len(report.scan_findings)}</div>
                        <div class="text-[11px] uppercase tracking-wider text-gray-400 font-semibold">Findings</div>
                    </div>
                </div>
            </div>
        </div>

        <div class="grid grid-cols-1 lg:grid-cols-3 gap-6">
            <div class="lg:col-span-2 space-y-4">
                <h2 class="text-base font-bold text-gray-200">🚨 Production Hazards ({len(report.breaking_issues)})</h2>
                {issues_html or no_hazards}
                <h2 class="text-base font-bold text-gray-200 pt-4">🔒 Security, Dependencies, Secrets &amp; Code Quality ({len(report.scan_findings)})</h2>
                {_findings_section(report.scan_findings, report.scan_warnings)}
            </div>
            <div class="space-y-6">
                <div class="bg-gray-900 border border-gray-800 rounded-xl p-5">
                    <h3 class="text-sm font-bold text-gray-200 mb-3">🔄 Live Production Matrix</h3>
                    <table class="w-full text-left"><tbody>{matrix_html}</tbody></table>
                </div>
                <div class="bg-gray-900 border border-gray-800 rounded-xl p-5">
                    <h3 class="text-sm font-bold text-gray-200 mb-3">🚀 Zero-Downtime Rollout Guidance</h3>
                    <ul class="space-y-1">{rollout_html or '<li class="text-xs text-gray-400">Standard rolling deployment applies.</li>'}</ul>
                </div>
            </div>
        </div>

        <footer class="pt-6 border-t border-gray-800 text-center text-xs text-gray-400">
            Generated by <a class="underline" href="https://github.com/Sidd-hass/breaking-code-changes-review-agent">prod-guard</a>
        </footer>
    </div>
</body>
</html>
"""
