"""Git diff parser and PR context extractor for both local CLI and GitHub Actions."""

import json
import os
import re
import subprocess
from typing import List, Optional, Tuple
from .models import ChangedFile, PRContext
from .context_enricher import enrich_changed_files

# Extra unchanged lines around each change, so the model sees e.g. the env block a changed
# line belongs to (with the default 3, the first self-review flagged a "missing" setting
# that sat just outside the hunk).
DIFF_CONTEXT = "-U10"


def run_git_command(args: List[str], cwd: Optional[str] = None) -> Tuple[int, str, str]:
    """Execute a git command safely."""
    try:
        proc = subprocess.run(
            ["git"] + args,
            cwd=cwd or os.getcwd(),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
        return proc.returncode, proc.stdout, proc.stderr
    except FileNotFoundError:
        return 1, "", "git executable not found in PATH"


def parse_unified_diff(diff_text: str) -> List[ChangedFile]:
    """Parse a unified git diff into individual ChangedFile objects."""
    files: List[ChangedFile] = []
    current_file: Optional[ChangedFile] = None
    current_patch_lines: List[str] = []

    # Regex for file header: diff --git a/path b/path
    diff_header_pattern = re.compile(r"^diff --git a/(.*) b/(.*)$")

    for line in diff_text.splitlines(keepends=True):
        match = diff_header_pattern.match(line)
        if match:
            # Save previous file if exists
            if current_file:
                current_file.patch = "".join(current_patch_lines)
                files.append(current_file)
                current_patch_lines = []

            file_path = match.group(2)
            current_file = ChangedFile(
                path=file_path,
                status="modified",
                additions=0,
                deletions=0,
                patch="",
            )
            current_patch_lines.append(line)
        else:
            if current_file:
                current_patch_lines.append(line)
                if line.startswith("+++ /dev/null"):
                    current_file.status = "deleted"
                elif line.startswith("--- /dev/null"):
                    current_file.status = "added"
                elif line.startswith("+") and not line.startswith("+++"):
                    current_file.additions += 1
                elif line.startswith("-") and not line.startswith("---"):
                    current_file.deletions += 1

    if current_file:
        current_file.patch = "".join(current_patch_lines)
        files.append(current_file)

    return enrich_changed_files(files)


def extract_local_diff(base_branch: str = "main", max_diff_chars: int = 60000) -> PRContext:
    """Extract diff from the local git repository against a base branch."""
    # Check if inside git repo
    code, _, _ = run_git_command(["rev-parse", "--is-inside-work-tree"])
    if code != 0:
        raise RuntimeError("Current directory is not a git repository.")

    # Get branch name
    _, current_branch, _ = run_git_command(["rev-parse", "--abbrev-ref", "HEAD"])
    current_branch = current_branch.strip()

    # Get recent commit message as title
    _, commit_msg, _ = run_git_command(["log", "-1", "--pretty=%B"])
    title = commit_msg.strip().split("\n")[0] if commit_msg else f"Changes on {current_branch}"

    # Try 3-dot diff first, fallback to 2-dot
    code, diff_out, err = run_git_command(["diff", DIFF_CONTEXT, f"{base_branch}...HEAD"])
    if code != 0:
        code, diff_out, err = run_git_command(["diff", DIFF_CONTEXT, base_branch])
        if code != 0:
            # Fallback to diff against HEAD
            code, diff_out, err = run_git_command(["diff", DIFF_CONTEXT, "HEAD~1"])
            if code != 0:
                raise RuntimeError(f"Could not compute git diff against {base_branch}: {err}")

    raw_diff = diff_out
    if len(raw_diff) > max_diff_chars:
        truncated_note = f"\n\n[... Diff truncated: {len(raw_diff)} total characters exceed limit of {max_diff_chars} ...]\n"
        diff_for_parsing = raw_diff[:max_diff_chars] + truncated_note
    else:
        diff_for_parsing = raw_diff

    changed_files = parse_unified_diff(raw_diff)
    total_adds = sum(f.additions for f in changed_files)
    total_dels = sum(f.deletions for f in changed_files)

    return PRContext(
        title=title,
        description="Local branch inspection",
        base_branch=base_branch,
        head_branch=current_branch,
        changed_files=changed_files,
        raw_diff=diff_for_parsing,
        total_additions=total_adds,
        total_deletions=total_dels,
    )


def extract_from_github_event(event_path: str, max_diff_chars: int = 60000) -> PRContext:
    """Extract PR context directly from GitHub Actions event payload."""
    if not os.path.exists(event_path):
        raise FileNotFoundError(f"GitHub event file not found: {event_path}")

    with open(event_path, "r", encoding="utf-8") as f:
        event = json.load(f)

    pr = event.get("pull_request")
    if not pr:
        raise ValueError("GitHub event payload does not contain 'pull_request'. Is this a pull_request workflow?")

    pr_number = pr.get("number")
    title = pr.get("title", "Untitled PR")
    body = pr.get("body", "") or ""
    author = pr.get("user", {}).get("login", "unknown")
    base_ref = pr.get("base", {}).get("ref", "main")
    head_ref = pr.get("head", {}).get("ref", "feature")

    # In GitHub Actions checkout, origin/base_ref is fetched or we compute git diff
    code, diff_out, _ = run_git_command(["diff", DIFF_CONTEXT, f"origin/{base_ref}...HEAD"])
    if code != 0 or not diff_out.strip():
        # Fallback to diff with HEAD~1 or base
        code, diff_out, _ = run_git_command(["diff", DIFF_CONTEXT, f"origin/{base_ref}"])
        if code != 0:
            diff_out = ""

    if len(diff_out) > max_diff_chars:
        truncated_note = f"\n\n[... Diff truncated: {len(diff_out)} total characters exceed limit of {max_diff_chars} ...]\n"
        diff_for_parsing = diff_out[:max_diff_chars] + truncated_note
    else:
        diff_for_parsing = diff_out

    changed_files = parse_unified_diff(diff_out) if diff_out else []
    total_adds = pr.get("additions", sum(f.additions for f in changed_files))
    total_dels = pr.get("deletions", sum(f.deletions for f in changed_files))

    return PRContext(
        pr_number=pr_number,
        title=title,
        description=body,
        author=author,
        base_branch=base_ref,
        head_branch=head_ref,
        changed_files=changed_files,
        raw_diff=diff_for_parsing,
        total_additions=total_adds,
        total_deletions=total_dels,
    )


def extract_from_diff_file(file_path: str, title: str = "Test PR Diff") -> PRContext:
    """Load a PR context from an offline .diff or .patch file."""
    if not os.path.exists(file_path):
        raise FileNotFoundError(f"Diff file not found: {file_path}")

    with open(file_path, "r", encoding="utf-8") as f:
        diff_text = f.read()

    changed_files = parse_unified_diff(diff_text)
    total_adds = sum(f.additions for f in changed_files)
    total_dels = sum(f.deletions for f in changed_files)

    return PRContext(
        title=title,
        description=f"Loaded from diff file: {os.path.basename(file_path)}",
        base_branch="main",
        head_branch="feature",
        changed_files=changed_files,
        raw_diff=diff_text,
        total_additions=total_adds,
        total_deletions=total_dels,
    )
