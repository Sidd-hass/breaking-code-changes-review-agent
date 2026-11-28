"""Context enricher: categorizes files and flags high-risk patterns in diffs."""

import re
from typing import List, Dict, Any
from .models import ChangedFile, RiskCategory

# Regex patterns for classifying files
FILE_PATTERNS = {
    "DATABASE_MIGRATION": [
        r"migrations?/",
        r"alembic/",
        r"\.sql$",
        r"schema\.prisma$",
        r"db/migrate/",
        r"flyway",
        r"liquibase",
    ],
    "API_CONTRACT": [
        r"api/",
        r"routes?/",
        r"controllers?/",
        r"endpoints?/",
        r"schemas?/",
        r"openapi\.(ya?ml|json)$",
        r"\.proto$",
        r"schema\.graphql$",
    ],
    "CONFIGURATION_INFRA": [
        r"\.env(\.example)?$",
        r"Dockerfile.*",
        r"docker-compose.*",
        r"k8s/",
        r"helm/",
        r"terraform/",
        r"settings\.py$",
        r"config\.(py|ts|js|json|ya?ml)$",
    ],
    "STATE_OR_QUEUE": [
        r"tasks?\.py$",
        r"celery\.py$",
        r"queues?/",
        r"events?/",
        r"consumers?/",
        r"producers?/",
        r"kafka",
        r"redis",
    ],
    "TEST": [
        r"tests?/",
        r"__tests__/",
        r"test_.*\.py$",
        r".*_test\.py$",
        r".*\.spec\.(ts|js)$",
        r".*\.test\.(ts|js)$",
    ],
}

# Heuristic patterns that indicate common production breakages
HAZARD_HEURISTICS = [
    {
        "category": RiskCategory.DATABASE_MIGRATION_HAZARD,
        "pattern": r"(?i)ALTER\s+TABLE\s+.*(DROP\s+COLUMN|RENAME\s+COLUMN)",
        "signal": "Dropping or renaming a database column directly breaks running instances (V1) during rollout.",
    },
    {
        "category": RiskCategory.DATABASE_MIGRATION_HAZARD,
        "pattern": r"(?i)ADD\s+COLUMN\s+.*\bNOT\s+NULL\b(?!\s+DEFAULT)",
        "signal": "Adding NOT NULL column without a default value fails immediately on existing tables with data.",
    },
    {
        "category": RiskCategory.DATABASE_MIGRATION_HAZARD,
        "pattern": r"(?i)CREATE\s+(UNIQUE\s+)?INDEX\s+(?!CONCURRENTLY)",
        "signal": "Adding an index without CONCURRENTLY in PostgreSQL locks the table against writes.",
    },
    {
        "category": RiskCategory.CONFIG_OR_ENV_MISSING,
        "pattern": r"os\.environ\[[\'\"][A-Z0-9_]+[\'\"]\]",
        "signal": "Direct os.environ lookup throws KeyError and crashes container on startup if env var is missing in production deployment.",
    },
    {
        "category": RiskCategory.API_CONTRACT_BREAK,
        "pattern": r"-(@.*(router|app)\.(get|post|put|delete|patch)\([\'\"][^\'\"]+[\'\"])",
        "signal": "Removed or changed an existing API endpoint path or HTTP method, breaking active mobile/web/third-party clients.",
    },
]


def classify_file(path: str) -> str:
    """Classify the role of a file in the project."""
    for category, patterns in FILE_PATTERNS.items():
        for pat in patterns:
            if re.search(pat, path, re.IGNORECASE):
                return category
    return "BUSINESS_LOGIC"


def scan_heuristic_hazards(diff_text: str) -> List[Dict[str, Any]]:
    """Fast pre-scan for obvious production hazards to highlight in the prompt."""
    detected = []
    for heuristic in HAZARD_HEURISTICS:
        matches = re.finditer(heuristic["pattern"], diff_text)
        for m in matches:
            detected.append({
                "category": heuristic["category"].value,
                "signal": heuristic["signal"],
                "matched_snippet": m.group(0)[:100],
            })
    return detected


def enrich_changed_files(files: List[ChangedFile]) -> List[ChangedFile]:
    """Tag each changed file with its architectural classification."""
    enriched = []
    for f in files:
        cat = classify_file(f.path)
        f.file_category = cat
        enriched.append(f)
    return enriched
