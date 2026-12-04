"""Command Line Interface for prod-guard."""

import json
import os
import shutil
import subprocess
import sys
import tempfile
from typing import Optional, Tuple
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
from .git_diff import run_git_command
from .ci.platform import detect_platform
from .ci.gitlab import GitLabClient
from .exporters import to_gitlab_code_quality, to_sarif, write_json
from . import __version__

app = typer.Typer(
    name="prod-guard",
    help="AI PR review for any language and any CI: production-breaking changes, security issues, vulnerable dependencies, leaked secrets and code quality, with a fix for each finding.",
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
    _post_to_github(report, context, settings, repo_config, pr_number or context.pr_number or settings.pr_number)

    # 6. Check exit policy
    _exit_with_verdict(report, settings)


def _post_to_github(report, context, settings, repo_config, pr_number) -> None:
    """Annotations, step summary and outputs; sticky comment + inline fixes when on a PR."""
    gh_client = GitHubClient(token=settings.github_token, repository=settings.github_repository)
    gh_client.emit_workflow_commands(report, gates=repo_config.gates)
    if not (pr_number and settings.comment_on_pr):
        return
    console.print(f"[dim]Syncing comment with GitHub PR #{pr_number}...[/dim]")
    gh_client.post_or_update_comment(
        pr_number=pr_number,
        report=report,
        commit_sha=settings.github_sha or "",
        sticky=settings.sticky_comment,
        gates=repo_config.gates,
    )
    if repo_config.scan.inline_comments and report.scan_findings:
        posted = gh_client.post_inline_findings(
            pr_number=pr_number,
            commit_sha=settings.github_sha or "",
            findings=report.scan_findings,
            added_lines=added_lines_by_file(context.raw_diff),
            max_comments=repo_config.scan.max_inline_comments,
        )
        if posted:
            console.print(f"[dim]Posted {posted} inline review comment(s) with fixes.[/dim]")


def _exit_with_verdict(report, settings) -> None:
    if report.verdict == Verdict.BLOCK and settings.block_on_breaking:
        console.print()
        console.print("[bold red]❌ CI CHECK FAILED: PR contains blocking production hazards.[/bold red]")
        raise typer.Exit(code=1)
    elif report.verdict == Verdict.WARN:
        console.print()
        console.print("[bold yellow]⚠️ CI CHECK PASSED WITH WARNINGS: Review highlighted production risks.[/bold yellow]")
    else:
        console.print()
        console.print("[bold green]✅ CI CHECK PASSED: Code changes appear safe for zero-downtime deployment.[/bold green]")


PACKAGE_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _git(*args: str) -> Tuple[int, str]:
    code, out, _ = run_git_command(list(args))
    return code, out.strip()


def _prepare_base_ref(base: str) -> Optional[str]:
    """Make the target branch available locally, even in shallow CI clones. Returns the ref to diff against."""
    code, shallow = _git("rev-parse", "--is-shallow-repository")
    if code == 0 and shallow == "true":
        console.print("[dim]Shallow clone detected: fetching full history so the PR diff and merge-base are exact...[/dim]")
        _git("fetch", "--no-tags", "--quiet", "--unshallow", "origin")
    _git("fetch", "--no-tags", "--quiet", "origin", f"+refs/heads/{base}:refs/remotes/origin/{base}")
    for ref in (f"origin/{base}", base):
        if _git("rev-parse", "--verify", "--quiet", ref)[0] == 0:
            return ref
    return None


@app.command()
def ci(
    base: Optional[str] = typer.Option(None, "--base", "-b", help="Target branch (default: detected from the CI system, else main)"),
    output_dir: str = typer.Option("prod-guard-report", "--output-dir", "-o", help="Where to write report.json/html/md, SARIF and GitLab Code Quality files"),
    scan: bool = typer.Option(True, "--scan/--no-scan", help="Run Gitleaks, Semgrep and Trivy"),
    comment: bool = typer.Option(True, "--comment/--no-comment", help="Comment on the GitHub PR / GitLab MR"),
    mock: bool = typer.Option(False, "--mock", help="Skip the AI calls (scanners and rules only)"),
    fail_on: Optional[str] = typer.Option(None, "--fail-on", help="Breaking-change severity that fails the build (CRITICAL, HIGH, MEDIUM)"),
):
    """Do everything in one step, on any CI system: scan, review, report, comment, set exit code.

    This is what the Docker image runs. Works on GitHub Actions, GitLab CI, Bitbucket Pipelines,
    Azure DevOps, Jenkins, or any runner with git (set PROD_GUARD_BASE_BRANCH elsewhere).
    """
    settings = get_settings()
    if fail_on:
        settings.fail_on_severity = fail_on.upper()
    platform = detect_platform()
    base_branch = base or platform.base_branch or "main"
    console.print(Panel.fit(f"[bold cyan]🛡️ prod-guard {__version__}[/bold cyan]  ·  CI: {platform.name}  ·  target: {base_branch}"))

    if _git("rev-parse", "--is-inside-work-tree")[0] != 0:
        console.print("[bold red]Not a git repository.[/bold red] Mount or check out the project (with git history) and run from its root.")
        raise typer.Exit(code=2)
    if not os.access(".", os.W_OK):
        console.print(
            f"[bold red]The checkout is not writable by user {os.getuid() if hasattr(os, 'getuid') else '?'}.[/bold red] "
            "prod-guard needs to fetch the target branch and write its reports. Run the container as the "
            'checkout\'s owner: docker run --user "$(id -u):$(id -g)" ...  (or as root: --user 0).'
        )
        raise typer.Exit(code=2)
    base_ref = _prepare_base_ref(base_branch)
    if not base_ref:
        console.print(f"[bold red]Target branch '{base_branch}' not found.[/bold red] Pass --base or set PROD_GUARD_BASE_BRANCH.")
        raise typer.Exit(code=2)

    # 1. Scanners
    sarif_dir = os.path.join(tempfile.gettempdir(), "prod-guard-sarif")
    scan_findings, scan_warnings = [], []
    if scan:
        shutil.rmtree(sarif_dir, ignore_errors=True)
        script = os.path.join(PACKAGE_ROOT, "scripts", "run-scanners.sh")
        result = subprocess.run(["bash", script, sarif_dir, base_ref], check=False)
        scan_findings = load_sarif_dir(sarif_dir)
        scan_warnings = load_scanner_status(sarif_dir)
        if not os.path.isfile(os.path.join(sarif_dir, "scanner-status.txt")):
            # The launcher died before recording anything: never present that as a clean scan
            scan_warnings.append(f"security scanners did not run (scanner script exited with {result.returncode})")
    else:
        scan_warnings = ["security scanners disabled (--no-scan)"]

    # SARIF from the project's own linters (ESLint, Ruff, golangci-lint...)
    extra_dir = os.getenv("PROD_GUARD_EXTRA_SARIF_DIR")
    if extra_dir:
        if os.path.isdir(extra_dir):
            extra = load_sarif_dir(extra_dir)
            console.print(f"[dim]Loaded {len(extra)} finding(s) from {extra_dir}[/dim]")
            scan_findings += extra
        else:
            console.print(f"[yellow]PROD_GUARD_EXTRA_SARIF_DIR not found: {extra_dir}[/yellow]")

    # 2. Diff + PR details
    try:
        if platform.name == "github" and platform.is_pull_request:
            context = extract_from_github_event(settings.github_event_path, max_diff_chars=settings.max_diff_chars)
        else:
            context = extract_local_diff(base_branch=base_ref, max_diff_chars=settings.max_diff_chars)
    except Exception as e:
        console.print(f"[bold red]Failed to compute the diff:[/bold red] {e}")
        raise typer.Exit(code=2)
    context.pr_number = platform.pr_number or context.pr_number
    context.title = platform.title or context.title
    if platform.description is not None:
        context.description = platform.description
    console.print(f"[bold]Changes:[/bold] {len(context.changed_files)} files (+{context.total_additions}/-{context.total_deletions}) · {context.title}")

    # 3. Review
    repo_config = load_repo_config()
    report = Reviewer(settings=settings, repo_config=repo_config).review_pr(
        context, mock=mock, scan_findings=scan_findings, scan_warnings=scan_warnings
    )
    _print_terminal_report(report)

    # 4. Reports for any CI system
    head_sha = platform.head_sha or settings.github_sha or ""
    os.makedirs(output_dir, exist_ok=True)
    markdown = format_markdown_comment(report, head_sha, repo_config.gates)
    with open(os.path.join(output_dir, "report.json"), "w", encoding="utf-8") as f:
        f.write(report.model_dump_json(indent=2))
    with open(os.path.join(output_dir, "report.md"), "w", encoding="utf-8") as f:
        f.write(markdown)
    with open(os.path.join(output_dir, "report.html"), "w", encoding="utf-8") as f:
        f.write(generate_html_report(report, pr_title=context.title, commit_sha=head_sha))
    write_json(os.path.join(output_dir, "prod-guard.sarif"), to_sarif(report, __version__))
    write_json(os.path.join(output_dir, "gl-code-quality-report.json"), to_gitlab_code_quality(report))
    console.print(f"[dim]Reports written to {output_dir}/ (report.html, report.json, report.md, prod-guard.sarif, gl-code-quality-report.json)[/dim]")

    # 5. Comment on the PR / MR
    if platform.name == "github":
        settings.github_sha = head_sha
        _post_to_github(report, context, settings, repo_config, context.pr_number if comment else None)
    elif platform.name == "gitlab" and comment and platform.is_pull_request:
        gitlab = GitLabClient(platform.extra.get("api_url"), platform.extra.get("project_id"), os.getenv("GITLAB_TOKEN"))
        if gitlab.enabled and gitlab.post_or_update_note(platform.pr_number, markdown):
            console.print(f"[dim]Updated the prod-guard note on merge request !{platform.pr_number}.[/dim]")
        elif not gitlab.enabled:
            console.print("[dim]Set GITLAB_TOKEN (api scope) to get the report as a merge request comment.[/dim]")

    _exit_with_verdict(report, settings)


@app.command()
def version():
    """Print the prod-guard version."""
    console.print(__version__)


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

    console.print("[dim]Next: add the LLM_API_KEY secret and make 'prod-guard' a required status check. See TEMPLATE_SETUP.md.[/dim]")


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
