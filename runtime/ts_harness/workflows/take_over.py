"""What a person needs to continue a ticket by hand: the "Take over locally" panel.

Read-only. Built from what the harness already recorded: the coding runs' results (repository,
PR head branch, the install and check commands verification ran) and the latest blocking review
findings or QA defects. Nothing here carries a token or an environment value: repository URLs
lose any credentials, and commands lose absolute tool paths and anything that looks like a secret.
"""

from __future__ import annotations

import re
import shlex
from typing import Any

from ts_harness.workflows import phase_activity as pa
from ts_harness.workflows.ticket_story import GATE_STEPS, _finding
from ts_harness.workflows.work_order_waves import awaiting_human_decision

WORK_ORDER_LIMIT = 8000
FINDINGS_LIMIT = 20
_SECRET_ASSIGNMENT = re.compile(r"(?i)\b([A-Z0-9_]*(?:TOKEN|SECRET|PASSWORD|PASSWD|API_KEY|APIKEY|KEY|AUTH)[A-Z0-9_]*)=(\S+)")
_SECRET_FLAG = re.compile(r"(?i)(--?(?:token|password|secret|api-key|auth)[= ])(\S+)")
_KNOWN_TOKENS = re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|sk-[A-Za-z0-9-]{20,}|xox[abpr]-[A-Za-z0-9-]{10,})\b")
_URL_USERINFO = re.compile(r"(https?://)[^/@\s]+@")
_SAFE_BRANCH = re.compile(r"^[A-Za-z0-9._/@+-]+$")


def redact(text: str) -> str:
    """``text`` without credentials in URLs, secret-looking assignments or flags, or known token shapes."""
    text = _URL_USERINFO.sub(r"\1", str(text or ""))
    text = _SECRET_ASSIGNMENT.sub(lambda m: f"{m.group(1)}=<redacted>", text)
    text = _SECRET_FLAG.sub(lambda m: f"{m.group(1)}<redacted>", text)
    return _KNOWN_TOKENS.sub("<redacted>", text)


def clean_command(command: str) -> str:
    """A command as a person would type it: tool names instead of absolute paths, secrets removed."""
    text = redact(command).strip()
    try:
        parts = shlex.split(text)
    except ValueError:
        return text
    if not parts:
        return ""
    first = parts[0]
    if "/" in first:
        name = first.rsplit("/", 1)[-1]
        if "/node_modules/.bin/" in first:
            parts = ["npx", name, *parts[1:]]
        else:
            parts[0] = "python" if re.fullmatch(r"python[0-9.]*", name) else name
    if parts[:2] == ["sh", "-c"] and len(parts) == 3:
        return parts[2]
    return shlex.join(parts)


def _github_repo(url: str) -> str:
    match = re.match(r"^(?:https?://|git@)github\.com[/:]([^/\s]+)/([^/\s]+?)(?:\.git)?/?$", str(url or "").strip())
    return f"{match.group(1)}/{match.group(2)}" if match else ""


def _input(task: dict[str, Any]) -> dict[str, Any]:
    return task.get("input") if isinstance(task.get("input"), dict) else {}


def _output(task: dict[str, Any]) -> dict[str, Any]:
    return task.get("output") if isinstance(task.get("output"), dict) else {}


def _result(job: dict[str, Any]) -> dict[str, Any]:
    return job.get("result") if isinstance(job.get("result"), dict) else {}


def _verification_commands(verification: dict[str, Any]) -> tuple[list[str], list[dict[str, Any]]]:
    install = [clean_command(c) for c in verification.get("install_commands") or [] if isinstance(c, str) and c.strip()]
    checks: list[dict[str, Any]] = []
    seen: set[str] = set()
    for check in verification.get("checks") or []:
        if not isinstance(check, dict) or not check.get("command"):
            continue
        command = clean_command(str(check["command"]))
        if not command or command in seen:
            continue
        seen.add(command)
        exit_code = check.get("exit_code")
        checks.append({
            "label": str(check.get("check") or "check"),
            "command": command,
            "passed": exit_code == 0 if isinstance(exit_code, int) else None,
        })
    return list(dict.fromkeys(install)), checks


def _gate_findings(task: dict[str, Any]) -> list[dict[str, Any]]:
    step = str(task.get("step_name") or "")
    output = _output(task)
    if step == "finalize_code_review":
        from ts_harness.workflows.code_review import is_blocking

        findings = [f for f in (_finding(item) for item in output.get("findings") or []) if f]
        return [f for f in findings if is_blocking(f)]
    result = output.get("result") if isinstance(output.get("result"), dict) else output
    raw = [d for pr in result.get("prs") or [] if isinstance(pr, dict) for d in pr.get("defects") or []]
    raw = raw or list(result.get("defects") or [])
    return [f for f in (_finding(item) for item in raw) if f]


def latest_findings(tasks: list[dict[str, Any]], jobs: list[dict[str, Any]]) -> tuple[str, list[dict[str, Any]]]:
    """The newest blocking review findings or QA defects, else the last run's open pre-push findings."""
    gates = [t for t in tasks if str(t.get("step_name") or "") in GATE_STEPS and str(t.get("status") or "") == "blocked"]
    gates.sort(key=lambda t: str(t.get("updated_at") or t.get("completed_at") or ""), reverse=True)
    for task in gates:
        findings = _gate_findings(task)
        if findings:
            return GATE_STEPS[str(task.get("step_name"))], findings[:FINDINGS_LIMIT]
    for job in jobs:
        review = _result(job).get("pre_push_review")
        open_blocking = (review or {}).get("open_blocking") if isinstance(review, dict) else None
        findings = [f for f in (_finding(item) for item in open_blocking or []) if f]
        if findings:
            return "Pre-push review", findings[:FINDINGS_LIMIT]
    return "", []


def next_step_text(step: str, decisions: list[str], branch: str) -> str:
    """What to do in the console after pushing a fix by hand, from what the decisions really do."""
    where = f"`{branch}`" if branch else "the PR branch"
    if step == "await_pr_checks":
        return (
            f"Push your fix to {where}; it starts a new CI run. Then choose Retry: the step waits for CI on "
            "the PR again, and once it passes, code review and QA run on the new head."
        )
    if step in GATE_STEPS and "revise" in decisions:
        return (
            f"Push your fix to {where}. Retry and Accept as is work from the commit that was already "
            f"{'reviewed' if step == 'finalize_code_review' else 'tested'}, so they do not look at your push. "
            "Choose Revise again and say in the guidance that you pushed the fix (for example: \"I pushed the fix; "
            "check it and leave it unless something is still broken\"). The coding run starts from the branch "
            "with your commit, then CI, code review and QA run again on the new head."
        )
    if "revise" in decisions:
        return (
            f"Push your fix to {where}, then choose Revise again with guidance saying what you changed. The coding "
            "run starts from the branch with your commit, then CI, code review and QA run on the new head."
        )
    return f"Push your fix to {where}, then choose Retry: it runs `{step or 'the step'}` again."


def take_over(memory: Any, workflow: dict[str, Any], *, task_id: str = "") -> dict[str, Any]:
    """Repository, branch, PR, commands, findings and the work order for continuing by hand."""
    tasks = [t for t in workflow.get("tasks") or [] if isinstance(t, dict)]
    workflow_id = str(workflow.get("id") or (workflow.get("workflow") or {}).get("id") or "")
    try:
        jobs = list(memory.list_coding_jobs(workflow_id=workflow_id, limit=100) or []) if workflow_id else []
    except Exception:  # noqa: BLE001 - the panel still shows what the steps recorded
        jobs = []
    jobs.sort(key=lambda j: str(j.get("created_at") or ""), reverse=True)
    task = next((t for t in tasks if str(t.get("id") or "") == task_id), None) if task_id else None
    if task is None:
        task = next((t for t in tasks if awaiting_human_decision(t)), None)
    coding_tasks = [t for t in tasks if t.get("agent_id") == pa.CODING_AGENT]
    coding_tasks.sort(key=lambda t: str(t.get("updated_at") or t.get("created_at") or ""), reverse=True)

    def first(*values: Any) -> str:
        return next((str(v).strip() for v in values if str(v or "").strip()), "")

    results = [_result(j) for j in jobs]
    outputs = [_output(t) for t in coding_tasks]
    inputs = [_input(t) for t in coding_tasks]
    branch = first(*(r.get("branch") for r in results), *(o.get("branch") for o in outputs))
    pr_url = first(*(r.get("pr_url") for r in results), *(o.get("pr_url") for o in outputs),
                   *(_output(t).get("pr_url") for t in tasks if t.get("status") == "succeeded"))
    repo_url = redact(first(*(j.get("repo_url") for j in jobs), *(i.get("repo_url") for i in inputs)))
    base_branch = first(*(j.get("base_branch") for j in jobs), *(i.get("base_branch") for i in inputs))
    head_sha = first(*(r.get("head_sha") for r in results))
    verification = next(
        (v for v in [*(r.get("verification") for r in results), *(o.get("verification") for o in outputs)]
         if isinstance(v, dict) and (v.get("checks") or v.get("install_commands"))),
        {},
    )
    install, checks = _verification_commands(verification)
    commands: list[dict[str, str]] = []
    if repo_url:
        commands.append({"label": "Clone (if you don't have it yet)", "command": f"git clone {shlex.quote(repo_url)}"})
    safe_branch = branch if _SAFE_BRANCH.match(branch or "") else ""
    if safe_branch:
        commands.append({"label": "Check out the PR branch", "command": f"git fetch origin {safe_branch} && git checkout {safe_branch}"})
    commands.extend({"label": "Install", "command": command} for command in install)
    commands.extend({"label": f"Check: {check['label']}", "command": check["command"]} for check in checks)
    if safe_branch:
        commands.append({"label": "Push your fix", "command": f"git push origin {safe_branch}"})
    source, findings = latest_findings(tasks, jobs)
    work_order_id = first(*(i.get("work_order_id") for i in inputs), *(j.get("work_order_id") for j in jobs),
                          *(_input(t).get("work_order_id") for t in tasks))
    body = first(*(i.get("work_order_body") for i in inputs), *(_input(t).get("work_order_body") for t in tasks))
    step = str((task or {}).get("step_name") or "")
    decisions: list[str] = []
    if task is not None:
        try:
            from ts_harness.workflows.engine import get_workflow_engine
            from ts_harness.workflows.human_decisions import stuck_summary

            decisions = list(stuck_summary(get_workflow_engine(), workflow_id, str(task.get("id"))).get("decisions") or [])
        except Exception:  # noqa: BLE001 - the text falls back to the generic advice
            decisions = []
    return {
        "workflow_id": workflow_id,
        "task_id": str((task or {}).get("id") or ""),
        "step_name": step,
        "repo_url": repo_url,
        "repo": _github_repo(repo_url),
        "base_branch": base_branch,
        "branch": branch,
        "head_sha": head_sha,
        "pr_url": redact(pr_url),
        "commands": commands,
        "install_commands_known": bool(install),
        "checks": checks,
        "findings_source": source,
        "findings": findings,
        "work_order": {
            "id": work_order_id,
            "text": redact(body[:WORK_ORDER_LIMIT]),
            "truncated": len(body) > WORK_ORDER_LIMIT,
        },
        "next_step": next_step_text(step, decisions, branch),
    }
