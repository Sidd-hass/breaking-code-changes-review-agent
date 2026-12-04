"""Detect the CI system and read the pull/merge request details it exposes."""

import json
import os
from dataclasses import dataclass, field
from typing import Optional


@dataclass
class CIPlatform:
    name: str                      # github, gitlab, bitbucket, azure, jenkins, local
    base_branch: Optional[str] = None
    pr_number: Optional[int] = None
    title: Optional[str] = None
    description: Optional[str] = None
    head_sha: Optional[str] = None
    extra: dict = field(default_factory=dict)

    @property
    def is_pull_request(self) -> bool:
        return self.pr_number is not None


def _int(value: Optional[str]) -> Optional[int]:
    try:
        return int(value) if value else None
    except ValueError:
        return None


def _strip_ref(ref: Optional[str]) -> Optional[str]:
    if ref and ref.startswith("refs/heads/"):
        return ref[len("refs/heads/"):]
    return ref or None


def detect_platform(env: Optional[dict] = None) -> CIPlatform:
    """Read PR/MR details from the environment of the CI system running us.

    PROD_GUARD_BASE_BRANCH always wins, so any other CI system can be supported by setting it.
    """
    e = env if env is not None else os.environ
    override = e.get("PROD_GUARD_BASE_BRANCH") or None

    if e.get("GITHUB_ACTIONS") == "true":
        p = CIPlatform("github", head_sha=e.get("GITHUB_SHA"))
        event_path = e.get("GITHUB_EVENT_PATH")
        if event_path and os.path.isfile(event_path):
            with open(event_path, "r", encoding="utf-8") as f:
                pr = (json.load(f) or {}).get("pull_request") or {}
            if pr:
                p.pr_number = pr.get("number")
                p.base_branch = (pr.get("base") or {}).get("ref")
                p.title = pr.get("title")
                p.description = pr.get("body") or ""
                p.head_sha = (pr.get("head") or {}).get("sha") or p.head_sha
    elif e.get("GITLAB_CI") == "true":
        p = CIPlatform(
            "gitlab",
            base_branch=e.get("CI_MERGE_REQUEST_TARGET_BRANCH_NAME"),
            pr_number=_int(e.get("CI_MERGE_REQUEST_IID")),
            title=e.get("CI_MERGE_REQUEST_TITLE"),
            description=e.get("CI_MERGE_REQUEST_DESCRIPTION"),
            head_sha=e.get("CI_COMMIT_SHA"),
            extra={"api_url": e.get("CI_API_V4_URL"), "project_id": e.get("CI_PROJECT_ID")},
        )
    elif e.get("BITBUCKET_BUILD_NUMBER"):
        p = CIPlatform(
            "bitbucket",
            base_branch=e.get("BITBUCKET_PR_DESTINATION_BRANCH"),
            pr_number=_int(e.get("BITBUCKET_PR_ID")),
            head_sha=e.get("BITBUCKET_COMMIT"),
        )
    elif e.get("TF_BUILD", "").lower() == "true":
        p = CIPlatform(
            "azure",
            base_branch=_strip_ref(e.get("SYSTEM_PULLREQUEST_TARGETBRANCH")),
            pr_number=_int(e.get("SYSTEM_PULLREQUEST_PULLREQUESTID")),
            head_sha=e.get("BUILD_SOURCEVERSION"),
        )
    elif e.get("JENKINS_URL"):
        p = CIPlatform(
            "jenkins",
            base_branch=e.get("CHANGE_TARGET"),
            pr_number=_int(e.get("CHANGE_ID")),
            title=e.get("CHANGE_TITLE"),
            head_sha=e.get("GIT_COMMIT"),
        )
    else:
        p = CIPlatform("local")

    if override:
        p.base_branch = override
    return p
