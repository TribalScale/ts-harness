"""Writing a workflow step's ``input`` without undoing someone else's change.

The memory API keeps a step's input as one jsonb object plus ``input_version`` (migration 059),
which goes up on every change. Replacing the whole object from a copy read earlier puts back
whatever changed in between (a retry cleared ``_awaiting_human_decision``; a writer holding an
older copy restored it on a running step). So:

- To set or clear particular keys, call ``client.merge_task_input(task_id, {key: value},
  remove=[key], actor=...)``: one UPDATE, other keys untouched.
- When the new value depends on the stored one (append to a list, add to a set), use
  ``update_task_input``: it sends the version it read and, on a conflict, re-reads and recomputes.
"""

from __future__ import annotations

from typing import Any, Callable

CONFLICT_CODE = "input_version_conflict"
MAX_ATTEMPTS = 3
_MISSING = object()


def task_input_merge_body(
    set_keys: dict[str, Any] | None,
    remove: list[str] | None,
    *,
    actor: str,
    expected_version: int | None = None,
) -> dict[str, Any]:
    body: dict[str, Any] = {"set": dict(set_keys or {}), "remove": list(remove or []), "actor": actor}
    if expected_version is not None:
        body["expected_version"] = int(expected_version)
    return body


def stored_input(task: dict[str, Any] | None) -> dict[str, Any]:
    value = (task or {}).get("input")
    return dict(value) if isinstance(value, dict) else {}


def input_changes(before: dict[str, Any] | None, after: dict[str, Any]) -> dict[str, Any]:
    """The keys of ``after`` whose value is new or differs from ``before``."""
    before = before or {}
    return {key: value for key, value in after.items() if before.get(key, _MISSING) != value}


def is_input_conflict(exc: BaseException) -> bool:
    return str(getattr(exc, "code", "") or "") == CONFLICT_CODE


def fresh_task(client: Any, task: dict[str, Any]) -> dict[str, Any]:
    """The step as stored now (falls back to ``task`` when it cannot be read)."""
    try:
        payload = client.get_workflow(str(task.get("workflow_id") or ""))
        current = next((t for t in payload.get("tasks") or [] if str(t.get("id")) == str(task.get("id"))), None)
    except Exception:  # noqa: BLE001 - the copy in hand
        current = None
    return current if isinstance(current, dict) else task


def update_task_input(
    client: Any,
    task: dict[str, Any],
    compute: Callable[[dict[str, Any]], dict[str, Any] | tuple[dict[str, Any], list[str]] | None],
    *,
    actor: str,
    attempts: int = MAX_ATTEMPTS,
) -> dict[str, Any] | None:
    """Read-compute-write one step's input with optimistic concurrency.

    ``compute(input)`` gets the stored input and returns the keys to set (or ``(set, remove)``;
    ``None`` or empty means nothing to write). The write carries the ``input_version`` it was
    computed from; when the step changed meanwhile, it re-reads and computes again, up to
    ``attempts`` times. Returns the merge result, or ``None`` when there was nothing to write.
    """
    current = task
    for attempt in range(max(1, attempts)):
        changes = compute(stored_input(current))
        set_keys, remove = changes if isinstance(changes, tuple) else (changes or {}, [])
        if not set_keys and not remove:
            return None
        version = current.get("input_version")
        try:
            return client.merge_task_input(
                str(task.get("id")),
                set_keys,
                remove=remove or None,
                actor=actor,
                expected_version=int(version) if isinstance(version, int) and not isinstance(version, bool) else None,
            )
        except Exception as exc:
            if not is_input_conflict(exc) or attempt + 1 >= max(1, attempts):
                raise
            current = fresh_task(client, task)
    return None
