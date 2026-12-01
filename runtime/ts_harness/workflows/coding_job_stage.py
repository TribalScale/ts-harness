"""Run a deliver stage as a queued coding job instead of an agent turn.

The runner creates the job and parks the task on ``coding.finished``. When the
worker finishes, the memory API puts the task back to pending; the runner then
turns the job result into the stage output and checks it against the stage
contract exactly as the agent loop would.
"""

from __future__ import annotations

import os
from typing import Any

from ts_harness.implementation.coding_job import (
    binding_from_task_input,
    build_coding_request,
    coding_stage_output,
)
from ts_harness.workflows import stage_contracts

EVENT_TYPE = "coding.finished"
WAIT_ERROR = f"awaiting_external:{EVENT_TYPE}"
ACTIVE = frozenset({"queued", "starting", "running"})
TERMINAL = frozenset({"succeeded", "failed", "lost", "cancelled"})
TRANSPORT_ERROR_PREFIX = "transport_error:"


def enabled() -> bool:
    return os.environ.get("CODING_JOBS_ENABLED", "").strip().lower() in {"1", "true", "yes", "on"}


def stage_spec(task: dict[str, Any], task_input: dict[str, Any], *, program_id: str | None) -> dict[str, Any]:
    """The job spec for a deliver task; raises ``CodingRequestError`` when it cannot run."""
    workflow_id = str(task.get("workflow_id") or "").strip() or None
    bound = binding_from_task_input(task_input)
    args = {
        **task_input,
        "mode": "refresh" if bound.get("refresh") else "implement",
        "workflow_id": workflow_id,
    }
    spec = build_coding_request(
        args,
        delivery_workflow_id=workflow_id,
        program_id=program_id,
        requested_by=str(task_input.get("requested_by") or "") or None,
        bound=bound,
        agent_id=str(task.get("agent_id") or "dev-agent"),
        tenant_id=str(task.get("tenant_id") or "").strip() or None,
    )
    if not spec.get("api_contract"):
        # The worker's token covers only its own repository: the harness reads the backend spec.
        from ts_harness.implementation.backend_contract import backend_contract

        contract = backend_contract(
            str(spec.get("repo_url") or ""),
            str(spec.get("base_branch") or ""),
            program_id=program_id,
            work_order_id=str(spec.get("work_order_id") or ""),
            tenant_id=str(task.get("tenant_id") or "").strip() or "default",
        )
        if contract:
            spec = {**spec, "api_contract": contract}
    # The worker cannot read runtime_kv: the cached base-branch test baselines travel in the spec.
    from ts_harness.implementation.test_health import with_test_baseline

    spec = with_test_baseline(spec)
    return with_versions(with_canary(spec, task_input, tenant_id=str(task.get("tenant_id") or "").strip() or "default"),
                         task_input)


def with_canary(spec: dict[str, Any], task_input: dict[str, Any], *, tenant_id: str = "default") -> dict[str, Any]:
    """The spec as the ticket's improvement canary wants it: a ``candidate`` ticket of a pre-push
    review proposal reviews with the candidate rubric (ts_harness.improvement.canary). Never stops
    the job: on any error the spec is unchanged (the ticket runs as control)."""
    from ts_harness.improvement import versions as run_versions

    variants = (task_input.get(run_versions.VERSIONS_KEY) or {}).get("variants") if isinstance(
        task_input.get(run_versions.VERSIONS_KEY), dict) else None
    if not variants or not any(str(name).startswith("proposal-") for name in variants):
        return spec
    try:
        from ts_harness.improvement.canary import apply_to_spec
        from ts_harness.memory.client import get_memory_client

        return apply_to_spec(spec, task_input, memory=get_memory_client(), tenant_id=tenant_id)
    except Exception:  # noqa: BLE001 - the ticket runs as control
        import logging

        logging.getLogger(__name__).warning("canary not applied to the coding job", exc_info=True)
        return spec


def with_versions(spec: dict[str, Any], task_input: dict[str, Any]) -> dict[str, Any]:
    """The spec with ``versions``: the task's ``_versions`` plus the job's models and review variant.

    See ts_harness.improvement.versions. Tagging never stops the job.
    """
    from ts_harness.improvement import versions as run_versions

    stamped = run_versions.safe_versions(
        lambda: run_versions.with_coding_spec(task_input.get(run_versions.VERSIONS_KEY), spec)
    )
    return {**spec, "versions": stamped} if stamped else spec


def record_test_health(job: dict[str, Any], task: dict[str, Any]) -> dict[str, Any]:
    """Record a finished job's base-branch baseline, flaky tests and check durations (never raises)."""
    from ts_harness.implementation.test_health import record_run_safely

    run = job.get("result") if isinstance(job.get("result"), dict) else None
    if run is None:
        return {"status": "skipped"}
    return record_run_safely(run, tenant_id=str(task.get("tenant_id") or "").strip() or "default")


def _synthetic_tool_audit(run: dict[str, Any]) -> list[dict[str, Any]]:
    """Present the job result the way the agent loop records a run_coding_backend call."""
    return [{"tool": "run_coding_backend", "decision": "allow", "result_preview": run, "coding_result": run}]


def dispatch_result(
    job: dict[str, Any],
    contract: dict[str, Any] | None,
    task_input: dict[str, Any],
) -> dict[str, Any]:
    """Map a finished job to the runner's dispatch result (succeeded or blocked)."""
    job_id = str(job.get("id") or "")
    status = str(job.get("status") or "")
    run = job.get("result") if isinstance(job.get("result"), dict) else None
    if status == "lost":
        reason = (run or {}).get("error") or f"coding job lost: {job.get('error') or 'no result'}"
        return {"status": "blocked", "error": f"{TRANSPORT_ERROR_PREFIX} {reason}", "output": {}, "coding_job_id": job_id}
    if status == "cancelled":
        return {
            "status": "blocked",
            "error": f"coding job cancelled: {job.get('error') or 'cancelled'}",
            "output": {},
            "coding_job_id": job_id,
        }
    run = run or {"ok": False, "error": job.get("error") or "coding job returned no result"}
    from ts_harness.implementation.disputed_findings import accepted_dispute

    disputes = accepted_dispute(run, task_input)
    if disputes:
        # A review or QA revision kept the reviewed code and says why: the PR goes back to that
        # gate unchanged, with the dispute, instead of failing (implementation/disputed_findings.py).
        run = {**run, "ok": True, "error": None, "disputed_findings": disputes}
    output = coding_stage_output(run)
    if run.get("ok") is not True:
        error = f"deliver_work_order cannot succeed when run_coding_backend failed: {output.get('error')}"
        return {"status": "blocked", "error": error, "output": output, "coding_job_id": job_id}
    if not contract:
        return {"status": "succeeded", "output": output, "coding_job_id": job_id}

    tool_audit = _synthetic_tool_audit(run)
    violations = stage_contracts.validate_stage_output(contract, output, task_input, tool_audit)
    if violations:
        error = "; ".join(f"{v.path or '/'}: {v.message}" for v in violations)
        return {"status": "blocked", "error": error, "output": output, "coding_job_id": job_id}
    if "validate_coding_backend_pr_url" in (contract.get("semantic_validators") or []):
        output = {**output, **stage_contracts.trusted_coding_backend_fields(tool_audit)}
    if stage_contracts.resolve_stage_outcome(contract, output) == "blocked":
        return {"status": "blocked", "error": "stage contract outcome: blocked", "output": output, "coding_job_id": job_id}
    return {"status": "succeeded", "output": output, "coding_job_id": job_id}
