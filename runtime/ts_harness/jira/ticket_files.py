"""A Jira ticket's file attachments, for its coding run: spreadsheets, PDFs, JSON, text, documents.

``prepare_ticket_delivery`` reads every attachment that is not an image (images become design
references), within limits, and stores each in the intake bucket under ``design/<tenant>/files/``
(kept as long as design references). The step's output carries a reference per file
(``ticket_attachments``: name, type, size, object key, a short shape summary), and the work order
body gets a ``## Ticket attachments`` section listing them, so code review and QA see them too.

The coding job downloads them into ``<workspace>/.ts-harness/attachments/<name>``, next to the
repository and outside it, so nothing is committed by accident (implementation/attachment_files.py).

Limits (environment, best effort; a file over a limit is skipped and listed in ``warnings``):

- ``TS_HARNESS_TICKET_ATTACHMENT_MAX_MB``: per file, default 10.
- ``TS_HARNESS_TICKET_ATTACHMENTS_TOTAL_MB``: all files of a ticket, default 30.
- ``TS_HARNESS_TICKET_ATTACHMENTS_MAX_COUNT``: files per ticket, default 20.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import logging
import mimetypes
import os
import re
import zipfile
from dataclasses import dataclass
from typing import Any
from xml.etree import ElementTree

logger = logging.getLogger(__name__)

FILES_PREFIX = "design/"
ATTACHMENTS_DIR = ".ts-harness/attachments"
SECTION_HEADING = "## Ticket attachments"
DEFAULT_MAX_FILE_MB = 10
DEFAULT_MAX_TOTAL_MB = 30
DEFAULT_MAX_COUNT = 20
_MAX_NAME = 120
_UNSAFE = re.compile(r"[^A-Za-z0-9._()+ -]+")
_SEGMENT = re.compile(r"[^A-Za-z0-9_.-]+")
# Summaries read at most this much uncompressed XML per sheet, and this many sheets.
_SUMMARY_SHEETS = 10
_SUMMARY_XML_BYTES = 40_000_000
_HEADER_CELLS = 15

_KINDS = {
    ".xlsx": "Excel spreadsheet",
    ".xlsm": "Excel spreadsheet",
    ".xls": "Excel spreadsheet (legacy)",
    ".ods": "OpenDocument spreadsheet",
    ".csv": "CSV",
    ".tsv": "TSV",
    ".pdf": "PDF",
    ".json": "JSON",
    ".txt": "text",
    ".md": "Markdown",
    ".docx": "Word document",
    ".doc": "Word document (legacy)",
    ".xml": "XML",
    ".yaml": "YAML",
    ".yml": "YAML",
    ".zip": "ZIP archive",
}


@dataclass(frozen=True)
class Limits:
    max_file_bytes: int
    max_total_bytes: int
    max_count: int


def _env_int(name: str, default: int) -> int:
    try:
        value = int(str(os.environ.get(name) or "").strip() or default)
    except ValueError:
        return default
    return max(0, value)


def limits() -> Limits:
    return Limits(
        max_file_bytes=_env_int("TS_HARNESS_TICKET_ATTACHMENT_MAX_MB", DEFAULT_MAX_FILE_MB) * 1024 * 1024,
        max_total_bytes=_env_int("TS_HARNESS_TICKET_ATTACHMENTS_TOTAL_MB", DEFAULT_MAX_TOTAL_MB) * 1024 * 1024,
        max_count=_env_int("TS_HARNESS_TICKET_ATTACHMENTS_MAX_COUNT", DEFAULT_MAX_COUNT),
    )


def human_size(size: int) -> str:
    if size < 1024:
        return f"{size} B"
    if size < 1024 * 1024:
        return f"{size / 1024:.1f} KB"
    return f"{size / (1024 * 1024):.1f} MB"


def safe_filename(name: str, taken: set[str] | None = None) -> str:
    """A plain file name for ``name``: no directories, no control or shell characters, no leading
    dot, at most 120 characters with the extension kept, and unique within ``taken`` (``-2``...).
    ``taken`` is updated (compared case-insensitively)."""
    base = re.split(r"[\\/]", str(name or ""))[-1]
    base = _UNSAFE.sub("_", base).strip(" ._") or "attachment"
    stem, dot, ext = base.rpartition(".")
    if not dot or not stem:
        stem, ext = base, ""
    ext = ext[:16]
    stem = stem[: _MAX_NAME - len(ext) - 1].rstrip(" .") or "attachment"
    candidate = f"{stem}.{ext}" if ext else stem
    if taken is None:
        return candidate
    number = 2
    while candidate.lower() in taken:
        candidate = f"{stem}-{number}.{ext}" if ext else f"{stem}-{number}"
        number += 1
    taken.add(candidate.lower())
    return candidate


def file_kind(name: str, mime: str) -> str:
    ext = os.path.splitext(name)[1].lower()
    if ext in _KINDS:
        return _KINDS[ext]
    mime = str(mime or "").lower()
    if mime.startswith("text/"):
        return "text"
    return mime or "file"


def _mime(name: str, mime: str) -> str:
    mime = str(mime or "").lower()
    if mime and mime != "application/octet-stream":
        return mime
    return mimetypes.guess_type(name)[0] or mime or "application/octet-stream"


def file_key(*, tenant_id: str, data: bytes) -> str:
    segment = _SEGMENT.sub("-", str(tenant_id or "default")).strip("-") or "default"
    return f"{FILES_PREFIX}{segment}/files/{hashlib.sha256(data).hexdigest()}"


def store_ticket_file(store: Any, *, tenant_id: str, data: bytes) -> str:
    """Put the file under ``design/<tenant>/files/`` (content-addressed); return its key."""
    key = file_key(tenant_id=tenant_id, data=data)
    try:
        if store.head(key) is not None:
            return key
    except Exception:  # noqa: BLE001 - a failed head just means we write again
        pass
    store.put(key, data)
    return key


def is_image(item: dict[str, Any]) -> bool:
    return str(item.get("mime") or "").lower().startswith("image/")


def collect_ticket_files(
    jira: Any, key: str, store: Any, tenant_id: str, *, limit: Limits | None = None
) -> tuple[list[dict[str, Any]], list[str]]:
    """``(files, warnings)``: the ticket's non-image attachments, stored, within the limits.

    Each file is ``{name, original_name, mime, kind, size, object_key, summary}``; ``name`` is the
    safe file name it gets in the workspace. Never raises for one file: it is skipped with a warning.
    """
    limit = limit or limits()
    files: list[dict[str, Any]] = []
    warnings: list[str] = []
    taken: set[str] = set()
    total = 0
    items = [item for item in jira.attachments(key) or [] if isinstance(item, dict) and not is_image(item)]
    for item in items:
        original = str(item.get("filename") or "") or "attachment"
        listed = int(item.get("size") or 0)
        if len(files) >= limit.max_count:
            warnings.append(f"attachment {original} skipped: {key} has more than {limit.max_count} files attached")
            continue
        if listed > limit.max_file_bytes:
            warnings.append(
                f"attachment {original} skipped: {human_size(listed)} is over the {human_size(limit.max_file_bytes)} per-file limit"
            )
            continue
        if total + listed > limit.max_total_bytes:
            warnings.append(
                f"attachment {original} skipped: the ticket's files would pass the {human_size(limit.max_total_bytes)} total limit"
            )
            continue
        try:
            data = jira.attachment_content(str(item["id"]))
        except Exception as exc:  # noqa: BLE001
            warnings.append(f"attachment {original} skipped: could not download it ({str(exc)[:120]})")
            continue
        if not data:
            warnings.append(f"attachment {original} skipped: Jira returned it empty")
            continue
        if len(data) > limit.max_file_bytes or total + len(data) > limit.max_total_bytes:
            warnings.append(f"attachment {original} skipped: {human_size(len(data))} is over the size limits")
            continue
        try:
            object_key = store_ticket_file(store, tenant_id=tenant_id, data=data)
        except Exception as exc:  # noqa: BLE001
            warnings.append(f"attachment {original} skipped: could not store it ({str(exc)[:120]})")
            continue
        name = safe_filename(original, taken)
        mime = _mime(original, str(item.get("mime") or ""))
        total += len(data)
        files.append(
            {
                "name": name,
                "original_name": original,
                "mime": mime,
                "kind": file_kind(name, mime),
                "size": len(data),
                "object_key": object_key,
                "summary": summarize_file(name, data),
            }
        )
    return files, warnings


# --- shape summaries ------------------------------------------------------------------------------


def summarize_file(name: str, data: bytes) -> list[str]:
    """A few lines on a spreadsheet's or data file's shape (sheets, header row, rows); ``[]`` when
    the type has none or it cannot be read. Never raises."""
    ext = os.path.splitext(name)[1].lower()
    try:
        if ext in {".xlsx", ".xlsm"}:
            return _xlsx_summary(data)
        if ext in {".csv", ".tsv"}:
            return _csv_summary(data, "\t" if ext == ".tsv" else ",")
        if ext == ".json":
            return _json_summary(data)
    except Exception as exc:  # noqa: BLE001 - a summary is a nicety
        logger.info("no summary for %s: %s", name, exc)
    return []


def _cells(values: list[str]) -> str:
    shown = [v.strip()[:40] for v in values[:_HEADER_CELLS]]
    more = f", ... ({len(values)} columns)" if len(values) > _HEADER_CELLS else ""
    return ", ".join(shown) + more


def _csv_summary(data: bytes, delimiter: str) -> list[str]:
    text = data.decode("utf-8-sig", errors="replace")
    rows = [row for row in csv.reader(io.StringIO(text), delimiter=delimiter) if any(c.strip() for c in row)]
    if not rows:
        return ["empty"]
    return [f"{len(rows) - 1} data rows; header: {_cells(rows[0])}"]


def _json_summary(data: bytes) -> list[str]:
    value = json.loads(data.decode("utf-8-sig"))
    if isinstance(value, list):
        first = value[0] if value else None
        keys = f"; first item's keys: {_cells([str(k) for k in first])}" if isinstance(first, dict) else ""
        return [f"a list of {len(value)} items{keys}"]
    if isinstance(value, dict):
        return [f"an object with keys: {_cells([str(k) for k in value])}"]
    return [f"a {type(value).__name__}"]


_NS_MAIN = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
_NS_REL = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
_NS_PKG_REL = "{http://schemas.openxmlformats.org/package/2006/relationships}"


def _member(archive: zipfile.ZipFile, path: str) -> bytes | None:
    try:
        info = archive.getinfo(path)
    except KeyError:
        return None
    if info.file_size > _SUMMARY_XML_BYTES:
        raise ValueError(f"{path} is too large to summarise")
    return archive.read(info)


def _xlsx_summary(data: bytes) -> list[str]:
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        workbook = _member(archive, "xl/workbook.xml")
        if workbook is None:
            return []
        rels_raw = _member(archive, "xl/_rels/workbook.xml.rels")
        targets: dict[str, str] = {}
        if rels_raw:
            for rel in ElementTree.fromstring(rels_raw).iter(f"{_NS_PKG_REL}Relationship"):
                target = str(rel.get("Target") or "").lstrip("/")
                targets[str(rel.get("Id") or "")] = target if target.startswith("xl/") else f"xl/{target}"
        shared: list[str] = []
        strings_raw = _member(archive, "xl/sharedStrings.xml")
        if strings_raw:
            for item in ElementTree.fromstring(strings_raw).iter(f"{_NS_MAIN}si"):
                shared.append("".join(t.text or "" for t in item.iter(f"{_NS_MAIN}t")))
        sheets = list(ElementTree.fromstring(workbook).iter(f"{_NS_MAIN}sheet"))
        lines: list[str] = []
        for sheet in sheets[:_SUMMARY_SHEETS]:
            title = str(sheet.get("name") or "sheet")
            path = targets.get(str(sheet.get(f"{_NS_REL}id") or ""), "")
            raw = _member(archive, path) if path else None
            if raw is None:
                lines.append(f'Sheet "{title}"')
                continue
            rows, header = _sheet_shape(raw, shared)
            line = f'Sheet "{title}": {rows} rows'
            if header:
                line += f"; first row: {_cells(header)}"
            lines.append(line)
        if len(sheets) > _SUMMARY_SHEETS:
            lines.append(f"... and {len(sheets) - _SUMMARY_SHEETS} more sheets")
        return lines


def _sheet_shape(raw: bytes, shared: list[str]) -> tuple[int, list[str]]:
    rows = 0
    header: list[str] = []
    for row in ElementTree.fromstring(raw).iter(f"{_NS_MAIN}row"):
        values = []
        for cell in row.iter(f"{_NS_MAIN}c"):
            kind = cell.get("t")
            if kind == "inlineStr":
                values.append("".join(t.text or "" for t in cell.iter(f"{_NS_MAIN}t")))
                continue
            found = cell.find(f"{_NS_MAIN}v")
            text = found.text if found is not None and found.text is not None else ""
            if kind == "s" and text.isdigit() and int(text) < len(shared):
                text = shared[int(text)]
            values.append(text)
        if not any(v.strip() for v in values):
            continue
        rows += 1
        if not header:
            header = values
    return rows, header


# --- the work order section -----------------------------------------------------------------------


def relative_path(name: str) -> str:
    """Where the file is from the repository root (the repository is ``<workspace>/repo``)."""
    return f"../{ATTACHMENTS_DIR}/{name}"


def attachments_section(files: list[dict[str, Any]]) -> str:
    """``## Ticket attachments``: each file with its type, size, place and shape; "" without files."""
    if not files:
        return ""
    lines = [
        SECTION_HEADING,
        "",
        "Files attached to the Jira ticket. In the coding run they are in `.ts-harness/attachments/` next to "
        "the repository, outside it (the paths below are from the repository root). Use them as the real input "
        "format and data; copy one into the repository (for example as a test fixture) only when this work "
        "order calls for it, and never commit secrets or personal data.",
        "",
    ]
    for item in files:
        name = str(item.get("name") or "")
        line = f"- `{name}` ({item.get('kind') or item.get('mime') or 'file'}, {human_size(int(item.get('size') or 0))}): `{relative_path(name)}`"
        if item.get("original_name") and item["original_name"] != name:
            line += f" (attached as \"{item['original_name']}\")"
        lines.append(line)
        lines.extend(f"  - {text}" for text in item.get("summary") or [] if str(text).strip())
    return "\n".join(lines) + "\n"


def with_attachments_section(body: str, files: list[dict[str, Any]]) -> str:
    section = attachments_section(files)
    if not section or SECTION_HEADING in body:
        return body
    return body.rstrip() + "\n\n" + section


def public_file(item: dict[str, Any]) -> dict[str, Any]:
    """The reference the coding job gets (no bytes)."""
    keys = ("name", "original_name", "mime", "kind", "size", "object_key", "summary")
    return {k: item[k] for k in keys if k in item}


def ticket_attachments_for_task(task_input: dict[str, Any], tasks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The ticket's files for a coding step: its own input, else what ``prepare_ticket_delivery``
    found (so a revision gets the same files as the first run)."""

    def valid(value: Any) -> list[dict[str, Any]]:
        if not isinstance(value, list):
            return []
        return [item for item in value if isinstance(item, dict) and item.get("object_key") and item.get("name")]

    own = valid(task_input.get("ticket_attachments"))
    if own:
        return own
    for item in sorted(tasks, key=lambda row: str(row.get("created_at") or ""), reverse=True):
        if item.get("status") not in (None, "succeeded"):
            continue
        output = item.get("output") if isinstance(item.get("output"), dict) else {}
        found = valid(output.get("ticket_attachments"))
        if found:
            return found
    return []
