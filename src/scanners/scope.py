"""Keep only scanner findings that the pull request is responsible for."""

from typing import Dict, Iterable, List, Set

from ..models import FindingKind, ScanFinding
from ..repo_config import is_path_ignored


def _touches_added_lines(finding: ScanFinding, added: Set[int]) -> bool:
    if finding.line is None:
        return True  # file-level finding in a changed file
    end = finding.end_line or finding.line
    return any(n in added for n in range(finding.line, end + 1))


def filter_findings(
    findings: Iterable[ScanFinding],
    changed_paths: Iterable[str],
    added_lines: Dict[str, Set[int]],
    ignore_paths: List[str],
    scope: str = "changed_lines",
) -> List[ScanFinding]:
    """Apply ignore_paths and the configured scope.

    Secrets are always kept: gitleaks only scans the PR's own commits, and a secret is a
    leak even in a test file or after a later commit deletes it. ignore_paths (meant to cut
    review noise, e.g. `*.txt`) never hides a vulnerable dependency manifest.
    """
    changed = set(changed_paths)
    kept: List[ScanFinding] = []
    for f in findings:
        if f.kind == FindingKind.SECRET:
            kept.append(f)
            continue
        if f.kind != FindingKind.VULNERABILITY and is_path_ignored(f.file_path, ignore_paths):
            continue
        if scope == "all":
            kept.append(f)
        elif f.file_path not in changed:
            continue
        elif scope == "changed_files" or f.kind == FindingKind.VULNERABILITY:
            kept.append(f)  # a CVE in a manifest/lockfile the PR changed
        elif _touches_added_lines(f, added_lines.get(f.file_path, set())):
            kept.append(f)
    return kept
