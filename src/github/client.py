"""GitHub API client for posting and updating sticky PR comments and annotations."""

import logging
import os
from typing import Optional
import httpx
from ..models import AssessmentReport, Verdict, RiskSeverity
from .formatter import format_markdown_comment

logger = logging.getLogger(__name__)

ANCHOR_TAG = "<!-- prod-guard-report-anchor -->"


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
        self.api_base = api_base.rstrip("/")
        self.headers = {
            "Accept": "application/vnd.github.v3+json",
            "User-Agent": "prod-guard-ci-agent",
        }
        if self.token:
            self.headers["Authorization"] = f"Bearer {self.token}"

    def post_or_update_comment(
        self, pr_number: int, report: AssessmentReport, commit_sha: str = "", sticky: bool = True
    ) -> bool:
        """Post a new comment or update an existing one containing the anchor tag."""
        if not self.token or not self.repository:
            logger.info("GitHub token or repository not provided. Printing markdown comment to stdout.")
            print("\n" + format_markdown_comment(report, commit_sha) + "\n")
            return False

        markdown_body = format_markdown_comment(report, commit_sha)

        with httpx.Client(headers=self.headers, timeout=30.0) as client:
            # 1. Search for existing comment with anchor if sticky is enabled
            if sticky:
                comments_url = f"{self.api_base}/repos/{self.repository}/issues/{pr_number}/comments"
                res = client.get(comments_url)
                if res.status_code == 200:
                    comments = res.json()
                    for c in comments:
                        if ANCHOR_TAG in c.get("body", ""):
                            # Update existing comment
                            comment_id = c["id"]
                            update_url = f"{self.api_base}/repos/{self.repository}/issues/comments/{comment_id}"
                            patch_res = client.patch(update_url, json={"body": markdown_body})
                            if patch_res.status_code == 200:
                                logger.info(f"Successfully updated sticky comment #{comment_id} on PR #{pr_number}.")
                                return True
                            else:
                                logger.warning(f"Failed to update comment: {patch_res.status_code} {patch_res.text}")

            # 2. If no existing comment found or sticky is False, create new comment
            post_url = f"{self.api_base}/repos/{self.repository}/issues/{pr_number}/comments"
            res = client.post(post_url, json={"body": markdown_body})
            if res.status_code in (200, 201):
                logger.info(f"Successfully posted new comment on PR #{pr_number}.")
                return True
            else:
                logger.error(f"Failed to post comment on PR #{pr_number}: {res.status_code} {res.text}")
                return False

    def emit_workflow_commands(self, report: AssessmentReport) -> None:
        """Emit GitHub Actions workflow commands and annotations."""
        # Annotate breaking issues in the GitHub Actions UI
        for issue in report.breaking_issues:
            cmd = "error" if issue.severity in (RiskSeverity.CRITICAL, RiskSeverity.HIGH) else "warning"
            file_arg = f"file={issue.file_path}," if issue.file_path and issue.file_path != "N/A" else ""
            title_arg = f"title={issue.title},"
            print(f"::{cmd} {file_arg}{title_arg}::[{issue.id}] {issue.description}")

        # Export GITHUB_OUTPUT variables if running inside an action
        output_file = os.getenv("GITHUB_OUTPUT")
        if output_file and os.path.exists(output_file):
            with open(output_file, "a", encoding="utf-8") as f:
                f.write(f"verdict={report.verdict.value}\n")
                f.write(f"risk_score={report.overall_risk_score}\n")
                f.write(f"highest_severity={report.highest_severity.value}\n")
                f.write(f"issues_count={len(report.breaking_issues)}\n")

        # Write to GITHUB_STEP_SUMMARY for rich build overview
        summary_file = os.getenv("GITHUB_STEP_SUMMARY")
        if summary_file and os.path.exists(summary_file):
            try:
                with open(summary_file, "a", encoding="utf-8") as f:
                    f.write("\n" + format_markdown_comment(report) + "\n")
            except Exception as e:
                logger.debug(f"Failed to write GITHUB_STEP_SUMMARY: {e}")
