"""Convert SARIF 2.1.0 output from any scanner into ScanFinding objects.

Every scanner prod-guard runs (gitleaks, semgrep, trivy) emits SARIF, and so do most
language linters (ESLint, Ruff, golangci-lint, CodeQL, PMD, ...). Dropping any extra
`*.sarif` file into the scan directory adds its findings to the PR report.
"""

import glob
import json
import logging
import os
import re
from typing import Any, Dict, List, Optional
from urllib.parse import unquote

from ..models import FindingKind, RiskSeverity, ScanFinding

logger = logging.getLogger(__name__)

# Where scripts/run-scanners.sh mounts the repository inside scanner containers.
CONTAINER_ROOTS = ("/repo/", "/src/", "/github/workspace/")

SECRET_FIX = (
    "Treat this secret as compromised: revoke/rotate it at the provider now, then remove it "
    "from the code and load it from the environment or a secret manager (GitHub Actions secrets, "
    "Vault, AWS/GCP/Azure secret manager). Deleting the line is not enough: it stays in git "
    "history, so rotate first and purge history (git filter-repo) if the repo is public."
)

VULN_ID_RE = re.compile(r"^(CVE|GHSA|PYSEC|GO|RUSTSEC|OSV|SNYK|DLA|DSA|USN|ALAS|RHSA)-", re.IGNORECASE)
TRIVY_FIELD_RE = re.compile(r"^(Package|Installed Version|Fixed Version|Severity):\s*(.*)$", re.MULTILINE)

KIND_PREFIX = {
    FindingKind.SECURITY: "SEC",
    FindingKind.VULNERABILITY: "VULN",
    FindingKind.SECRET: "SECRET",
    FindingKind.QUALITY: "QUAL",
}


def _text(obj: Optional[Dict[str, Any]]) -> str:
    if not obj:
        return ""
    return (obj.get("text") or obj.get("markdown") or "").strip()


def _truncate(text: str, limit: int = 600) -> str:
    text = text.strip()
    return text if len(text) <= limit else text[: limit - 3].rstrip() + "..."


def normalize_path(uri: str) -> str:
    """Turn a SARIF artifact URI into a repo-relative path."""
    path = unquote(uri or "")
    if path.startswith("file://"):
        path = path[len("file://"):]
    path = path.replace("\\", "/")
    for root in CONTAINER_ROOTS:
        if path.startswith(root):
            return path[len(root):]
    # Native scanners (prod-guard Docker image) may report absolute paths under the repo
    for root in (os.getenv("GITHUB_WORKSPACE", ""), os.getcwd()):
        root = root.replace("\\", "/").rstrip("/")
        if root and path.startswith(root + "/"):
            return path[len(root) + 1:]
    return path[2:] if path.startswith("./") else path


def _severity(rule: Dict[str, Any], result: Dict[str, Any]) -> RiskSeverity:
    props = rule.get("properties") or {}
    tags = [str(t).upper() for t in props.get("tags", [])]
    for sev in ("CRITICAL", "HIGH", "MEDIUM", "LOW"):
        if sev in tags:
            return RiskSeverity(sev)

    score = props.get("security-severity")
    try:
        score = float(score) if score is not None else None
    except (TypeError, ValueError):
        score = None
    if score is not None:
        if score >= 9.0:
            return RiskSeverity.CRITICAL
        if score >= 7.0:
            return RiskSeverity.HIGH
        if score >= 4.0:
            return RiskSeverity.MEDIUM
        return RiskSeverity.LOW

    level = result.get("level") or (rule.get("defaultConfiguration") or {}).get("level") or "warning"
    return {"error": RiskSeverity.HIGH, "warning": RiskSeverity.MEDIUM}.get(level, RiskSeverity.LOW)


def _kind(tool: str, rule_id: str, rule: Dict[str, Any]) -> FindingKind:
    tool = tool.lower()
    tags = [str(t).lower() for t in (rule.get("properties") or {}).get("tags", [])]
    # Secret rules from any tool (e.g. Semgrep's generic.secrets.*) must be handled as secrets:
    # redacted before the model sees the diff, and never quoted inline
    if (
        "gitleaks" in tool
        or any(t in ("secret", "secrets") for t in tags)
        or re.search(r"(^|[.\-_/])secrets?([.\-_/]|$)", (rule_id or "").lower())
    ):
        return FindingKind.SECRET
    if VULN_ID_RE.match(rule_id or "") or "vulnerability" in tags:
        return FindingKind.VULNERABILITY
    if "trivy" in tool:
        return FindingKind.SECURITY  # IaC / Dockerfile misconfiguration
    if "security" in tags or any(t.startswith("cwe") or "cwe-" in t for t in tags):
        return FindingKind.SECURITY
    if "codeql" in tool and "security" in " ".join(tags):
        return FindingKind.SECURITY
    return FindingKind.QUALITY


PROMO_RE = re.compile(r"^.*(Enable cross-file analysis|sg\.run/pro).*$", re.MULTILINE)
ADVICE_RE = re.compile(
    r"\b(instead|use |using |ensure|consider|avoid|recommend|should|make sure|prefer|sanitiz|validat|escape|parameteri)",
    re.IGNORECASE,
)


def _strip_promo(text: str) -> str:
    return PROMO_RE.sub("", text).strip()


def _sentences(text: str) -> List[str]:
    return [s.strip() for s in re.split(r"(?<=[.!?])\s+", text.replace("\n", " ")) if s.strip()]


def _first_sentence(text: str) -> str:
    sentences = _sentences(text)
    return _truncate(sentences[0].rstrip("."), 120) if sentences else ""


def _advice_sentences(text: str) -> str:
    """Pull the remediation sentences ("Use X instead", "Ensure ...") out of a rule message."""
    sentences = _sentences(text)[1:]  # the first sentence states the problem
    return " ".join(s for s in sentences if ADVICE_RE.search(s))


def _version_key(version: str):
    return tuple(int(p) if p.isdigit() else 0 for p in re.split(r"[.\-+]", version.strip()) if p)


def _trivy_vuln_fix(message: str, file_path: str) -> str:
    fields = dict(TRIVY_FIELD_RE.findall(message))
    pkg = fields.get("Package", "the package")
    installed = fields.get("Installed Version", "")
    fixed = fields.get("Fixed Version", "").strip()
    if fixed:
        return (
            f"Upgrade `{pkg}` from `{installed}` to `{fixed}` or later in `{file_path}`, "
            "regenerate the lockfile, and re-run the tests."
        )
    return (
        f"No patched version of `{pkg}` is published yet. Check whether the vulnerable code path is "
        "reachable; if it is, switch to an alternative package or add a mitigation, otherwise document "
        "the accepted risk."
    )


def _suggested_code_from_fixes(result: Dict[str, Any]) -> Optional[str]:
    """Use a SARIF autofix (e.g. Semgrep `fix:`) as a suggestion when it replaces a region."""
    for fix in result.get("fixes") or []:
        for change in fix.get("artifactChanges") or []:
            for repl in change.get("replacements") or []:
                content = (repl.get("insertedContent") or {}).get("text")
                if content is not None:
                    return content
    return None


def parse_sarif(data: Dict[str, Any]) -> List[ScanFinding]:
    """Parse one SARIF document. IDs are assigned later by `number_findings`."""
    findings: List[ScanFinding] = []
    for run in data.get("runs") or []:
        driver = ((run.get("tool") or {}).get("driver")) or {}
        tool = (driver.get("name") or "scanner").strip()
        rules_list = driver.get("rules") or []
        rules_by_id = {r.get("id"): r for r in rules_list if isinstance(r, dict)}

        for result in run.get("results") or []:
            rule_id = result.get("ruleId") or ""
            rule = rules_by_id.get(rule_id)
            if rule is None and isinstance(result.get("ruleIndex"), int) and result["ruleIndex"] < len(rules_list):
                rule = rules_list[result["ruleIndex"]]
            rule = rule or {}

            locations = result.get("locations") or []
            phys = (locations[0].get("physicalLocation") if locations else None) or {}
            file_path = normalize_path((phys.get("artifactLocation") or {}).get("uri", ""))
            region = phys.get("region") or {}
            line = region.get("startLine")
            end_line = region.get("endLine") or line

            message = _strip_promo(_text(result.get("message")))
            kind = _kind(tool, rule_id, rule)
            title = _text(rule.get("shortDescription")) or rule.get("name") or rule_id or message.split("\n")[0]
            help_text = _strip_promo(_text(rule.get("help")) or _text(rule.get("fullDescription")))
            if title.startswith("Semgrep Finding") or title == rule_id:
                title = _first_sentence(message) or title

            if kind == FindingKind.SECRET:
                severity = RiskSeverity.CRITICAL
                fix = SECRET_FIX
                description = f"A {rule_id or 'secret'} credential was committed in this pull request."
            elif kind == FindingKind.VULNERABILITY:
                severity = _severity(rule, result)
                fix = _trivy_vuln_fix(message, file_path) if "Package:" in message else _truncate(help_text)
                description = _truncate(_text(rule.get("fullDescription")) or message, 500)
            elif "trivy" in tool.lower():
                # IaC / Dockerfile misconfiguration: "Message:" holds the concrete fix
                severity = _severity(rule, result)
                fix_line = re.search(r"^Message:\s*(.+)$", message, re.MULTILINE)
                full = _text(rule.get("fullDescription"))
                fix = _truncate(" ".join(p for p in (fix_line.group(1).rstrip(".") + "." if fix_line else "", full) if p))
                description = _truncate(full or message, 500)
            else:
                severity = _severity(rule, result)
                advice = _advice_sentences(message)
                fix = advice or (_truncate(help_text) if help_text and help_text != message else "")
                description = _truncate(message, 500)

            refs = [rule["helpUri"]] if rule.get("helpUri") else []
            pkg_fields = dict(TRIVY_FIELD_RE.findall(message)) if kind == FindingKind.VULNERABILITY else {}
            findings.append(
                ScanFinding(
                    id="",
                    kind=kind,
                    source=tool.lower().split()[0],
                    rule_id=rule_id or None,
                    severity=severity,
                    title=_truncate(title, 140),
                    file_path=file_path or "N/A",
                    line=line,
                    end_line=end_line,
                    description=description,
                    fix=fix,
                    suggested_code=_suggested_code_from_fixes(result),
                    references=refs,
                    package=pkg_fields.get("Package") or None,
                    installed_version=pkg_fields.get("Installed Version") or None,
                    fixed_version=(pkg_fields.get("Fixed Version") or "").strip() or None,
                )
            )
    return findings


def _rank(f: ScanFinding) -> int:
    return SEVERITY_ORDER.index(f.severity.value)


def group_vulnerabilities(findings: List[ScanFinding]) -> List[ScanFinding]:
    """One finding per vulnerable package, with a single upgrade target that fixes every CVE."""
    groups: Dict[tuple, List[ScanFinding]] = {}
    for f in findings:
        groups.setdefault((f.file_path, f.package, f.installed_version), []).append(f)

    merged: List[ScanFinding] = []
    for (file_path, pkg, installed), items in groups.items():
        items.sort(key=_rank)
        worst = items[0]
        if len(items) == 1:
            merged.append(worst)
            continue
        cves = [i.rule_id for i in items if i.rule_id]
        fixed_versions = [
            v.strip() for i in items if i.fixed_version for v in i.fixed_version.split(",") if v.strip()
        ]
        unfixed = [i.rule_id for i in items if not i.fixed_version]
        target = max(fixed_versions, key=_version_key) if fixed_versions else None
        fix = (
            f"Upgrade `{pkg}` from `{installed}` to `{target}` or later in `{file_path}`; that single upgrade "
            f"covers every listed advisory with a published fix. Regenerate the lockfile and re-run the tests."
            if target else _trivy_vuln_fix("", file_path)
        )
        if unfixed:
            fix += f" No fix is published yet for: {', '.join(unfixed)}."
        details = "\n".join(f"- `{i.severity.value}` {i.rule_id}: {i.title}" for i in items)
        merged.append(
            worst.model_copy(update={
                "title": f"{pkg} {installed} has {len(items)} known vulnerabilities",
                "rule_id": ", ".join(cves[:3]) + (f" +{len(cves) - 3} more" if len(cves) > 3 else ""),
                "description": f"Advisories affecting this version:\n{details}",
                "fix": fix,
                "fixed_version": target,
                "references": [r for i in items[:3] for r in i.references],
            })
        )
    return merged


def collapse_same_line(findings: List[ScanFinding]) -> List[ScanFinding]:
    """Several rules often flag one line (e.g. 4 SQL-injection rules): keep the most severe."""
    groups: Dict[tuple, List[ScanFinding]] = {}
    order: List[tuple] = []
    for f in findings:
        key = (f.kind, f.file_path, f.line) if f.line else (f.kind, f.file_path, f.rule_id, id(f))
        if key not in groups:
            order.append(key)
        groups.setdefault(key, []).append(f)
    merged = []
    for key in order:
        items = sorted(groups[key], key=_rank)
        best = items[0]
        others = [i.rule_id for i in items[1:] if i.rule_id and i.rule_id != best.rule_id]
        if others:
            sentences: List[str] = []
            for i in items:
                for s in _sentences(i.fix):
                    if s not in sentences:
                        sentences.append(s)
            best = best.model_copy(update={
                "description": best.description + "\n\nAlso flagged by: " + ", ".join(f"`{o}`" for o in others),
                "fix": _truncate(" ".join(sentences), 900),
            })
        merged.append(best)
    return merged


def dedupe_findings(findings: List[ScanFinding]) -> List[ScanFinding]:
    vulns = [f for f in findings if f.kind == FindingKind.VULNERABILITY]
    rest = [f for f in findings if f.kind != FindingKind.VULNERABILITY]
    return collapse_same_line(rest) + group_vulnerabilities(vulns)


SEVERITY_ORDER = ["CRITICAL", "HIGH", "MEDIUM", "LOW", "NEGLIGIBLE"]


def number_findings(findings: List[ScanFinding]) -> List[ScanFinding]:
    """Sort most severe first and assign stable IDs like SEC-001, VULN-002."""
    findings = sorted(findings, key=lambda f: (SEVERITY_ORDER.index(f.severity.value), f.file_path, f.line or 0))
    counters: Dict[FindingKind, int] = {}
    for f in findings:  # continue numbering after IDs assigned in an earlier pass
        if f.id and f.id.rsplit("-", 1)[-1].isdigit():
            counters[f.kind] = max(counters.get(f.kind, 0), int(f.id.rsplit("-", 1)[-1]))
    for f in findings:
        if not f.id:
            counters[f.kind] = counters.get(f.kind, 0) + 1
            f.id = f"{KIND_PREFIX[f.kind]}-{counters[f.kind]:03d}"
    return findings


def load_scanner_status(sarif_dir: str) -> List[str]:
    """Return a warning per scanner that failed or was skipped (from scripts/run-scanners.sh)."""
    path = os.path.join(sarif_dir, "scanner-status.txt")
    if not os.path.isfile(path):
        return []
    warnings = []
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            name, _, state = line.strip().partition("=")
            if name and state != "ok":
                warnings.append(f"{name} {state or 'did not report a result'}")
    return warnings


def load_sarif_dir(sarif_dir: str) -> List[ScanFinding]:
    """Load every *.sarif / *.sarif.json file in a directory."""
    findings: List[ScanFinding] = []
    paths = sorted(glob.glob(os.path.join(sarif_dir, "*.sarif")) + glob.glob(os.path.join(sarif_dir, "*.sarif.json")))
    for path in paths:
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, json.JSONDecodeError) as e:
            logger.warning(f"Skipping unreadable SARIF file {path}: {e}")
            continue
        parsed = parse_sarif(data)
        logger.info(f"Loaded {len(parsed)} findings from {os.path.basename(path)}")
        findings.extend(parsed)
    return dedupe_findings(findings)
