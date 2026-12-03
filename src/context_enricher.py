"""Context enricher: categorizes files and flags high-risk patterns in diffs."""

import re
from typing import List, Dict, Any
from .models import ChangedFile, RiskCategory
from .diff_lines import iter_changed_lines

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

# Heuristic patterns that indicate common production breakages.
# "on": "+" scans lines the PR adds, "-" scans lines it removes.
HAZARD_HEURISTICS = [
    {
        "category": RiskCategory.DATABASE_MIGRATION_HAZARD,
        "on": "+",
        "pattern": r"(?i)ALTER\s+TABLE\s+.*(DROP\s+COLUMN|RENAME\s+COLUMN|RENAME\s+TO)",
        "signal": "Dropping or renaming a database column/table directly breaks running instances (V1) during rollout.",
    },
    {
        "category": RiskCategory.DATABASE_MIGRATION_HAZARD,
        "on": "+",
        "pattern": r"(?i)\bDROP\s+TABLE\b",
        "signal": "Dropping a table breaks every running instance that still reads or writes it.",
    },
    {
        "category": RiskCategory.DATABASE_MIGRATION_HAZARD,
        "on": "+",
        "pattern": r"(?i)ADD\s+COLUMN\s+(?!.*\bDEFAULT\b).*\bNOT\s+NULL\b",
        "signal": "Adding NOT NULL column without a default value fails immediately on existing tables with data.",
    },
    {
        "category": RiskCategory.DATABASE_MIGRATION_HAZARD,
        "on": "+",
        "pattern": r"(?i)ALTER\s+COLUMN\s+\S+\s+(SET\s+DATA\s+)?TYPE\b",
        "signal": "Changing a column type rewrites the table under an exclusive lock and can break V1 readers.",
    },
    {
        "category": RiskCategory.DATABASE_MIGRATION_HAZARD,
        "on": "+",
        "pattern": r"(?i)CREATE\s+(UNIQUE\s+)?INDEX\s+(?!CONCURRENTLY)",
        "signal": "Adding an index without CONCURRENTLY in PostgreSQL locks the table against writes.",
    },
    {
        "category": RiskCategory.CONFIG_OR_ENV_MISSING,
        "on": "+",
        "pattern": r"os\.environ\[['\"][A-Z0-9_]+['\"]\]",
        "signal": "Direct os.environ lookup throws KeyError and crashes container on startup if env var is missing in production deployment.",
    },
    {
        "category": RiskCategory.CONFIG_OR_ENV_MISSING,
        "on": "+",
        "pattern": r"process\.env\.[A-Z0-9_]+!",
        "signal": "Non-null asserted process.env lookup: undefined at runtime if the variable is not provisioned in production.",
    },
    {
        "category": RiskCategory.CONFIG_OR_ENV_MISSING,
        "on": "+",
        "pattern": r"ENV\.fetch\(\s*['\"][A-Z0-9_]+['\"]\s*\)",
        "signal": "ENV.fetch without a default raises KeyError on boot if the variable is missing in production.",
    },
    {
        "category": RiskCategory.CONFIG_OR_ENV_MISSING,
        "on": "+",
        "pattern": r"env::var\(\s*\"[A-Z0-9_]+\"\s*\)\s*\.(unwrap|expect)\(",
        "signal": "env::var(...).unwrap() panics on startup if the variable is missing in production.",
    },
    {
        "category": RiskCategory.API_CONTRACT_BREAK,
        "on": "-",
        "pattern": r"(@.*(router|app|bp|api)\.(get|post|put|delete|patch)\(['\"][^'\"]+['\"])",
        "signal": "Removed or changed an existing API endpoint path or HTTP method, breaking active mobile/web/third-party clients.",
    },
    {
        "category": RiskCategory.API_CONTRACT_BREAK,
        "on": "-",
        "pattern": r"\b(router|app)\.(get|post|put|delete|patch)\(\s*['\"][^'\"]+['\"]",
        "signal": "Removed or changed an Express/Koa-style route, breaking clients still calling it.",
    },
    {
        "category": RiskCategory.API_CONTRACT_BREAK,
        "on": "-",
        "pattern": r"@(Get|Post|Put|Delete|Patch|Request)Mapping\(",
        "signal": "Removed or changed a Spring endpoint mapping, breaking clients still calling it.",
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
    """Fast pre-scan for obvious production hazards in the lines a diff adds or removes."""
    compiled = [(h, re.compile(h["pattern"])) for h in HAZARD_HEURISTICS]
    detected = []
    for path, sign, line_no, content in iter_changed_lines(diff_text):
        for heuristic, regex in compiled:
            if heuristic["on"] != sign:
                continue
            m = regex.search(content)
            if m:
                detected.append({
                    "category": heuristic["category"].value,
                    "signal": heuristic["signal"],
                    "matched_snippet": (sign + content.strip())[:160],
                    "file_path": path,
                    "line": line_no,
                })
                break  # one finding per line
    return detected


def enrich_changed_files(files: List[ChangedFile]) -> List[ChangedFile]:
    """Tag each changed file with its architectural classification."""
    enriched = []
    for f in files:
        cat = classify_file(f.path)
        f.file_category = cat
        enriched.append(f)
    return enriched
