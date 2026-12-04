"""Configuration loader for prod-guard."""

import os
from typing import Optional
from pydantic import BaseModel, Field
from dotenv import load_dotenv

# Load .env if present
load_dotenv()


DEFAULT_BASE_URL = "https://integrate.api.nvidia.com/v1"
DEFAULT_MODEL = "moonshotai/kimi-k3.1-pro"


def _env(*names: str, default: Optional[str] = None) -> Optional[str]:
    """First non-empty environment variable. Empty counts as unset (Actions passes "" for unset inputs)."""
    for name in names:
        value = os.getenv(name)
        if value:
            return value
    return default


def _default_reasoning_effort() -> str:
    explicit = _env("LLM_REASONING_EFFORT", "NVIDIA_REASONING_EFFORT")
    if explicit is not None:
        return "" if explicit.lower() in ("none", "off") else explicit
    # Only the default NVIDIA model is known to accept it; other providers may reject the field
    return "low" if _env("LLM_BASE_URL", "NVIDIA_BASE_URL", default=DEFAULT_BASE_URL) == DEFAULT_BASE_URL else ""


class Settings(BaseModel):
    # LLM: any OpenAI-compatible chat completions API (NVIDIA NIM by default, also OpenAI,
    # Azure OpenAI, OpenRouter, Groq, Ollama, vLLM...). LLM_* variables take precedence over
    # the original NVIDIA_* names, which keep working.
    nvidia_api_key: Optional[str] = Field(
        default_factory=lambda: _env("LLM_API_KEY", "NVIDIA_API_KEY", "OPENAI_API_KEY")
    )
    nvidia_base_url: str = Field(
        default_factory=lambda: _env("LLM_BASE_URL", "NVIDIA_BASE_URL", default=DEFAULT_BASE_URL)
    )
    nvidia_model: str = Field(
        default_factory=lambda: _env("LLM_MODEL", "NVIDIA_MODEL", default=DEFAULT_MODEL)
    )
    temperature: float = Field(default=0.1)
    max_tokens: int = Field(default=16384)
    seed: int = Field(default=0)
    reasoning_effort: str = Field(default_factory=_default_reasoning_effort)
    stream: bool = Field(default=True)
    timeout_seconds: float = Field(default=180.0)

    # GitHub Actions & PR Context
    github_token: Optional[str] = Field(
        default_factory=lambda: os.getenv("GITHUB_TOKEN")
    )
    github_repository: Optional[str] = Field(
        default_factory=lambda: os.getenv("GITHUB_REPOSITORY")
    )
    github_event_path: Optional[str] = Field(
        default_factory=lambda: os.getenv("GITHUB_EVENT_PATH")
    )
    github_sha: Optional[str] = Field(
        default_factory=lambda: os.getenv("GITHUB_SHA")
    )
    pr_number: Optional[int] = Field(
        default_factory=lambda: int(os.getenv("PR_NUMBER")) if os.getenv("PR_NUMBER") else None
    )

    # CI Policy Gates
    fail_on_severity: str = Field(
        default_factory=lambda: os.getenv("FAIL_ON_SEVERITY", "HIGH")  # CRITICAL, HIGH, MEDIUM
    )
    block_on_breaking: bool = Field(
        default_factory=lambda: os.getenv("BLOCK_ON_BREAKING", "true").lower() in ("true", "1", "yes")
    )
    max_diff_chars: int = Field(
        default_factory=lambda: int(os.getenv("MAX_DIFF_CHARS", "60000"))
    )
    sticky_comment: bool = Field(
        default_factory=lambda: os.getenv("STICKY_COMMENT", "true").lower() in ("true", "1", "yes")
    )
    comment_on_pr: bool = Field(
        default_factory=lambda: os.getenv("COMMENT_ON_PR", "true").lower() in ("true", "1", "yes")
    )


def get_settings() -> Settings:
    return Settings()
