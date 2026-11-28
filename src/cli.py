"""Command Line Interface for prod-guard."""

import json
import os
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

    # 2. Review
    reviewer = Reviewer(settings=settings)
    console.print("[dim]Analyzing production safety with NVIDIA Nemotron...[/dim]")
    report = reviewer.review_pr(context, mock=mock)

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
    gh_client.emit_workflow_commands(report)

    effective_pr = pr_number or context.pr_number or settings.pr_number
    if effective_pr and settings.comment_on_pr:
        console.print(f"[dim]Syncing comment with GitHub PR #{effective_pr}...[/dim]")
        gh_client.post_or_update_comment(
            pr_number=effective_pr,
            report=report,
            commit_sha=settings.github_sha or "",
            sticky=settings.sticky_comment,
        )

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
    review(base=base, diff_file=None, event_path=None, pr_number=None, mock=False, fail_on=None, output_json=None)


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

    review(base="main", diff_file=target, event_path=None, pr_number=None, mock=True, fail_on=None, output_json=None)


@app.command()
def init():
    """Scaffold GitHub Actions workflow into current repository."""
    wf_dir = os.path.join(os.getcwd(), ".github", "workflows")
    os.makedirs(wf_dir, exist_ok=True)
    wf_path = os.path.join(wf_dir, "prod-guard.yml")

    workflow_content = """name: "Production Safety & Breaking Change Assessment"

on:
  pull_request:
    types: [opened, synchronize, reopened]

jobs:
  prod-guard:
    runs-on: ubuntu-latest
    permissions:
      contents: read
      pull-requests: write
    steps:
      - name: Checkout repository
        uses: actions/checkout@v4
        with:
          fetch-depth: 0

      - name: Set up Python
        uses: actions/setup-python@v5
        with:
          python-version: "3.11"

      - name: Install prod-guard
        run: |
          pip install -r requirements.txt

      - name: Run prod-guard Production Safety Review
        env:
          NVIDIA_API_KEY: ${{ secrets.NVIDIA_API_KEY }}
          NVIDIA_MODEL: "nvidia/llama-3.1-nemotron-70b-instruct"
          GITHUB_TOKEN: ${{ secrets.GITHUB_TOKEN }}
          GITHUB_EVENT_PATH: ${{ github.event_path }}
          GITHUB_REPOSITORY: ${{ github.repository }}
          GITHUB_SHA: ${{ github.event.pull_request.head.sha }}
          FAIL_ON_SEVERITY: "HIGH"
          BLOCK_ON_BREAKING: "true"
        run: |
          python -m src.cli review
"""
    with open(wf_path, "w", encoding="utf-8") as f:
        f.write(workflow_content)

    console.print(f"[bold green]Created workflow file at:[/bold green] {wf_path}")
    console.print("[dim]Make sure to set NVIDIA_API_KEY in your repository secrets.[/dim]")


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


if __name__ == "__main__":
    app()
