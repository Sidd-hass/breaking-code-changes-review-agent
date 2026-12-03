"""GitHub API client for sticky PR comments, inline review comments and annotations."""

import hashlib
import logging
import os
import re
from typing import Dict, Iterator, List, Optional, Set
import httpx
from ..models import AssessmentReport, FindingKind, RiskSeverity, ScanFinding
from ..repo_config import GateConfig
from .formatter import format_markdown_comment, SEVERITY_ICON, _fence

logger = logging.getLogger(__name__)

ANCHOR_TAG = "<!-- prod-guard-report-anchor -->"
INLINE_MARKER = "<!-- prod-guard:{} -->"


def _escape_data(value: str) -> str:
    return value.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")


def _escape_property(value: str) -> str:
    return _escape_data(value).replace(":", "%3A").replace(",", "%2C")


def finding_fingerprint(f: ScanFinding) -> str:
    """Stable across pushes (no line number), so re-runs don't repeat the same comment."""
    key = f"{f.kind.value}|{f.rule_id or f.title}|{f.file_path}|{(f.suggested_code or '')[:200]}"
    return hashlib.sha1(key.encode("utf-8")).hexdigest()[:16]


def format_inline_comment(f: ScanFinding) -> str:
    lines = [
        INLINE_MARKER.format(finding_fingerprint(f)),
        f"{SEVERITY_ICON.get(f.severity, '⚪')} **prod-guard [{f.id}] {f.title}** — `{f.severity.value}` · {f.kind.value.lower()} · `{f.source}`",
        "",
    ]
    if f.description:
        lines.extend([f.description.strip(), ""])
    if f.fix:
        lines.extend(["**How to fix:** " + f.fix.strip(), ""])
    if f.suggested_code:
        lines.extend([_fence(f.suggested_code, "suggestion"), ""])
    return "\n".join(lines)


class GitHubClient:
    """Interacts with GitHub REST API for Pull Requests."""

    def __init__(
        self,
        token: Optional[str] = None,
        repository: Optional[str] = None,
        api_base: str = "https://api.github.com",
    ):
        self.token = token or os.getenv("GITHUB_TOKEN")
        self.repository = repository or os.getenv("GITHUB_REPOSITORY")
        self.api_base = os.getenv("GITHUB_API_URL", api_base).rstrip("/")
        self.headers = {
            "Accept": "application/vnd.github+json",
            "User-Agent": "prod-guard-ci-agent",
            "X-GitHub-Api-Version": "2022-11-28",
        }
        if self.token:
            self.headers["Authorization"] = f"Bearer {self.token}"

    def _paginate(self, client: httpx.Client, url: str) -> Iterator[dict]:
        page = 1
        while True:
            res = client.get(url, params={"per_page": 100, "page": page})
            if res.status_code != 200:
                logger.warning(f"GET {url} failed: {res.status_code} {res.text[:200]}")
                return
            items = res.json()
            yield from items
            if len(items) < 100:
                return
            page += 1

    def post_or_update_comment(
        self,
        pr_number: int,
        report: AssessmentReport,
        commit_sha: str = "",
        sticky: bool = True,
        gates: Optional[GateConfig] = None,
    ) -> bool:
        """Post a new comment or update an existing one containing the anchor tag."""
        markdown_body = format_markdown_comment(report, commit_sha, gates)
        if not self.token or not self.repository:
            logger.info("GitHub token or repository not provided. Printing markdown comment to stdout.")
            print("\n" + markdown_body + "\n")
            return False

        with httpx.Client(headers=self.headers, timeout=30.0) as client:
            comments_url = f"{self.api_base}/repos/{self.repository}/issues/{pr_number}/comments"
            # 1. Search for existing comment with anchor if sticky is enabled
            if sticky:
                for c in self._paginate(client, comments_url):
                    if ANCHOR_TAG in (c.get("body") or ""):
                        update_url = f"{self.api_base}/repos/{self.repository}/issues/comments/{c['id']}"
                        patch_res = client.patch(update_url, json={"body": markdown_body})
                        if patch_res.status_code == 200:
                            logger.info(f"Successfully updated sticky comment #{c['id']} on PR #{pr_number}.")
                            return True
                        logger.warning(f"Failed to update comment: {patch_res.status_code} {patch_res.text}")
                        break

            # 2. If no existing comment found or sticky is False, create new comment
            res = client.post(comments_url, json={"body": markdown_body})
            if res.status_code in (200, 201):
                logger.info(f"Successfully posted new comment on PR #{pr_number}.")
                return True
            logger.error(f"Failed to post comment on PR #{pr_number}: {res.status_code} {res.text}")
            return False

    def post_inline_findings(
        self,
        pr_number: int,
        commit_sha: str,
        findings: List[ScanFinding],
        added_lines: Dict[str, Set[int]],
        max_comments: int = 30,
    ) -> int:
        """Post findings as review comments on the PR lines, with GitHub suggestions where possible.

        Only lines the PR adds can carry a comment. Findings already commented on in an
        earlier run (same fingerprint) are skipped. Returns the number of comments posted.
        """
        if not self.token or not self.repository or not commit_sha:
            return 0

        candidates = []
        for f in findings:
            if f.kind == FindingKind.SECRET or not f.line:
                continue  # never quote secret lines; file-level findings stay in the summary
            added = added_lines.get(f.file_path, set())
            end = f.end_line or f.line
            if not all(n in added for n in range(f.line, end + 1)):
                continue
            candidates.append(f)

        if not candidates:
            return 0

        base = f"{self.api_base}/repos/{self.repository}/pulls/{pr_number}"
        with httpx.Client(headers=self.headers, timeout=30.0) as client:
            existing = {
                c.get("body", "").split("-->")[0] + "-->"
                for c in self._paginate(client, f"{base}/comments")
                if (c.get("body") or "").startswith("<!-- prod-guard:")
            }
            comments = []
            for f in candidates:
                if INLINE_MARKER.format(finding_fingerprint(f)) in existing:
                    continue
                comment = {"path": f.file_path, "line": f.end_line or f.line, "side": "RIGHT", "body": format_inline_comment(f)}
                if f.end_line and f.end_line != f.line:
                    comment.update({"start_line": f.line, "start_side": "RIGHT"})
                comments.append(comment)
                if len(comments) >= max_comments:
                    break

            if not comments:
                return 0

            res = client.post(
                f"{base}/reviews",
                json={
                    "commit_id": commit_sha,
                    "event": "COMMENT",
                    "body": f"prod-guard found {len(comments)} issue(s) on changed lines. Each comment explains the fix; click **Commit suggestion** to apply a proposed change.",
                    "comments": comments,
                },
            )
            if res.status_code in (200, 201):
                return len(comments)

            # One bad line position fails the whole review: fall back to single comments
            logger.warning(f"Batch review failed ({res.status_code}); posting comments one by one.")
            posted = 0
            for c in comments:
                r = client.post(f"{base}/comments", json={"commit_id": commit_sha, **c})
                if r.status_code in (200, 201):
                    posted += 1
                else:
                    logger.debug(f"Inline comment on {c['path']}:{c['line']} rejected: {r.status_code}")
            return posted

    def emit_workflow_commands(self, report: AssessmentReport, gates: Optional[GateConfig] = None) -> None:
        """Emit GitHub Actions workflow commands and annotations."""
        # Annotate breaking issues in the GitHub Actions UI
        for issue in report.breaking_issues:
            cmd = "error" if issue.severity in (RiskSeverity.CRITICAL, RiskSeverity.HIGH) else "warning"
            props = [f"title={_escape_property(issue.title)}"]
            if issue.file_path and issue.file_path not in ("N/A", "See diff"):
                props.insert(0, f"file={_escape_property(issue.file_path)}")
                line = re.match(r"L(\d+)", issue.line_range or "")
                if line:
                    props.insert(1, f"line={line.group(1)}")
            print(f"::{cmd} {','.join(props)}::{_escape_data(f'[{issue.id}] {issue.description}')}")

        for f in report.scan_findings:
            blocks = bool(gates and gates.blocks(f.kind.value, f.severity.value))
            cmd = "error" if blocks else ("warning" if f.severity in (RiskSeverity.CRITICAL, RiskSeverity.HIGH, RiskSeverity.MEDIUM) else "notice")
            props = [f"title={_escape_property(f'[{f.id}] {f.title}')}"]
            if f.file_path and f.file_path != "N/A":
                props.insert(0, f"file={_escape_property(f.file_path)}")
                if f.line:
                    props.insert(1, f"line={f.line}")
            message = f.description if f.kind == FindingKind.SECRET else (f.fix or f.description)
            print(f"::{cmd} {','.join(props)}::{_escape_data(message[:1000])}")

        # Export GITHUB_OUTPUT variables if running inside an action
        output_file = os.getenv("GITHUB_OUTPUT")
        if output_file and os.path.exists(output_file):
            with open(output_file, "a", encoding="utf-8") as f:
                f.write(f"verdict={report.verdict.value}\n")
                f.write(f"risk_score={report.overall_risk_score}\n")
                f.write(f"highest_severity={report.highest_severity.value}\n")
                f.write(f"issues_count={len(report.breaking_issues)}\n")
                f.write(f"findings_count={len(report.scan_findings)}\n")

        # Write to GITHUB_STEP_SUMMARY for rich build overview
        summary_file = os.getenv("GITHUB_STEP_SUMMARY")
        if summary_file and os.path.exists(summary_file):
            try:
                with open(summary_file, "a", encoding="utf-8") as f:
                    f.write("\n" + format_markdown_comment(report, gates=gates) + "\n")
            except Exception as e:
                logger.debug(f"Failed to write GITHUB_STEP_SUMMARY: {e}")
