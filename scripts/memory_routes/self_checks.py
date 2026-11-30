"""Read-only facts for the harness self-checks (``ts_harness.self_checks``).

One call returns what the checks need from the database: recent system cron runs from
``runtime_audit_events``, steps that still carry a waiting-for-a-person flag while they
move, and blocked steps with no way forward. Nothing here writes.
"""

from __future__ import annotations

from typing import Any

MAX_CRON_ROWS = 5000
MAX_TASK_ROWS = 100


def _bounded(body: dict[str, Any], name: str, default: int, low: int, high: int) -> int:
    try:
        value = int(body.get(name) if body.get(name) is not None else default)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} must be a whole number") from exc
    if not low <= value <= high:
        raise ValueError(f"{name} must be between {low} and {high}")
    return value


def _label_columns(alias: str = "t") -> str:
    return f"{alias}.input ->> 'work_order_id' AS work_order_id, {alias}.input ->> 'jira_issue_key' AS jira_issue_key"


def _task_row(row: dict[str, Any]) -> dict[str, Any]:
    out = dict(row)
    for key in ("id", "workflow_id"):
        if out.get(key) is not None:
            out[key] = str(out[key])
    return out


def self_check_facts(conn, body: dict[str, Any]) -> dict[str, Any]:
    tenant_id = str(body.get("tenant_id") or "default")
    window = _bounded(body, "window_seconds", 1800, 60, 86400)
    stranded = _bounded(body, "stranded_seconds", 7200, 60, 30 * 86400)
    with conn.cursor() as cur:
        cur.execute("SELECT extract(epoch FROM now()) AS now")
        now = float(cur.fetchone()["now"])
        cur.execute(
            """
            SELECT payload ->> 'handler' AS handler,
                   extract(epoch FROM occurred_at) AS at,
                   COALESCE(payload ->> 'process', '') AS process
              FROM runtime_audit_events
             WHERE action_type = 'system_cron_job'
               AND occurred_at > now() - make_interval(secs => %s)
               AND COALESCE(payload ->> 'forced', '') <> 'true'
             ORDER BY occurred_at
             LIMIT %s
            """,
            (window, MAX_CRON_ROWS),
        )
        cron_runs = [
            {"handler": str(row["handler"] or ""), "at": float(row["at"]), "process": str(row["process"] or "")}
            for row in cur.fetchall()
        ]
        # A step that moved on (running, or waiting on its coding job or CI) but still carries the
        # waiting-for-a-person flag: the Inbox and chat think a decision is needed when none is.
        cur.execute(
            f"""
            SELECT t.id, t.workflow_id, t.workflow_type, t.step_name, t.status, t.error, t.updated_at,
                   {_label_columns()}
              FROM workflow_tasks t
              JOIN workflows w ON w.id = t.workflow_id
             WHERE t.tenant_id = %s
               AND w.status = 'running'
               AND t.input ->> '_awaiting_human_decision' IS NOT NULL
               AND (t.status = 'running'
                    OR (t.status = 'blocked' AND COALESCE(t.error, '') LIKE 'awaiting\\_external:%%'))
             ORDER BY t.updated_at
             LIMIT %s
            """,
            (tenant_id, MAX_TASK_ROWS),
        )
        waiting_flag_steps = [_task_row(row) for row in cur.fetchall()]
        # Blocked steps nothing will move and the Inbox does not show: no decision flag, no wait
        # token, no merge or pause marker, and either no reason at all, a coding wait with no
        # coding job left to finish (or to be picked up), or a wait for child workflows none of
        # which is still running. Waits on outside events (GitHub, channels) are left to the
        # wait-deadline escalation.
        cur.execute(
            f"""
            SELECT t.id, t.workflow_id, t.workflow_type, t.step_name, t.error, t.updated_at,
                   {_label_columns()}
              FROM workflow_tasks t
              JOIN workflows w ON w.id = t.workflow_id
             WHERE t.tenant_id = %s
               AND w.status = 'running'
               AND t.status = 'blocked'
               AND t.updated_at < now() - make_interval(secs => %s)
               AND t.input ->> '_awaiting_human_decision' IS NULL
               AND t.wait_token IS NULL
               AND t.input -> '_merge_expected' IS NULL
               AND t.input -> '_pause_hold' IS NULL
               AND (
                     COALESCE(t.error, '') = ''
                  OR (t.error LIKE 'awaiting\\_external:coding.%%'
                      AND NOT EXISTS (
                          SELECT 1 FROM coding_jobs j
                           WHERE j.task_id = t.id
                             AND (j.status IN ('queued', 'starting', 'running') OR j.consumed_at IS NULL)))
                  OR (t.error LIKE 'awaiting\\_external:workflow.child\\_terminal%%'
                      AND NOT EXISTS (
                          SELECT 1 FROM workflows c
                           WHERE c.parent_workflow_id = t.workflow_id AND c.status = 'running'))
               )
             ORDER BY t.updated_at
             LIMIT %s
            """,
            (tenant_id, stranded, MAX_TASK_ROWS),
        )
        stranded_steps = [_task_row(row) for row in cur.fetchall()]
    conn.commit()
    return {
        "now": now,
        "window_seconds": window,
        "cron_runs": cron_runs,
        "cron_runs_truncated": len(cron_runs) >= MAX_CRON_ROWS,
        "waiting_flag_steps": waiting_flag_steps,
        "stranded_steps": stranded_steps,
    }
