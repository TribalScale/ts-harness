"""The Jira ticket's files in a coding job's workspace, outside the repository.

``prepare_ticket_delivery`` stores a ticket's file attachments and the job gets references
(``CodingRequest.ticket_attachments``). Before OpenCode starts, they are written to
``<workspace>/.ts-harness/attachments/<name>``: the repository is ``<workspace>/repo``, so nothing
here can be committed by accident. The agent reads them by absolute path (the prompt lists them).

Bytes come from the intake bucket. A worker has no access to the bucket: it asks the runtime with
its job token (``GET /internal/coding-jobs/<job>/attachment?key=...``), which serves only the files
the job's own spec lists. A run inside the runtime reads the bucket directly. A file that cannot be
fetched is listed as unavailable; it never stops the run.
"""

from __future__ import annotations

import logging
import os
import shutil
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable

from ts_harness.jira.ticket_files import ATTACHMENTS_DIR, human_size, safe_filename

logger = logging.getLogger(__name__)

Fetch = Callable[[dict[str, Any]], bytes]
FETCH_TIMEOUT = 120


def _runtime_fetch(runtime_url: str, job_id: str, token: str) -> Fetch:
    def fetch(item: dict[str, Any]) -> bytes:
        query = urllib.parse.urlencode({"key": str(item.get("object_key") or "")})
        url = f"{runtime_url.rstrip('/')}/internal/coding-jobs/{urllib.parse.quote(job_id, safe='')}/attachment?{query}"
        request = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}"})
        with urllib.request.urlopen(request, timeout=FETCH_TIMEOUT) as response:
            return response.read()

    return fetch


def _store_fetch(item: dict[str, Any]) -> bytes:
    from ts_harness.intake.blobs import intake_store

    return intake_store().get(str(item.get("object_key") or ""))


def default_fetch(environ: dict[str, str] | None = None) -> Fetch:
    """From the runtime with the job token inside a worker, else from the bucket."""
    env = os.environ if environ is None else environ
    runtime_url, job_id, token = env.get("HARNESS_RUNTIME_URL", ""), env.get("JOB_ID", ""), env.get("JOB_TOKEN", "")
    if runtime_url and job_id and token:
        return _runtime_fetch(runtime_url, job_id, token)
    return _store_fetch


def attachments_dir(workspace_dir: Path) -> Path:
    return Path(workspace_dir) / ATTACHMENTS_DIR


def materialize_ticket_attachments(
    workspace_dir: Path, items: list[dict[str, Any]] | None, *, fetch: Fetch | None = None
) -> list[dict[str, Any]]:
    """Write each file into ``<workspace>/.ts-harness/attachments/``; return what the prompt lists:
    ``[{name, kind, size, path, error}]`` (``path`` absolute, "" when the file is unavailable)."""
    entries = [item for item in items or [] if isinstance(item, dict) and item.get("object_key")]
    if not entries:
        return []
    folder = attachments_dir(workspace_dir)
    # A reused workspace (a revision) gets the files afresh.
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir(parents=True, exist_ok=True)
    root = folder.resolve()
    fetch = fetch or default_fetch()
    taken: set[str] = set()
    written: list[dict[str, Any]] = []
    for item in entries:
        name = safe_filename(str(item.get("name") or item.get("original_name") or ""), taken)
        target = (folder / name).resolve()
        entry = {"name": name, "kind": str(item.get("kind") or item.get("mime") or "file"),
                 "size": int(item.get("size") or 0), "path": "", "error": ""}
        if target.parent != root:
            entry["error"] = "unsafe file name"
            written.append(entry)
            continue
        try:
            data = fetch(item)
        except Exception as exc:  # noqa: BLE001 - the run goes on without this file
            logger.warning("ticket attachment %s not fetched: %s", name, exc)
            entry["error"] = f"could not be fetched ({str(exc)[:120]})"
            written.append(entry)
            continue
        if not data:
            entry["error"] = "empty"
            written.append(entry)
            continue
        target.write_bytes(data)
        entry.update(path=str(target), size=len(data))
        written.append(entry)
    return written


def render_attachments_prompt(files: list[dict[str, Any]]) -> str:
    """The prompt's list of the ticket's files with their absolute paths."""
    if not files:
        return ""
    lines = ["Files attached to the Jira ticket (harness files outside the repository, not part of your change):"]
    for item in files:
        where = item["path"] or f"(unavailable: {item.get('error') or 'not fetched'})"
        lines.append(f"- {item['name']} ({item['kind']}, {human_size(int(item.get('size') or 0))}): {where}")
    lines.append(
        "Read them where the work order needs them: they are the real input format and data. Copy a file into "
        "the repository (for example as a test fixture) only when the work order calls for it, and never commit "
        "secrets or personal data from them."
    )
    return "\n".join(lines) + "\n"
