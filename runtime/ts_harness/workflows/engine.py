"""Config-driven workflow engine with hook registry."""

from __future__ import annotations

import json
import functools
import logging
import os
from pathlib import Path
from typing import Any, Callable

from ts_harness.agent.sessions import SessionRecord
from ts_harness.memory.client import MemoryClient, get_memory_client
from ts_harness.repo_paths import workflows_dir
from ts_harness.storage.shared_tree import sync_definitions
from ts_harness.workflows.hooks import build_default_registry
from ts_harness.workflows.hooks._helpers import load_workflow_payload
from ts_harness.workflows.materialize import (
    list_skeleton_types,
    load_skeleton,
)
from ts_harness.workflows.pr_rejection import PR_CHANGES_REQUESTED_REASON, PR_CLOSED_REASON
from ts_harness.workflows.presentation import (
    should_present_specialist_output,
)
from ts_harness.workflows.definition_paths import (
    ensure_history_snapshot,
    list_history_paths_for_version,
    safe_component,
)
from ts_harness.workflows.decisions import decision_request_fields
from ts_harness.workflows.registry import HookContext, HookRegistry
from ts_harness.workflows.workflow_locks import workflow_lock
from ts_harness.workflows.session_compat import (
    read_source_workflow_id,
    read_workflow_phase,
)
from ts_harness.workflows.workflow_session import (
    derive_workflow_phase,
    get_phase_tracking,
    has_session_tracking,
    phase_for_step_transition,
    set_workflow_phase_for_workflow,
    sync_workflow_session_for_workflow,
)
import workflow_definitions  # noqa: E402

logger = logging.getLogger(__name__)


def hook_engine_enabled() -> bool:
    enabled = os.environ.get("TS_HARNESS_HOOK_ENGINE", "true").lower()
    return enabled in {"1", "true", "yes"}


def _locked(workflow_of: Callable[..., Any]) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    """Hold the workflow's write lock for the call; ``workflow_of`` picks the workflow id from the arguments."""

    def decorate(method: Callable[..., Any]) -> Callable[..., Any]:
        @functools.wraps(method)
        def wrapper(self: "WorkflowEngine", *args: Any, **kwargs: Any) -> Any:
            with workflow_lock(self.client, workflow_of(*args, **kwargs)):
                return method(self, *args, **kwargs)

        return wrapper

    return decorate


def _task_workflow(task: dict[str, Any], *_: Any, **__: Any) -> Any:
    return (task or {}).get("workflow_id")


def _first_workflow(workflow_id: str, *_: Any, **__: Any) -> str:
    return workflow_id


def _keyword_workflow(*_: Any, workflow_id: str = "", **__: Any) -> str:
    return workflow_id


_QUEUE_GATE_STEPS = frozenset({"pick_ticket"})


def _queue_gate_rejection(client: Any, payload: dict[str, Any], gate_task: dict[str, Any]) -> bool:
    """A queue stops when its ticket list is rejected."""
    if str(gate_task.get("step_name") or "") not in _QUEUE_GATE_STEPS:
        return False
    workflow = payload.get("workflow") if isinstance(payload.get("workflow"), dict) else {}
    program_id = str(workflow.get("program_id") or "").strip()
    if not program_id or not hasattr(client, "get_program"):
        return False
    try:
        program = (client.get_program(program_id) or {}).get("program") or {}
    except Exception:
        return False
    metadata = program.get("metadata") or {}
    if not isinstance(metadata, dict):
        return False
    artifacts = metadata.get("artifacts") if isinstance(metadata.get("artifacts"), dict) else {}
    keys = artifacts.get("jira_issue_keys")
    return (
        isinstance(keys, list)
        and bool(keys)
        and all(isinstance(item, str) and item.strip() for item in keys)
    )


class WorkflowEngine:
    def __init__(
        self,
        *,
        client: MemoryClient | None = None,
        registry: HookRegistry | None = None,
        skeleton_dir: Path | None = None,
    ):
        self.client = client or get_memory_client()
        self.registry = registry or build_default_registry()
        self._skeletons: dict[str, Any] = {}
        self._versioned_skeletons: dict[tuple[str, str], Any] = {}
        self._skeleton_dir = skeleton_dir or workflows_dir()
        self._definition_manifest_generation: int | None = None
        sync_definitions(force=True)
        root = self._skeleton_dir
        if root.exists():
            for workflow_type in list_skeleton_types(root):
                skeleton = load_skeleton(workflow_type, root)
                self._skeletons[skeleton.workflow_type] = skeleton
                self._ensure_history_snapshot(skeleton)
        self._definition_manifest_generation = self._read_manifest_generation()

    def _definition_manifest_path(self) -> Path | None:
        root = os.environ.get(
            "TS_HARNESS_WORKFLOW_DEFINITION_STORE",
            "",
        ).strip()
        if not root:
            return None
        return Path(root) / "active" / "manifest.json"

    def _definition_store_root(self) -> Path | None:
        root = os.environ.get(
            "TS_HARNESS_WORKFLOW_DEFINITION_STORE",
            "",
        ).strip()
        return Path(root) if root else None

    def _read_manifest_generation(self) -> int | None:
        path = self._definition_manifest_path()
        if path is None or not path.exists():
            return None
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError("workflow definition manifest must be an object")
        return int(data.get("generation") or 0)

    def _managed_active_path(self, workflow_type: str) -> Path | None:
        safe_type = safe_component(workflow_type, field="workflow_type")
        store_root = self._definition_store_root()
        if store_root is not None:
            return store_root / "active" / f"{safe_type}.json"
        managed_root = os.environ.get(
            "TS_HARNESS_MANAGED_WORKFLOWS_DIR",
            "",
        ).strip()
        if managed_root:
            return Path(managed_root) / f"{safe_type}.json"
        return None

    def _has_managed_active(self, workflow_type: str) -> bool:
        path = self._managed_active_path(workflow_type)
        return path is not None and path.exists()

    def _ensure_history_snapshot(self, skeleton: Any) -> None:
        store_root = self._definition_store_root()
        if store_root is None:
            return
        ensure_history_snapshot(store_root, skeleton)

    def reload_definitions(self) -> bool:
        try:
            root = self._skeleton_dir
            skeletons: dict[str, Any] = {}
            for workflow_type in list_skeleton_types(root):
                skeleton = load_skeleton(workflow_type, root)
                skeletons[skeleton.workflow_type] = skeleton
                self._ensure_history_snapshot(skeleton)
            generation = self._read_manifest_generation()
        except Exception:
            logger.exception(
                "workflow definition reload failed; keeping last good set"
            )
            return False
        for workflow_type, skeleton in self._skeletons.items():
            version = str(getattr(skeleton, "definition_version", "") or "").strip()
            if version:
                self._versioned_skeletons.setdefault((workflow_type, version), skeleton)
        self._skeletons = skeletons
        self._definition_manifest_generation = generation
        # Keep program registry in sync for snapshot-driven starts; failures are
        # non-fatal here because in-flight programs use pinned snapshots.
        try:
            from ts_harness.workflows.program_registry import (
                get_program_definition_registry,
            )

            get_program_definition_registry().reload_definitions()
        except Exception:
            logger.exception("program definition reload failed during workflow reload")
        return True

    def reload_if_changed(self) -> bool:
        workflow_ok = True
        sync_definitions()
        try:
            generation = self._read_manifest_generation()
        except Exception:
            logger.exception("workflow definition manifest read failed")
            workflow_ok = False
            generation = self._definition_manifest_generation
        if workflow_ok and generation != self._definition_manifest_generation:
            workflow_ok = self.reload_definitions()
        try:
            from ts_harness.workflows.program_registry import (
                get_program_definition_registry,
            )

            program_ok = get_program_definition_registry().reload_if_changed()
        except Exception:
            logger.exception("program definition reload_if_changed failed")
            program_ok = False
        return bool(workflow_ok and program_ok)

    def skeleton(
        self,
        workflow_type: str,
        definition_version: str | None = None,
    ) -> Any:
        if workflow_type not in self._skeletons:
            self._skeletons[workflow_type] = load_skeleton(workflow_type)
        current = self._skeletons[workflow_type]
        requested = str(definition_version or "").strip()
        if not requested or requested == str(current.definition_version):
            return current

        key = (workflow_type, requested)
        if key in self._versioned_skeletons:
            return self._versioned_skeletons[key]

        store_root = self._definition_store_root()
        if store_root is not None:
            matches = list_history_paths_for_version(
                store_root,
                workflow_type,
                requested,
            )
            if matches:
                skeleton = workflow_definitions.load_skeleton(matches[-1])
                if skeleton.workflow_type != workflow_type:
                    raise ValueError(
                        "workflow history definition type mismatch: "
                        f"requested {workflow_type}, "
                        f"loaded {skeleton.workflow_type}"
                    )
                if str(skeleton.definition_version) != requested:
                    raise ValueError(
                        "workflow history definition version mismatch: "
                        f"requested {requested}, "
                        f"loaded {skeleton.definition_version}"
                    )
                self._versioned_skeletons[key] = skeleton
                return skeleton

        if store_root is not None and not self._has_managed_active(workflow_type):
            try:
                self._ensure_history_snapshot(current)
            except Exception:
                logger.exception(
                    "workflow builtin history snapshot failed: %s",
                    workflow_type,
                )
            matches = list_history_paths_for_version(
                store_root,
                workflow_type,
                requested,
            )
            if matches:
                skeleton = workflow_definitions.load_skeleton(matches[-1])
                if skeleton.workflow_type == workflow_type and str(
                    skeleton.definition_version
                ) == requested:
                    self._versioned_skeletons[key] = skeleton
                    return skeleton

        message = (
            "workflow skeleton version not found: "
            f"workflow_type={workflow_type} definition_version={requested}"
        )
        logger.error(message)
        raise LookupError(message)

    def _workflow_payload(self, workflow_id: str) -> dict[str, Any]:
        if workflow_id and workflow_id not in {"pending"}:
            return self.client.get_workflow(workflow_id)
        return {"workflow": {}, "tasks": []}

    def _definition_version_from_state(
        self,
        *,
        task: dict[str, Any] | None,
        payload: dict[str, Any],
    ) -> str | None:
        if task and task.get("definition_version"):
            return str(task["definition_version"])

        task_id = str((task or {}).get("id") or "")
        tasks = list(payload.get("tasks") or [])
        if task_id:
            for item in tasks:
                if (
                    str(item.get("id") or "") == task_id
                    and item.get("definition_version")
                ):
                    return str(item["definition_version"])

        versions = {
            str(item.get("definition_version"))
            for item in tasks
            if item.get("definition_version")
        }
        if len(versions) == 1:
            return next(iter(versions))

        workflow = payload.get("workflow") or {}
        if isinstance(workflow, dict) and workflow.get("definition_version"):
            return str(workflow["definition_version"])
        return None

    def _skeleton_for_state(
        self,
        workflow_type: str,
        *,
        task: dict[str, Any] | None = None,
        payload: dict[str, Any] | None = None,
        workflow_id: str = "",
    ) -> Any:
        state = (
            payload
            if payload is not None
            else self._workflow_payload(workflow_id)
        )
        version = self._definition_version_from_state(task=task, payload=state)
        try:
            return self.skeleton(workflow_type, definition_version=version)
        except LookupError:
            current = self._skeletons.get(workflow_type)
            active = str(getattr(current, "definition_version", "") or "")
            workflow = state.get("workflow") if isinstance(state.get("workflow"), dict) else {}
            record_version = str(workflow.get("definition_version") or "")
            task_version = str((task or {}).get("definition_version") or "")
            # A task row can carry another workflow's version (for example the
            # previous phase). When the workflow record itself matches the
            # active file, that pin is the one that was materialized.
            if active and active in {record_version, task_version}:
                logger.warning(
                    "workflow skeleton %s %s missing; using active %s from the workflow pin",
                    workflow_type,
                    version,
                    active,
                )
                return current
            raise

    def _context(
        self,
        *,
        workflow_id: str,
        workflow_type: str,
        tenant_id: str,
        task: dict[str, Any] | None = None,
        actor: str,
        reject_comments: str = "",
        runner_event: str = "",
        dispatch_result: dict[str, Any] | None = None,
        extras: dict[str, Any] | None = None,
    ) -> HookContext:
        payload = self._workflow_payload(workflow_id)
        skeleton = self._skeleton_for_state(
            workflow_type,
            task=task,
            payload=payload,
        )
        stage = None
        if task and task.get("step_name"):
            try:
                stage = skeleton.stage(str(task["step_name"]))
            except KeyError:
                stage = None
        return HookContext(
            workflow_id=workflow_id,
            workflow_type=workflow_type,
            tenant_id=tenant_id,
            task=task,
            stage=stage,
            skeleton=skeleton,
            actor=actor,
            memory_client=self.client,
            reject_comments=reject_comments,
            runner_event=runner_event,
            dispatch_result=dispatch_result or {},
            extras=extras or {},
            tasks=list(payload.get("tasks") or []),
            workflow=dict(payload.get("workflow") or {}),
        )

    def _sync_session(
        self,
        workflow_id: str,
        workflow_type: str,
        tenant_id: str,
        *,
        task: dict[str, Any] | None = None,
    ) -> None:
        skeleton = self._skeleton_for_state(
            workflow_type,
            task=task,
            workflow_id=workflow_id,
        )
        if has_session_tracking(skeleton):
            sync_workflow_session_for_workflow(workflow_id, skeleton, tenant_id=tenant_id)

    def start_promotion(
        self,
        *,
        session: SessionRecord,
        workflow_type: str,
        summary: str,
        tenant_id: str,
        binding_key: str,
        requester_actor_id: str | None = None,
        correlation_id: str | None = None,
        transcript_messages: list[dict[str, Any]] | None = None,
        extra_input: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        skeleton = self.skeleton(workflow_type)
        ctx = self._context(
            workflow_id="pending",
            workflow_type=workflow_type,
            tenant_id=tenant_id,
            actor=requester_actor_id or session.agent_id,
            extras={
                "session": session,
                "summary": summary,
                "binding_key": binding_key,
                "correlation_id": correlation_id,
                "transcript_messages": transcript_messages or [],
                "extra_input": extra_input or {},
            },
        )
        ctx.skeleton = skeleton
        return self.registry.invoke("promote", ctx)

    @_locked(_keyword_workflow)
    def handle_reject(
        self,
        *,
        workflow_id: str,
        gate_task: dict[str, Any],
        comments: str,
        actor: str,
        tenant_id: str = "default",
        decision: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        workflow_type = str(gate_task.get("workflow_type") or "")
        payload = self._workflow_payload(workflow_id)
        self._require_ready(gate_task, payload)
        skeleton = self._skeleton_for_state(
            workflow_type,
            task=gate_task,
            payload=payload,
        )
        stage = skeleton.stage(str(gate_task.get("step_name")))
        on_reject = dict(stage.on_reject or {})
        hook_name = str(on_reject.get("hook") or "")
        if hook_name == "revise_on_reject":
            ctx = self._context(
                workflow_id=workflow_id,
                workflow_type=workflow_type,
                tenant_id=tenant_id,
                task=gate_task,
                actor=actor,
                reject_comments=comments,
                extras={"decision": dict(decision or {})},
            )
            result = self.registry.invoke("revise_on_reject", ctx)
            tracking = get_phase_tracking(skeleton)
            if tracking is not None:
                set_workflow_phase_for_workflow(
                    workflow_id,
                    tracking.drafting_value,
                    skeleton,
                    tenant_id=tenant_id,
                )
            return result
        if _queue_gate_rejection(self.client, payload, gate_task):
            return self._fail_queue_gate(
                workflow_id=workflow_id,
                workflow_type=workflow_type,
                tenant_id=tenant_id,
                gate_task=gate_task,
                comments=comments,
                actor=actor,
                payload=payload,
                decision=decision,
            )
        result = self.client.reject_task(
            str(gate_task["id"]),
            actor=actor,
            **decision_request_fields(decision, payload.get("workflow")),
        )
        self._sync_session(workflow_id, workflow_type, tenant_id, task=gate_task)
        return result

    def _fail_queue_gate(
        self,
        *,
        workflow_id: str,
        workflow_type: str,
        tenant_id: str,
        gate_task: dict[str, Any],
        comments: str,
        actor: str,
        payload: dict[str, Any],
        decision: dict[str, Any] | None,
    ) -> dict[str, Any]:
        result = self.client.reject_task(
            str(gate_task["id"]),
            actor=actor,
            **decision_request_fields(decision, payload.get("workflow")),
        )
        gate_id = str(gate_task["id"])
        for task in list(payload.get("tasks") or []):
            task_id = str(task.get("id") or "")
            if not task_id or task_id == gate_id:
                continue
            if str(task.get("status") or "") in {"pending", "running", "blocked"}:
                self.client.cancel_task(task_id, actor=actor, reason="ticket queue stopped")
        self.client.fail_task(gate_id, comments or "ticket queue rejected", actor=actor)
        ctx = self._context(
            workflow_id=workflow_id,
            workflow_type=workflow_type,
            tenant_id=tenant_id,
            task=gate_task,
            actor=actor,
            reject_comments=comments,
            extras={"decision": dict(decision or {})},
        )
        phase = self._maybe_complete_program_phase(ctx)
        self._sync_session(workflow_id, workflow_type, tenant_id, task=gate_task)
        if isinstance(result, dict):
            result = {**result, "status": "failed"}
            if isinstance(phase, dict):
                result["phase"] = phase
        return result

    @staticmethod
    def _require_ready(gate_task: dict[str, Any], payload: dict[str, Any]) -> None:
        """Refuse a decision on a gate whose step has not run yet (a later gate is pending too)."""
        from ts_harness.workflows.operability import require_gate_ready

        tasks = payload.get("tasks") if isinstance(payload, dict) else None
        if not isinstance(tasks, list):
            return
        current = next((task for task in tasks if str(task.get("id")) == str(gate_task.get("id"))), gate_task)
        require_gate_ready(current, tasks)

    @_locked(_keyword_workflow)
    def handle_approve(
        self,
        *,
        workflow_id: str,
        gate_task: dict[str, Any],
        actor: str,
        tenant_id: str = "default",
        decision: dict[str, Any] | None = None,
        reply_text: str = "",
        reply_in_chat: bool = False,
    ) -> dict[str, Any]:
        """Approve ``gate_task``. ``reply_in_chat``: the caller replies in the thread itself,
        so phase completion returns its message instead of posting it."""
        workflow_type = str(gate_task.get("workflow_type") or "")
        payload = self._workflow_payload(workflow_id)
        # Re-read the gate under the workflow lock: a second click (or a chat "yes") that arrived
        # while the first approval was still running must not approve it, and start the next
        # phase, a second time.
        current = next(
            (task for task in payload.get("tasks") or [] if str(task.get("id")) == str(gate_task.get("id"))), None
        ) if isinstance(payload, dict) else None
        if isinstance(current, dict) and str(current.get("approval_status") or "") not in {"", "pending"}:
            return {"status": "already_decided", "task_id": str(gate_task.get("id") or ""),
                    "approval_status": str(current.get("approval_status") or "")}
        self._require_ready(gate_task, payload)
        ctx = self._context(
            workflow_id=workflow_id,
            workflow_type=workflow_type,
            tenant_id=tenant_id,
            task=gate_task,
            actor=actor,
            extras={
                "decision": dict(decision or {}),
                "reply_text": reply_text,
                "reply_in_chat": reply_in_chat,
            },
        )
        result = self.registry.invoke("approve_gate", ctx)
        # Approval gates are marked succeeded in memory and never dispatched, so
        # this is the only path that records the phase's produces_artifacts.
        phase_result = self._maybe_complete_program_phase(ctx)
        self._maybe_notify(ctx, "succeeded")
        self._sync_session(workflow_id, workflow_type, tenant_id, task=gate_task)
        if isinstance(result, dict) and isinstance(phase_result, dict) and phase_result.get("status"):
            result = {**result, "phase": phase_result}
        return result

    @_locked(_task_workflow)
    def on_task_transition(
        self,
        task: dict[str, Any],
        event: str,
        *,
        dispatch_result: dict[str, Any] | None = None,
        error: str | None = None,
    ) -> dict[str, Any] | None:
        if not hook_engine_enabled():
            return None

        workflow_id = str(task.get("workflow_id") or "")
        workflow_type = str(task.get("workflow_type") or "")
        tenant_id = str(task.get("tenant_id") or "default")
        if not workflow_type and workflow_id:
            workflow_type = str(
                (
                    self.client.get_workflow(workflow_id).get("workflow") or {}
                ).get("workflow_type")
                or ""
            )
        ctx = self._context(
            workflow_id=workflow_id,
            workflow_type=workflow_type,
            tenant_id=tenant_id,
            task=task,
            actor="workflow-runner",
            runner_event=event,
            dispatch_result=dispatch_result or {},
            extras={"error": error},
        )
        skeleton = ctx.skeleton

        if event == "succeeded":
            step_name = str(task.get("step_name") or "")
            if ctx.stage is not None:
                proposed = (dispatch_result or {}).get("proposed_tasks")
                if proposed and ctx.stage.kind == "expand":
                    expand_result = self.registry.invoke("expand_on_complete", ctx)
                    if expand_result.get("status") == "awaiting_plan_approval":
                        self._maybe_notify(ctx, "awaiting_approval")
                        return expand_result

                on_complete = dict(ctx.stage.on_complete or {})
                hook_name = str(on_complete.get("hook") or "")
                if hook_name == "hydrate_input":
                    downstream = list(on_complete.get("downstream") or [])
                    if downstream:
                        from ts_harness.workflows.hooks import hydrate_input

                        hydrate_input.hydrate_downstream(ctx, downstream)
                elif hook_name:
                    hook_result = self.registry.invoke(hook_name, ctx)
                    if hook_result is not None:
                        return hook_result

                if ctx.stage.join and ctx.stage.join.get("hook") == "merge_outputs":
                    return self.registry.invoke("merge_outputs", ctx)

            tracking = get_phase_tracking(skeleton)
            if tracking is not None and step_name:
                phase = phase_for_step_transition(step_name, tracking)
                if phase is not None:
                    set_workflow_phase_for_workflow(workflow_id, phase, skeleton, tenant_id=tenant_id)

            # A step with nothing to show this time (``"skipped": true``, e.g. no designs) stays quiet.
            skipped_output = isinstance(task.get("output"), dict) and task["output"].get("skipped") is True
            if not skipped_output and should_present_specialist_output(ctx.stage, skeleton, step_name=step_name):
                try:
                    workflow, tasks = load_workflow_payload(self.client, workflow_id)
                    ctx.workflow = workflow
                    ctx.tasks = tasks
                    present_result = self.registry.invoke(
                        "present_specialist_output",
                        ctx,
                    )
                except Exception as exc:
                    return {
                        "hook": "present_specialist_output",
                        "status": "error",
                        "error": f"specialist output presentation failed: {exc}",
                    }
                if present_result.get("status") == "presented":
                    self._maybe_notify(ctx, "awaiting_approval")
                    try:
                        self._sync_session(
                            workflow_id,
                            workflow_type,
                            tenant_id,
                            task=task,
                        )
                    except Exception:
                        logger.exception(
                            "workflow session sync failed after presentation workflow_id=%s",
                            workflow_id,
                        )
                    return present_result
                return present_result

        if event == "failed":
            self._notify_parent_of_failure(workflow_id)

        if event == "failed" and ctx.stage is not None:
            on_failure = dict(ctx.stage.on_failure or {})
            if on_failure.get("hook") == "compensate_on_failure":
                return self.registry.invoke("compensate_on_failure", ctx)

        if event == "blocked" and ctx.stage is not None:
            on_block = dict(getattr(ctx.stage, "on_block", None) or {})
            if on_block.get("hook") == "revise_on_reject":
                ctx.reject_comments = _qa_feedback_text(
                    task,
                    dispatch_result,
                    error,
                )
                revise_result = self.registry.invoke("revise_on_reject", ctx)
                cause, failed = _revision_cause(error)
                if revise_result.get("status") == "revising" and (revise_result.get("triage") or {}).get("arbitrated"):
                    plan = revise_result.get("triage") or {}
                    ctx.extras["error"] = (
                        f"{cause}; code review and QA sent it back in turn, so an arbiter ruled against the work order "
                        f"({plan.get('reason') or 'the work order settles it'}) and it was sent back with one consolidated "
                        f"instruction (revision {plan.get('total_revisions', 0) + 1} of at most 8)."
                    )
                elif revise_result.get("status") == "revising" and revise_result.get("auto_grant"):
                    triage = revise_result.get("triage") or {}
                    ctx.extras["error"] = (
                        f"{cause}; the automatic revisions ran out, but {triage.get('reason') or 'the PR is improving'}, "
                        f"so it was sent back with consolidated guidance on the stronger model "
                        f"(revision {triage.get('total_revisions', 0) + 1} of at most 8)."
                    )
                elif revise_result.get("status") == "auto_accept":
                    revise_result = self._auto_accept(ctx, task, revise_result)
                    ctx.extras["error"] = str(revise_result.get("message") or "")
                elif revise_result.get("status") == "revising" and revise_result.get("guided"):
                    approach = str((revise_result.get("diagnosis") or {}).get("approach") or "").strip()
                    ctx.extras["error"] = (
                        f"{cause}; the same finding came back after a revision, so it was diagnosed and sent "
                        f"back to OpenCode with guidance (revision {revise_result.get('revision_number')})."
                        + (f" Approach: {approach[:400]}" if approach else "")
                    )
                elif revise_result.get("status") == "revising":
                    ctx.extras["error"] = (
                        f"{cause}; sending it back to OpenCode "
                        f"(revision {revise_result.get('revision_number')}/"
                        f"{revise_result.get('max_revisions')})."
                    )
                elif revise_result.get("status") == "revision_limit":
                    from ts_harness.workflows import human_decisions

                    ctx.extras["error"] = (
                        f"{error or failed}\n"
                        "Automatic OpenCode revision limit reached; a human "
                        "must decide next steps."
                    )
                    tasks = list(self._workflow_payload(workflow_id).get("tasks") or [])
                    reason = str(revise_result.get("reason") or "revision_limit")
                    human_decisions.mark_awaiting_human_decision(
                        self.client, str(task.get("id") or ""), tasks, reason=reason
                    )
                    label = human_decisions.work_order_label(tasks, ctx.workflow)
                    decisions = human_decisions.available_decisions(ctx.stage)
                    if reason == "run_limit":
                        ctx.extras["error"] = (
                            f"{cause}; this ticket has had {revise_result.get('runs')} coding runs "
                            f"(the most a ticket gets, whatever sent it back), so it waits for a decision."
                        )
                        ctx.extras["channel_text"] = (
                            f"{label}: {revise_result.get('runs')} coding runs and it keeps being sent back ({cause}). "
                            "Another automatic round is unlikely to fix it, so it stopped for a decision. "
                            "The latest feedback is in the Inbox; revise with guidance, amend the work order, accept or stop."
                        )
                    elif reason == "disputed_upheld":
                        from ts_harness.implementation.disputed_findings import dispute_text

                        disputed = dispute_text((revise_result.get("dispute") or {}).get("disputed_findings"))
                        ctx.extras["error"] = (
                            f"{error or failed}\nThe coding agent kept the code and disputed these findings, and "
                            f"{'QA' if task.get('step_name') == 'qa_gate' else 'code review'} upheld them on the same "
                            f"head; no further revision starts, the arbiter or a person decides.\n{disputed}"
                        )[:4000]
                        ctx.extras["channel_text"] = (
                            f"{label}: {cause}, and the coding agent disputes the findings with evidence:\n{disputed[:1500]}\n"
                            "The reviewer upheld them, so it waits for a decision instead of another revision. "
                            + human_decisions._decision_options(
                                label, decisions, revise_hint="with guidance that settles the disagreement"
                            )
                        )
                    elif reason == "conflicting_feedback":
                        ctx.extras["error"] = (
                            "Code review and QA keep asking for opposite changes; a human must decide."
                        )
                        ctx.extras["channel_text"] = human_decisions.conflicting_feedback_text(
                            label=label, conflict=list(revise_result.get("conflict") or []), decisions=decisions
                        )
                    else:
                        ctx.extras["channel_text"] = human_decisions.revision_limit_text(
                            label=label,
                            cause=cause,
                            feedback=ctx.reject_comments,
                            max_revisions=int(revise_result.get("max_revisions") or 0),
                            decisions=decisions,
                            diagnosis=revise_result.get("diagnosis") or None,
                            triage=revise_result.get("triage") or None,
                        )
                elif revise_result.get("status") == "stopped":
                    ctx.extras["error"] = f"{cause}; the work order is stopped."
                notify_result = self._maybe_notify(ctx, "blocked")
                self._sync_session(workflow_id, workflow_type, tenant_id, task=task)
                phase_result = None
                if revise_result.get("status") != "revising":
                    phase_result = self._maybe_complete_program_phase(ctx)
                result = {**revise_result, "notify": notify_result}
                if phase_result:
                    result["program_phase"] = phase_result
                return result

        if event == "blocked" and ctx.stage is not None:
            self._park_failed_run_for_a_human(ctx, task, error)

        if event == "ready" and ctx.stage is not None and ctx.stage.wait_external:
            wait_result = self.registry.invoke("wait_external", ctx)
            self._maybe_notify(ctx, "awaiting_external")
            return wait_result

        notify_result = self._maybe_notify(ctx, event)
        self._sync_session(workflow_id, workflow_type, tenant_id, task=task)
        if event == "blocked":
            # A child blocked for good must wake join_wave. Waits stay pending
            # inside child_state, so this does not finish a merge or approval wait.
            phase_result = self._maybe_complete_program_phase(ctx)
            if isinstance(notify_result, dict) and phase_result:
                notify_result = {**notify_result, "program_phase": phase_result}
        # Program-phase completion needs persisted task status/output. The runner
        # calls after_task_succeeded() after complete_task(); resume/recovery
        # paths pass an already-succeeded task and complete here.
        if event == "succeeded" and str(task.get("status") or "") == "succeeded":
            self._maybe_complete_program_phase(ctx)
        if event in {"blocked", "failed"}:
            return notify_result
        return None

    def _park_failed_run_for_a_human(self, ctx: HookContext, task: dict[str, Any], error: str | None) -> None:
        """A coding run that failed for good waits for a person to re-run or stop it.

        Marked as awaiting a human decision, the block no longer counts as a failed work
        order, so the wave keeps waiting instead of failing while the run can still be fixed.
        """
        from ts_harness.workflows import human_decisions

        if not human_decisions._reruns_on_revise(ctx.stage) or human_decisions.awaiting_human_decision(task):
            return
        reason = str(error or task.get("error") or "")
        if not reason or reason.startswith(("awaiting_external:", "awaiting_tool_approval:", human_decisions.STOPPED_PREFIX)):
            return
        tasks = list(self._workflow_payload(ctx.workflow_id).get("tasks") or [])
        task_id = str(task.get("id") or "")
        human_decisions.mark_awaiting_human_decision(self.client, task_id, tasks, reason="failed_run")
        task.setdefault("input", {})
        if isinstance(task["input"], dict):
            task["input"][human_decisions.HUMAN_DECISION_KEY] = {"reason": "failed_run"}
        label = human_decisions.work_order_label(tasks, ctx.workflow)
        from ts_harness.implementation.disputed_findings import no_change_outcome

        if no_change_outcome(reason):
            # Deterministic: the same input ends the same way, so a plain retry is not offered first.
            ctx.extras["channel_text"] = (
                f"{label}: the revision ended with no change to the pull request: {reason[:600]}\n"
                "Running it again with the same input ends the same way. "
                f"Reply `/revise {label} <guidance>` with what to change (or amend the work order), "
                f"or `/stop {label}` to stop the work order. You can also decide from the admin Inbox."
            )
            return
        ctx.extras["channel_text"] = (
            f"{label}: the coding run failed: {reason[:600]}\n"
            f"Reply `/revise {label} <guidance>` to run it again, or `/stop {label}` to stop the work order. "
            "You can also decide from the admin Inbox."
        )

    def notify_tool_approval_waiting(
        self,
        task: dict[str, Any],
        *,
        tool_name: str,
    ) -> dict[str, Any] | None:
        """Tell the bound thread a stage is parked on a tool approval, without on_block hooks."""
        if not hook_engine_enabled():
            return None
        workflow_id = str(task.get("workflow_id") or "")
        workflow_type = str(task.get("workflow_type") or "")
        if not workflow_type and workflow_id:
            workflow_type = str(
                (self.client.get_workflow(workflow_id).get("workflow") or {}).get("workflow_type") or ""
            )
        step_name = str(task.get("step_name") or "workflow step")
        ctx = self._context(
            workflow_id=workflow_id,
            workflow_type=workflow_type,
            tenant_id=str(task.get("tenant_id") or "default"),
            task=task,
            actor="workflow-runner",
            extras={
                "channel_text": (
                    f"Step `{step_name}` is waiting for approval to run `{tool_name or 'a tool'}`.\n"
                    "Reply *approve* or *reject* in this thread, or decide it in Inbox → Approvals."
                ),
            },
        )
        return self._maybe_notify(ctx, "awaiting_approval")

    @_locked(_task_workflow)
    def after_task_succeeded(
        self,
        task: dict[str, Any],
        *,
        dispatch_result: dict[str, Any] | None = None,
    ) -> dict[str, Any] | None:
        """Run program-phase completion after task output is persisted.

        Unlike on_task_transition(), this skips presentation/notify side effects
        so the runner can call it safely after complete_task().
        """
        if not hook_engine_enabled():
            return None
        workflow_id = str(task.get("workflow_id") or "")
        workflow_type = str(task.get("workflow_type") or "")
        tenant_id = str(task.get("tenant_id") or "default")
        persisted = {**task, "status": "succeeded"}
        output = (dispatch_result or {}).get("output")
        if isinstance(output, dict) and not persisted.get("output"):
            persisted["output"] = dict(output)
        ctx = self._context(
            workflow_id=workflow_id,
            workflow_type=workflow_type,
            tenant_id=tenant_id,
            task=persisted,
            actor="workflow-runner",
            runner_event="succeeded",
            dispatch_result=dispatch_result or {},
        )
        # on_complete hydrate also runs before persist; repeat it here so
        # $prior.<step>.output is read from the committed task row.
        if ctx.stage is not None:
            on_complete = dict(ctx.stage.on_complete or {})
            if str(on_complete.get("hook") or "") == "hydrate_input":
                downstream = list(on_complete.get("downstream") or [])
                if downstream:
                    from ts_harness.workflows.hooks import hydrate_input

                    hydrate_input.hydrate_downstream(ctx, downstream)
        result = self._maybe_complete_program_phase(ctx)
        self._sync_session(workflow_id, workflow_type, tenant_id, task=persisted)
        return result

    def _notify_parent_of_failure(self, workflow_id: str) -> None:
        try:
            workflow = self.client.get_workflow(workflow_id).get("workflow") or {}
            if workflow.get("parent_workflow_id") and not workflow.get("program_id"):
                from ts_harness.workflows.work_order_waves import notify_parent

                notify_parent(self.client, workflow, "failed")
        except Exception:
            logger.exception("parent join notification failed workflow_id=%s", workflow_id)

    def _maybe_complete_program_phase(self, ctx: HookContext) -> dict[str, Any] | None:
        try:
            return self.registry.invoke("complete_program_phase", ctx)
        except Exception as exc:
            logger.exception(
                "complete_program_phase failed workflow_id=%s workflow_type=%s",
                ctx.workflow_id,
                ctx.workflow_type,
            )
            self._phase_completion_failed(ctx, exc)
            return None

    def _phase_completion_failed(self, ctx: HookContext, exc: Exception) -> None:
        """Queue the program workflow for ``retry_program_phases`` and tell its chat, once.

        A failure here used to be logged only: the program stayed at its phase, running,
        with nothing to show it had stalled.
        """
        from ts_harness.workflows import phase_retries

        workflow = ctx.workflow if isinstance(ctx.workflow, dict) else {}
        if not workflow.get("program_id"):
            return
        try:
            first = phase_retries.record_failure(
                self.client, workflow_id=ctx.workflow_id, workflow_type=ctx.workflow_type,
                tenant_id=ctx.tenant_id, error=str(exc),
            )
        except Exception:  # noqa: BLE001 - the retry record is best effort
            logger.exception("could not queue phase completion retry workflow_id=%s", ctx.workflow_id)
            return
        if first:
            ctx.extras["channel_text"] = (
                "Moving this program to its next phase failed: "
                f"{str(exc)[:300]}\nIt will be retried automatically every few minutes."
            )
            self._maybe_notify(ctx, "blocked")

    @_locked(_first_workflow)
    def cancel(self, workflow_id: str, *, actor: str, tenant_id: str = "default", reason: str = "") -> dict[str, Any]:
        payload = self.client.get_workflow(workflow_id)
        workflow_type = str((payload.get("workflow") or {}).get("workflow_type") or "generic")
        ctx = self._context(
            workflow_id=workflow_id,
            workflow_type=workflow_type,
            tenant_id=tenant_id,
            actor=actor,
            extras={"reason": reason},
        )
        result = self.registry.invoke("cancel_workflow", ctx)
        self._maybe_notify(ctx, "cancelled")
        return result

    def _auto_accept(self, ctx: Any, task: dict[str, Any], revise_result: dict[str, Any]) -> dict[str, Any]:
        """Accept the step on the triage's authority and file the findings left open as follow-ups."""
        from ts_harness.workflows import human_decisions, revision_triage

        workflow_id = str(ctx.workflow_id)
        triage = dict(revise_result.get("triage") or {})
        tasks = list(self._workflow_payload(workflow_id).get("tasks") or [])
        human_decisions.mark_awaiting_human_decision(self.client, str(task.get("id") or ""), tasks, reason="auto_accept")
        reason = str(triage.get("reason") or "only minor findings remain")
        accepted = self.decide_blocked_step(
            workflow_id, str(task.get("id") or ""), "accept", actor="harness-triage",
            guidance=f"Accepted by the harness: {reason}.", tenant_id=str(ctx.tenant_id or "default"),
        )
        ticket = next((str((item.get("input") or {}).get("jira_issue_key") or "") for item in tasks
                       if isinstance(item.get("input"), dict) and (item.get("input") or {}).get("jira_issue_key")), "")
        follow_ups = list((triage.get("triage") or {}).get("follow_ups") or [])
        filed: list[str] = []
        if ticket and follow_ups:
            try:
                from ts_harness.integrations.jira_client import JiraClient

                filed = revision_triage.file_follow_ups(JiraClient.from_env(), ticket_key=ticket, follow_ups=follow_ups)
            except Exception:  # noqa: BLE001 - the accept stands; the findings stay in the review
                logger.exception("follow-up tickets for %s not filed", ticket)
        message = f"Accepted by the harness: {reason}."
        if filed:
            message += f" Follow-up tickets: {', '.join(filed)}."
        return {**revise_result, "accepted": accepted, "follow_ups": filed, "message": message}

    @_locked(_first_workflow)
    def decide_blocked_step(
        self,
        workflow_id: str,
        task_id: str,
        action: str,
        *,
        actor: str,
        guidance: str = "",
        tenant_id: str = "default",
    ) -> dict[str, Any]:
        """Revise again, accept, or stop a step parked for a human decision."""
        from ts_harness.workflows import human_decisions

        return human_decisions.decide(
            self, workflow_id, task_id, action, actor=actor, guidance=guidance, tenant_id=tenant_id
        )

    @_locked(_first_workflow)
    def resume_external(
        self,
        workflow_id: str,
        *,
        event_type: str,
        payload: dict[str, Any],
        actor: str,
        tenant_id: str = "default",
        task_output: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        workflow_payload = self.client.get_workflow(workflow_id)
        workflow_type = str(
            (workflow_payload.get("workflow") or {}).get("workflow_type") or "generic"
        )
        event_payload = dict(payload or {})
        ctx = self._context(
            workflow_id=workflow_id,
            workflow_type=workflow_type,
            tenant_id=tenant_id,
            actor=actor,
            extras={
                "event_type": event_type,
                # Must remain the external event body (e.g. github.merge pr_url),
                # not the workflow record — pollers/webhooks match against this.
                "payload": event_payload,
                "task_output": task_output,
            },
        )
        from ts_harness.workflows.hooks import wait_external

        result = wait_external.resume(ctx)
        task_id = str(result.get("task_id") or "")
        status = result.get("status")
        if status in {"resumed", "blocked"} and task_id:
            task = self._find_task(workflow_id, task_id)
            if task is not None and status == "resumed":
                self.on_task_transition(
                    task,
                    "succeeded",
                    dispatch_result={"output": task.get("output") or {}},
                )
            elif task is not None:
                result = {
                    **result,
                    "on_block": self.on_task_transition(
                        task,
                        "blocked",
                        dispatch_result={"output": task.get("output") or {}},
                        error=str(result.get("reason") or ""),
                    ),
                }
        return result

    @_locked(_first_workflow)
    def block_wait(
        self,
        workflow_id: str,
        task_id: str,
        reason: str,
        *,
        output: dict[str, Any] | None = None,
        actor: str = "workflow-runner",
    ) -> dict[str, Any] | None:
        """Block an armed external wait and run the stage's ``on_block``."""
        self.client.block_task_api(task_id, reason, output=output, actor=actor)
        task = self._find_task(workflow_id, task_id)
        if task is None:
            return None
        return self.on_task_transition(
            task,
            "blocked",
            dispatch_result={"output": output or task.get("output") or {}},
            error=reason,
        )

    def block_case_prefixes(self, workflow_id: str, task_id: str) -> list[str]:
        """``error_prefix`` of each ``on_block`` case on the task's stage, from its pinned definition."""
        payload = self._workflow_payload(workflow_id)
        task = next((item for item in payload.get("tasks") or [] if str(item.get("id")) == task_id), None)
        workflow_type = str((task or {}).get("workflow_type") or (payload.get("workflow") or {}).get("workflow_type") or "")
        if task is None or not workflow_type:
            return []
        try:
            stage = self._skeleton_for_state(workflow_type, task=task, payload=payload).stage(str(task.get("step_name") or ""))
        except (KeyError, LookupError):
            return []
        cases = (getattr(stage, "on_block", None) or {}).get("cases") or []
        return [str(case.get("error_prefix")) for case in cases if isinstance(case, dict) and case.get("error_prefix")]

    def _find_task(self, workflow_id: str, task_id: str) -> dict[str, Any] | None:
        workflow_payload = self.client.get_workflow(workflow_id)
        return next(
            (item for item in (workflow_payload.get("tasks") or []) if str(item.get("id")) == task_id),
            None,
        )

    def get_status(self, workflow_id: str) -> dict[str, Any]:
        return self.client.get_workflow_status(workflow_id)

    def get_workflow_phase(self, workflow_id: str, workflow_type: str, *, tenant_id: str = "default") -> str:
        from ts_harness.agent.sessions import get_session_store

        payload = self.client.get_workflow(workflow_id)
        skeleton = self._skeleton_for_state(
            workflow_type,
            payload=payload,
            workflow_id=workflow_id,
        )
        tracking = get_phase_tracking(skeleton)
        if tracking is None:
            return "unknown"

        for session in get_session_store().list_for_tenant(tenant_id):
            metadata = session.metadata or {}
            if metadata.get("workflow_id") == workflow_id or read_source_workflow_id(metadata) == workflow_id:
                phase = read_workflow_phase(metadata)
                if phase:
                    return phase

        tasks = list(payload.get("tasks") or [])
        return derive_workflow_phase(tasks, tracking)

    def get_prd_phase(self, workflow_id: str, *, tenant_id: str = "default") -> str:
        return self.get_workflow_phase(workflow_id, "prd_request", tenant_id=tenant_id)

    def bridge_workflow(
        self,
        *,
        session: SessionRecord,
        actor: str,
        tenant_id: str = "default",
        summary: str = "",
        target_workflow_type: str | None = None,
        target_node: str | None = None,
        decision: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        metadata = session.metadata or {}
        source_workflow_type = str(metadata.get("workflow_type") or "prd_request")
        source_workflow_id = read_source_workflow_id(metadata)
        payload = self._workflow_payload(source_workflow_id or "pending")
        skeleton = self._skeleton_for_state(
            source_workflow_type,
            payload=payload,
        )
        bridge = dict(getattr(skeleton, "bridge", None) or {})
        target = str(target_workflow_type or bridge.get("target_workflow_type") or "")
        from ts_harness.workflows.session_compat import read_approved_artifact

        extras = {
            "session": session,
            "source_workflow_id": source_workflow_id,
            "approved_artifact": read_approved_artifact(metadata),
            "binding_key": metadata.get("binding_key"),
            "summary": summary,
            "target_workflow_type": target,
        }
        if target_node:
            extras["target_node"] = target_node
        if decision:
            extras["decision"] = dict(decision)
        ctx = self._context(
            workflow_id=source_workflow_id or "pending",
            workflow_type=source_workflow_type,
            tenant_id=tenant_id,
            actor=actor,
            extras=extras,
        )
        return self.registry.invoke("bridge_workflow", ctx)

    def continue_delivery(
        self,
        *,
        session: SessionRecord,
        actor: str,
        tenant_id: str = "default",
        summary: str = "",
    ) -> dict[str, Any]:
        return self.bridge_workflow(
            session=session,
            actor=actor,
            tenant_id=tenant_id,
            summary=summary,
            target_workflow_type=None,
        )

    def _maybe_notify(self, ctx: HookContext, event: str) -> dict[str, Any] | None:
        ctx.runner_event = event
        try:
            return self.registry.invoke("notify_bound_channel", ctx)
        except Exception as exc:
            logger.exception(
                "notify_bound_channel failed workflow_id=%s event=%s",
                ctx.workflow_id,
                event,
            )
            return {"status": "error", "error": str(exc)}


_default_engine: WorkflowEngine | None = None


def _revision_cause(error: str | None) -> tuple[str, str]:
    """(message for a started revision, fallback text when the limit is hit)."""
    text = str(error or "")
    for reason, verb in ((PR_CLOSED_REASON, "closed the PR without merging"), (PR_CHANGES_REQUESTED_REASON, "requested changes")):
        if text.startswith(reason):
            who = text[len(reason):].strip().removeprefix("by ").strip() or "A reviewer"
            return f"{who} {verb}", "Human-requested revision failed"
    if "stale_base" in text or "base_advanced" in text:
        return "The base branch moved; refreshing the PR", "Base branch refresh failed"
    if "code_review" in text:
        return "Code review blocked the PR", "Code review failed"
    return "QA rejected the PR", "QA failed"


def _qa_feedback_text(
    task: dict[str, Any],
    dispatch_result: dict[str, Any] | None,
    error: str | None,
) -> str:
    output = (dispatch_result or {}).get("output") or (task or {}).get("output") or {}
    if not isinstance(output, dict):
        return str(error or output or "").strip()
    review_feedback = str(output.get("review_feedback") or "").strip()
    if review_feedback:
        return review_feedback
    if str(output.get("checks_state") or "") == "failure":
        return _failed_checks_feedback(output)
    parts: list[str] = []
    result = output.get("result") if isinstance(output.get("result"), dict) else {}
    summary = str(result.get("summary") or output.get("summary") or "").strip()
    if summary:
        parts.append(summary)
    prs = result.get("prs") if isinstance(result.get("prs"), list) else []
    for pr in prs:
        if not isinstance(pr, dict):
            continue
        pr_summary = str(pr.get("summary") or "").strip()
        if pr_summary and pr_summary not in parts:
            parts.append(pr_summary)
        defects = pr.get("defects") or []
        if defects:
            parts.append("Defects: " + json.dumps(defects))
    if parts:
        return "\n".join(parts)
    return str(error or "").strip()


def _failed_checks_feedback(output: dict[str, Any]) -> str:
    """What OpenCode needs to fix failing CI: which checks failed and how each job's log ends."""
    failed = [str(item) for item in output.get("failed_checks") or [] if item]
    lines = ["The PR's CI checks failed: " + (", ".join(failed) or "see the PR checks") + "."]
    lines.append(
        "Fix the cause so these checks pass in CI, not only locally; CI may use a different environment. "
        "When CI retries a failed test, the retries often fail differently (on data the first attempt left "
        "behind): fix the first failure. A test that builds random data can collide with other text on the page."
    )
    logs = output.get("failed_check_logs") if isinstance(output.get("failed_check_logs"), dict) else {}
    for name, tail in logs.items():
        lines.append(f"\nLog of {name}:\n{str(tail)[-6000:]}")
    return "\n".join(lines)


def get_workflow_engine() -> WorkflowEngine:
    global _default_engine
    if _default_engine is None:
        _default_engine = WorkflowEngine()
    return _default_engine
