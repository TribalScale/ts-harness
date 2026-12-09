"""Admin BFF helpers: inbox aggregate, cron CRUD, auth config, sessions."""

from __future__ import annotations

import logging
import os
from typing import Any
from urllib.parse import quote

from ts_harness.gateway.auth import AuthContext
from ts_harness.gateway.cron_store import (
    cron_config_path,
    editing_cron_file,
    load_cron_file,
    save_cron_file,
    validate_cron_job,
    validate_skill_hints_against_catalog,
)
from ts_harness.tools.approvals import get_approval_queue

logger = logging.getLogger(__name__)


def auth_config_payload(runtime: Any) -> dict[str, Any]:
    identity = runtime.config.identity
    allow_static = os.environ.get("TS_HARNESS_ALLOW_STATIC_TOKEN", "true").lower() in {
        "1",
        "true",
        "yes",
    }
    if getattr(identity, "provider", "static") == "oidc":
        from ts_harness.gateway.identity_presets import identity_setting, uses_legacy_endpoints
        from ts_harness.gateway.oidc_discovery import discover

        issuer = (identity.issuer or "").rstrip("/")
        client_id = (
            getattr(identity, "client_id", None)
            or os.environ.get("OIDC_CLIENT_ID")
            or ""
        )
        authz = getattr(identity, "authorization_endpoint", None) or os.environ.get(
            "OIDC_AUTHORIZATION_ENDPOINT"
        )
        token_ep = getattr(identity, "token_endpoint", None) or os.environ.get("OIDC_TOKEN_ENDPOINT")
        jwks_url = identity.jwks_url
        legacy = uses_legacy_endpoints(identity)
        if issuer and not legacy and not (authz and token_ep and jwks_url):
            doc = discover(identity.issuer)
            authz = authz or doc.get("authorization_endpoint")
            token_ep = token_ep or doc.get("token_endpoint")
            jwks_url = jwks_url or doc.get("jwks_uri")
        if legacy and issuer:
            authz = authz or f"{issuer}/authorize"
            token_ep = token_ep or f"{issuer}/oauth/token"
        return {
            "mode": "oidc",
            "issuer": identity.issuer,
            "client_id": client_id,
            "authorization_endpoint": authz or "",
            "token_endpoint": token_ep or "",
            "audience": identity.audience,
            "token_type": identity_setting(identity, "token_type"),
            "scopes": (os.environ.get("OIDC_SCOPES") or "openid profile email").split(),
            "jwks_url": jwks_url,
            "allow_static_fallback": allow_static
            and os.environ.get("TS_HARNESS_OIDC_STATIC_FALLBACK", "false").lower()
            in {"1", "true", "yes"},
        }
    if not allow_static:
        return {
            "mode": "disabled",
            "error": "static token auth disabled; configure identity.provider=oidc",
            "scopes": [],
        }
    return {"mode": "static", "scopes": [], "allow_static_fallback": True}


def auth_config_for_request(runtime: Any, auth: Any | None) -> dict[str, Any]:
    payload = auth_config_payload(runtime)
    payload["authenticated"] = auth is not None
    if auth is None:
        payload["permissions"] = []
        return payload
    from ts_harness.policy.permissions import actor_permissions

    payload["permissions"] = sorted(actor_permissions(auth, getattr(runtime, "config", None)))
    payload["roles"] = [str(role) for role in (getattr(auth, "roles", None) or [])]
    return payload


def is_admin(auth: AuthContext, runtime: Any) -> bool:
    from ts_harness.policy.permissions import actor_permissions

    return "edit_config" in actor_permissions(auth, getattr(runtime, "config", None))


def build_inbox(
    runtime: Any,
    auth: AuthContext,
    *,
    memory: Any,
    skills_root: str,
) -> dict[str, Any]:
    items: list[dict[str, Any]] = []

    if is_admin(auth, runtime):
        try:
            from ts_harness.skills.authoring import list_drafts
            from ts_harness.skills.repository import sync_skill_mirror

            sync_skill_mirror()
            drafts = list_drafts(skills_root)
        except Exception:
            drafts = []
        for draft in drafts:
            skill_id = str(draft.get("id") or draft.get("skill_id") or "")
            items.append(
                {
                    "type": "skill_draft",
                    "id": skill_id,
                    "title": skill_id,
                    "subtitle": f"Proposed skill · {draft.get('approval_status') or 'draft'}",
                    "created_at": draft.get("updated_at") or draft.get("created_at"),
                    "href": f"/#/inbox/skill_draft/{quote(skill_id, safe='')}",
                    "meta": draft,
                }
            )

    for approval in get_approval_queue().list_pending(tenant_id=str(auth.tenant_id or "default")):
        data = approval.__dict__ if hasattr(approval, "__dict__") else dict(approval)
        approval_id = str(data.get("approval_id") or data.get("id") or "")
        if data.get("status") not in {None, "pending"}:
            continue
        items.append(
            {
                "type": "tool_approval",
                "id": approval_id,
                "title": str(data.get("tool_name") or "tool"),
                "subtitle": f"{data.get('agent_id') or 'agent'} · tool approval",
                "created_at": data.get("requested_at"),
                "href": f"/#/inbox/tool_approval/{quote(approval_id, safe='')}",
                "meta": data,
            }
        )

    from ts_harness.gateway.program_access import list_actor_params

    try:
        listed = memory.list_programs(
            tenant_id=auth.tenant_id, status=None, limit=100, offset=0, actor_params=list_actor_params(auth)
        )
    except Exception:
        listed = {"programs": []}
    approvable = _approvable_program_filter(memory, auth)
    for program in list(listed.get("programs") or []):
        program_id = str(program.get("id") or "")
        if not program_id:
            continue
        if program.get("status") not in {"running", "blocked"}:
            continue
        try:
            status = memory.get_program_status(program_id)
        except Exception:
            continue
        waiting = status.get("waiting_on") or {}
        if waiting.get("kind") != "approval":
            items.extend(_child_gate_items(memory, program, status, approvable))
            continue
        if not approvable(program_id):
            continue
        match = waiting.get("match") or {}
        task_id = str(match.get("task_id") or "")
        step = str(match.get("step_name") or status.get("active_step") or "gate")
        meta = {
            "program_id": program_id,
            "task_id": task_id,
            "step_name": step,
            "program_label": str(program.get("display_name") or program.get("summary") or program_id)[:120],
            "waiting_on": waiting,
            "recommended_action": status.get("recommended_action"),
        }
        checks = _gate_draft_checks(memory, str(status.get("active_workflow_id") or ""))
        if checks is not None:
            meta["prd_checks"] = checks
        reply = gate_reply_kind(step, program_id)
        if reply:
            meta["reply"] = reply
        items.append(
            {
                "type": "workflow_gate",
                "id": task_id or program_id,
                "title": step,
                "subtitle": f"Program {program.get('display_name') or program.get('summary') or program_id}",
                "created_at": waiting.get("since"),
                "href": f"/#/inbox/workflow_gate/{quote(task_id or program_id, safe='')}",
                "meta": meta,
            }
        )

    items.extend(_stuck_step_items(memory, auth, approvable))
    items.extend(_paused_items(memory, auth, approvable, admin=is_admin(auth, runtime)))
    items.extend(_knowledge_note_items(memory, auth, runtime))
    items.extend(_proposal_items(auth))
    if is_admin(auth, runtime):
        items.extend(_improvement_items(memory, auth))
    items.sort(key=lambda item: str(item.get("created_at") or ""), reverse=True)
    return {"items": items, "total": len(items)}


# Gates whose approval carries an answer, not only a yes: the console shows a reply box
# (and, for a repo pick, the allowlisted repos), sent as the approval's comments.
_ANSWER_GATES = {"await_ready": "answer"}


def gate_reply_kind(step_name: str, program_id: str) -> dict[str, Any] | None:
    if step_name == "pick_repo":
        try:
            from ts_harness.workflows.repo_pick import allowlisted_repos

            repos = allowlisted_repos(program_id)
        except Exception:  # noqa: BLE001 - free text still works
            repos = []
        return {
            "kind": "repo",
            "options": [{"id": str(r["id"]), "default_branch": str(r.get("default_branch") or "")} for r in repos],
        }
    kind = _ANSWER_GATES.get(step_name)
    return {"kind": kind} if kind else None


def _child_gate_items(memory: Any, program: dict[str, Any], status: dict[str, Any], approvable: Any) -> list[dict[str, Any]]:
    """Gates waiting inside workflows a phase started, such as a release track's promote gates.

    The phase itself waits for its children (``workflow.child_terminal``); the gate a human
    must decide is on a child, listed in ``waiting_on.children``.
    """
    program_id = str(program.get("id") or "")
    waiting = status.get("waiting_on") or {}
    gates = [
        child
        for child in waiting.get("children") or []
        if isinstance(child, dict) and child.get("waiting_for") == "approval" and child.get("task_id")
    ]
    if not gates or not approvable(program_id):
        return []
    items = []
    for child in gates:
        task_id = str(child["task_id"])
        step = str(child.get("step") or "gate")
        items.append(
            {
                "type": "workflow_gate",
                "id": task_id,
                "title": step,
                "subtitle": f"Program {program.get('display_name') or program.get('summary') or program_id}",
                "created_at": child.get("since") or waiting.get("since"),
                "href": f"/#/inbox/workflow_gate/{quote(task_id, safe='')}",
                "meta": {
                    "program_id": program_id,
                    "program_label": str(program.get("display_name") or program.get("summary") or program_id)[:120],
                    "task_id": task_id,
                    "step_name": step,
                    "workflow_id": child.get("workflow_id"),
                    "workflow_type": child.get("workflow_type"),
                    "waiting_on": waiting,
                    "recommended_action": status.get("recommended_action"),
                },
            }
        )
    return items


def _gate_draft_checks(memory: Any, workflow_id: str) -> list[str] | None:
    """The automatic PRD checks on the draft a gate is approving, or None when it has none.

    ``draft_prd`` and ``revise_prd`` outputs carry ``prd_checks``; the newest one is the
    draft in front of the reviewer. Other gates have no such output and get None.
    """
    if not workflow_id:
        return None
    try:
        tasks = list((memory.get_workflow(workflow_id) or {}).get("tasks") or [])
    except Exception:
        return None
    drafts = [
        task
        for task in tasks
        if isinstance(task.get("output"), dict) and isinstance(task["output"].get("prd_checks"), list)
    ]
    if not drafts:
        return None
    latest = max(drafts, key=lambda task: str(task.get("updated_at") or task.get("created_at") or ""))
    return [str(item) for item in latest["output"]["prd_checks"] if str(item).strip()]


_STUCK_REASONS = {
    "revision_limit": "Revision limit reached",
    "conflicting_feedback": "Code review and QA disagree",
    "ticket_not_ready": "Needs product decision",
    "run_limit": "Too many coding runs",
    "disputed_upheld": "Reviewer and coding agent disagree",
}


def _knowledge_note_items(memory: Any, auth: AuthContext, runtime: Any) -> list[dict[str, Any]]:
    """Proposed notes the actor can approve. Org, promotion and exception notes are admin-only."""
    from ts_harness.gateway.knowledge_access import can_see_proposal

    try:
        listed = memory.list_knowledge_notes(tenant_id=auth.tenant_id or "default", status="proposed")
    except Exception:
        return []
    notes = listed.get("notes") if isinstance(listed, dict) else None
    if not isinstance(notes, list):
        return []
    config = getattr(runtime, "config", None)
    projects: dict[str, dict[str, Any]] = {}
    items = []
    for note in notes:
        project = None
        project_id = str(note.get("project_id") or "")
        if project_id:
            if project_id not in projects:
                try:
                    projects[project_id] = memory.get_project(project_id)
                except Exception:
                    projects[project_id] = {}
            project = projects[project_id] or None
        if not can_see_proposal(auth, config, note, project):
            continue
        meta: dict[str, Any] = {"note": note, "evidence": note.get("evidence") or []}
        revision_of = str(note.get("revision_of") or "")
        if revision_of and hasattr(memory, "get_knowledge_note"):
            try:
                meta["target"] = memory.get_knowledge_note(revision_of)
            except Exception:
                meta["target"] = None
        action = str(note.get("proposal_action") or "add")
        items.append(
            {
                "type": "knowledge_note",
                "id": str(note.get("id") or ""),
                "title": str(note.get("title") or "Knowledge note"),
                "subtitle": f"{note.get('scope') or 'note'} · {action}"
                + (" · drafted from a run" if note.get("source") == "drafted" else ""),
                "created_at": note.get("updated_at") or note.get("created_at"),
                "href": f"/#/inbox/knowledge_note/{quote(str(note.get('id') or ''), safe='')}",
                "meta": meta,
            }
        )
    return items


def _approvable_program_filter(memory: Any, auth: AuthContext, need: str = "approve") -> Any:
    """Predicate: does this actor have *need* on the program? Always true unless enforcing."""
    from ts_harness.gateway.program_access import (
        ProgramAccessDenied,
        access_mode,
        actor_context,
        check_program_access,
    )

    actor = actor_context(auth)
    if actor is None or access_mode() != "enforce":
        return lambda program_id: True
    cache: dict[str, bool] = {}

    def approvable(program_id: str | None) -> bool:
        if not program_id:
            return True
        if program_id not in cache:
            try:
                check_program_access(
                    memory, program_id, actor, need, tenant_id=str(auth.tenant_id or "default"), route="inbox"
                )
                cache[program_id] = True
            except ProgramAccessDenied:
                cache[program_id] = False
        return cache[program_id]

    return approvable


def _proposal_items(auth: AuthContext) -> list[dict[str, Any]]:
    """Chat offers still waiting for a yes or no ("I can start the … program"), to see or cancel."""
    try:
        from ts_harness.gateway.proposals import tenant_proposals

        rows = tenant_proposals(str(auth.tenant_id or "default"))
    except Exception:  # noqa: BLE001 - the Inbox shows the rest
        return []
    items = []
    for row in rows:
        item_id = f"{row['session_id']}:{row['key']}"
        items.append({
            "type": "pending_proposal",
            "id": item_id,
            "title": row["description"],
            "subtitle": f"Waiting for a yes or no in {row.get('source') or 'chat'}",
            "created_at": row.get("proposed_at") or row.get("started_at"),
            "href": f"/#/inbox/pending_proposal/{quote(item_id, safe='')}",
            "meta": {**row, "status": "pending"},
        })
    return items


_IMPROVEMENT_SUBTITLES = {
    "awaiting_approval": "Canary passed: promote or reject",
    "needs_design": "Needs a person to design (off limits for the loop)",
    "proposed": "No offline check available: approve or reject",
}


def _improvement_items(memory: Any, auth: AuthContext) -> list[dict[str, Any]]:
    """Self-improvement proposals waiting for a person (admins only; see ts_harness.improvement)."""
    try:
        from ts_harness.improvement.proposals import needs_person

        rows = list(memory.list_improvement_proposals(tenant_id=str(auth.tenant_id or "default"),
                                                      status="proposed,awaiting_approval", limit=100))
    except Exception:  # noqa: BLE001 - the Inbox shows the rest
        return []
    items = []
    for row in rows:
        if not isinstance(row, dict) or not needs_person(row):
            continue
        key = "needs_design" if row.get("type") == "needs_design" else str(row.get("status") or "")
        items.append({
            "type": "improvement_proposal",
            "id": str(row.get("id") or ""),
            "title": str(row.get("title") or "Improvement proposal"),
            "subtitle": f"{str(row.get('type') or '').replace('_', ' ')} · {_IMPROVEMENT_SUBTITLES.get(key, key)}",
            "created_at": row.get("updated_at") or row.get("created_at"),
            "href": f"/#/inbox/improvement_proposal/{quote(str(row.get('id') or ''), safe='')}",
            "meta": {"proposal": row, "status": row.get("status")},
        })
    return items


def _stuck_step_items(memory: Any, auth: AuthContext, approvable: Any = None) -> list[dict[str, Any]]:
    """Steps parked for a human to revise again, accept or stop."""
    try:
        stuck = list(memory.list_stuck_tasks(tenant_id=auth.tenant_id) or [])
    except Exception:
        return []
    from ts_harness.workflows.engine import get_workflow_engine
    from ts_harness.workflows.human_decisions import stuck_summary

    engine = get_workflow_engine()
    items: list[dict[str, Any]] = []
    for task in stuck:
        task_id = str(task.get("id") or "")
        workflow_id = str(task.get("workflow_id") or "")
        if not task_id or not workflow_id:
            continue
        try:
            summary = stuck_summary(engine, workflow_id, task_id)
        except Exception:
            continue
        if approvable is not None and not approvable(summary.get("program_id")):
            continue
        reason = _STUCK_REASONS.get(summary["reason"], "Blocked")
        arbiter = summary.get("arbiter") or {}
        if arbiter.get("current") and arbiter.get("label"):
            reason = str(arbiter["label"])  # the arbiter looked and handed it over: say why
        items.append(
            {
                "type": "stuck_step",
                "id": task_id,
                "title": f"{summary['work_order']} · {summary['step_name']}",
                "subtitle": f"{reason} · waiting for your decision",
                "created_at": task.get("updated_at") or task.get("created_at"),
                "href": f"/#/inbox/stuck_step/{quote(task_id, safe='')}",
                "meta": {
                    **summary,
                    "ticket_url": _ticket_url(str(summary.get("ticket_key") or "")),
                    "status": "blocked",
                    "updated_at": task.get("updated_at"),
                },
            }
        )
    return items


def _ticket_url(key: str) -> str:
    """The ticket's page in Jira, or "" when there is no ticket key or no Jira site configured."""
    if not key:
        return ""
    try:
        from ts_harness.integrations.atlassian_auth import _env, normalize_site

        site = normalize_site(_env("ATLASSIAN_SITE_URL", "JIRA_URL"))
    except Exception:  # noqa: BLE001 - the link is a convenience
        return ""
    return f"{site}/browse/{quote(key, safe='')}" if site else ""


def _paused_items(memory: Any, auth: AuthContext, approvable: Any = None, *, admin: bool = False) -> list[dict[str, Any]]:
    """What is paused (ts_harness.workflows.pause): who paused it, when, and the steps waiting for a resume."""
    from ts_harness.workflows import pause

    state = pause.read_state(memory)
    if pause.is_empty(state):
        return []
    state = pause.forget_finished(memory, state)
    held = pause.held_tasks(memory, tenant_id=str(auth.tenant_id or "default"))
    view = pause.view(state, held)
    items: list[dict[str, Any]] = []

    def item(scope: str, target_id: str, entry: dict[str, Any], *, title: str, waiting: list[dict[str, Any]],
             can_resume: bool) -> dict[str, Any]:
        kinds = sorted({str((t.get("hold") or {}).get("kind") or "") for t in waiting} - {""})
        detail = ", ".join(pause.status_label(kind) for kind in kinds) or "nothing held yet"
        item_id = f"{scope}:{target_id or 'all'}"
        return {
            "type": "paused",
            "id": item_id,
            "title": title,
            "subtitle": f"Paused by {entry.get('by') or 'someone'} · {detail}",
            "created_at": entry.get("at"),
            "href": f"/#/inbox/paused/{quote(item_id, safe='')}",
            "meta": {"scope": scope, "target_id": target_id, "by": entry.get("by"), "at": entry.get("at"),
                     "reason": entry.get("reason") or "", "label": entry.get("label") or "",
                     "kind": entry.get("kind") or scope, "held": waiting, "can_resume": can_resume},
        }

    if view["global"]:
        items.append(item("global", "", view["global"], title="All coding is paused", waiting=[], can_resume=admin))
    for program in view["programs"]:
        program_id = str(program.get("program_id") or "")
        if approvable is not None and not approvable(program_id):
            continue
        waiting = [t for t in held if str(t.get("program_id") or "") == program_id]
        items.append(item("program", program_id, program, title=f"Program {program.get('label') or program_id} is paused",
                          waiting=waiting, can_resume=True))
    for workflow in view["workflows"]:
        workflow_id = str(workflow.get("workflow_id") or "")
        program_id = str(workflow.get("program_id") or "")
        if approvable is not None and program_id and not approvable(program_id):
            continue
        noun = "Ticket queue" if workflow.get("kind") == "queue" else "Ticket"
        items.append(item("ticket", workflow_id, workflow, title=f"{noun} {workflow.get('label') or workflow_id} is paused",
                          waiting=list(workflow.get("held") or []), can_resume=True))
    return items


def build_portfolio(
    memory: Any,
    auth: AuthContext,
    *,
    status: str | None = None,
    phase: str | None = None,
    owner: str | None = None,
    waiting_hours: float | None = None,
    limit: int = 50,
    offset: int = 0,
) -> dict[str, Any]:
    """Root programs with their wait, escalation and recommended action for the portfolio board."""
    from ts_harness.gateway.program_access import list_actor_params

    listed = memory.list_programs(
        tenant_id=auth.tenant_id,
        status=status,
        limit=limit,
        offset=offset,
        roots_only=True,
        phase=phase,
        owner=owner,
        actor_params=list_actor_params(auth),
    )
    rows: list[dict[str, Any]] = []
    for program in list(listed.get("programs") or []):
        program_id = str(program.get("id") or "")
        try:
            program_status = memory.get_program_status(program_id) if program_id else {}
        except Exception:
            program_status = {}
        waiting = program_status.get("waiting_on") or {}
        age = waiting.get("age_seconds")
        rows.append(
            {
                **program,
                "owner": program.get("requester_actor_id"),
                "phase": program.get("current_phase"),
                "status": program_status.get("status") or program.get("status"),
                "waiting_on_kind": waiting.get("kind"),
                "waiting_on_event": waiting.get("event_type"),
                "wait_age_seconds": age,
                "escalated": bool(waiting.get("escalated")),
                "recommended_action": program_status.get("recommended_action"),
                "compensation_status": (program.get("artifacts") or {}).get("compensation_status"),
            }
        )
    if waiting_hours is not None and waiting_hours > 0:
        threshold = waiting_hours * 3600
        rows = [row for row in rows if (row.get("wait_age_seconds") or 0) >= threshold]
    return {
        "programs": rows,
        "total": listed.get("total", len(rows)),
        "limit": listed.get("limit", limit),
        "offset": listed.get("offset", offset),
    }


def list_cron_jobs_admin(runtime: Any) -> dict[str, Any]:
    jobs = runtime.scheduler.list_cron_jobs()
    return {"jobs": jobs, "total": len(jobs), "path": str(cron_config_path())}


def create_cron_job_admin(runtime: Any, body: dict[str, Any]) -> dict[str, Any]:
    with editing_cron_file():
        jobs = load_cron_file()
        names = {str(j.get("name")) for j in jobs}
        job = validate_cron_job(body, existing_names=names)
        hints = list(job.get("skill_hints") or [])
        validate_skill_hints_against_catalog(hints, getattr(runtime, "skill_catalog", None))
        jobs.append(job)
        save_cron_file(jobs)
    runtime.scheduler.replace_cron_jobs(jobs)
    return {"job": job}


def update_cron_job_admin(runtime: Any, name: str, body: dict[str, Any]) -> dict[str, Any]:
    with editing_cron_file():
        jobs = load_cron_file()
        idx = next((i for i, j in enumerate(jobs) if str(j.get("name")) == name), -1)
        if idx < 0:
            raise KeyError(f"cron job not found: {name}")
        merged = {**jobs[idx], **body, "name": name}
        job = validate_cron_job(merged, existing_names=None)
        hints = list(job.get("skill_hints") or [])
        validate_skill_hints_against_catalog(hints, getattr(runtime, "skill_catalog", None))
        jobs[idx] = job
        save_cron_file(jobs)
    runtime.scheduler.replace_cron_jobs(jobs)
    return {"job": job}


def delete_cron_job_admin(runtime: Any, name: str) -> dict[str, Any]:
    with editing_cron_file():
        jobs = load_cron_file()
        kept = [j for j in jobs if str(j.get("name")) != name]
        if len(kept) == len(jobs):
            raise KeyError(f"cron job not found: {name}")
        save_cron_file(kept)
    runtime.scheduler.replace_cron_jobs(kept)
    return {"deleted": name}


def _memory_client() -> Any:
    from ts_harness.memory.client import get_memory_client

    return get_memory_client()


def list_sessions_admin(runtime: Any, auth: AuthContext, *, channel: str | None = "web") -> dict[str, Any]:
    from ts_harness.agent.sessions import get_session_store

    store = get_session_store()
    sessions = store.list_for_tenant(auth.tenant_id)
    if channel:
        sessions = [
            s
            for s in sessions
            if s.source == channel or (s.routing_key or "").startswith(f"{channel}:")
        ]
    readable = _approvable_program_filter(_memory_client(), auth, "read")
    sessions = [s for s in sessions if readable(str((s.metadata or {}).get("program_id") or "").strip() or None)]
    # Prefer actor-owned web sessions when available
    actor = auth.actor_id
    if actor:
        owned = [s for s in sessions if actor in (s.routing_key or "") or s.agent_id]
        if owned:
            sessions = sessions
    recent = sorted(
        sessions,
        key=lambda s: str(getattr(s, "started_at", None) or ""),
        reverse=True,
    )[:100]
    first_messages = _first_messages([s.session_id for s in recent])
    payload = [
        {
            "session_id": s.session_id,
            "tenant_id": s.tenant_id,
            "agent_id": s.agent_id,
            "source": s.source,
            "routing_key": s.routing_key,
            "binding_key": str((s.metadata or {}).get("binding_key") or ""),
            "started_at": getattr(s, "started_at", None),
            "first_message": first_messages.get(s.session_id, ""),
        }
        for s in recent
    ]
    return {"sessions": payload, "total": len(payload)}


SESSION_TITLE_CHARS = 160


def _first_messages(session_ids: list[str]) -> dict[str, str]:
    """Each session's opening user message, shortened, so the console can name it.

    A transcript store that fails leaves the titles empty instead of failing the list.
    """
    from ts_harness.agent.transcript import get_transcript_store

    try:
        found = get_transcript_store().first_user_messages(session_ids)
    except Exception:  # noqa: BLE001 - titles are decoration; the list must still load
        logger.warning("could not read first messages for the session list", exc_info=True)
        return {}
    out: dict[str, str] = {}
    for sid, text in found.items():
        line = " ".join(str(text).split())
        if len(line) > SESSION_TITLE_CHARS:
            line = line[: SESSION_TITLE_CHARS - 1].rstrip() + "\u2026"
        out[sid] = line
    return out


def search_sessions_admin(
    auth: AuthContext, *, q: str, limit: int = 20
) -> dict[str, Any]:
    from dataclasses import asdict

    from ts_harness.agent.transcript import get_transcript_store

    hits = get_transcript_store().search(
        tenant_id=auth.tenant_id, query=q, limit=limit
    )
    return {"hits": [asdict(hit) for hit in hits]}


def session_messages_admin(session_id: str, auth: AuthContext) -> dict[str, Any]:
    from ts_harness.agent.sessions import get_session_store
    from ts_harness.agent.transcript import get_transcript_store

    session = get_session_store().get(session_id)
    # A cross-tenant session is reported as missing so callers cannot probe for
    # session existence in other tenants.
    if session is None or session.tenant_id != auth.tenant_id:
        raise KeyError("session not found")
    metadata = session.metadata or {}
    program_id = str(metadata.get("program_id") or "").strip()
    if program_id and not _approvable_program_filter(_memory_client(), auth, "read")(program_id):
        raise KeyError("session not found")
    messages = get_transcript_store().load_messages(session_id)
    payload: dict[str, Any] = {
        "session_id": session_id,
        "agent_id": session.agent_id,
        "source": session.source,
        "messages": messages,
    }
    if program_id:
        payload["program_id"] = program_id
    return payload
