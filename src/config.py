"""Configuration loader for prod-guard."""

import os
from typing import Optional
from pydantic import BaseModel, Field
from dotenv import load_dotenv

# Load .env if present
load_dotenv()


class Settings(BaseModel):
    # NVIDIA Nemotron Configuration
    nvidia_api_key: Optional[str] = Field(
        default_factory=lambda: os.getenv("NVIDIA_API_KEY") or os.getenv("OPENAI_API_KEY")
    )
    nvidia_base_url: str = Field(
        default_factory=lambda: os.getenv("NVIDIA_BASE_URL", "https://integrate.api.nvidia.com/v1")
    )
    nvidia_model: str = Field(
        default_factory=lambda: os.getenv("NVIDIA_MODEL", "nvidia/llama-3.1-nemotron-70b-instruct")
    )
    temperature: float = Field(default=0.1)  # Low temp for deterministic and strict assessment
    max_tokens: int = Field(default=4096)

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


def get_settings() -> Settings:
    return Settings()
