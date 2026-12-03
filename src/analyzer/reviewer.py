"""Assessment Orchestrator: coordinates context gathering, LLM evaluation, and verdict."""

import logging
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from typing import Iterable, Optional, List, Dict, Set, Tuple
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
    ScanFinding,
    FindingKind,
    ChangedFile,
)
from ..context_enricher import scan_heuristic_hazards
from ..diff_lines import DIFF_HEADER_RE, HUNK_RE, added_lines_by_file
from ..scanners.scope import filter_findings
from ..scanners.sarif import number_findings, SEVERITY_ORDER
from .prompts import SYSTEM_PROMPT, build_pr_review_prompt
from .nemotron_client import NemotronClient
from .fix_advisor import FixAdvisor

logger = logging.getLogger(__name__)

SEVERITY_SCORE = {"CRITICAL": 90, "HIGH": 70, "MEDIUM": 40, "LOW": 15, "NEGLIGIBLE": 5}

# Riskiest files go first, so the size limit drops tests and docs rather than migrations
REVIEW_PRIORITY = ["DATABASE_MIGRATION", "API_CONTRACT", "CONFIGURATION_INFRA", "STATE_OR_QUEUE", "BUSINESS_LOGIC", "TEST"]


def build_review_diff(files: List[ChangedFile], max_chars: int) -> str:
    """Join per-file patches, riskiest categories first, and name the files that did not fit."""
    ordered = sorted(
        files,
        key=lambda f: REVIEW_PRIORITY.index(f.file_category) if f.file_category in REVIEW_PRIORITY else len(REVIEW_PRIORITY),
    )
    parts: List[str] = []
    used = 0
    skipped: List[str] = []
    for f in ordered:
        patch = f.patch or ""
        if used + len(patch) > max_chars:
            if parts:
                skipped.append(f.path)
                continue
            # The riskiest file alone is too big: review its beginning rather than nothing
            patch = patch[:max_chars] + f"\n[... {f.path} truncated at {max_chars} characters ...]\n"
        parts.append(patch)
        used += len(patch)
    diff = "".join(parts)
    if skipped:
        diff += "\n[... Not reviewed (diff size limit): " + ", ".join(skipped) + " ...]\n"
    return diff


def redact_lines(diff_text: str, locations: Iterable[Tuple[str, int]]) -> str:
    """Replace the content of specific added lines (file, new line number) with a marker."""
    targets: Set[Tuple[str, int]] = set(locations)
    out: List[str] = []
    current_file = ""
    new_line = 0
    in_hunk = False
    for line in diff_text.splitlines(keepends=True):
        bare = line.rstrip("\r\n")
        header = DIFF_HEADER_RE.match(bare)
        hunk = HUNK_RE.match(bare)
        if header:
            current_file, in_hunk = header.group(2), False
        elif hunk:
            new_line, in_hunk = int(hunk.group(1)), True
        elif in_hunk and line.startswith("+"):
            if (current_file, new_line) in targets:
                line = "+[REDACTED: secret detected by gitleaks]\n"
            new_line += 1
        elif in_hunk and not line.startswith("-") and not line.startswith("\\"):
            new_line += 1
        out.append(line)
    return "".join(out)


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

    def review_pr(
        self,
        context: PRContext,
        mock: bool = False,
        scan_findings: Optional[List[ScanFinding]] = None,
        scan_warnings: Optional[List[str]] = None,
    ) -> AssessmentReport:
        """Run complete production assessment on the given PRContext.

        `scan_findings` are raw findings from external scanners (SARIF). They are scoped to
        what this PR changed, enriched with AI fix guidance, and gated by .prod-guard.yml.
        """
        # Scanner scoping sees every changed file (a CVE in an ignored requirements.txt still counts)
        all_changed_paths = [f.path for f in context.changed_files]
        all_added_lines = added_lines_by_file("".join(f.patch or "" for f in context.changed_files) or context.raw_diff)

        # Filter out ignored files based on .prod-guard.yml, and drop them from the diff too
        context.changed_files = [
            f for f in context.changed_files
            if not is_path_ignored(f.path, self.repo_config.ignore_paths)
        ]
        if all_changed_paths:
            # Rebuild even when every file is ignored, so ignored content is never reviewed or uploaded
            context.raw_diff = build_review_diff(context.changed_files, self.settings.max_diff_chars)

        added_lines = added_lines_by_file(context.raw_diff)
        scan_cfg = self.repo_config.scan
        findings = number_findings(
            filter_findings(
                scan_findings or [],
                changed_paths=all_changed_paths,
                added_lines=all_added_lines,
                ignore_paths=self.repo_config.ignore_paths,
                scope=scan_cfg.scope,
            )
        )

        # Never send a detected secret to the model
        secret_lines = {(f.file_path, f.line) for f in findings if f.kind == FindingKind.SECRET and f.line}
        llm_diff = redact_lines(context.raw_diff, secret_lines) if secret_lines else context.raw_diff

        # 1. Scan heuristics on the lines the PR adds/removes
        heuristic_hits = scan_heuristic_hazards(llm_diff)
        heuristic_signals = ""
        if heuristic_hits:
            heuristic_signals = "\n".join(
                f"- [{hit['category']}] {hit['signal']} at {hit['file_path'] or 'diff'}:{hit['line']} (Matched: `{hit['matched_snippet']}`)"
                for hit in heuristic_hits
            )

        # 2. Summarize changed files
        files_summary_lines = []
        for f in context.changed_files:
            files_summary_lines.append(
                f"- `{f.path}` ({f.status}, +{f.additions}/-{f.deletions}) [Category: {f.file_category}]"
            )
        changed_files_summary = "\n".join(files_summary_lines) or "No individual files parsed."

        quality_findings: List[ScanFinding] = []

        # 3. Handle Mock / Dry-Run mode
        if mock or not self.client.api_key:
            if not self.client.api_key and not mock:
                logger.warning("No NVIDIA_API_KEY detected. Falling back to heuristic assessment engine.")
            report = self._generate_heuristic_report(context, heuristic_hits)
        else:
            # 4. Breaking-change review and fix/quality review run in parallel
            user_prompt = build_pr_review_prompt(
                pr_title=context.title,
                pr_description=context.description or "",
                changed_files_summary=changed_files_summary,
                heuristic_signals=heuristic_signals,
                raw_diff=llm_diff,
            )
            want_advice = bool(scan_cfg.ai_fix_suggestions and findings) or scan_cfg.ai_quality_review
            with ThreadPoolExecutor(max_workers=2) as pool:
                breaking_future = pool.submit(self.client.evaluate_pr, SYSTEM_PROMPT, user_prompt)
                advice_future = None
                if want_advice:
                    advice_future = pool.submit(
                        FixAdvisor(self.client).advise,
                        findings if scan_cfg.ai_fix_suggestions else [],
                        llm_diff,
                        added_lines,
                        scan_cfg.ai_quality_review,
                        scan_cfg.max_ai_findings,
                    )
                try:
                    report = breaking_future.result()
                except Exception as e:
                    logger.error(f"AI API request failed or timed out: {e}. Falling back to heuristic rules engine.")
                    report = self._generate_heuristic_report(context, heuristic_hits)
                    report.summary = f"Notice: AI request timed out or encountered an issue ({e}). Evaluated via production heuristics engine: {report.summary}"
                if advice_future is not None:
                    try:
                        quality_findings = advice_future.result()
                    except Exception as e:
                        logger.error(f"AI fix/quality review failed: {e}. Keeping scanner fix hints only.")

        report.scan_findings = number_findings(findings + quality_findings)
        report.scan_warnings = list(scan_warnings or [])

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

        # Security / vulnerability / secret / quality gates from .prod-guard.yml.
        # The override token only covers breaking changes, never these.
        blocking = [
            f for f in report.scan_findings
            if self.repo_config.gates.blocks(f.kind.value, f.severity.value)
        ]
        if blocking:
            report.verdict = Verdict.BLOCK
        elif report.verdict == Verdict.PASS and any(
            f.severity in (RiskSeverity.CRITICAL, RiskSeverity.HIGH, RiskSeverity.MEDIUM) for f in report.scan_findings
        ):
            report.verdict = Verdict.WARN

        # A scan that did not run is not a clean scan
        if report.scan_warnings and report.verdict == Verdict.PASS:
            report.verdict = Verdict.WARN
        if report.scan_warnings:
            report.summary += " Not fully scanned: " + "; ".join(report.scan_warnings) + "."

        if report.scan_findings:
            worst = report.scan_findings[0].severity  # number_findings sorts most severe first
            if SEVERITY_ORDER.index(worst.value) < SEVERITY_ORDER.index(report.highest_severity.value):
                report.highest_severity = worst
            report.overall_risk_score = max(report.overall_risk_score, SEVERITY_SCORE[worst.value])
            counts = Counter(f.kind.value.lower() for f in report.scan_findings)
            parts = ", ".join(f"{n} {kind}" for kind, n in counts.items())
            report.summary += f" Scanners and code review also found: {parts} issue(s)"
            report.summary += f", {len(blocking)} blocking the merge." if blocking else "."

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
                    file_path=hit.get("file_path") or "See diff",
                    line_range=f"L{hit['line']}" if hit.get("file_path") else None,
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
