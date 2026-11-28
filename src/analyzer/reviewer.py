"""Assessment Orchestrator: coordinates context gathering, LLM evaluation, and verdict."""

import logging
from typing import Optional, List, Dict
from ..config import Settings, get_settings
from ..repo_config import RepoConfig, load_repo_config, is_path_ignored
from ..models import (
    PRContext,
    AssessmentReport,
    Verdict,
    RiskSeverity,
    RiskCategory,
    BreakingIssue,
    RolloutStep,
)
from ..context_enricher import scan_heuristic_hazards
from .prompts import SYSTEM_PROMPT, build_pr_review_prompt
from .nemotron_client import NemotronClient

logger = logging.getLogger(__name__)


class Reviewer:
    """Orchestrates production breakage assessment on a Pull Request."""

    def __init__(
        self,
        settings: Optional[Settings] = None,
        client: Optional[NemotronClient] = None,
        repo_config: Optional[RepoConfig] = None,
    ):
        self.settings = settings or get_settings()
        self.client = client or NemotronClient(self.settings)
        self.repo_config = repo_config or load_repo_config()

    def review_pr(self, context: PRContext, mock: bool = False) -> AssessmentReport:
        """Run complete production assessment on the given PRContext."""
        # Filter out ignored files based on .prod-guard.yml
        filtered_files = [
            f for f in context.changed_files
            if not is_path_ignored(f.path, self.repo_config.ignore_paths)
        ]
        context.changed_files = filtered_files

        # 1. Scan heuristics on raw diff
        heuristic_hits = scan_heuristic_hazards(context.raw_diff)
        heuristic_signals = ""
        if heuristic_hits:
            heuristic_signals = "\n".join(
                f"- [{hit['category']}] {hit['signal']} (Matched: `{hit['matched_snippet']}`)"
                for hit in heuristic_hits
            )

        # 2. Summarize changed files
        files_summary_lines = []
        for f in context.changed_files:
            files_summary_lines.append(
                f"- `{f.path}` ({f.status}, +{f.additions}/-{f.deletions}) [Category: {f.file_category}]"
            )
        changed_files_summary = "\n".join(files_summary_lines) or "No individual files parsed."

        # 3. Handle Mock / Dry-Run mode
        if mock or not self.client.api_key:
            if not self.client.api_key and not mock:
                logger.warning("No NVIDIA_API_KEY detected. Falling back to heuristic assessment engine.")
            report = self._generate_heuristic_report(context, heuristic_hits)
        else:
            # 4. Construct prompt and query NVIDIA Nemotron / Kimi
            user_prompt = build_pr_review_prompt(
                pr_title=context.title,
                pr_description=context.description or "",
                changed_files_summary=changed_files_summary,
                heuristic_signals=heuristic_signals,
                raw_diff=context.raw_diff,
            )
            try:
                report = self.client.evaluate_pr(SYSTEM_PROMPT, user_prompt)
            except Exception as e:
                logger.error(f"AI API request failed or timed out: {e}. Falling back to heuristic rules engine.")
                report = self._generate_heuristic_report(context, heuristic_hits)
                report.summary = f"Notice: AI request timed out or encountered an issue ({e}). Evaluated via production heuristics engine: {report.summary}"

        # 5. Apply policy overrides and PR description bypass tokens
        report = self._apply_policy_rules(report, context)
        return report

    def _apply_policy_rules(self, report: AssessmentReport, context: PRContext) -> AssessmentReport:
        """Enforce strict CI policy rules and check PR override tokens."""
        has_critical = any(i.severity == RiskSeverity.CRITICAL for i in report.breaking_issues)
        has_high = any(i.severity == RiskSeverity.HIGH for i in report.breaking_issues)

        # Check for PR description override token (e.g. [ALLOW-BREAKING-CHANGE])
        override_token = self.repo_config.rules.override_token
        has_override = (
            self.repo_config.rules.allow_override_token
            and context.description
            and override_token in context.description
        )

        if self.settings.fail_on_severity == "CRITICAL" and has_critical:
            report.verdict = Verdict.BLOCK
        elif self.settings.fail_on_severity in ("HIGH", "CRITICAL") and (has_critical or has_high):
            report.verdict = Verdict.BLOCK
        elif report.verdict == Verdict.BLOCK and not (has_critical or has_high):
            report.verdict = Verdict.WARN

        # If override token is present, downgrade BLOCK to WARN with audit note
        if report.verdict == Verdict.BLOCK and has_override:
            report.verdict = Verdict.WARN
            report.summary += f" [NOTICE: Blocking verdict was overridden via PR description token '{override_token}'.]"

        return report

    def _generate_heuristic_report(
        self, context: PRContext, heuristic_hits: List[Dict[str, str]]
    ) -> AssessmentReport:
        """Fallback rule-based assessment when running without an active API key."""
        issues: List[BreakingIssue] = []

        for idx, hit in enumerate(heuristic_hits, start=1):
            category = RiskCategory(hit["category"])
            severity = RiskSeverity.HIGH
            if category in (RiskCategory.DATABASE_MIGRATION_HAZARD, RiskCategory.CONFIG_OR_ENV_MISSING):
                severity = RiskSeverity.CRITICAL

            issues.append(
                BreakingIssue(
                    id=f"HEUR-{idx:03d}",
                    title=f"Detected {category.value.replace('_', ' ').title()}",
                    category=category,
                    severity=severity,
                    file_path="See diff",
                    line_range="N/A",
                    code_snippet=hit["matched_snippet"],
                    description=hit["signal"],
                    production_failure_scenario="Will trigger immediate runtime error or table lock when deployed to production.",
                    recommended_fix="Refactor change to be backward-compatible or implement multi-stage rollout.",
                )
            )

        if not issues:
            return AssessmentReport(
                summary="No obvious production-breaking hazards detected in pre-scan heuristics. DDL, API contracts, and environment variables appear backward-compatible.",
                verdict=Verdict.PASS,
                overall_risk_score=5,
                highest_severity=RiskSeverity.NEGLIGIBLE,
                breaking_issues=[],
                safe_rollout_plan=[
                    RolloutStep(
                        phase="Standard Rollout",
                        action="Deploy to staging, run smoke tests, then initiate rolling deployment to production.",
                        is_mandatory=False,
                    )
                ],
                suggested_tests=["Standard end-to-end regression tests."],
                compatibility_matrix={
                    "api_clients": "COMPATIBLE",
                    "database_schema": "SAFE",
                    "in_flight_tasks": "COMPATIBLE",
                    "rolling_update_pods": "SAFE",
                },
            )

        has_critical = any(i.severity == RiskSeverity.CRITICAL for i in issues)
        highest = RiskSeverity.CRITICAL if has_critical else RiskSeverity.HIGH
        verdict = Verdict.BLOCK if (has_critical or self.settings.fail_on_severity == "HIGH") else Verdict.WARN

        return AssessmentReport(
            summary=f"Automated pre-scan identified {len(issues)} potential production-breaking hazards that could disrupt running production services.",
            verdict=verdict,
            overall_risk_score=85 if has_critical else 65,
            highest_severity=highest,
            breaking_issues=issues,
            safe_rollout_plan=[
                RolloutStep(
                    phase="Phase 1: Pre-requisite Review",
                    action="Resolve backward-incompatible schema changes or missing environment variables before deployment.",
                    is_mandatory=True,
                )
            ],
            suggested_tests=["Test dual-version rolling restart in staging environment."],
            compatibility_matrix={
                "api_clients": "POSSIBLE_BREAKAGE",
                "database_schema": "HAZARD",
                "in_flight_tasks": "UNKNOWN",
                "rolling_update_pods": "RACE_CONDITION",
            },
        )
