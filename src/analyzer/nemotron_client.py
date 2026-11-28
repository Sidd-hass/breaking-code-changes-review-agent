"""NVIDIA Nemotron API client via OpenAI-compatible endpoint."""

import json
import logging
import re
from typing import Optional, Dict, Any
from openai import OpenAI
from ..config import Settings, get_settings
from ..models import AssessmentReport, Verdict, RiskSeverity, RiskCategory, BreakingIssue, RolloutStep

logger = logging.getLogger(__name__)


class NemotronClient:
    """Client for querying NVIDIA Nemotron NIM models."""

    def __init__(self, settings: Optional[Settings] = None):
        self.settings = settings or get_settings()
        self.api_key = self.settings.nvidia_api_key
        self.base_url = self.settings.nvidia_base_url
        self.model = self.settings.nvidia_model

        if self.api_key:
            self.client = OpenAI(
                base_url=self.base_url,
                api_key=self.api_key,
            )
        else:
            self.client = None

    def clean_json_response(self, raw_text: str) -> str:
        """Strip markdown code fence blocks if returned by the LLM."""
        text = raw_text.strip()
        # Remove ```json ... ``` or ``` ... ```
        match = re.search(r"```(?:json)?\s*([\s\S]*?)\s*```", text)
        if match:
            return match.group(1).strip()
        return text

    def call_nemotron(self, system_prompt: str, user_prompt: str) -> str:
        """Call the NVIDIA Nemotron model and return raw completion text."""
        if not self.client:
            raise ValueError(
                "NVIDIA API Key not configured! Set NVIDIA_API_KEY environment variable "
                "or pass --api-key flag."
            )

        response = self.client.chat.completions.create(
            model=self.model,
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            temperature=self.settings.temperature,
            max_tokens=self.settings.max_tokens,
        )

        return response.choices[0].message.content or ""

    def evaluate_pr(self, system_prompt: str, user_prompt: str) -> AssessmentReport:
        """Query Nemotron and parse the response into a validated AssessmentReport."""
        raw_completion = self.call_nemotron(system_prompt, user_prompt)
        cleaned_json = self.clean_json_response(raw_completion)

        try:
            data = json.loads(cleaned_json)
            return AssessmentReport.model_validate(data)
        except (json.JSONDecodeError, Exception) as e:
            logger.warning(f"Failed to directly validate JSON from Nemotron ({e}). Attempting fuzzy recovery...")
            return self._attempt_fuzzy_json_recovery(cleaned_json, str(e))

    def _attempt_fuzzy_json_recovery(self, text: str, error_msg: str) -> AssessmentReport:
        """Fuzzy recovery in case the model returned slightly malformed JSON."""
        # Find first { and last }
        start = text.find("{")
        end = text.rfind("}")
        if start != -1 and end != -1:
            snippet = text[start : end + 1]
            try:
                data = json.loads(snippet)
                return AssessmentReport.model_validate(data)
            except Exception:
                pass

        # Return a warning report explaining the parsing error
        return AssessmentReport(
            summary=f"Automated evaluation completed but model response could not be fully parsed into standard JSON: {error_msg}",
            verdict=Verdict.WARN,
            overall_risk_score=50,
            highest_severity=RiskSeverity.MEDIUM,
            breaking_issues=[
                BreakingIssue(
                    id="PARSE-ERR",
                    title="Model Output Parsing Error",
                    category=RiskCategory.GENERAL_REGRESSION,
                    severity=RiskSeverity.MEDIUM,
                    file_path="N/A",
                    description=text[:500],
                    production_failure_scenario="Could not extract structured JSON report from LLM response.",
                    recommended_fix="Verify NVIDIA API key and token limits or re-run analysis.",
                )
            ],
            safe_rollout_plan=[],
            suggested_tests=["Perform manual sanity review of PR."],
            compatibility_matrix={},
        )
