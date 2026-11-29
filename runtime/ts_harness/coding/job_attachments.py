"""Ticket files for coding workers, which have no access to the intake bucket.

The worker presents its job token; the memory API confirms it by returning the job's spec (only
while the job runs), and the runtime serves a file only when that spec lists its object key under
``ticket_attachments``. See implementation/attachment_files.py.
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Callable

from ts_harness.coding.github_tokens import JobTokenRejected


class AttachmentNotListed(LookupError):
    pass


def fetch_job_spec(job_id: str, job_token: str, *, base_url: str | None = None) -> dict[str, Any]:
    base = (base_url or os.environ.get("MEMORY_API_URL") or "http://127.0.0.1:18792").rstrip("/")
    request = urllib.request.Request(
        f"{base}/coding-jobs/{urllib.parse.quote(job_id, safe='')}/spec",
        headers={"Authorization": f"Bearer {job_token}"},
    )
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            return json.loads(response.read() or b"{}")
    except urllib.error.HTTPError as exc:
        if exc.code in (400, 401, 403, 404):
            raise JobTokenRejected("job token rejected or job not running") from exc
        raise


def job_attachment(
    job_id: str,
    job_token: str,
    object_key: str,
    *,
    spec: Callable[[str, str], dict[str, Any]] = fetch_job_spec,
    store: Any = None,
) -> tuple[bytes, str, str]:
    """``(data, mime, name)`` of a file the running job's spec lists."""
    if not job_token:
        raise JobTokenRejected("job token required")
    job = spec(job_id, job_token)
    if str(job.get("status") or "") != "running":
        raise JobTokenRejected("job is not running")
    listed = ((job.get("spec") or {}).get("ticket_attachments") or []) if isinstance(job.get("spec"), dict) else []
    item = next((i for i in listed if isinstance(i, dict) and str(i.get("object_key") or "") == object_key), None)
    if not object_key or item is None:
        raise AttachmentNotListed("this job has no such attachment")
    if store is None:
        from ts_harness.intake.blobs import intake_store

        store = intake_store()
    return store.get(object_key), str(item.get("mime") or "application/octet-stream"), str(item.get("name") or "")
