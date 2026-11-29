"""Jira Cloud REST client used by cancel compensation.

Authenticates through ``AtlassianAuth``, the same credentials as the MCP bridge:
a service account OAuth credential, or an email and API token. The transport is
injectable so tests never touch the network.
"""

from __future__ import annotations

import json
import urllib.parse
from dataclasses import dataclass
from typing import Any

from ts_harness.integrations.adf import adf_from_text
from ts_harness.integrations.atlassian_auth import AtlassianAuth, AtlassianAuthError
from ts_harness.integrations.github_client import Transport, _urllib_transport


class JiraError(RuntimeError):
    def __init__(self, status: int, message: str):
        super().__init__(f"Jira API error ({status}): {message[:300]}")
        self.status = status


MAX_BULK_CREATE = 50
MAX_PROJECT_PAGES = 20



@dataclass
class JiraClient:
    auth: AtlassianAuth
    transport: Transport = _urllib_transport

    @classmethod
    def from_env(cls, *, transport: Transport | None = None) -> "JiraClient":
        try:
            auth = AtlassianAuth.from_env(transport=transport)
        except AtlassianAuthError as exc:
            raise JiraError(exc.status, str(exc)) from exc
        return cls(auth=auth, transport=transport or _urllib_transport)

    def request(self, method: str, path: str, *, body: dict[str, Any] | None = None) -> Any:
        data = json.dumps(body).encode() if body is not None else None
        status, raw = self._send(method, path, data)
        if status == 401 and self.auth.mode == "oauth":
            self.auth.invalidate()
            status, raw = self._send(method, path, data)
        if status >= 400:
            raise JiraError(status, raw.decode(errors="replace") if raw else "")
        if not raw:
            return {}
        return json.loads(raw.decode())

    def _send(self, method: str, path: str, data: bytes | None) -> tuple[int, bytes]:
        try:
            headers = {
                "Authorization": self.auth.authorization(),
                "Accept": "application/json",
                "User-Agent": "ts-harness",
            }
            url = f"{self.auth.base_url()}{path}"
        except AtlassianAuthError as exc:
            raise JiraError(exc.status, str(exc)) from exc
        if data is not None:
            headers["Content-Type"] = "application/json"
        response = self.transport(method, url, headers, data)
        return response[0], response[1]

    def _issue_path(self, key: str) -> str:
        return f"/rest/api/3/issue/{urllib.parse.quote(key, safe='')}"

    def add_label(self, key: str, label: str) -> None:
        self.request("PUT", self._issue_path(key), body={"update": {"labels": [{"add": label}]}})

    def comment(self, key: str, text: str) -> None:
        self.request("POST", f"{self._issue_path(key)}/comment", body={"body": adf_from_text(text)})

    def comments(self, key: str, *, max_results: int = 50) -> list[dict[str, Any]]:
        """The issue's comments, oldest first (``id``, ``author``, ``created``, ADF ``body``)."""
        payload = self.request("GET", f"{self._issue_path(key)}/comment?maxResults={max(1, min(int(max_results), 100))}&orderBy=created") or {}
        return list(payload.get("comments") or [])

    def transition(self, key: str, name: str) -> bool:
        """Apply the transition named ``name``; ``False`` when the issue has no such transition."""
        payload = self.request("GET", f"{self._issue_path(key)}/transitions") or {}
        wanted = name.strip().lower()
        for option in payload.get("transitions") or []:
            names = {str(option.get("name") or "").lower(), str((option.get("to") or {}).get("name") or "").lower()}
            if wanted in names:
                self.request("POST", f"{self._issue_path(key)}/transitions", body={"transition": {"id": option["id"]}})
                return True
        return False

    def search(self, jql: str, *, max_results: int = 10, fields: list[str] | None = None) -> list[dict[str, Any]]:
        params = urllib.parse.urlencode(
            {
                "jql": jql,
                "maxResults": str(max(1, min(int(max_results), 100))),
                "fields": ",".join(fields or ["summary", "status", "issuetype", "assignee"]),
            }
        )
        payload = self.request("GET", f"/rest/api/3/search/jql?{params}") or {}
        return list(payload.get("issues") or [])

    def get_issue(self, key: str) -> dict[str, Any]:
        fields = "summary,status,issuetype,description,parent,labels,priority,assignee,issuelinks"
        return self.request("GET", f"{self._issue_path(key)}?fields={fields}") or {}

    def attachments(self, key: str) -> list[dict[str, Any]]:
        """Every attachment of the issue: ``[{id, filename, mime, size}]``, in Jira's order."""
        payload = self.request("GET", f"{self._issue_path(key)}?fields=attachment") or {}
        out = []
        for item in (payload.get("fields") or {}).get("attachment") or []:
            if not isinstance(item, dict) or not item.get("id"):
                continue
            try:
                size = int(item.get("size") or 0)
            except (TypeError, ValueError):
                size = 0
            out.append(
                {
                    "id": str(item["id"]),
                    "filename": str(item.get("filename") or ""),
                    "mime": str(item.get("mimeType") or "").lower(),
                    "size": size,
                }
            )
        return out

    def image_attachments(self, key: str) -> list[dict[str, Any]]:
        """The issue's image attachments: ``[{id, filename, mime, size}]``."""
        return [item for item in self.attachments(key) if item["mime"].startswith("image/")]

    def attachment_content(self, attachment_id: str) -> bytes:
        """An attachment's bytes (Jira redirects to its media store; the transport follows it)."""
        status, raw = self._send("GET", f"/rest/api/3/attachment/content/{urllib.parse.quote(str(attachment_id), safe='')}", None)
        if status == 401 and self.auth.mode == "oauth":
            self.auth.invalidate()
            status, raw = self._send("GET", f"/rest/api/3/attachment/content/{urllib.parse.quote(str(attachment_id), safe='')}", None)
        if status >= 400:
            raise JiraError(status, raw.decode(errors="replace") if raw else "")
        return raw or b""

    def list_projects(self, *, action: str = "browse") -> list[dict[str, Any]]:
        projects: list[dict[str, Any]] = []
        for _ in range(MAX_PROJECT_PAGES):
            params = urllib.parse.urlencode(
                {"action": action, "maxResults": "50", "orderBy": "key", "startAt": str(len(projects))}
            )
            payload = self.request("GET", f"/rest/api/3/project/search?{params}") or {}
            page = list(payload.get("values") or [])
            projects.extend(page)
            if not page or payload.get("isLast", True):
                break
        return projects

    def create_issue(self, fields: dict[str, Any]) -> dict[str, Any]:
        return self.request("POST", "/rest/api/3/issue", body={"fields": fields}) or {}

    def update_issue(self, key: str, *, fields: dict[str, Any] | None = None, update: dict[str, Any] | None = None) -> None:
        body: dict[str, Any] = {}
        if fields:
            body["fields"] = fields
        if update:
            body["update"] = update
        self.request("PUT", self._issue_path(key), body=body)

    def bulk_create_issues(self, issues: list[dict[str, Any]]) -> dict[str, Any]:
        if len(issues) > MAX_BULK_CREATE:
            raise JiraError(400, f"at most {MAX_BULK_CREATE} issues per bulk create")
        body = {"issueUpdates": [{"fields": fields} for fields in issues]}
        return self.request("POST", "/rest/api/3/issue/bulk", body=body) or {}

    def link_issues(self, link_type: str, *, inward_key: str, outward_key: str) -> None:
        # For Blocks, outward_key blocks inward_key. POST /issueLink gives the outward
        # description ("blocks") to the body's inwardIssue, so the keys swap.
        body = {"type": {"name": link_type}, "inwardIssue": {"key": outward_key}, "outwardIssue": {"key": inward_key}}
        self.request("POST", "/rest/api/3/issueLink", body=body)

    def browse_url(self, key: str) -> str:
        site = self.auth.site_url
        return f"{site}/browse/{key}" if site else ""
