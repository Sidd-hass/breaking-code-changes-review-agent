"""Command Line Interface for prod-guard."""

import json
import os
import shutil
import sys
from typing import Optional
import typer
from rich.console import Console
from rich.table import Table
from rich.panel import Panel
from rich.markdown import Markdown

from .config import get_settings
from .git_diff import extract_local_diff, extract_from_github_event, extract_from_diff_file
from .analyzer.reviewer import Reviewer
from .github.client import GitHubClient
from .github.formatter import format_markdown_comment
from .github.html_report import generate_html_report
from .repo_config import load_repo_config
from .models import Verdict, RiskSeverity
from .scanners.sarif import load_sarif_dir, load_scanner_status
from .diff_lines import added_lines_by_file

app = typer.Typer(
    name="prod-guard",
    help="AI-Powered CI/CD agent for detecting production breaking changes and zero-downtime hazards with NVIDIA Nemotron.",
    add_completion=False,
)
console = Console()


@app.command()
def review(
    base: str = typer.Option("main", "--base", "-b", help="Base branch to compare against"),
    diff_file: Optional[str] = typer.Option(None, "--diff-file", "-f", help="Evaluate a saved .diff file"),
    event_path: Optional[str] = typer.Option(None, "--event-path", "-e", help="Path to GitHub event.json"),
    pr_number: Optional[int] = typer.Option(None, "--pr-number", "-p", help="Pull request number"),
    mock: bool = typer.Option(False, "--mock", help="Run without calling external LLM API"),
    fail_on: Optional[str] = typer.Option(None, "--fail-on", help="Severity to trigger exit 1 (CRITICAL, HIGH, MEDIUM)"),
    output_json: Optional[str] = typer.Option(None, "--output-json", "-o", help="Save raw JSON report to file"),
    export_html: Optional[str] = typer.Option(None, "--export-html", help="Save standalone HTML dashboard to file"),
    sarif_dir: Optional[str] = typer.Option(
        None, "--sarif-dir", "-s", help="Directory of scanner SARIF files (semgrep, trivy, gitleaks, linters) to include"
    ),
):
    """Run production breakage assessment on a Pull Request or git diff."""
    settings = get_settings()
    if fail_on:
        settings.fail_on_severity = fail_on

    console.print(Panel.fit("[bold cyan]🛡️ prod-guard: Production Breaking-Change Assessment[/bold cyan]"))

    # 1. Gather context
    try:
        if diff_file:
            console.print(f"[dim]Loading diff from file: {diff_file}[/dim]")
            context = extract_from_diff_file(diff_file)
        elif event_path or settings.github_event_path:
            target_event = event_path or settings.github_event_path
            console.print(f"[dim]Loading PR context from GitHub event: {target_event}[/dim]")
            context = extract_from_github_event(target_event, max_diff_chars=settings.max_diff_chars)
        else:
            console.print(f"[dim]Analyzing local git branch against '{base}'...[/dim]")
            context = extract_local_diff(base_branch=base, max_diff_chars=settings.max_diff_chars)
    except Exception as e:
        console.print(f"[bold red]Failed to extract PR context:[/bold red] {e}")
        raise typer.Exit(code=1)

    console.print(f"[bold]PR Title:[/bold] {context.title}")
    console.print(f"[bold]Changed Files:[/bold] {len(context.changed_files)} (+{context.total_additions}/-{context.total_deletions})")

    scan_findings = []
    scan_warnings = []
    if sarif_dir and os.path.isdir(sarif_dir):
        scan_findings = load_sarif_dir(sarif_dir)
        scan_warnings = load_scanner_status(sarif_dir)
        console.print(f"[bold]Scanner findings (whole repo):[/bold] {len(scan_findings)} from {sarif_dir}")
    elif sarif_dir:
        console.print(f"[yellow]SARIF directory not found: {sarif_dir}[/yellow]")
        scan_warnings = ["security scanners did not run (no scanner output found)"]
    else:
        scan_warnings = ["security scanners were not run (no --sarif-dir)"]

    # 2. Review
    repo_config = load_repo_config()
    reviewer = Reviewer(settings=settings, repo_config=repo_config)
    console.print("[dim]Analyzing breaking changes, security and code quality...[/dim]")
    report = reviewer.review_pr(context, mock=mock, scan_findings=scan_findings, scan_warnings=scan_warnings)

    # 3. Print Rich Terminal Summary
    _print_terminal_report(report)

    # 4. Save JSON / HTML if requested
    if output_json:
        with open(output_json, "w", encoding="utf-8") as f:
            f.write(report.model_dump_json(indent=2))
        console.print(f"[dim]Saved JSON report to {output_json}[/dim]")

    if export_html:
        html_content = generate_html_report(report, pr_title=context.title, commit_sha=settings.github_sha or "")
        with open(export_html, "w", encoding="utf-8") as f:
            f.write(html_content)
        console.print(f"[dim]Exported HTML dashboard to {export_html}[/dim]")

    # 5. GitHub Action Comment / Annotation integration
    gh_client = GitHubClient(
        token=settings.github_token,
        repository=settings.github_repository,
    )
    gh_client.emit_workflow_commands(report, gates=repo_config.gates)

    effective_pr = pr_number or context.pr_number or settings.pr_number
    if effective_pr and settings.comment_on_pr:
        console.print(f"[dim]Syncing comment with GitHub PR #{effective_pr}...[/dim]")
        gh_client.post_or_update_comment(
            pr_number=effective_pr,
            report=report,
            commit_sha=settings.github_sha or "",
            sticky=settings.sticky_comment,
            gates=repo_config.gates,
        )
        if repo_config.scan.inline_comments and report.scan_findings:
            posted = gh_client.post_inline_findings(
                pr_number=effective_pr,
                commit_sha=settings.github_sha or "",
                findings=report.scan_findings,
                added_lines=added_lines_by_file(context.raw_diff),
                max_comments=repo_config.scan.max_inline_comments,
            )
            if posted:
                console.print(f"[dim]Posted {posted} inline review comment(s) with fixes.[/dim]")

    # 6. Check exit policy
    if report.verdict == Verdict.BLOCK and settings.block_on_breaking:
        console.print("\n[bold red]❌ CI CHECK FAILED: PR contains blocking production hazards.[/bold red]")
        raise typer.Exit(code=1)
    elif report.verdict == Verdict.WARN:
        console.print("\n[bold yellow]⚠️ CI CHECK PASSED WITH WARNINGS: Review highlighted production risks.[/bold yellow]")
    else:
        console.print("\n[bold green]✅ CI CHECK PASSED: Code changes appear safe for zero-downtime deployment.[/bold green]")


@app.command()
def check(base: str = typer.Option("main", "--base", "-b", help="Base branch")):
    """Quick local check before opening a PR."""
    review(base=base, diff_file=None, event_path=None, pr_number=None, mock=False, fail_on=None, output_json=None, export_html=None, sarif_dir=None)


@app.command()
def mock_demo(example: str = typer.Option("db", "--example", "-e", help="Example diff: db, api, or env")):
    """Run a simulated assessment on realistic breaking PR diffs."""
    current_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    example_files = {
        "db": os.path.join(current_dir, "examples", "sample_breaking_prs", "01_breaking_db_migration.diff"),
        "api": os.path.join(current_dir, "examples", "sample_breaking_prs", "02_breaking_api_contract.diff"),
        "env": os.path.join(current_dir, "examples", "sample_breaking_prs", "03_missing_env_and_queue.diff"),
    }
    target = example_files.get(example)
    if not target or not os.path.exists(target):
        console.print(f"[bold red]Example '{example}' not found. Available: db, api, env[/bold red]")
        raise typer.Exit(code=1)

    review(base="main", diff_file=target, event_path=None, pr_number=None, mock=True, fail_on=None, output_json=None, export_html=None, sarif_dir=None)


@app.command()
def init(
    target: str = typer.Option(".", "--target", "-t", help="Project directory to install the PR checks into"),
    force: bool = typer.Option(False, "--force", help="Overwrite files that already exist"),
):
    """Install the prod-guard PR checks (workflow, config, PR template) into a project."""
    template_root = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "templates", "project")
    for dirpath, _, filenames in os.walk(template_root):
        for name in filenames:
            src_path = os.path.join(dirpath, name)
            rel = os.path.relpath(src_path, template_root)
            dest = os.path.join(os.path.abspath(target), rel)
            if os.path.exists(dest) and not force:
                console.print(f"[yellow]Exists, skipped:[/yellow] {rel} (use --force to overwrite)")
                continue
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            shutil.copyfile(src_path, dest)
            console.print(f"[bold green]Created:[/bold green] {rel}")

    console.print("[dim]Next: add the NVIDIA_API_KEY secret and make 'prod-guard / review' a required status check. See TEMPLATE_SETUP.md.[/dim]")


def _print_terminal_report(report):
    """Render terminal report with Rich tables."""
    verdict_colors = {
        Verdict.PASS: "bold green",
        Verdict.WARN: "bold yellow",
        Verdict.BLOCK: "bold red",
    }
    v_color = verdict_colors.get(report.verdict, "bold white")

    console.print()
    console.print(f"[{v_color}]FINAL VERDICT: {report.verdict.value}[/{v_color}] | Risk Score: [bold]{report.overall_risk_score}/100[/bold] | Highest Severity: [bold]{report.highest_severity.value}[/bold]")
    console.print(f"[italic]{report.summary}[/italic]\n")

    if report.breaking_issues:
        table = Table(title="🚨 Detected Production Hazards", border_style="red")
        table.add_column("ID", style="cyan", no_wrap=True)
        table.add_column("Severity", style="bold")
        table.add_column("Category", style="magenta")
        table.add_column("Location", style="dim")
        table.add_column("Title & Production Failure Scenario", style="white")

        for issue in report.breaking_issues:
            sev_color = "red" if issue.severity in (RiskSeverity.CRITICAL, RiskSeverity.HIGH) else "yellow"
            table.add_row(
                issue.id,
                f"[{sev_color}]{issue.severity.value}[/{sev_color}]",
                issue.category.value,
                f"{issue.file_path} {issue.line_range or ''}",
                f"[bold]{issue.title}[/bold]\n[dim]{issue.production_failure_scenario}[/dim]",
            )
        console.print(table)

    if report.scan_findings:
        table = Table(title="🔒 Security, Dependency, Secret & Quality Findings", border_style="yellow")
        table.add_column("ID", style="cyan", no_wrap=True)
        table.add_column("Severity", style="bold")
        table.add_column("Tool", style="magenta")
        table.add_column("Location", style="dim")
        table.add_column("Issue & How to Fix", style="white")
        for f in report.scan_findings:
            sev_color = "red" if f.severity in (RiskSeverity.CRITICAL, RiskSeverity.HIGH) else "yellow"
            table.add_row(
                f.id,
                f"[{sev_color}]{f.severity.value}[/{sev_color}]",
                f.source,
                f"{f.file_path}" + (f":{f.line}" if f.line else ""),
                f"[bold]{f.title}[/bold]\n[dim]{(f.fix or f.description)[:300]}[/dim]",
            )
        console.print(table)


if __name__ == "__main__":
    app()
