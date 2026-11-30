"""Coding jobs: queued OpenCode runs that a launcher hands to worker containers.

A worker holds only a job token, which the memory API accepts on that job's
spec, heartbeat and complete endpoints. Finishing a job (or losing it) puts
the parked workflow task back to pending; the runner then reads the result,
checks the stage contract and carries on as if the agent had returned it.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import time
import uuid
from typing import Any

from memory_routes import compute_cost as compute
from memory_routes import pause as pause_routes

ACTIVE = ("queued", "starting", "running")
RUNNING = ("starting", "running")
TERMINAL = ("succeeded", "failed", "lost", "cancelled")
WAIT_ERROR = "awaiting_external:coding.finished"
TOKEN_PREFIX = "cj1"
DEFAULT_TOKEN_TTL = 4 * 3600
MAX_LAUNCH_ATTEMPTS = 3
_LAST_OUTPUT_LIMIT = 2000


def _uuid(value: Any, field: str = "job_id") -> str:
    try:
        return str(uuid.UUID(str(value)))
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{field} must be a UUID") from exc


def _secret() -> bytes:
    explicit = os.environ.get("CODING_JOB_SECRET", "").strip()
    if explicit:
        return explicit.encode()
    base = os.environ.get("MEMORY_API_TOKEN", "").strip()
    if not base:
        raise RuntimeError("CODING_JOB_SECRET or MEMORY_API_TOKEN is required for coding job tokens")
    return hmac.new(base.encode(), b"ts-harness-coding-job", hashlib.sha256).hexdigest().encode()


def issue_job_token(job_id: str, *, ttl_seconds: int = DEFAULT_TOKEN_TTL, now: float | None = None) -> str:
    expiry = int((now if now is not None else time.time()) + ttl_seconds)
    message = f"{job_id}|{expiry}".encode()
    signature = hmac.new(_secret(), message, hashlib.sha256).hexdigest()
    return f"{TOKEN_PREFIX}.{job_id}.{expiry}.{signature}"


def verify_job_token(token: str, job_id: str, *, now: float | None = None) -> bool:
    try:
        prefix, token_job, expiry, signature = str(token or "").split(".")
    except ValueError:
        return False
    if prefix != TOKEN_PREFIX or token_job != str(job_id):
        return False
    try:
        if int(expiry) < (now if now is not None else time.time()):
            return False
    except ValueError:
        return False
    expected = hmac.new(_secret(), f"{token_job}|{expiry}".encode(), hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature)


def _audit(cur, action_type: str, summary: str, details: dict[str, Any], actor: str) -> None:
    cur.execute(
        """
        INSERT INTO session_audit_log (id, session_id, agent_id, action_type, summary, details, occurred_at)
        VALUES (uuid_generate_v4(), %s, %s, %s, %s, %s::jsonb, now())
        """,
        (
            str(details.get("workflow_id") or details.get("job_id") or "coding-job"),
            actor,
            action_type,
            summary,
            json.dumps(details, default=str),
        ),
    )


def _public(row: dict[str, Any], *, spec: bool = False) -> dict[str, Any]:
    keys = (
        "id", "tenant_id", "workflow_id", "task_id", "program_id", "team_slug", "project_id",
        "requested_by", "repo_url", "base_branch", "work_order_id", "status", "launcher",
        "runner_ref", "attempt", "heartbeat_at", "last_output", "result", "error",
        "created_at", "claimed_at", "started_at", "finished_at", "consumed_at",
        "worker_cpu", "worker_memory_mb", "progress", "held_reason", "budget_note",
        "compute", "compute_cost_usd",
    )
    job = {key: row.get(key) for key in keys}
    if job.get("compute_cost_usd") is not None:
        job["compute_cost_usd"] = float(job["compute_cost_usd"])
    row_spec = row.get("spec") if isinstance(row.get("spec"), dict) else {}
    if row_spec.get("model"):
        job["model"] = str(row_spec["model"])
    # Whether the job has a pre-push reviewer (TS_HARNESS_PRE_PUSH_REVIEW_MODEL=off: no).
    job["pre_push_review"] = bool(row_spec.get("review_model"))
    if isinstance(row_spec.get("versions"), dict):
        # Run tagging (ts_harness.improvement.versions): what the job ran with, for metrics.
        job["versions"] = row_spec["versions"]
    sized = _spec_sizing(row)
    if sized:
        job["spec_memory_mb"] = sized["worker_memory_mb"]
    for key in ("id", "workflow_id", "task_id", "program_id"):
        if job.get(key) is not None:
            job[key] = str(job[key])
    if spec:
        job["spec"] = row.get("spec")
    return job


def _resume_task(cur, task_id: Any, job_id: str, actor: str) -> bool:
    """Put the parked task back to pending so the runner reads the job result."""
    if not task_id:
        return False
    cur.execute(
        """
        UPDATE workflow_tasks
        SET status = 'pending',
            error = NULL,
            wait_token = NULL,
            expected_event_type = NULL,
            escalate_at = NULL,
            expires_at = NULL,
            escalated_at = NULL,
            locked_by = NULL,
            lock_expires_at = NULL,
            attempt = GREATEST(attempt - 1, 0),
            next_attempt_at = now()
        WHERE id = %s AND status = 'blocked' AND error = %s
        """,
        (task_id, WAIT_ERROR),
    )
    resumed = getattr(cur, "rowcount", 0) > 0
    if resumed:
        _audit(
            cur,
            "workflow_task_external_resumed",
            "Workflow task resumed via external event: coding.finished",
            {"task_id": str(task_id), "event_type": "coding.finished", "job_id": job_id},
            actor,
        )
    return resumed


def create_coding_job(conn, body: dict[str, Any]) -> dict[str, Any]:
    spec = body.get("spec")
    if not isinstance(spec, dict) or not str(spec.get("repo_url") or "").strip():
        raise ValueError("spec with repo_url is required")
    task_id = _uuid(body.get("task_id"), "task_id") if body.get("task_id") else None
    workflow_id = _uuid(body.get("workflow_id"), "workflow_id") if body.get("workflow_id") else None
    program_id = _uuid(body.get("program_id"), "program_id") if body.get("program_id") else None
    actor = str(body.get("actor") or "workflow-runner")
    with conn.cursor() as cur:
        if task_id:
            cur.execute(
                "SELECT * FROM coding_jobs WHERE task_id = %s AND status = ANY(%s) ORDER BY created_at DESC LIMIT 1",
                (task_id, list(ACTIVE)),
            )
            existing = cur.fetchone()
            if existing:
                return {**_public(existing), "created": False}
        cur.execute(
            """
            INSERT INTO coding_jobs
              (tenant_id, workflow_id, task_id, program_id, team_slug, project_id, requested_by,
               repo_url, base_branch, work_order_id, spec, budget_note)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s)
            RETURNING *
            """,
            (
                str(body.get("tenant_id") or "default"),
                workflow_id,
                task_id,
                program_id,
                body.get("team_slug"),
                body.get("project_id"),
                spec.get("requested_by"),
                spec["repo_url"],
                spec.get("base_branch"),
                spec.get("work_order_id"),
                json.dumps(spec),
                str(spec.get("budget_note") or "").strip() or None,
            ),
        )
        row = cur.fetchone()
        _audit(
            cur,
            "coding_job_created",
            f"Coding job queued for {spec.get('work_order_id') or 'work order'}",
            {"job_id": str(row["id"]), "workflow_id": workflow_id, "task_id": task_id, "repo_url": spec["repo_url"]},
            actor,
        )
    conn.commit()
    return {**_public(row), "created": True}


def _spec_of(row: dict[str, Any]) -> dict[str, Any]:
    spec = row.get("spec")
    if isinstance(spec, str):
        try:
            spec = json.loads(spec)
        except json.JSONDecodeError:
            spec = {}
    return spec if isinstance(spec, dict) else {}


def _spec_sizing(row: dict[str, Any]) -> dict[str, int]:
    """A job's own memory size (a retry after the worker ran out of memory) wins over the project's."""
    memory = _spec_of(row).get("worker_memory_mb")
    return {"worker_memory_mb": int(memory)} if isinstance(memory, int) and memory > 0 else {}


def _project_sizing(cur, rows: list[dict[str, Any]]) -> dict[tuple[str, str], dict[str, int]]:
    keys = {(r["tenant_id"], r["project_id"]) for r in rows if r.get("project_id")}
    if not keys:
        return {}
    cur.execute(
        """
        SELECT tenant_id, key, worker_cpu, worker_memory_mb FROM projects
         WHERE (tenant_id, key) IN (SELECT * FROM unnest(%s::text[], %s::text[]))
        """,
        ([k[0] for k in keys], [k[1] for k in keys]),
    )
    sizing: dict[tuple[str, str], dict[str, int]] = {}
    for row in cur.fetchall():
        values = {k: row[k] for k in ("worker_cpu", "worker_memory_mb") if row.get(k)}
        if values:
            sizing[(row["tenant_id"], row["key"])] = values
    return sizing


QUOTA_KEYS = ("per_user", "per_program", "per_team")


def _quotas(raw: Any) -> dict[str, int]:
    """Positive per-user, per-program and per-team limits; missing or 0 means no limit."""
    if raw in (None, ""):
        return {}
    if not isinstance(raw, dict):
        raise ValueError("quotas must be an object")
    out: dict[str, int] = {}
    for key in QUOTA_KEYS:
        value = raw.get(key)
        if value in (None, "", 0):
            continue
        try:
            number = int(value)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"quotas.{key} must be an integer") from exc
        if number > 0:
            out[key] = number
    return out


def _owner_keys(row: dict[str, Any]) -> dict[str, str]:
    return {
        "per_user": str(row.get("requester") or ""),
        "per_program": str(row.get("program") or ""),
        "per_team": str(row.get("team") or ""),
    }


TEAM_HELD_REASON = "team budget reached"
PROGRAM_HELD_REASON = "program budget reached"


def _stopped_programs(cur, rows: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Programs of queued jobs that reached their budget with ``budgets.program_action: stop``."""
    programs = sorted({r["program"] for r in rows if r["status"] == "queued" and r.get("program")})
    if not programs:
        return {}
    cur.execute(
        """
        SELECT p.id::text AS id, COALESCE(NULLIF(p.display_name, ''), p.summary) AS name,
               program_spend(p.id) AS spent, program_budget(p.id) AS budget, COALESCE(s.currency, 'USD') AS currency
          FROM delivery_programs p
          LEFT JOIN budget_settings s ON s.tenant_id = p.tenant_id
         WHERE p.id::text = ANY(%s)
           AND COALESCE(s.program_action, 'downgrade') = 'stop'
           AND program_budget_reached(p.id)
        """,
        (programs,),
    )
    return {r["id"]: r for r in cur.fetchall()}


def held_note(program: dict[str, Any]) -> str:
    return (
        f"Coding for this ticket is on hold: program {program['name']} reached its LLM budget "
        f"({float(program['spent']):,.2f} of {float(program['budget']):,.2f} {program['currency']}). "
        "It starts once an admin or the team's manager raises the budget on the program page."
    )


def _mark_held(
    cur,
    rows: list[dict[str, Any]],
    over_budget: set[str],
    stopped: dict[str, dict[str, Any]],
    paused: dict[str, str] | None = None,
) -> None:
    """Record why queued jobs wait (a pause first, then team budget) and clear the reason of jobs
    no longer held.

    A job newly held for its program also gets a ``budget_note`` for its ticket's thread.
    """
    paused = paused or {}
    queued = [r for r in rows if r["status"] == "queued"]
    by_reason: dict[str, list[str]] = {}
    for job_id, reason in paused.items():
        by_reason.setdefault(reason, []).append(job_id)
    for reason, ids in by_reason.items():
        cur.execute(
            "UPDATE coding_jobs SET held_reason = %s WHERE id = ANY(%s::uuid[]) AND held_reason IS DISTINCT FROM %s",
            (reason, ids, reason),
        )
    queued = [r for r in queued if str(r["id"]) not in paused]
    team_held = [str(r["id"]) for r in queued if r["team"] in over_budget]
    program_held: dict[str, list[str]] = {}
    for row in queued:
        if row["team"] not in over_budget and row.get("program") in stopped:
            program_held.setdefault(row["program"], []).append(str(row["id"]))
    if team_held:
        cur.execute(
            "UPDATE coding_jobs SET held_reason = %s WHERE id = ANY(%s::uuid[]) AND held_reason IS DISTINCT FROM %s",
            (TEAM_HELD_REASON, team_held, TEAM_HELD_REASON),
        )
    for program, ids in program_held.items():
        cur.execute(
            """
            UPDATE coding_jobs SET held_reason = %s, budget_note = %s, budget_noted_at = NULL
             WHERE id = ANY(%s::uuid[]) AND held_reason IS DISTINCT FROM %s
            """,
            (PROGRAM_HELD_REASON, held_note(stopped[program]), ids, PROGRAM_HELD_REASON),
        )
    held = list(paused) + team_held + [i for ids in program_held.values() for i in ids]
    cur.execute(
        "UPDATE coding_jobs SET held_reason = NULL "
        "WHERE status = 'queued' AND held_reason IS NOT NULL AND NOT (id = ANY(%s::uuid[]))",
        (held,),
    )


def claim_coding_jobs(conn, body: dict[str, Any]) -> dict[str, Any]:
    """Claim queued jobs, oldest first, within the global limit and the per-user, program and team quotas."""
    launcher = str(body.get("launcher") or "local")
    try:
        max_running = max(0, int(body.get("max_running", 3)))
        limit = max(0, int(body.get("limit", max_running)))
    except (TypeError, ValueError) as exc:
        raise ValueError("max_running and limit must be integers") from exc
    quotas = _quotas(body.get("quotas"))
    ttl = int(body.get("token_ttl_seconds") or DEFAULT_TOKEN_TTL)
    deferred = 0
    held_by_budget = 0
    held_by_program_budget = 0
    held_by_pause = 0
    with conn.cursor() as cur:
        cur.execute("SELECT pg_advisory_xact_lock(hashtext('coding_jobs_claim'))")
        cur.execute(
            """
            SELECT j.id, j.status, j.workflow_id::text AS workflow_id,
                   COALESCE(t.requested_by, j.requested_by) AS requester,
                   COALESCE(j.program_id, workflow_program_id(j.workflow_id))::text AS program,
                   COALESCE(t.team_id::text, j.team_slug) AS team
              FROM coding_jobs j
              LEFT JOIN workflow_tasks t ON t.id = j.task_id
             WHERE j.status = ANY(%s)
             ORDER BY j.created_at
             LIMIT 1000
            """,
            (list(RUNNING) + ["queued"],),
        )
        rows = list(cur.fetchall())
        cur.execute("SELECT id::text AS id FROM teams WHERE team_budget_reached(tenant_id, id::text)")
        over_budget = {r["id"] for r in cur.fetchall()}
        stopped = _stopped_programs(cur, rows)
        # A paused ticket, program or everything: its queued jobs stay queued (never cancelled)
        # and are not claimed until the pause ends (memory_routes/pause.py).
        paused = pause_routes.held_job_ids(cur, rows)
        _mark_held(cur, rows, over_budget, stopped, paused)
        active = [r for r in rows if r["status"] in RUNNING]
        running = len(active)
        room = min(limit, max_running - running)
        counts: dict[tuple[str, str], int] = {}
        for row in active:
            for key, owner in _owner_keys(row).items():
                if owner:
                    counts[(key, owner)] = counts.get((key, owner), 0) + 1
        ids: list[Any] = []
        for row in rows:
            if len(ids) >= room:
                break
            if row["status"] != "queued":
                continue
            if str(row["id"]) in paused:
                held_by_pause += 1
                continue
            if row["team"] in over_budget:
                held_by_budget += 1
                continue
            if row["program"] in stopped:
                held_by_program_budget += 1
                continue
            owners = {key: owner for key, owner in _owner_keys(row).items() if owner and key in quotas}
            if any(counts.get((key, owner), 0) >= quotas[key] for key, owner in owners.items()):
                deferred += 1
                continue
            for key, owner in owners.items():
                counts[(key, owner)] = counts.get((key, owner), 0) + 1
            ids.append(row["id"])
        claimed: list[dict[str, Any]] = []
        if ids:
            cur.execute(
                """
                UPDATE coding_jobs
                SET status = 'starting', claimed_at = now(), launcher = %s, attempt = attempt + 1,
                    heartbeat_at = now(), held_reason = NULL
                WHERE id = ANY(%s) AND status = 'queued'
                RETURNING *
                """,
                (launcher, ids),
            )
            claimed = sorted(cur.fetchall(), key=lambda r: r["created_at"])
            sizing = _project_sizing(cur, claimed)
            claimed = [{**r, **sizing.get((r["tenant_id"], r.get("project_id")), {}), **_spec_sizing(r)} for r in claimed]
    conn.commit()
    return {
        "running": running,
        "deferred_by_quota": deferred,
        "held_by_budget": held_by_budget,
        "held_by_program_budget": held_by_program_budget,
        "held_by_pause": held_by_pause,
        "jobs": [{**_public(r), "token": issue_job_token(str(r["id"]), ttl_seconds=ttl)} for r in claimed],
    }


def record_launch(conn, job_id: str, body: dict[str, Any]) -> dict[str, Any]:
    """The launcher started the worker (``runner_ref``) or failed to (``error``)."""
    jid = _uuid(job_id)
    actor = str(body.get("actor") or "coding-launcher")
    error = str(body.get("error") or "").strip()
    with conn.cursor() as cur:
        cur.execute("SELECT * FROM coding_jobs WHERE id = %s FOR UPDATE", (jid,))
        row = cur.fetchone()
        if not row:
            raise LookupError("coding job not found")
        if row["status"] != "starting":
            conn.commit()
            return _public(row)
        if not error:
            cur.execute(
                "UPDATE coding_jobs SET runner_ref = %s WHERE id = %s RETURNING *",
                (str(body.get("runner_ref") or ""), jid),
            )
            row = cur.fetchone()
        elif body.get("retryable") is True:
            # Capacity or quota limits: wait for room without spending a launch attempt.
            cur.execute(
                """
                UPDATE coding_jobs SET status = 'queued', error = %s, claimed_at = NULL,
                       attempt = GREATEST(attempt - 1, 0)
                WHERE id = %s RETURNING *
                """,
                (f"waiting for capacity: {error}", jid),
            )
            row = cur.fetchone()
        elif int(row["attempt"]) < MAX_LAUNCH_ATTEMPTS:
            cur.execute(
                "UPDATE coding_jobs SET status = 'queued', error = %s, claimed_at = NULL WHERE id = %s RETURNING *",
                (f"launch failed: {error}", jid),
            )
            row = cur.fetchone()
        else:
            cur.execute(
                """
                UPDATE coding_jobs SET status = 'failed', error = %s, finished_at = now(),
                       result = %s::jsonb
                WHERE id = %s RETURNING *
                """,
                (f"launch failed: {error}", json.dumps({"ok": False, "error": f"coding job could not start: {error}"}), jid),
            )
            row = cur.fetchone()
            _audit(cur, "coding_job_finished", "Coding job could not start", {"job_id": jid, "workflow_id": str(row.get("workflow_id") or ""), "status": "failed"}, actor)
            _resume_task(cur, row.get("task_id"), jid, actor)
    conn.commit()
    return _public(row)


def job_identity(conn, job_id: str) -> dict[str, Any]:
    """Who a running job acts for and on which repository; used to mint its GitHub token."""
    with conn.cursor() as cur:
        cur.execute("SELECT * FROM coding_jobs WHERE id = %s", (_uuid(job_id),))
        row = cur.fetchone()
    if not row:
        raise LookupError("coding job not found")
    if row["status"] not in ("starting", "running"):
        raise ValueError("coding job is not running")
    identity = {key: _public(row)[key] for key in ("id", "tenant_id", "status", "repo_url", "requested_by", "project_id")}
    # A job may change CI workflow files only when its work order is about them (the GitHub token
    # gets the workflows permission only then).
    spec = row.get("spec") if isinstance(row.get("spec"), dict) else {}
    identity["edits_workflows"] = ".github/workflows" in str(spec.get("work_order_body") or "")
    return identity


def get_job_spec(conn, job_id: str) -> dict[str, Any]:
    """The worker's first call: returns the spec and marks the job running."""
    jid = _uuid(job_id)
    with conn.cursor() as cur:
        cur.execute(
            """
            UPDATE coding_jobs SET status = 'running', started_at = COALESCE(started_at, now()), heartbeat_at = now()
            WHERE id = %s AND status = 'starting'
            RETURNING *
            """,
            (jid,),
        )
        row = cur.fetchone()
        if row:
            _audit(cur, "coding_job_started", "Coding job started", {"job_id": jid, "workflow_id": str(row.get("workflow_id") or "")}, "coding-worker")
        else:
            cur.execute("SELECT * FROM coding_jobs WHERE id = %s", (jid,))
            row = cur.fetchone()
            if not row:
                raise LookupError("coding job not found")
    conn.commit()
    return _public(row, spec=True)


_PROGRESS_LIMIT = 8000


def _progress_json(progress: dict[str, Any] | None) -> str | None:
    """Progress as JSON within the size limit: drop the step list before anything else, never cut the text."""
    if not progress:
        return None
    text = json.dumps(progress)
    if len(text) > _PROGRESS_LIMIT:
        text = json.dumps({k: v for k, v in progress.items() if k != "steps"})
    return text if len(text) <= _PROGRESS_LIMIT else None


def heartbeat_coding_job(conn, job_id: str, body: dict[str, Any]) -> dict[str, Any]:
    jid = _uuid(job_id)
    last_output = body.get("last_output")
    # Where the run is (phase, seconds in it, finished phases) for the Live page.
    progress = body.get("progress") if isinstance(body.get("progress"), dict) else None
    with conn.cursor() as cur:
        cur.execute(
            """
            UPDATE coding_jobs
            SET heartbeat_at = now(), last_output = COALESCE(%s, last_output),
                progress = COALESCE(%s::jsonb, progress)
            WHERE id = %s AND status = ANY(%s)
            RETURNING id, status
            """,
            (
                str(last_output)[-_LAST_OUTPUT_LIMIT:] if last_output is not None else None,
                _progress_json(progress),
                jid,
                list(RUNNING),
            ),
        )
        row = cur.fetchone()
        if not row:
            cur.execute("SELECT id, status FROM coding_jobs WHERE id = %s", (jid,))
            row = cur.fetchone()
            if not row:
                raise LookupError("coding job not found")
    conn.commit()
    return {"id": jid, "status": row["status"]}


def _github_slug(repo_url: str) -> str:
    raw = str(repo_url or "").strip()
    if raw.startswith("git@"):
        path = raw.partition(":")[2]
    elif "://" in raw:
        host, _, path = raw.split("://", 1)[1].partition("/")
        if host.lower() not in {"github.com", "www.github.com"}:
            return raw
    else:
        path = raw
    parts = [p for p in path.strip("/").split("/") if p]
    if len(parts) < 2:
        return raw
    repo = parts[1][:-4] if parts[1].endswith(".git") else parts[1]
    return f"{parts[0]}/{repo}".lower()


def _record_refs(cur, row: dict[str, Any], result: dict[str, Any]) -> list[str]:
    """Record the branch and PR a finished job produced against its program."""
    program_id = row.get("program_id")
    if not program_id:
        return []
    spec = row.get("spec") if isinstance(row.get("spec"), dict) else {}
    slug = _github_slug(str(result.get("repo_url") or row.get("repo_url") or ""))
    workflow_id = spec.get("record_workflow_id") or row.get("workflow_id")
    refs: list[tuple[str, str]] = []
    if result.get("branch"):
        refs.append(("branch", f"{slug}#{result['branch']}"))
    if result.get("pr_url"):
        refs.append(("pull_request", str(result["pr_url"])))
    metadata = json.dumps(
        {
            "repo": slug,
            "branch": result.get("branch"),
            "work_order_id": result.get("work_order_id") or row.get("work_order_id") or "",
            "created_by_harness": True,
            "coding_job_id": str(row["id"]),
        }
    )
    for kind, ref in refs:
        cur.execute(
            """
            INSERT INTO program_external_refs (id, tenant_id, program_id, workflow_id, kind, ref, state, metadata)
            VALUES (%s, %s, %s, %s, %s, %s, 'open', %s::jsonb)
            ON CONFLICT (program_id, kind, ref) DO UPDATE
              SET workflow_id = COALESCE(EXCLUDED.workflow_id, program_external_refs.workflow_id),
                  metadata = program_external_refs.metadata || EXCLUDED.metadata,
                  updated_at = now()
            """,
            (str(uuid.uuid4()), row.get("tenant_id") or "default", program_id, workflow_id, kind, ref, metadata),
        )
        _audit(
            cur,
            "program_external_ref_recorded",
            f"Program external {kind} recorded",
            {"program_id": str(program_id), "workflow_id": str(workflow_id or ""), "kind": kind, "ref": ref, "state": "open"},
            "coding-worker",
        )
    return [ref for _, ref in refs]


def complete_coding_job(conn, job_id: str, body: dict[str, Any]) -> dict[str, Any]:
    jid = _uuid(job_id)
    result = body.get("result") if isinstance(body.get("result"), dict) else None
    error = str(body.get("error") or "").strip() or None
    if result is None:
        result = {"ok": False, "error": error or "coding worker returned no result"}
    status = "succeeded" if result.get("ok") is True else "failed"
    with conn.cursor() as cur:
        cur.execute(
            """
            UPDATE coding_jobs
            SET status = %s, result = %s::jsonb, error = %s, finished_at = now(), heartbeat_at = now()
            WHERE id = %s AND status = ANY(%s)
            RETURNING *
            """,
            (status, json.dumps(result, default=str), error or result.get("error"), jid, list(RUNNING)),
        )
        row = cur.fetchone()
        if not row:
            cur.execute("SELECT * FROM coding_jobs WHERE id = %s", (jid,))
            row = cur.fetchone()
            if not row:
                raise LookupError("coding job not found")
            conn.commit()
            return {**_public(row), "ignored": True, "task_resumed": False}
        _audit(
            cur,
            "coding_job_finished",
            f"Coding job {status}",
            {"job_id": jid, "workflow_id": str(row.get("workflow_id") or ""), "status": status, "pr_url": result.get("pr_url")},
            "coding-worker",
        )
        refs = _record_refs(cur, row, result)
        usage_rows = _record_usage(cur, row, result)
        row = _record_compute(cur, row)
        resumed = _resume_task(cur, row.get("task_id"), jid, "coding-worker")
    conn.commit()
    return {**_public(row), "task_resumed": resumed, "refs_recorded": refs, "usage_recorded": usage_rows}


def _record_usage(cur, row: dict[str, Any], result: dict[str, Any]) -> int:
    """The worker's OpenCode token usage, as ``llm_usage`` and ``agent_token_usage`` rows.

    A worker has no database connection; without the metering proxy this is the only place
    its usage is counted. Through the proxy the worker reports none, so nothing is doubled.
    """
    written = 0
    # The job's program, else the spec's (jobs created outside the runner), else the workflow's (SQL).
    program_id = str(row.get("program_id") or _spec_of(row).get("program_id") or "") or None
    for item in result.get("usage") or []:
        if not isinstance(item, dict):
            continue
        try:
            fresh = max(0, int(item.get("input_tokens") or 0))
            cached = max(0, int(item.get("cache_read_tokens") or 0))
            output = max(0, int(item.get("output_tokens") or 0))
            cost = max(0.0, float(item.get("cost_usd") or 0))
        except (TypeError, ValueError):
            continue
        provider, model = str(item.get("provider") or "unknown"), str(item.get("model") or "unknown")
        task_id = str(row.get("task_id") or "") or None
        workflow_id = str(row.get("workflow_id") or "") or None
        cur.execute(
            """
            INSERT INTO llm_usage (tenant_id, team_id, program_id, workflow_id, task_id, actor, agent_id,
                                   provider, model, input_tokens, output_tokens, cost_usd, status)
            VALUES (%s, (SELECT team_id::text FROM workflow_tasks WHERE id = %s::uuid),
                    COALESCE(%s::text, workflow_program_id(%s::uuid)::text), %s, %s, %s,
                    'coding-backend', %s, %s, %s, %s, %s, 200)
            """,
            (str(row.get("tenant_id") or "default"), task_id, program_id, workflow_id,
             workflow_id, task_id, str(row.get("requested_by") or "") or "coding-backend",
             provider, model, fresh + cached, output, cost),
        )
        cur.execute(
            "INSERT INTO agent_token_usage (agent_id, provider, model, input_tokens, output_tokens, session_id) "
            "VALUES ('coding-backend', %s, %s, %s, %s, %s)",
            (provider, model, fresh + cached, output, str(item.get("session_id") or "") or None),
        )
        written += 1
    return written


def _record_compute(cur, row: dict[str, Any]) -> dict[str, Any]:
    """Record the finished job's worker cost (``compute_cost``) and the team and program it counts toward.

    The program and team resolve as for its ``llm_usage`` rows. A job that never started costs 0.
    Never fails the completion: on any error the job keeps no compute cost.
    """
    if not row:
        return row
    try:
        cur.execute("SAVEPOINT compute_cost")
        tenant = str(row.get("tenant_id") or "default")
        cur.execute("SELECT * FROM budget_settings WHERE tenant_id = %s", (tenant,))
        pricing = compute.pricing_from_settings(cur.fetchone())
        sizing = {**_project_sizing(cur, [row]).get((row.get("tenant_id"), row.get("project_id")), {}), **_spec_sizing(row)}
        result = row.get("result") if isinstance(row.get("result"), dict) else {}
        detail = compute.compute_cost({**row, **sizing, "result": result}, pricing, os.environ)
        task_id = str(row.get("task_id") or "") or None
        workflow_id = str(row.get("workflow_id") or "") or None
        program_id = str(row.get("program_id") or _spec_of(row).get("program_id") or "") or None
        cur.execute(
            """
            UPDATE coding_jobs
               SET compute_cost_usd = %s, compute = %s::jsonb,
                   compute_team_id = (SELECT team_id::text FROM workflow_tasks WHERE id = %s::uuid),
                   compute_program_id = COALESCE(%s::text, workflow_program_id(%s::uuid)::text)
             WHERE id = %s
            RETURNING *
            """,
            (detail["cost_usd"], json.dumps(detail), task_id, program_id, workflow_id, str(row["id"])),
        )
        updated = cur.fetchone()
        cur.execute("RELEASE SAVEPOINT compute_cost")
        return updated or row
    except Exception as exc:  # noqa: BLE001 - the job's outcome matters more than its cost
        try:
            cur.execute("ROLLBACK TO SAVEPOINT compute_cost")
        except Exception:  # noqa: BLE001
            pass
        print(json.dumps({"event": "coding_job_compute_cost_failed", "job_id": str(row.get("id")), "error": str(exc)[:300]}), flush=True)
        return row


def _mark_lost(cur, row: dict[str, Any], reason: str, actor: str) -> dict[str, Any]:
    jid = str(row["id"])
    cur.execute(
        """
        UPDATE coding_jobs SET status = 'lost', error = %s, finished_at = now(), result = %s::jsonb
        WHERE id = %s RETURNING *
        """,
        (reason, json.dumps({"ok": False, "error": f"coding job lost: {reason}"}), jid),
    )
    lost = _record_compute(cur, cur.fetchone())
    _audit(cur, "coding_job_lost", f"Coding job lost: {reason}", {"job_id": jid, "workflow_id": str(row.get("workflow_id") or ""), "reason": reason}, actor)
    _resume_task(cur, row.get("task_id"), jid, actor)
    return _public(lost)


def _span(seconds: int) -> str:
    return f"{seconds} seconds" if seconds < 120 else f"{seconds // 60} minutes"


def sweep_stale_coding_jobs(conn, body: dict[str, Any]) -> dict[str, Any]:
    """Mark jobs lost when their heartbeat stopped or they ran too long.

    A running worker beats every 30 seconds, so ``heartbeat_seconds`` can be short. A job
    still ``starting`` (the launcher is pulling the image or starting the container) has not
    beaten yet and gets ``starting_seconds`` instead (default: the longer of 5 minutes and
    ``heartbeat_seconds``).
    """
    heartbeat_seconds = int(body.get("heartbeat_seconds") or 300)
    starting_seconds = int(body.get("starting_seconds") or max(300, heartbeat_seconds))
    max_runtime_seconds = int(body.get("max_runtime_seconds") or 14400)
    actor = str(body.get("actor") or "coding-watchdog")
    lost: list[dict[str, Any]] = []
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT *,
                   started_at < now() - make_interval(secs => %s) AS overtime
            FROM coding_jobs
            WHERE status = ANY(%s)
              AND ((status = 'starting' AND heartbeat_at < now() - make_interval(secs => %s))
                   OR (status <> 'starting' AND heartbeat_at < now() - make_interval(secs => %s))
                   OR started_at < now() - make_interval(secs => %s))
            FOR UPDATE SKIP LOCKED
            """,
            (max_runtime_seconds, list(RUNNING), starting_seconds, heartbeat_seconds, max_runtime_seconds),
        )
        for row in cur.fetchall():
            if row.get("overtime"):
                reason = f"ran longer than {max_runtime_seconds // 60} minutes"
            elif row.get("status") == "starting":
                reason = f"worker did not start within {_span(starting_seconds)}"
            else:
                reason = f"no heartbeat for {_span(heartbeat_seconds)}"
            lost.append(_mark_lost(cur, row, reason, actor))
        # A job can end before the runner has parked its task; pick those up here.
        cur.execute(
            """
            SELECT DISTINCT j.task_id, j.id
            FROM coding_jobs j
            JOIN workflow_tasks t ON t.id = j.task_id
            WHERE j.status = ANY(%s) AND j.consumed_at IS NULL
              AND t.status = 'blocked' AND t.error = %s
            """,
            (list(TERMINAL), WAIT_ERROR),
        )
        resumed = [str(r["task_id"]) for r in cur.fetchall() if _resume_task(cur, r["task_id"], str(r["id"]), actor)]
    conn.commit()
    return {"lost": lost, "resumed_tasks": resumed}


def cancel_coding_jobs(conn, body: dict[str, Any]) -> dict[str, Any]:
    """Cancel active jobs by id or by workflow; returns them so the caller can stop workers."""
    job_ids = [_uuid(j) for j in body.get("job_ids") or []]
    workflow_ids = [_uuid(w, "workflow_id") for w in body.get("workflow_ids") or []]
    if not job_ids and not workflow_ids:
        raise ValueError("job_ids or workflow_ids is required")
    actor = str(body.get("actor") or "orchestrator")
    reason = str(body.get("reason") or "cancelled")
    with conn.cursor() as cur:
        cur.execute(
            """
            UPDATE coding_jobs
            SET status = 'cancelled', error = %s, finished_at = now()
            WHERE status = ANY(%s) AND (id = ANY(%s::uuid[]) OR workflow_id = ANY(%s::uuid[]))
            RETURNING *
            """,
            (reason, list(ACTIVE), job_ids, workflow_ids),
        )
        rows = [_record_compute(cur, row) for row in list(cur.fetchall())]
        for row in rows:
            _audit(cur, "coding_job_cancelled", f"Coding job cancelled: {reason}", {"job_id": str(row["id"]), "workflow_id": str(row.get("workflow_id") or "")}, actor)
    conn.commit()
    return {"cancelled": [_public(r) for r in rows]}


def consume_coding_job(conn, job_id: str) -> dict[str, Any]:
    jid = _uuid(job_id)
    with conn.cursor() as cur:
        cur.execute(
            "UPDATE coding_jobs SET consumed_at = COALESCE(consumed_at, now()) WHERE id = %s RETURNING id, consumed_at",
            (jid,),
        )
        row = cur.fetchone()
        if not row:
            raise LookupError("coding job not found")
    conn.commit()
    return {"id": jid, "consumed_at": row["consumed_at"]}


def list_coding_jobs(conn, query: dict[str, Any]) -> dict[str, Any]:
    clauses: list[str] = []
    params: list[Any] = []
    for key in ("id", "workflow_id", "task_id"):
        if query.get(key):
            clauses.append(f"{key} = %s")
            params.append(_uuid(query[key], key))
    if query.get("repo_url"):
        clauses.append("repo_url = %s")
        params.append(str(query["repo_url"]))
    if query.get("status"):
        statuses = [s.strip() for s in str(query["status"]).split(",") if s.strip()]
        clauses.append("status = ANY(%s)")
        params.append(statuses)
    if str(query.get("unconsumed") or "").lower() in {"1", "true"}:
        clauses.append("consumed_at IS NULL")
    if query.get("finished_within"):
        try:
            seconds = int(query["finished_within"])
        except (TypeError, ValueError) as exc:
            raise ValueError("finished_within must be seconds") from exc
        clauses.append("finished_at > now() - make_interval(secs => %s)")
        params.append(seconds)
    try:
        limit = max(1, min(int(query.get("limit") or 50), 200))
    except (TypeError, ValueError):
        limit = 50
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    with conn.cursor() as cur:
        cur.execute(f"SELECT * FROM coding_jobs {where} ORDER BY created_at DESC LIMIT %s", [*params, limit])
        rows = list(cur.fetchall())
    return {"jobs": [_public(r) for r in rows]}
