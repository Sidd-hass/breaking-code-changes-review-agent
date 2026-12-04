"""Sticky merge request note on GitLab (gitlab.com or self-managed)."""

import logging
from typing import Iterator, Optional
from urllib.parse import quote

import httpx

from ..github.client import ANCHOR_TAG

logger = logging.getLogger(__name__)


class GitLabClient:
    """Posts the prod-guard report as one MR note and updates it on every pipeline.

    Needs a token with `api` scope (project/group access token or personal token) in
    GITLAB_TOKEN; CI_JOB_TOKEN cannot write MR notes.
    """

    def __init__(self, api_url: Optional[str], project_id: Optional[str], token: Optional[str]):
        self.api_url = (api_url or "https://gitlab.com/api/v4").rstrip("/")
        self.project = quote(str(project_id or ""), safe="")
        self.headers = {"PRIVATE-TOKEN": token or "", "User-Agent": "prod-guard-ci-agent"}
        self.enabled = bool(token and project_id)

    def _notes(self, client: httpx.Client, mr_iid: int) -> Iterator[dict]:
        page = 1
        while True:
            res = client.get(
                f"{self.api_url}/projects/{self.project}/merge_requests/{mr_iid}/notes",
                params={"per_page": 100, "page": page, "sort": "asc"},
            )
            if res.status_code != 200:
                logger.warning(f"GitLab: listing MR notes failed: {res.status_code} {res.text[:200]}")
                return
            items = res.json()
            yield from items
            if len(items) < 100:
                return
            page += 1

    def post_or_update_note(self, mr_iid: int, body: str) -> bool:
        if not self.enabled:
            return False
        base = f"{self.api_url}/projects/{self.project}/merge_requests/{mr_iid}/notes"
        with httpx.Client(headers=self.headers, timeout=30.0) as client:
            for note in self._notes(client, mr_iid):
                if ANCHOR_TAG in (note.get("body") or ""):
                    res = client.put(f"{base}/{note['id']}", json={"body": body})
                    if res.status_code == 200:
                        return True
                    # Don't post a second copy: repeated failures would pile up duplicate notes
                    logger.warning(f"GitLab: updating note failed: {res.status_code} {res.text[:200]}")
                    return False
            res = client.post(base, json={"body": body})
            if res.status_code in (200, 201):
                return True
            logger.error(f"GitLab: posting MR note failed: {res.status_code} {res.text[:200]}")
            return False
