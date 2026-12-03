"""NVIDIA API client supporting moonshotai/kimi-k3.1-pro and Nemotron models."""

import json
import logging
import re
import time
from typing import Optional, Dict, Any
import httpx
from ..config import Settings, get_settings
from ..models import AssessmentReport, Verdict, RiskSeverity, RiskCategory, BreakingIssue, RolloutStep

logger = logging.getLogger(__name__)

RETRYABLE_STATUS = {408, 429, 500, 502, 503, 504}


class RetryableAPIError(RuntimeError):
    """Transient API failure (overloaded, rate limited, gateway error)."""


class NemotronClient:
    """Client for querying NVIDIA NIM models including moonshotai/kimi-k3.1-pro."""

    def __init__(self, settings: Optional[Settings] = None):
        self.settings = settings or get_settings()
        self.api_key = self.settings.nvidia_api_key
        self.base_url = self.settings.nvidia_base_url.rstrip("/")
        self.invoke_url = f"{self.base_url}/chat/completions"
        self.model = self.settings.nvidia_model

    def clean_json_response(self, raw_text: str) -> str:
        """Strip markdown code fence blocks if returned by the LLM."""
        text = raw_text.strip()
        # Remove ```json ... ``` or ``` ... ```
        match = re.search(r"```(?:json)?\s*([\s\S]*?)\s*```", text)
        if match:
            return match.group(1).strip()
        return text

    def call_nvidia_api(self, system_prompt: str, user_prompt: str) -> str:
        """Call the model, retrying when the service is overloaded, rate limited or times out."""
        delays = [10, 30]
        for attempt in range(len(delays) + 1):
            try:
                return self._call_once(system_prompt, user_prompt)
            except (RetryableAPIError, httpx.TimeoutException, httpx.TransportError) as e:
                if attempt == len(delays):
                    raise
                logger.warning(f"NVIDIA API attempt {attempt + 1} failed ({e}); retrying in {delays[attempt]}s.")
                time.sleep(delays[attempt])
        raise RuntimeError("unreachable")

    def _call_once(self, system_prompt: str, user_prompt: str) -> str:
        """Invoke NVIDIA NIM API endpoint with streaming and reasoning support."""
        if not self.api_key:
            raise ValueError(
                "NVIDIA API Key not configured! Set NVIDIA_API_KEY environment variable "
                "or pass --api-key flag."
            )

        stream = self.settings.stream
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Accept": "text/event-stream" if stream else "application/json",
            "Content-Type": "application/json",
        }

        payload: Dict[str, Any] = {
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "model": self.model,
            "max_tokens": self.settings.max_tokens,
            "seed": self.settings.seed,
            "stream": stream,
        }

        if self.settings.reasoning_effort:
            payload["reasoning_effort"] = self.settings.reasoning_effort

        timeout = httpx.Timeout(
            timeout=self.settings.timeout_seconds,
            connect=30.0,
            read=self.settings.timeout_seconds,
        )

        with httpx.Client(timeout=timeout) as client:
            if stream:
                # Streaming SSE parser - keeps connection alive during reasoning
                full_content = []
                with client.stream("POST", self.invoke_url, headers=headers, json=payload) as response:
                    if response.status_code != 200:
                        body = response.read().decode("utf-8", errors="replace")
                        error_cls = RetryableAPIError if response.status_code in RETRYABLE_STATUS else RuntimeError
                        raise error_cls(f"NVIDIA API streaming request failed [{response.status_code}]: {body}")

                    for line in response.iter_lines():
                        if not line or not line.startswith("data: "):
                            continue
                        data_str = line[len("data: "):].strip()
                        if data_str == "[DONE]":
                            break
                        try:
                            chunk = json.loads(data_str)
                            choices = chunk.get("choices") or []
                            if not choices:
                                continue
                            delta = choices[0].get("delta", {})
                            content_piece = delta.get("content") or ""
                            if content_piece:
                                full_content.append(content_piece)
                        except Exception:
                            continue

                result = "".join(full_content)
                if not result.strip():
                    raise RetryableAPIError("NVIDIA API returned empty completion stream.")
                return result
            else:
                # Standard non-streaming request
                response = client.post(self.invoke_url, headers=headers, json=payload)
                if response.status_code != 200:
                    error_cls = RetryableAPIError if response.status_code in RETRYABLE_STATUS else RuntimeError
                    raise error_cls(f"NVIDIA API request failed [{response.status_code}]: {response.text}")

                data = response.json()
                choices = data.get("choices", [])
                if not choices:
                    raise RuntimeError(f"No choices returned from model: {data}")

                message = choices[0].get("message", {})
                return message.get("content") or ""

    def evaluate_pr(self, system_prompt: str, user_prompt: str) -> AssessmentReport:
        """Query the model and parse the response into a validated AssessmentReport."""
        try:
            raw_completion = self.call_nvidia_api(system_prompt, user_prompt)
            cleaned_json = self.clean_json_response(raw_completion)
            data = json.loads(cleaned_json)
            return AssessmentReport.model_validate(data)
        except json.JSONDecodeError:
            logger.warning("Failed to directly decode JSON from model. Attempting fuzzy recovery...")
            return self._attempt_fuzzy_json_recovery(raw_completion, "JSON decode error")
        except Exception as e:
            logger.error(f"NVIDIA API call encountered an error: {e}")
            raise e

    def _attempt_fuzzy_json_recovery(self, text: str, error_msg: str) -> AssessmentReport:
        """Fuzzy recovery in case the model returned conversational text wrapping the JSON."""
        start = text.find("{")
        end = text.rfind("}")
        if start != -1 and end != -1:
            snippet = text[start : end + 1]
            try:
                data = json.loads(snippet)
                return AssessmentReport.model_validate(data)
            except Exception:
                pass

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
