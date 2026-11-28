"""Interactive HTML report generator for prod-guard assessment results."""

import json
from datetime import datetime, timezone
from ..models import AssessmentReport, Verdict, RiskSeverity


def generate_html_report(report: AssessmentReport, pr_title: str = "", commit_sha: str = "") -> str:
    """Generate a self-contained, responsive HTML report."""
    verdict_colors = {
        Verdict.PASS: {"bg": "#059669", "border": "#10b981", "badge": "bg-emerald-100 text-emerald-800", "text": "text-emerald-500"},
        Verdict.WARN: {"bg": "#d97706", "border": "#f59e0b", "badge": "bg-amber-100 text-amber-800", "text": "text-amber-500"},
        Verdict.BLOCK: {"bg": "#dc2626", "border": "#ef4444", "badge": "bg-rose-100 text-rose-800", "text": "text-rose-500"},
    }
    v_style = verdict_colors.get(report.verdict, verdict_colors[Verdict.WARN])
    generated_at = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")

    # Serialize issues for JavaScript interactivity
    issues_json = report.model_dump_json()

    # Generate issue cards HTML
    issues_html = ""
    for idx, issue in enumerate(report.breaking_issues, start=1):
        sev_color = "text-red-500 border-red-500/30 bg-red-500/10" if issue.severity in (RiskSeverity.CRITICAL, RiskSeverity.HIGH) else "text-amber-500 border-amber-500/30 bg-amber-500/10"
        
        snippet_html = ""
        if issue.code_snippet:
            snippet_html = f"""
            <div class="mt-3 bg-gray-950 rounded-lg p-3 border border-gray-800 font-mono text-xs overflow-x-auto text-gray-300">
                <pre><code>{issue.code_snippet}</code></pre>
            </div>
            """

        issues_html += f"""
        <div class="card p-6 bg-gray-900 border border-gray-800 rounded-xl mb-4 transition hover:border-gray-700">
            <div class="flex flex-wrap items-center justify-between gap-2 mb-3">
                <div class="flex items-center gap-3">
                    <span class="px-2.5 py-1 text-xs font-semibold rounded-md border {sev_color}">{issue.severity.value}</span>
                    <span class="text-xs font-mono text-cyan-400 bg-cyan-950/60 px-2 py-0.5 rounded border border-cyan-800/40">{issue.id}</span>
                    <h3 class="text-base font-bold text-gray-100">{issue.title}</h3>
                </div>
                <span class="text-xs text-gray-400 font-mono">{issue.file_path} {issue.line_range or ''}</span>
            </div>
            
            <p class="text-sm text-gray-300 mb-3">{issue.description}</p>
            
            <div class="bg-rose-950/30 border border-rose-900/40 rounded-lg p-3.5 mb-3">
                <div class="text-xs font-semibold uppercase tracking-wider text-rose-400 mb-1 flex items-center gap-1.5">
                    <span>💥 Live Production Failure Scenario</span>
                </div>
                <p class="text-sm text-rose-200/90 leading-relaxed">{issue.production_failure_scenario}</p>
            </div>

            {snippet_html}

            <div class="mt-3 bg-emerald-950/20 border border-emerald-900/30 rounded-lg p-3.5">
                <div class="text-xs font-semibold uppercase tracking-wider text-emerald-400 mb-1 flex items-center gap-1.5">
                    <span>🛠️ Remediation / Zero-Downtime Fix</span>
                </div>
                <p class="text-sm text-emerald-200/90 leading-relaxed">{issue.recommended_fix}</p>
            </div>
        </div>
        """

    # Compatibility rows
    matrix_html = ""
    for dim, status in report.compatibility_matrix.items():
        is_safe = status in ("SAFE", "COMPATIBLE")
        icon = "✅" if is_safe else "⚠️" if "WARN" in status or "REQUIRES" in status else "❌"
        badge_style = "bg-emerald-950 text-emerald-400 border-emerald-800" if is_safe else "bg-rose-950 text-rose-400 border-rose-800"
        matrix_html += f"""
        <tr class="border-b border-gray-800 hover:bg-gray-800/40">
            <td class="py-3 px-4 text-sm font-medium text-gray-200">{dim.replace('_', ' ').title()}</td>
            <td class="py-3 px-4">
                <span class="inline-flex items-center gap-1.5 px-2.5 py-0.5 rounded text-xs font-mono font-medium border {badge_style}">
                    {icon} {status}
                </span>
            </td>
        </tr>
        """

    # Rollout steps
    rollout_html = ""
    for step in report.safe_rollout_plan:
        tag_color = "bg-rose-950 text-rose-400 border-rose-800" if step.is_mandatory else "bg-gray-800 text-gray-400 border-gray-700"
        tag_text = "MANDATORY" if step.is_mandatory else "OPTIONAL"
        rollout_html += f"""
        <li class="flex items-start gap-3 py-2 border-b border-gray-800 last:border-0">
            <span class="px-2 py-0.5 text-[10px] font-mono font-semibold rounded border {tag_color} shrink-0 mt-0.5">{tag_text}</span>
            <div>
                <span class="font-semibold text-gray-200 text-sm">{step.phase}:</span>
                <span class="text-gray-300 text-sm ml-1">{step.action}</span>
            </div>
        </li>
        """

    return f"""<!DOCTYPE html>
<html lang="en" class="dark">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>prod-guard: Production Breaking-Change Assessment</title>
    <script src="https://cdn.tailwindcss.com"></script>
    <link rel="preconnect" href="https://fonts.googleapis.com">
    <link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
    <link href="https://fonts.googleapis.com/css2?family=JetBrains+Mono:wght@400;600&family=Plus+Jakarta+Sans:wght@400;500;600;700&display=swap" rel="stylesheet">
    <style>
        body {{ font-family: 'Plus Jakarta Sans', sans-serif; }}
        code, pre, .font-mono {{ font-family: 'JetBrains Mono', monospace; }}
    </style>
</head>
<body class="bg-gray-950 text-gray-100 min-h-screen py-10 px-4 sm:px-6 lg:px-8">
    <div class="max-w-5xl mx-auto space-y-6">
        
        <!-- Header -->
        <header class="flex flex-col sm:flex-row sm:items-center justify-between gap-4 border-b border-gray-800 pb-6">
            <div class="flex items-center gap-3">
                <div class="h-10 w-10 rounded-xl bg-gradient-to-tr from-cyan-600 to-indigo-600 flex items-center justify-center text-xl shadow-lg shadow-indigo-500/20">
                    🛡️
                </div>
                <div>
                    <h1 class="text-xl font-bold tracking-tight text-white flex items-center gap-2">
                        prod-guard
                        <span class="text-xs font-mono font-normal px-2 py-0.5 rounded bg-gray-800 text-gray-400">NVIDIA Nemotron</span>
                    </h1>
                    <p class="text-xs text-gray-400">Production Breaking-Change Assessment Report</p>
                </div>
            </div>
            <div class="text-right text-xs text-gray-400 font-mono">
                <div>Generated: {generated_at}</div>
                {f'<div class="text-gray-500">Commit: {commit_sha[:8]}</div>' if commit_sha else ''}
            </div>
        </header>

        <!-- Executive Summary Banner -->
        <div class="relative overflow-hidden rounded-2xl border border-gray-800 bg-gray-900/80 backdrop-blur p-6 sm:p-8">
            <div class="flex flex-col md:flex-row md:items-center justify-between gap-6">
                <div class="space-y-2">
                    <div class="flex items-center gap-3">
                        <span class="text-xs font-semibold uppercase tracking-wider text-gray-400">Final Verdict</span>
                        <span class="px-3 py-1 rounded-full text-xs font-bold tracking-wider uppercase {v_style['badge']}">
                            {report.verdict.value}
                        </span>
                    </div>
                    <h2 class="text-lg font-bold text-gray-100">{pr_title or "Pull Request Assessment"}</h2>
                    <p class="text-sm text-gray-300 max-w-2xl leading-relaxed">{report.summary}</p>
                </div>
                
                <div class="flex items-center gap-6 shrink-0 border-t md:border-t-0 md:border-l border-gray-800 pt-4 md:pt-0 md:pl-8">
                    <div class="text-center">
                        <div class="text-3xl font-extrabold {v_style['text']}">{report.overall_risk_score}</div>
                        <div class="text-[11px] uppercase tracking-wider text-gray-400 font-semibold">Risk Score</div>
                    </div>
                    <div class="text-center">
                        <div class="text-3xl font-extrabold text-gray-100">{len(report.breaking_issues)}</div>
                        <div class="text-[11px] uppercase tracking-wider text-gray-400 font-semibold">Hazards</div>
                    </div>
                </div>
            </div>
        </div>

        <div class="grid grid-cols-1 lg:grid-cols-3 gap-6">
            
            <!-- Left: Breaking Hazards -->
            <div class="lg:col-span-2 space-y-4">
                <div class="flex items-center justify-between">
                    <h2 class="text-base font-bold text-gray-200 flex items-center gap-2">
                        <span>🚨 Detected Production Hazards</span>
                        <span class="text-xs bg-gray-800 text-gray-300 px-2 py-0.5 rounded-full">{len(report.breaking_issues)}</span>
                    </h2>
                </div>

                {issues_html if report.breaking_issues else '''
                <div class="p-8 text-center bg-gray-900 border border-gray-800 rounded-xl">
                    <div class="text-3xl mb-2">🎉</div>
                    <div class="font-bold text-gray-200">Zero Breaking Hazards Detected</div>
                    <div class="text-sm text-gray-400 mt-1">Changes are backward-compatible and safe for zero-downtime deployment.</div>
                </div>
                '''}
            </div>

            <!-- Right Column: Compatibility Matrix & Rollout -->
            <div class="space-y-6">
                <!-- Live Compatibility -->
                <div class="bg-gray-900 border border-gray-800 rounded-xl p-5">
                    <h3 class="text-sm font-bold text-gray-200 mb-3 flex items-center gap-2">
                        <span>🔄 Live Production Matrix</span>
                    </h3>
                    <table class="w-full text-left">
                        <tbody>
                            {matrix_html}
                        </tbody>
                    </table>
                </div>

                <!-- Safe Rollout Plan -->
                <div class="bg-gray-900 border border-gray-800 rounded-xl p-5">
                    <h3 class="text-sm font-bold text-gray-200 mb-3 flex items-center gap-2">
                        <span>🚀 Zero-Downtime Rollout Guidance</span>
                    </h3>
                    <ul class="space-y-1">
                        {rollout_html or '<li class="text-xs text-gray-400">Standard rolling deployment applies.</li>'}
                    </ul>
                </div>
            </div>

        </div>

        <footer class="pt-6 border-t border-gray-800 text-center text-xs text-gray-400">
            Powered by <b>NVIDIA Nemotron</b> & prod-guard CI Pipeline Agent.
        </footer>
    </div>
</body>
</html>
"""
