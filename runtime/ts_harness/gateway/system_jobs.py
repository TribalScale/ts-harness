"""Deterministic system cron handlers (no LLM)."""

from __future__ import annotations

import logging
import os
import time
from typing import Any, Callable

from ts_harness.integrations.github_client import GitHubClient, GitHubError, github_for, parse_github_pr_url
from ts_harness.memory.client import get_memory_client
from ts_harness.workflows.engine import get_workflow_engine
from ts_harness.workflows.pr_rejection import REJECTION_REASONS, detect_rejection

logger = logging.getLogger(__name__)


def _coding_job_max_runtime_seconds() -> int:
    from ts_harness.implementation.coding_job import coding_job_max_runtime_seconds

    return coding_job_max_runtime_seconds()


__all__ = [
    "parse_github_pr_url",
    "fetch_pull_request",
    "poll_github_merges",
    "escalate_stale_waits",
    "dispatch_system_job",
]


def _github_or_none() -> GitHubClient | None:
    try:
        return github_for(None)
    except GitHubError:
        return None


def fetch_pull_request(
    owner: str,
    repo: str,
    number: int,
    *,
    github: GitHubClient,
) -> dict[str, Any]:
    return github.get_pull(owner, repo, number)


def _resume_merged_pr(
    *,
    workflow_id: str,
    pr_url: str,
    merge_sha: str,
    engine: Any,
    actor: str = "github-merge-poller",
    tenant_id: str = "default",
    merged_by: str = "",
) -> dict[str, Any]:
    payload = {
        "pr_url": pr_url,
        "merge_sha": merge_sha,
        "merge_commit_sha": merge_sha,
    }
    if merged_by:
        payload["merged_by"] = merged_by
    task_output = {
        "pr_url": pr_url,
        "merge_sha": merge_sha,
        "event_type": "github.merge",
        "external_event": payload,
    }
    if merged_by:
        task_output["merged_by"] = merged_by
    return engine.resume_external(
        workflow_id,
        event_type="github.merge",
        payload=payload,
        actor=actor,
        tenant_id=tenant_id,
        task_output=task_output,
    )


def block_if_rejected(wait: dict[str, Any], pr: dict[str, Any], *, github: GitHubClient, engine: Any, actor: str) -> bool:
    """Block a merge wait whose PR a human closed or sent back; True when it was blocked."""
    pr_url = str(wait.get("match_pr_url") or "").strip()
    workflow_id = str(wait.get("workflow_id") or "").strip()
    task_id = str(wait.get("task_id") or "").strip()
    parsed = parse_github_pr_url(pr_url)
    if parsed is None or not workflow_id or not task_id or pr.get("merged"):
        return False
    handled = engine.block_case_prefixes(workflow_id, task_id)
    if not any(prefix in handled for prefix in REJECTION_REASONS):
        return False
    rejection = detect_rejection(github, *parsed, pr)
    if rejection is None or not any(rejection["reason"].startswith(prefix) for prefix in handled):
        return False
    engine.block_wait(
        workflow_id,
        task_id,
        rejection["reason"],
        output={"pr_url": pr_url, "rejected_by": rejection["actor"], "review_feedback": rejection["feedback"]},
        actor=actor,
    )
    logger.info("%s rejection workflow_id=%s pr_url=%s reason=%s", actor, workflow_id, pr_url, rejection["reason"])
    return True


WEBHOOK_HEALTHY_WINDOW_SECONDS = 3600
_last_reconcile = {"at": 0.0}


def webhooks_healthy(*, now: float | None = None, memory: Any = None) -> bool:
    """A signed GitHub delivery arrived within the last hour, on any host."""
    from datetime import datetime

    now = time.time() if now is None else now
    try:
        hosts = (memory or get_memory_client()).github_webhook_status()
    except Exception:  # noqa: BLE001
        return False
    for host in hosts:
        received = host.get("last_received_at")
        if not received:
            continue
        stamp = received if isinstance(received, datetime) else datetime.fromisoformat(str(received).replace("Z", "+00:00"))
        if now - stamp.timestamp() <= WEBHOOK_HEALTHY_WINDOW_SECONDS:
            return True
    return False


def reconcile_due(*, now: float | None = None, memory: Any = None) -> bool:
    """Polling backs off to ``github_reconcile_interval_seconds`` while webhooks are arriving."""
    from ts_harness.config.deployment_profile import resolve_setting

    now = time.time() if now is None else now
    interval = int(resolve_setting("github_reconcile_interval_seconds"))
    if now - _last_reconcile["at"] >= interval or not webhooks_healthy(now=now, memory=memory):
        _last_reconcile["at"] = now
        return True
    return False


CONFLICT_REASON = "external_blocked:github.pr_checks base_conflict"
CONFLICT_FEEDBACK = (
    "The PR conflicts with its base branch ({base}): changes merged there since this branch was cut "
    "touch the same lines. GitHub runs no CI on a conflicting PR, so it cannot move on. "
    "Fetch and merge origin/{base} into this branch, resolve each conflict keeping the intent of both "
    "sides (usually both additions), run the checks, and push. Conflicting PR: {prs}."
)


def send_back_conflicting_checks(*, tenant_id: str = "default", github: GitHubClient | None = None) -> dict[str, Any]:
    """A PR waiting for CI that conflicts with its base never gets CI: send it back to resolve the conflict.

    The checks wait blocks with the conflict as feedback, which starts the stage's revision (the
    same path as failed CI); the re-gate pins the new head.
    """
    from ts_harness.integrations.github_client import parse_github_pr_url
    from ts_harness.workflows.merge_readiness import CHECKS_EVENT, pinned_heads

    github = github or _github_or_none()
    if github is None:
        return {"checked": 0, "sent_back": 0}
    memory = get_memory_client()
    engine = get_workflow_engine()
    waits = list((memory.find_external_waits(event_type=CHECKS_EVENT, tenant_id=tenant_id) or {}).get("waits") or [])
    checked = sent_back = errors = 0
    for wait in waits:
        workflow_id, task_id = str(wait.get("workflow_id") or ""), str(wait.get("task_id") or "")
        heads = pinned_heads(wait)
        if not workflow_id or not task_id or not heads:
            continue
        checked += 1
        try:
            conflicting = []
            for head in heads:
                parsed = parse_github_pr_url(str(head.get("pr_url") or ""))
                if parsed is None:
                    continue
                pull = github.get_pull(*parsed)
                if pull.get("merged") or pull.get("state") == "closed":
                    continue
                # None while GitHub is still computing; only a definite conflict counts.
                if pull.get("mergeable") is False:
                    conflicting.append({"pr_url": head["pr_url"], "base_ref": str((pull.get("base") or {}).get("ref") or "")})
            if not conflicting:
                continue
            base = conflicting[0]["base_ref"] or "the base branch"
            summary = CONFLICT_FEEDBACK.format(base=base, prs=", ".join(c["pr_url"] for c in conflicting))
            engine.block_wait(workflow_id, task_id, CONFLICT_REASON, output={"summary": summary, "conflicting_prs": conflicting},
                              actor="github-merge-poller")
            sent_back += 1
            logger.info("checks wait sent back for a base conflict workflow_id=%s prs=%s", workflow_id, conflicting)
        except Exception as exc:  # noqa: BLE001 - one wait must not stop the others
            errors += 1
            logger.warning("conflict check failed workflow_id=%s error=%s", workflow_id, exc)
    return {"checked": checked, "sent_back": sent_back, "errors": errors}


def send_back_conflicting_merges(
    *, tenant_id: str = "default", github: GitHubClient | None = None, program_defaults: dict[str, Any] | None = None
) -> dict[str, Any]:
    """A PR waiting for a person to merge it that now conflicts with its base: bring it up to date.

    Merges into the base no longer refresh every waiting PR, only those that conflict, and GitHub
    computes that after the merge, so this runs with every poll. The merge wait blocks with
    ``base_advanced`` (the same as the merge fan-out), which starts the stage's refresh.
    """
    from ts_harness.workflows.merge_readiness import (
        BASE_ADVANCED_REASON,
        _live_program_defaults,
        _wait_pr_urls,
        needs_refresh,
        pr_base_state,
        refresh_policy,
    )

    github = github or _github_or_none()
    if github is None:
        return {"checked": 0, "sent_back": 0}
    policy = refresh_policy(program_defaults if program_defaults is not None else _live_program_defaults())
    memory = get_memory_client()
    engine = get_workflow_engine()
    waits = list((memory.find_external_waits(event_type="github.merge", tenant_id=tenant_id) or {}).get("waits") or [])
    checked = sent_back = errors = 0
    for wait in waits:
        workflow_id, task_id = str(wait.get("workflow_id") or ""), str(wait.get("task_id") or "")
        urls = _wait_pr_urls(wait)
        if not workflow_id or not task_id or not urls:
            continue
        checked += 1
        try:
            stale = []
            for url in urls:
                parsed = parse_github_pr_url(url)
                # One read per PR each minute: compare only those GitHub reports as conflicting.
                if policy != "always" and (parsed is None or github.get_pull(*parsed).get("mergeable") is not False):
                    continue
                state = pr_base_state(github, url)
                if needs_refresh(state, policy):
                    stale.append({key: state[key] for key in ("pr_url", "base_ref", "head_sha", "behind_by", "status")})
            if not stale:
                continue
            engine.block_wait(workflow_id, task_id, BASE_ADVANCED_REASON, output={"stale": stale}, actor="github-merge-poller")
            sent_back += 1
            logger.info("merge wait sent back to update its PR workflow_id=%s prs=%s", workflow_id, stale)
        except Exception as exc:  # noqa: BLE001 - one wait must not stop the others
            errors += 1
            logger.warning("merge-wait conflict check failed workflow_id=%s error=%s", workflow_id, exc)
    return {"checked": checked, "sent_back": sent_back, "errors": errors}


def _keep_approved_current(tenant_id: str) -> dict[str, Any]:
    from ts_harness.workflows.merge_modes import keep_approved_current

    try:
        return keep_approved_current(tenant_id=tenant_id, github=_github_or_none())
    except Exception as exc:  # noqa: BLE001
        logger.warning("keeping approved PRs up to date failed: %s", exc)
        return {"checked": 0, "updated": 0, "error": str(exc)[:200]}


def _recheck_waiting_tickets(tenant_id: str) -> dict[str, Any]:
    """A hand-written ticket waiting for answers resumes when someone replies on it."""
    from ts_harness.jira.ticket_readiness import recheck_waiting_tickets

    try:
        return recheck_waiting_tickets(tenant_id=tenant_id)
    except Exception as exc:  # noqa: BLE001
        logger.warning("waiting tickets not rechecked: %s", exc)
        return {"checked": 0, "resumed": 0, "error": str(exc)[:200]}


def _reopen_pools(tenant_id: str) -> dict[str, Any]:
    from ts_harness.jira.ticket_pool import reopen_pools

    try:
        return {"reopened": reopen_pools(get_memory_client(), tenant_id=tenant_id, actor="github-merge-poller")}
    except Exception as exc:  # noqa: BLE001
        logger.warning("ticket pool reopen check failed: %s", exc)
        return {"reopened": [], "error": str(exc)[:200]}


def poll_github_merges(*, tenant_id: str = "default", force: bool = False) -> dict[str, Any]:
    """Reconcile GitHub waits when webhooks may have been missed; joins, release tracks and PR conflicts always."""
    local = {
        "joins": poll_wave_joins(tenant_id=tenant_id),
        "upstreams": poll_release_upstreams(tenant_id=tenant_id),
        "conflicts": send_back_conflicting_checks(tenant_id=tenant_id),
        "merge_conflicts": send_back_conflicting_merges(tenant_id=tenant_id),
        "ticket_replies": _recheck_waiting_tickets(tenant_id),
        "kept_current": _keep_approved_current(tenant_id),
        "pools": _reopen_pools(tenant_id),
    }
    if not force and not reconcile_due():
        return {"status": "skipped", "reason": "webhooks healthy; next reconcile later", "checked": 0, "resumed": 0, **local}
    github = _github_or_none()
    if github is None:
        return {"status": "error", "error": "GITHUB_TOKEN or a GitHub App is required", "checked": 0, "resumed": 0, **local}

    memory = get_memory_client()
    engine = get_workflow_engine()
    waits_payload = memory.find_external_waits(
        event_type="github.merge",
        tenant_id=tenant_id,
    )
    waits = list(waits_payload.get("waits") or [])

    checked = 0
    resumed = 0
    rejected = 0
    skipped = 0
    errors = 0

    for wait in waits:
        pr_url = str(wait.get("match_pr_url") or "").strip()
        workflow_id = str(wait.get("workflow_id") or "").strip()
        if not pr_url or not workflow_id:
            skipped += 1
            continue
        parsed = parse_github_pr_url(pr_url)
        if parsed is None:
            skipped += 1
            continue
        owner, repo, number = parsed
        checked += 1
        try:
            pr = fetch_pull_request(owner, repo, number, github=github)
            if not pr.get("merged"):
                if block_if_rejected(wait, pr, github=github, engine=engine, actor="github-merge-poller"):
                    rejected += 1
                else:
                    skipped += 1
                continue
            merge_sha = str(pr.get("merge_commit_sha") or "").strip()
            _resume_merged_pr(
                workflow_id=workflow_id,
                pr_url=pr_url,
                merge_sha=merge_sha,
                engine=engine,
                tenant_id=tenant_id,
                merged_by=str((pr.get("merged_by") or {}).get("login") or ""),
            )
            resumed += 1
            logger.info(
                "github_merge_poller resumed workflow_id=%s pr_url=%s",
                workflow_id,
                pr_url,
            )
            try:
                # The same as the merge webhook: mark the program's PR merged (it stayed "open"
                # on hosts without webhooks) and refresh sibling PRs on the same base.
                from ts_harness.workflows.merge_readiness import on_merge

                on_merge(
                    {
                        "pr_url": pr_url,
                        "base_branch": str((pr.get("base") or {}).get("ref") or ""),
                        "merged_by": str((pr.get("merged_by") or {}).get("login") or ""),
                        "merge_sha": merge_sha,
                    },
                    tenant_id=tenant_id,
                )
            except Exception as exc:  # noqa: BLE001 - recording the merge is best effort
                logger.warning("github_merge_poller merge record failed pr_url=%s error=%s", pr_url, exc)
        except Exception as exc:  # noqa: BLE001
            errors += 1
            logger.warning(
                "github_merge_poller wait failed workflow_id=%s pr_url=%s error=%s",
                workflow_id,
                pr_url,
                exc,
            )

    return {
        "status": "ok",
        "checked": checked,
        "resumed": resumed,
        "rejected": rejected,
        "skipped": skipped,
        "errors": errors,
        "checks": poll_github_checks(tenant_id=tenant_id, github=github),
        "deployments": poll_github_deployments(tenant_id=tenant_id, github=github),
        "amendments": _poll_amendments(tenant_id),
        **local,
    }


def _poll_amendments(tenant_id: str) -> dict[str, Any]:
    try:
        return poll_pr_amendments(tenant_id=tenant_id)
    except Exception as exc:  # noqa: BLE001 - the merge reconcile still reports
        logger.warning("amend poller failed: %s", exc)
        return {"status": "error", "error": str(exc)}


def poll_pr_amendments(
    *, tenant_id: str = "default", github: Any = None, memory: Any = None, handle: Any = None
) -> dict[str, Any]:
    """``/amend`` comments the webhook missed, on every running delivery's PR; each comment applied once."""
    from ts_harness.gateway.pr_commands import handle_amend_command, parse_command
    from ts_harness.workflows.work_order_amendments import comment_handled, running_deliveries

    memory = memory or get_memory_client()
    handle = handle or handle_amend_command
    checked = applied = errors = 0
    for delivery in running_deliveries(memory, tenant_id=tenant_id):
        parsed = parse_github_pr_url(str(delivery.get("pr_url") or ""))
        if parsed is None:
            continue
        checked += 1
        try:
            comments = (github or github_for(delivery["pr_url"])).list_issue_comments(*parsed)
        except Exception as exc:  # noqa: BLE001 - the next poll tries again
            errors += 1
            logger.warning("amend poller could not read comments of %s: %s", delivery.get("pr_url"), exc)
            continue
        for comment in comments:
            text = str(comment.get("body") or "").strip()
            command = parse_command(text)
            comment_id = str(comment.get("id") or "")
            if not command or command[0] != "amend" or not comment_id:
                continue
            if comment_handled(memory, str(delivery["workflow_id"]), comment_id):
                continue
            event = {
                "pr_url": delivery["pr_url"],
                "author": str((comment.get("user") or {}).get("login") or ""),
                "body": text,
                "comment_id": comment_id,
            }
            try:
                result = handle(event, tenant_id=tenant_id, memory=memory, delivery=delivery)
                applied += 1 if result.get("status") == "amended" else 0
            except Exception as exc:  # noqa: BLE001
                errors += 1
                logger.warning("amend poller failed on comment %s: %s", comment_id, exc)
    return {"checked": checked, "applied": applied, "errors": errors}


def poll_github_checks(*, tenant_id: str = "default", github: GitHubClient | None = None) -> dict[str, Any]:
    """Fallback for missed check webhooks: resume SHA-pinned checks waits that are terminal."""
    from ts_harness.workflows.merge_readiness import (
        CHECKS_EVENT,
        TERMINAL_STATES,
        aggregate_checks,
        checks_payload,
        pinned_heads,
    )

    github = github or _github_or_none()
    if github is None:
        return {"checked": 0, "resumed": 0, "errors": 0}
    memory = get_memory_client()
    engine = get_workflow_engine()
    waits = list((memory.find_external_waits(event_type=CHECKS_EVENT, tenant_id=tenant_id) or {}).get("waits") or [])
    checked = resumed = errors = 0
    for wait in waits:
        heads = pinned_heads(wait)
        workflow_id = str(wait.get("workflow_id") or "")
        if not heads or not workflow_id:
            continue
        checked += 1
        try:
            aggregate = aggregate_checks(github, heads)
            if aggregate["state"] not in TERMINAL_STATES:
                continue
            payload = checks_payload(aggregate, warnings=(wait.get("options") or {}).get("warnings"))
            engine.resume_external(
                workflow_id,
                event_type=CHECKS_EVENT,
                payload=payload,
                actor="github-merge-poller",
                tenant_id=tenant_id,
                task_output={**payload, "event_type": CHECKS_EVENT, "external_event": payload},
            )
            resumed += 1
        except Exception as exc:  # noqa: BLE001
            errors += 1
            logger.warning("github_checks_poller wait failed workflow_id=%s error=%s", workflow_id, exc)
    return {"checked": checked, "resumed": resumed, "errors": errors}


def poll_github_deployments(*, tenant_id: str = "default", github: GitHubClient | None = None) -> dict[str, Any]:
    """Fallback for missed deployment_status webhooks: resume terminal deployment waits."""
    from ts_harness.workflows.release import (
        DEPLOYMENT_EVENT,
        TERMINAL_DEPLOYMENT_STATES,
        deployment_payload,
        deployment_state,
    )

    github = github or _github_or_none()
    if github is None:
        return {"checked": 0, "resumed": 0, "errors": 0}
    memory = get_memory_client()
    engine = get_workflow_engine()
    waits = list((memory.find_external_waits(event_type=DEPLOYMENT_EVENT, tenant_id=tenant_id) or {}).get("waits") or [])
    checked = resumed = errors = 0
    for wait in waits:
        match = dict(wait.get("match") or {})
        options = dict(wait.get("options") or {})
        workflow_id = str(wait.get("workflow_id") or "")
        repo = str(options.get("repo") or "")
        if not workflow_id or not repo or not match.get("sha") or not match.get("environment"):
            continue
        checked += 1
        try:
            state = deployment_state(
                github,
                repo=repo,
                sha=str(match["sha"]),
                environment=str(match["environment"]),
                deployment_id=options.get("deployment_id"),
            )
            if not state or state["state"] not in TERMINAL_DEPLOYMENT_STATES:
                continue
            payload = deployment_payload(match, repo, state)
            engine.resume_external(
                workflow_id,
                event_type=DEPLOYMENT_EVENT,
                payload=payload,
                actor="github-merge-poller",
                tenant_id=tenant_id,
                task_output={**payload, "event_type": DEPLOYMENT_EVENT, "external_event": payload},
            )
            resumed += 1
        except Exception as exc:  # noqa: BLE001
            errors += 1
            logger.warning("github_deployments_poller wait failed workflow_id=%s error=%s", workflow_id, exc)
    return {"checked": checked, "resumed": resumed, "errors": errors}


def poll_wave_joins(*, tenant_id: str = "default") -> dict[str, Any]:
    """Fallback for missed child notifications: re-evaluate every waiting wave join."""
    from ts_harness.workflows.work_order_waves import CHILD_EVENT, wave_result

    memory = get_memory_client()
    engine = get_workflow_engine()
    waits = list((memory.find_external_waits(event_type=CHILD_EVENT, tenant_id=tenant_id) or {}).get("waits") or [])
    checked = resumed = errors = 0
    for wait in waits:
        children = [dict(c) for c in (wait.get("options") or {}).get("children") or [] if isinstance(c, dict)]
        workflow_id = str(wait.get("workflow_id") or "")
        if not children or not workflow_id:
            continue
        checked += 1
        try:
            aggregate = wave_result(memory, children)
            if aggregate["state"] == "pending":
                continue
            engine.resume_external(
                workflow_id,
                event_type=CHILD_EVENT,
                payload={"wave_state": aggregate["state"], "source": "poller"},
                actor="github-merge-poller",
                tenant_id=tenant_id,
            )
            resumed += 1
        except Exception as exc:  # noqa: BLE001
            errors += 1
            logger.warning("wave_join_poller wait failed workflow_id=%s error=%s", workflow_id, exc)
    return {"checked": checked, "resumed": resumed, "errors": errors}


def poll_release_upstreams(*, tenant_id: str = "default") -> dict[str, Any]:
    """Fallback for missed upstream notifications: re-evaluate every release track waiting on another."""
    from ts_harness.workflows.hooks._helpers import load_workflow_payload
    from ts_harness.workflows.release_tracks import UPSTREAM_EVENT, upstream_status

    memory = get_memory_client()
    engine = get_workflow_engine()
    waits = list((memory.find_external_waits(event_type=UPSTREAM_EVENT, tenant_id=tenant_id) or {}).get("waits") or [])
    checked = resumed = errors = 0
    for wait in waits:
        slot = str((wait.get("options") or {}).get("environment") or "")
        workflow_id = str(wait.get("workflow_id") or "")
        if not slot or not workflow_id:
            continue
        checked += 1
        try:
            workflow, tasks = load_workflow_payload(memory, workflow_id)
            if upstream_status(memory, workflow, tasks, slot)["state"] == "pending":
                continue
            engine.resume_external(
                workflow_id,
                event_type=UPSTREAM_EVENT,
                payload={"environment": slot, "source": "poller"},
                actor="github-merge-poller",
                tenant_id=tenant_id,
            )
            resumed += 1
        except Exception as exc:  # noqa: BLE001
            errors += 1
            logger.warning("release_upstream_poller wait failed workflow_id=%s error=%s", workflow_id, exc)
    return {"checked": checked, "resumed": resumed, "errors": errors}


def _bound_channel(memory: Any, workflow_id: str) -> tuple[str, str] | None:
    """(channel, thread_ts) of the workflow's Slack binding, falling back to its parent."""
    seen: set[str] = set()
    while workflow_id and workflow_id not in seen:
        seen.add(workflow_id)
        workflow = (memory.get_workflow(workflow_id) or {}).get("workflow") or {}
        source = str(workflow.get("source_channel") or "")
        if source.count(":") >= 2:
            _, channel, thread_ts = source.split(":", 2)
            return channel, thread_ts
        workflow_id = str(workflow.get("parent_workflow_id") or "")
    return None


def _role_slack_mentions(role: str) -> list[str]:
    if not role:
        return []
    try:
        from ts_harness.gateway.server import get_runtime

        identity = get_runtime().config.identity
    except Exception:  # noqa: BLE001
        return []
    emails = {email for email, roles in (identity.roles or {}).items() if role in {r.lower() for r in roles}}
    return sorted(f"<@{slack_id}>" for slack_id, email in (identity.slack_user_emails or {}).items() if email.lower() in emails)


def _escalation_text(wait: dict[str, Any], *, kind: str, role: str, action: str, mentions: list[str]) -> str:
    step = wait.get("step_name") or "wait"
    if kind == "expired":
        text = f"`{step}` passed its deadline and stays blocked. Recommended action: `{action}`."
    else:
        text = f"`{step}` has been waiting since before {wait.get('escalate_at')} and needs attention."
    if role:
        text += f" Escalated to {role}" + (f": {' '.join(mentions)}" if mentions else ".")
    return text


def _notify_escalation(memory: Any, wait: dict[str, Any], *, kind: str, role: str, action: str) -> bool:
    binding = _bound_channel(memory, str(wait.get("workflow_id") or ""))
    if binding is None:
        return False
    from ts_harness.notifications.slack import SlackNotifier

    text = _escalation_text(wait, kind=kind, role=role, action=action, mentions=_role_slack_mentions(role))
    SlackNotifier().post_thread_text(text=text, channel=binding[0], thread_ts=binding[1])
    return True


def escalate_stale_waits(
    *,
    tenant_id: str = "default",
    memory: Any = None,
    notify: Callable[..., bool] | None = None,
) -> dict[str, Any]:
    """Escalate waits past escalate_at; mark waits past expires_at with a recommended action."""
    from ts_harness.workflows.wait_deadlines import recommended_action

    memory = memory or get_memory_client()
    notify = notify or _notify_escalation
    waits = list((memory.list_due_waits(tenant_id=tenant_id) or {}).get("waits") or [])
    # A paused ticket's waits do not escalate while it is paused; resuming moves their deadlines
    # on by the time it was paused (ts_harness.workflows.pause.release_after_resume).
    from ts_harness.workflows.pause import without_paused

    waits = without_paused(memory, waits, task_key="task_id")
    escalated = expired = errors = 0
    for wait in waits:
        kind = "expired" if wait.get("due") == "expired" else "escalated"
        action = recommended_action(wait) if kind == "expired" else ""
        role = str((wait.get("approval_policy") or {}).get("escalate_to_role") or "")
        try:
            notified = bool(notify(memory, wait, kind=kind, role=role, action=action))
        except Exception as exc:  # noqa: BLE001
            logger.warning("wait escalation notify failed task_id=%s error=%s", wait.get("task_id"), exc)
            notified = False
        try:
            memory.mark_wait_deadline(
                str(wait["task_id"]),
                kind=kind,
                recommended_action=action,
                details={
                    "workflow_id": wait.get("workflow_id"),
                    "step_name": wait.get("step_name"),
                    "escalate_to_role": role or None,
                    "notified": notified,
                },
            )
        except Exception as exc:  # noqa: BLE001
            errors += 1
            logger.warning("wait deadline not recorded task_id=%s error=%s", wait.get("task_id"), exc)
            continue
        if kind == "expired":
            expired += 1
        else:
            escalated += 1
    return {"checked": len(waits), "escalated": escalated, "expired": expired, "errors": errors}


OPEN_PROGRAM_STATUSES = frozenset({"running", "blocked"})


def scheduled_binding_key(job_name: str) -> str:
    return f"cron:{job_name}"


def _is_not_found(exc: Exception) -> bool:
    from ts_harness.memory.client import ProgramNotFound

    return isinstance(exc, ProgramNotFound) or "program not found" in str(exc).lower()


def _open_scheduled_run(memory: Any, binding_key: str, tenant_id: str) -> dict[str, Any] | None:
    """Newest run for this schedule when its derived status is still open.

    The stored program status stays ``running`` after completion, so the derived
    status from ``get_program_status`` decides whether the run is still open.
    """
    try:
        found = memory.find_program_by_binding(binding_key, tenant_id=tenant_id)
    except Exception as exc:
        if _is_not_found(exc):
            return None
        raise
    program = (found or {}).get("program") or {}
    program_id = str(program.get("id") or "")
    if not program_id:
        return None
    status = memory.get_program_status(program_id) or {}
    derived = str(status.get("status") or "")
    if derived not in OPEN_PROGRAM_STATUSES:
        return None
    return {
        "program_id": program_id,
        "derived_status": derived,
        "waiting_on": status.get("waiting_on") or None,
    }


def _post_run_thread(notify: dict[str, Any], *, summary: str, notifier: Any = None) -> tuple[str | None, dict[str, Any]]:
    from ts_harness.notifications.slack import SlackNotifier

    channel = str(notify.get("channel") or "").strip()
    text = str(notify.get("text") or "").strip() or f"Scheduled run: {summary}"
    try:
        response = (notifier or SlackNotifier()).post_thread_text(channel=channel, text=text)
    except Exception as exc:  # noqa: BLE001
        response = {"ok": False, "error": str(exc)}
    ts = str((response or {}).get("ts") or "")
    if not (response or {}).get("ok") or not ts:
        return None, {"status": "failed", "error": str((response or {}).get("error") or "no ts")}
    return f"slack:{channel}:{ts}", {"status": "posted", "channel": channel, "ts": ts}


def default_entry_node(program_type: str) -> str | None:
    from ts_harness.workflows.program_registry import get_program_definition_registry

    registry = get_program_definition_registry()
    registry.reload_if_changed()
    try:
        definition = registry.load(program_type)
    except (FileNotFoundError, ValueError):
        return None
    startable = list(definition.get("startable_nodes") or [])
    return str(startable[0]) if startable else None


def start_scheduled_program(
    payload: dict[str, Any],
    *,
    memory: Any = None,
    service: Any = None,
    notifier: Any = None,
) -> dict[str, Any]:
    """Start one program run per schedule tick, skipping while the previous run is open."""
    from datetime import UTC, datetime

    from ts_harness.workflows.delivery_program import (
        get_delivery_program_service,
        resolve_program_tenant,
    )

    job_name = str(payload.get("name") or "").strip()
    program_cfg = payload.get("program") if isinstance(payload.get("program"), dict) else {}
    program_type = str(program_cfg.get("program_type") or "").strip()
    summary = str(program_cfg.get("summary") or "").strip()
    if not job_name or not program_type or not summary:
        return {"status": "error", "error": "job name, program.program_type and program.summary are required"}

    memory = memory or get_memory_client()
    tenant_id = resolve_program_tenant(None)
    binding_key = scheduled_binding_key(job_name)
    try:
        open_run = _open_scheduled_run(memory, binding_key, tenant_id)
    except Exception as exc:  # noqa: BLE001
        logger.warning("scheduled program guard lookup failed job=%s error=%s", job_name, exc)
        return {"status": "skipped", "reason": "guard_lookup_failed", "error": str(exc)}
    if open_run is not None:
        return {"status": "skipped", "reason": "previous_run_open", **open_run}

    service = service or get_delivery_program_service()
    entry_node = str(program_cfg.get("entry_node") or "").strip() or None
    if entry_node is None:
        entry_node = default_entry_node(program_type)
    if not entry_node:
        return {"status": "error", "error": f"no startable node for program type: {program_type}"}

    result: dict[str, Any] = {}
    source_channel: str | None = None
    notify = program_cfg.get("notify") if isinstance(program_cfg.get("notify"), dict) else None
    if notify and str(notify.get("channel") or "").strip():
        source_channel, result["notify"] = _post_run_thread(notify, summary=summary, notifier=notifier)

    artifacts = dict(program_cfg.get("artifacts") or {})
    artifacts["schedule_name"] = job_name
    artifacts["scheduled_at"] = datetime.now(UTC).isoformat()
    try:
        started = service.create_program(
            entry_node=entry_node,
            program_type=program_type,
            summary=summary,
            tenant_id=tenant_id,
            binding_key=binding_key,
            source_channel=source_channel,
            requester_actor_id="scheduler",
            artifacts=artifacts,
            extra_input=dict(program_cfg.get("input") or {}),
            actor="scheduler",
        )
    except Exception as exc:  # noqa: BLE001
        return {"status": "error", "error": str(exc), **result}
    return {
        "status": "started",
        "program_id": getattr(started, "program_id", None),
        "workflow_id": getattr(started, "workflow_id", None),
        **result,
    }


def sync_directory() -> dict[str, Any]:
    """Pull people, teams and offboarding from the configured identity directory."""
    from ts_harness.identity_directory import sync_directory as run_sync

    try:
        return run_sync()
    except Exception as exc:  # noqa: BLE001
        logger.warning("directory sync failed: %s", exc)
        return {"status": "error", "error": str(exc)}


def sweep_coding_jobs() -> dict[str, Any]:
    """Mark coding jobs lost when their heartbeat stops or they overrun; their tasks resume as blocked."""
    from ts_harness.memory.client import get_memory_client

    try:
        result = get_memory_client().sweep_stale_coding_jobs(
            # 5 minutes: a worker busy with parallel type checks once went 90 seconds without a beat
            # while still working, and was stopped as lost.
            heartbeat_seconds=int(os.environ.get("CODING_JOB_HEARTBEAT_TIMEOUT_SECONDS") or 300),
            starting_seconds=int(os.environ.get("CODING_JOB_START_TIMEOUT_SECONDS") or 300),
            max_runtime_seconds=_coding_job_max_runtime_seconds(),
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("coding job sweep failed: %s", exc)
        return {"status": "error", "error": str(exc)}
    return {
        "status": "ok",
        "lost": [job.get("id") for job in result.get("lost") or []],
        "resumed_tasks": list(result.get("resumed_tasks") or []),
    }


def budget_alerts() -> dict[str, Any]:
    """Warn at budgets.warn_at_percent and when a team reaches its monthly LLM budget or a program its budget."""
    from ts_harness.budgets import budget_alerts as run_alerts

    return run_alerts()


def check_alerts() -> dict[str, Any]:
    """Post production alerts (stuck decisions, lost jobs, spend, disk, health) to the ops channel."""
    from ts_harness.ops_alerts import check_alerts as run_checks

    try:
        return run_checks()
    except Exception as exc:  # noqa: BLE001
        logger.warning("ops alert check failed: %s", exc)
        return {"status": "error", "error": str(exc)}


def harness_self_checks() -> dict[str, Any]:
    """Check the harness's own invariants (cron runs once, one scheduler, workers match jobs, ...)."""
    from ts_harness.self_checks import harness_self_checks as run_checks

    try:
        return run_checks()
    except Exception as exc:  # noqa: BLE001 - never crashes the scheduler; tried again next run
        logger.warning("harness self-checks failed: %s", exc)
        return {"status": "error", "error": str(exc)[:300]}


def github_rate_limits() -> dict[str, Any]:
    """Record each GitHub App installation's remaining REST quota for the dashboard and alarm."""
    from ts_harness.observability.scale_metrics import refresh_github_rate_limits

    return refresh_github_rate_limits()


def review_finished_programs() -> dict[str, Any]:
    from ts_harness.learning.review_job import review_finished_programs as run_review

    try:
        return run_review()
    except Exception as exc:  # noqa: BLE001
        logger.warning("finished-program note review failed: %s", exc)
        return {"status": "error", "error": str(exc)}


def draft_failure_notes() -> dict[str, Any]:
    """Draft proposed knowledge notes from runs that failed and were then fixed (bounded, idempotent)."""
    from ts_harness.learning.failure_drafts import draft_failure_notes as run_drafts

    try:
        return run_drafts()
    except Exception as exc:  # noqa: BLE001
        logger.warning("failure note drafting failed: %s", exc)
        return {"status": "error", "error": str(exc)}


def sweep_channel_dedup() -> dict[str, Any]:
    """Forget inbound channel event ids older than a week; platforms stop retrying long before that."""
    from ts_harness.storage.backend import state_backend

    if state_backend() != "postgres":
        return {"status": "skipped", "reason": "state backend is local"}
    from ts_harness.memory.client import get_memory_client

    try:
        result = get_memory_client().sweep_channel_dedup(retention_days=7)
    except Exception as exc:  # noqa: BLE001
        logger.warning("channel dedup sweep failed: %s", exc)
        return {"status": "error", "error": str(exc)}
    return {"status": "ok", "deleted": int(result.get("deleted") or 0)}


def apply_data_retention() -> dict[str, Any]:
    """Trim and delete client data past its retention window, one batch per category (docs/data-handling.md)."""
    from ts_harness.data_retention import apply_data_retention as run_retention

    return run_retention()


def improvement_digest() -> dict[str, Any]:
    """Weekly failure-pattern digest: recurring problems across tickets become improvement proposals."""
    from ts_harness.improvement.digest import run_digest

    try:
        return run_digest()
    except Exception as exc:  # noqa: BLE001
        logger.warning("improvement digest failed: %s", exc)
        return {"status": "error", "error": str(exc)}


def test_suite_digest() -> dict[str, Any]:
    """Weekly per-repository test suite digest and growth alert (implementation/test_health.py)."""
    from ts_harness.implementation.test_health import run_digest as run_suite_digest

    try:
        result = run_suite_digest()
    except Exception as exc:  # noqa: BLE001 - never blocks anything: tried again tomorrow
        logger.warning("test suite digest failed: %s", exc)
        return {"status": "error", "error": str(exc)[:300]}
    return {k: v for k, v in result.items() if k != "text"}


def improvement_loop() -> dict[str, Any]:
    """Replay proposals offline, start canaries for those that pass, apply the canary stop rule."""
    from ts_harness.improvement.loop import run_loop

    try:
        return run_loop()
    except Exception as exc:  # noqa: BLE001
        logger.warning("improvement loop failed: %s", exc)
        return {"status": "error", "error": str(exc)}


def _retry_program_phases() -> dict[str, Any]:
    """Program phase completions that failed earlier (see ``workflows.phase_retries``)."""
    from ts_harness.workflows.phase_retries import retry_due

    return retry_due()


def _arbitrate_stuck_steps(tenant_id: str = "default") -> dict[str, Any]:
    """Triage steps waiting for a person; act where it's safe (see workflows/stuck_arbiter.py)."""
    from ts_harness.workflows.stuck_arbiter import arbitrate_stuck

    return arbitrate_stuck(tenant_id=tenant_id)


def harness_self_issues() -> dict[str, Any]:
    """File harness bugs on the harness's own repository and start self-fix PRs (improvement/harness_loop.py)."""
    from ts_harness.improvement.harness_loop import sweep

    try:
        return sweep()
    except Exception as exc:  # noqa: BLE001 - never an error loop: logged, tried again next run
        logger.warning("harness self-issue sweep failed: %s", exc)
        return {"status": "error", "error": str(exc)[:300]}


SYSTEM_HANDLERS: dict[str, Callable[..., dict[str, Any]]] = {
    "poll_github_merges": poll_github_merges,
    "escalate_stale_waits": escalate_stale_waits,
    "sync_directory": sync_directory,
    "sweep_coding_jobs": sweep_coding_jobs,
    "budget_alerts": budget_alerts,
    "check_alerts": check_alerts,
    "harness_self_checks": harness_self_checks,
    "github_rate_limits": github_rate_limits,
    "sweep_channel_dedup": sweep_channel_dedup,
    "apply_data_retention": apply_data_retention,
    "start_program": start_scheduled_program,
    "review_finished_programs": review_finished_programs,
    "draft_failure_notes": draft_failure_notes,
    "improvement_digest": improvement_digest,
    "test_suite_digest": test_suite_digest,
    "improvement_loop": improvement_loop,
    "retry_program_phases": lambda: _retry_program_phases(),
    "arbitrate_stuck_steps": lambda: _arbitrate_stuck_steps(),
    "harness_self_issues": harness_self_issues,
}

PAYLOAD_HANDLERS = frozenset({"start_program"})


def dispatch_system_job(payload: dict[str, Any]) -> dict[str, Any]:
    handler_name = str(payload.get("handler") or "").strip()
    handler = SYSTEM_HANDLERS.get(handler_name)
    if handler is None:
        return {"status": "error", "error": f"unknown system handler: {handler_name or '(empty)'}"}
    if handler_name in PAYLOAD_HANDLERS:
        return handler(payload)
    return handler()
