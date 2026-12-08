"""Read a Jira ticket and get it ready to code (the first step of ``implement_jira_ticket``).

``prepare_ticket_delivery`` is a system step (no agent) and the workflow's first step. The
person confirmed when they started the program; this step posts what it resolved and the
coding job starts:

- **The ticket**: summary and description from Jira become the work order body.
- **Repository and branch**: the description's ``Repo: org/repo@branch`` line, else the
  project linked to the ticket's Jira project (its repository and branch), else the runtime's
  ``implement_jira_ticket`` repository; a branch named in the request
  ("implement THD-33 on branch release/2") overrides the branch.
- **Design references**: those of the program the ticket was filed from (``Program:`` line),
  else of the program running it, plus the ticket's image attachments, named on its Design
  line. The coding job and QA see the references the body names.
- **Comments**: the team's comments on the ticket (answers, decisions), oldest first, go in a
  ``## Ticket comments`` section; the harness's own comments are left out by their wording
  (jira/ticket_comments.py).
- **Files**: attachments that are not images (spreadsheets, PDFs, JSON, text, documents) are
  stored and listed in a ``## Ticket attachments`` section; the coding job downloads them into
  ``<workspace>/.ts-harness/attachments/``, outside the repository (jira/ticket_files.py).
- **Onboarding**: a repository whose CI runs an e2e or integration suite but has no
  ``.ts-harness.yml`` gets the onboarding instructions added, so the ticket's PR sets it up.

A ticket that can't be read, or names no repository when none is configured, blocks the step
with what to fix. Every other lookup is best effort and listed in ``warnings``.
"""

from __future__ import annotations

import logging
import re
from typing import Any, Callable

from ts_harness.intake.design import max_design_refs, number_refs, store_design_image

logger = logging.getLogger(__name__)

MAX_ATTACHMENT_BYTES = 8_000_000
ONBOARDING_ID = "WO-0000"
_NAMED_BRANCH = re.compile(r"\bbranch\s+([A-Za-z0-9][A-Za-z0-9._/-]*)", re.IGNORECASE)


def _program_design_refs(memory: Any, task_id: str) -> list[dict[str, Any]]:
    """Design references of the ticket's program, or of the program it points at."""
    program_id = str((memory.task_program(task_id) or {}).get("program_id") or "")
    seen: set[str] = set()
    while program_id and program_id not in seen and len(seen) < 5:
        seen.add(program_id)
        status = memory.get_program_status(program_id) or {}
        refs = (status.get("artifacts") or {}).get("design_refs")
        if isinstance(refs, list) and refs:
            return [ref for ref in refs if isinstance(ref, dict) and ref.get("id")]
        payload = memory.get_program(program_id) or {}
        program = payload.get("program") if isinstance(payload.get("program"), dict) else payload
        program_id = str(program.get("parent_program_id") or "")
    return []


def _attachment_refs(jira: Any, key: str, store: Any, tenant_id: str) -> list[dict[str, Any]]:
    refs = []
    for item in jira.image_attachments(key):
        if item["size"] > MAX_ATTACHMENT_BYTES:
            continue
        data = jira.attachment_content(item["id"])
        if not data:
            continue
        refs.append(
            {
                "title": item["filename"] or f"{key} attachment",
                "source": "jira",
                "url": "",
                "mime": item["mime"],
                "object_key": store_design_image(store, tenant_id=tenant_id, data=data, mime=item["mime"]),
                "summary": f"Image attached to {key}",
            }
        )
    return refs


def _with_ticket_comments(body: str, jira: Any, key: str, warnings: list[str]) -> str:
    """``body`` with the team's comments on the ticket (the harness's own left out)."""
    if not callable(getattr(jira, "comments", None)):
        return body
    from ts_harness.jira.ticket_comments import with_comments_section

    try:
        rows = jira.comments(key)
        body, _kept, dropped = with_comments_section(body, list(rows or []))
    except Exception as exc:  # noqa: BLE001
        warnings.append(f"ticket comments unavailable: {exc}")
        return body
    if dropped:
        warnings.append(f"{dropped} older comment(s) on {key} left out of the work order for length")
    return body


def _with_design_line(body: str, ids: list[str]) -> str:
    """Add ``ids`` to the body's Design row or line (only the first is read), or add a line."""
    from ts_harness.intake.design import _DESIGN_LINE, _DESIGN_ROW

    if not ids:
        return body
    match = _DESIGN_ROW.search(body) or _DESIGN_LINE.search(body)
    if match is None:
        return body.rstrip() + "\n\n## Design\n\n- Design: " + ", ".join(ids) + "\n"
    named = match.group(1).rstrip()
    extra = [i for i in ids if not re.search(rf"\b{i}\b", named)]
    if not extra:
        return body
    return body[: match.start(1)] + named + ", " + ", ".join(extra) + body[match.start(1) + len(named) :]


def _with_work_order_design(body: str, artifacts: dict[str, Any], work_order_id: str | None, refs: list[dict[str, Any]]) -> str:
    """A ticket filed without its work order's design frames gets them from the work order.

    The coding job and QA receive the frames the body's ``Design:`` line names; a filing agent
    that dropped the section would leave the ticket with no design at all.
    """
    from ts_harness.intake.design import FRAMES_HEADING, _DESIGN_LINE, _DESIGN_ROW, link_design_refs, refs_named_by_work_order

    if not refs or not work_order_id or _DESIGN_ROW.search(body) or _DESIGN_LINE.search(body):
        return body
    from ts_harness.implementation.work_order_context import extract_work_order_section

    section = extract_work_order_section(str(artifacts.get("work_orders_markdown") or ""), work_order_id)
    if not section or not refs_named_by_work_order(refs, section):
        return body
    linked = link_design_refs(section, refs)
    frames = linked[linked.find(FRAMES_HEADING) :].strip()
    return body.rstrip() + "\n\n" + frames + "\n"


def _with_work_order_complexity(body: str, artifacts: dict[str, Any], work_order_id: str | None) -> str:
    """A ticket filed without its work order's ``Complexity: High`` line gets it back.

    The coding job starts a complex work order on the stronger model; a filing agent that
    dropped the line would send it to the default model.
    """
    from ts_harness.implementation.coding_job import is_complex_work_order
    from ts_harness.implementation.work_order_context import extract_work_order_section

    if not work_order_id or is_complex_work_order(body):
        return body
    section = extract_work_order_section(str(artifacts.get("work_orders_markdown") or ""), work_order_id)
    if not is_complex_work_order(section):
        return body
    return "Complexity: High\n\n" + body


def _workflow_input(memory: Any, task: dict[str, Any]) -> dict[str, Any]:
    from ts_harness.workflows.hooks._helpers import load_workflow_payload

    workflow, _tasks = load_workflow_payload(memory, str(task.get("workflow_id") or ""))
    found = workflow.get("input") if isinstance(workflow.get("input"), dict) else {}
    return {**found, "_external_ref": workflow.get("external_ref")}


def _repo_url(repo_id: str) -> str:
    repo_id = repo_id.strip()
    if "://" in repo_id:
        return repo_id.rstrip("/")
    return f"https://github.com/{repo_id.strip('/')}"


def _configured_repo() -> tuple[str, str]:
    try:
        from ts_harness.implementation.config import repo_for_workflow

        repo = repo_for_workflow("implement_jira_ticket")
        return str(repo.url or ""), str(repo.base_branch or "")
    except Exception:  # noqa: BLE001
        return "", ""


def resolve_target(pointer: Any, requested_branch: str = "", configured: tuple[str, str] = ("", "")) -> tuple[str, str, str]:
    """``(repo_url, base_branch, where it came from)`` for a ticket.

    The repository is the ticket's ``Repo:`` line, else the runtime's ``implement_jira_ticket``
    repository. The branch is the ``Repo:`` line's ``@branch``, else the configured branch for
    that repository, else the program's default, else ``dev``. A branch named in the request
    overrides it (``prepare_ticket_delivery``).
    """
    configured_url, configured_branch = configured
    if pointer.repo_id:
        url = _repo_url(pointer.repo_id)
        same = configured_url and configured_url.rstrip("/").lower() == url.lower()
        branch = pointer.base_branch or (configured_branch if same else "") or requested_branch or "dev"
        return url, branch, "the ticket's Repo line"
    if configured_url:
        return configured_url, configured_branch or requested_branch or "dev", "the runtime config"
    return "", "", ""


def project_target(memory: Any, *, tenant_id: str, jira_project: str, ticket_text: str) -> tuple[str, str, str]:
    """``(repo_url, base_branch, source)`` from the project linked to the ticket's Jira project.

    A project (System → Projects) names its Jira project key and its repositories. One
    repository is used as is; with several, the one the ticket names (``acme/web``). The branch
    is the repository's, else the project's default base branch, else ``dev``. No linked project
    gives ``("", "", "")``; several repositories and none named raises ``ValueError``.
    """
    jira_project = str(jira_project or "").strip().upper()
    if not jira_project or not hasattr(memory, "list_projects"):
        return "", "", ""
    listed = memory.list_projects(tenant_id=tenant_id or "default") or {}
    rows = listed.get("projects") if isinstance(listed, dict) else None
    project = next(
        (p for p in rows or [] if isinstance(p, dict) and str(p.get("jira_project_key") or "").strip().upper() == jira_project),
        None,
    )
    if project is None:
        return "", "", ""
    found = memory.list_project_repositories(str(project["id"])) or {}
    repositories = [r for r in (found.get("repositories") if isinstance(found, dict) else None) or [] if isinstance(r, dict) and r.get("full_name")]
    name = str(project.get("name") or project.get("key") or jira_project)
    if not repositories:
        raise ValueError(f"project {name} (Jira {jira_project}) has no repositories: add one in System → Projects")
    if len(repositories) > 1:
        text = ticket_text.lower()
        named = [r for r in repositories if str(r["full_name"]).lower() in text]
        if len(named) != 1:
            choices = ", ".join(str(r["full_name"]) for r in repositories)
            raise ValueError(
                f"project {name} has several repositories ({choices}) and the ticket names none of them: "
                "add a line `Repo: org/repo` to the ticket"
            )
        repositories = named
    repo = repositories[0]
    host = str(repo.get("github_host") or "github.com").strip() or "github.com"
    url = str(repo.get("repo_url") or f"https://{host}/{repo['full_name']}").rstrip("/")
    branch = str(repo.get("default_branch") or project.get("default_base_branch") or "dev")
    return url, branch, f"project {name}"


def _project_repository(memory: Any, *, tenant_id: str, jira_project: str, repo_url: str) -> tuple[str, dict[str, Any]]:
    """``(project name, repository row)`` for ``repo_url`` in the project linked to the Jira project."""
    if not hasattr(memory, "list_projects"):
        return "", {}
    listed = memory.list_projects(tenant_id=tenant_id or "default") or {}
    rows = listed.get("projects") if isinstance(listed, dict) else None
    project = next(
        (p for p in rows or [] if isinstance(p, dict) and str(p.get("jira_project_key") or "").strip().upper() == jira_project.upper()),
        None,
    )
    if project is None:
        return "", {}
    found = memory.list_project_repositories(str(project["id"])) or {}
    wanted = repo_url.rstrip("/").removesuffix(".git").lower()
    for repo in (found.get("repositories") if isinstance(found, dict) else None) or []:
        if isinstance(repo, dict) and wanted.endswith("/" + str(repo.get("full_name") or "").lower()):
            return str(project.get("name") or ""), {**repo, "bdd_mode": project.get("bdd_mode") or "auto"}
    return str(project.get("name") or ""), {}


def _with_test_policy(
    body: str,
    memory: Any,
    *,
    tenant_id: str,
    jira_project: str,
    repo_url: str,
    owner_repositories: list[dict[str, Any]],
    warnings: list[str],
    inspect_repo: Callable[..., Any] | None,
) -> str:
    """``body`` with a ``## Tests`` section (``BDD: required|off``) when it has none.

    A ticket filed from a program carries its work order's section; one filed without it (or
    written by hand) gets the decision its program made for the repository, else the project's
    setting applied to the repository as it is now (workflows/bdd_policy.py).
    """
    from ts_harness.workflows import bdd_policy

    if bdd_policy.marker(body) is not None:
        return body
    wanted = repo_url.rstrip("/").removesuffix(".git").lower()
    entry = next((r for r in owner_repositories if wanted.endswith("/" + str(r.get("full_name") or "").lower())), None)
    if entry is None or bdd_policy.repository_policy(entry) is None:
        try:
            _name, repository = _project_repository(memory, tenant_id=tenant_id, jira_project=jira_project, repo_url=repo_url)
        except Exception as exc:  # noqa: BLE001
            warnings.append(f"test policy lookup failed: {exc}")
            return body
        if not repository:
            return body
        try:
            if inspect_repo is not None:
                found = inspect_repo([repository])
            else:
                from ts_harness.integrations.github_client import github_for
                from ts_harness.workflows.repo_bootstrap import annotate_repositories

                found = annotate_repositories(github_for(repo_url), [repository])
        except Exception as exc:  # noqa: BLE001
            warnings.append(f"test policy check failed: {exc}")
            return body
        entry = found[0] if found else None
    if entry is None or bdd_policy.repository_policy(entry) is None:
        return body
    use = bool(entry["bdd"])
    return body.rstrip() + "\n\n" + bdd_policy.tests_section(use, needs_runner=use and not entry.get("has_gherkin_runner"))


def _ensure_repository_ready(
    memory: Any, *, tenant_id: str, jira_project: str, repo_url: str, base_branch: str, ready: Callable[..., Any] | None
) -> list[str]:
    """Notes for the summary; raises ``ValueError`` (the step blocks) while a bootstrap PR is open."""
    from ts_harness.workflows.repo_bootstrap import BootstrapError, ensure_ready

    try:
        project_name, repository = _project_repository(memory, tenant_id=tenant_id, jira_project=jira_project, repo_url=repo_url)
    except Exception as exc:  # noqa: BLE001
        return [f"repository template check skipped: {exc}"]
    if not repository.get("role"):
        return []
    try:
        if ready is None:
            from ts_harness.integrations.github_client import github_for

            result = ensure_ready(github_for(repo_url), repo_url, base_branch, role=repository.get("role"), title=project_name or None)
        else:
            result = ready(repo_url, base_branch, role=repository.get("role"), title=project_name or None)
    except BootstrapError as exc:
        raise ValueError(str(exc)) from exc
    except Exception as exc:  # noqa: BLE001 - a failed check never blocks a repository that has code
        return [f"repository template check failed: {exc}"]
    if not result.ready:
        from ts_harness.workflows.system_steps import StepBlocked

        raise StepBlocked(
            f"{result.message()}\nMerge it; this ticket continues on its own a few minutes later.",
            output={"bootstrap_prs": [url for url in [getattr(result, "pr_url", "")] if url]},
        )
    return list(result.notes)


def _program_name(memory: Any, program_id: str) -> str:
    try:
        program = (memory.get_program(program_id) or {}).get("program") or {}
    except Exception:  # noqa: BLE001 - the folder falls back to the id
        return ""
    return str(program.get("display_name") or program.get("summary") or "")[:80]


def _program_artifacts(memory: Any, program_id: str) -> dict[str, Any]:
    status = memory.get_program_status(program_id) or {}
    return status.get("artifacts") if isinstance(status.get("artifacts"), dict) else {}


def _rows(result: Any, key: str) -> list[dict[str, Any]]:
    rows = result.get(key) if isinstance(result, dict) else None
    return [row for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []


def _other_run_building(memory: Any, key: str, tenant_id: str, workflow_id: str) -> str:
    """The workflow id of another running delivery of ``key``, or ""."""
    try:
        rows = _rows(memory.running_ticket_work(tenant_id=tenant_id), "tickets")
    except Exception:  # noqa: BLE001 - without the check the ticket starts as before
        return ""
    for row in rows:
        other = str(row.get("workflow_id") or "")
        if str(row.get("key") or "") == key and other and other != workflow_id:
            return other
    return ""


MAX_SIBLINGS = 20


def _queue_siblings(memory: Any, task: dict[str, Any], tenant_id: str) -> list[str]:
    """Ticket keys running alongside this one: its pool's queue, and other running tickets of its program."""
    from ts_harness.workflows.hooks._helpers import load_workflow_payload

    keys: list[str] = []
    workflow, _tasks = load_workflow_payload(memory, str(task.get("workflow_id") or ""))
    parent_id = str(workflow.get("parent_workflow_id") or "")
    if parent_id:
        parent, parent_tasks = load_workflow_payload(memory, parent_id)
        found = (parent.get("input") or {}).get("jira_issue_keys") if isinstance(parent.get("input"), dict) else None
        keys.extend(str(k) for k in found or [] if k)
        for item in parent_tasks:
            output = item.get("output") if isinstance(item.get("output"), dict) else {}
            if item.get("step_name") == "fill_pool" and isinstance(output.get("queue"), list):
                keys.extend(str(k) for k in output["queue"] if k)
            item_input = item.get("input") if isinstance(item.get("input"), dict) else {}
            keys.extend(str(k) for k in item_input.get("jira_issue_keys") or [] if k)
    program_id = str(workflow.get("program_id") or "")
    try:
        rows = _rows(memory.running_ticket_work(tenant_id=tenant_id), "tickets")
    except Exception:  # noqa: BLE001 - the queue alone still finds siblings
        rows = []
    for row in rows:
        same_program = program_id and str(row.get("program_id") or "") == program_id
        same_parent = parent_id and str(row.get("parent_workflow_id") or "") == parent_id
        if (same_program or same_parent) and row.get("key"):
            keys.append(str(row["key"]))
    return list(dict.fromkeys(keys))


def _issue_text(issue: dict[str, Any]) -> tuple[str, str]:
    from ts_harness.integrations.adf import adf_to_text

    fields = issue.get("fields") if isinstance(issue.get("fields"), dict) else {}
    raw = fields.get("description")
    description = (adf_to_text(raw) if isinstance(raw, dict) else str(raw or "")).strip()
    return str(fields.get("summary") or "").strip(), description


def frame_siblings(
    memory: Any, jira: Any, task: dict[str, Any], *, key: str, tenant_id: str, artifacts: dict[str, Any],
    work_order_id: str | None,
) -> list[dict[str, Any]]:
    """``{ref, title, body}`` of the tickets and work orders that run alongside ``key``.

    The tickets of its queue (the pool's list) and the other running tickets of its program,
    read from Jira, plus the other work orders of the plan it was filed from that no queued
    ticket stands for.
    """
    from ts_harness.jira.pointer_block import parse_pointer_block

    siblings: list[dict[str, Any]] = []
    covered: set[str] = set()
    for other in [k for k in _queue_siblings(memory, task, tenant_id) if k != key][:MAX_SIBLINGS]:
        try:
            title, description = _issue_text(jira.get_issue(other) or {})
        except Exception:  # noqa: BLE001 - one unreadable sibling does not stop the rest
            continue
        pointer = parse_pointer_block(description)
        if pointer.work_order_id:
            covered.add(str(pointer.work_order_id).upper())
        siblings.append({"ref": other, "title": title, "body": f"# {other} {title}\n\n{description}"})
    markdown = str(artifacts.get("work_orders_markdown") or "")
    if markdown:
        from ts_harness.implementation.frame_scope import _sections

        for wo_id, section in _sections(markdown).items():
            if wo_id == str(work_order_id or "").upper() or wo_id in covered:
                continue
            siblings.append({"ref": wo_id, "title": "", "body": section})
    return siblings


def _with_shared_frames(
    body: str, siblings: list[dict[str, Any]], *, key: str, title: str, warnings: list[str]
) -> tuple[str, list[dict[str, Any]]]:
    """``body`` with ``## Shared frames`` and ``## Frame scope`` when a sibling names the same frames."""
    from ts_harness.implementation.frame_scope import ticket_overlaps, ticket_scope_sections

    if "## Shared frames" in body:
        return body, []
    text, shared = ticket_scope_sections(key, body, siblings, own_title=title)
    if not text:
        return body, []
    warnings.extend(ticket_overlaps(key, body + "\n" + text, shared))
    return body.rstrip() + "\n\n" + text, shared


def prepare_ticket_delivery(
    task: dict[str, Any],
    config: dict[str, Any],
    *,
    memory: Any,
    jira_factory: Callable[[], Any] | None = None,
    store_factory: Callable[[], Any] | None = None,
    inspect: Callable[..., Any] | None = None,
    configured: tuple[str, str] | None = None,
    ready: Callable[..., Any] | None = None,
    inspect_repo: Callable[..., Any] | None = None,
    readiness_check: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    """Read the ticket from Jira and resolve everything the coding job needs.

    Raises ``ValueError`` (the step blocks with the message) when the ticket can't be read
    or names no repository and none is configured.
    """
    from ts_harness.integrations.adf import adf_to_text
    from ts_harness.jira.pointer_block import parse_pointer_block

    workflow_input = _workflow_input(memory, task)
    task_input = task.get("input") if isinstance(task.get("input"), dict) else {}
    key = str(task_input.get("jira_issue_key") or config.get("jira_issue_key") or workflow_input.get("jira_issue_key") or workflow_input.get("_external_ref") or "").strip()
    if not key:
        raise ValueError("no Jira issue key on this workflow")
    tenant_id = str(task.get("tenant_id") or "default")
    warnings: list[str] = []
    other = _other_run_building(memory, key, tenant_id, str(task.get("workflow_id") or ""))
    if other:
        raise ValueError(
            f"{key} is already being built by another run (workflow {other}); not starting a second one. "
            "Stop that run first if you want to start over."
        )

    from ts_harness.integrations.jira_client import JiraClient

    try:
        jira = (jira_factory or JiraClient.from_env)()
        issue = jira.get_issue(key)
    except Exception as exc:  # noqa: BLE001
        raise ValueError(f"could not read {key} from Jira: {exc}") from exc
    fields = issue.get("fields") if isinstance(issue.get("fields"), dict) else {}
    from ts_harness.jira.prepare_ticket_queue import is_epic

    if is_epic(issue):
        # An epic is a container: coding it would build every ticket in one PR, ignoring the
        # split, the order and anything held. Its tickets are implemented one by one instead.
        raise ValueError(
            f"{key} is an epic, not a ticket. Ask to implement its tickets instead: "
            f"`implement the tickets in epic {key}` queues them, blockers first."
        )
    summary = str(fields.get("summary") or "").strip()
    raw = fields.get("description")
    description = (adf_to_text(raw) if isinstance(raw, dict) else str(raw or "")).strip()
    if not description:
        warnings.append(f"{key} has no description; the coding job works from its summary alone")
    pointer = parse_pointer_block(description)
    requested = str(task_input.get("base_branch") or workflow_input.get("base_branch") or "")
    if pointer.repo_id:
        repo_url, base_branch, repo_source = resolve_target(pointer, requested, configured if configured is not None else _configured_repo())
    else:
        # No Repo line: the project linked to the ticket's Jira project, else the runtime default.
        try:
            repo_url, base_branch, repo_source = project_target(
                memory, tenant_id=tenant_id, jira_project=key.split("-", 1)[0], ticket_text=f"{summary}\n{description}"
            )
        except ValueError:
            raise
        except Exception as exc:  # noqa: BLE001
            warnings.append(f"project lookup failed: {exc}")
            repo_url, base_branch, repo_source = "", "", ""
        if not repo_url:
            repo_url, base_branch, repo_source = resolve_target(pointer, requested, configured if configured is not None else _configured_repo())
    # A branch named in the request ("implement THD-33 on branch release/2") wins: there is no
    # kickoff gate to name it at, the request is the confirmation.
    named = _NAMED_BRANCH.search(str(task_input.get("summary") or workflow_input.get("summary") or ""))
    if named and repo_url:
        base_branch, repo_source = named.group(1), f"{repo_source}; branch from your request"
    if not repo_url:
        raise ValueError(
            f"{key} names no repository: add a line `Repo: org/repo@branch` to its description, or link "
            f"Jira project {key.split('-', 1)[0]} to a project with its repository in System → Projects, then run it again"
        )
    # An empty repository starts from a harness template: a bootstrap PR that merges first.
    warnings.extend(_ensure_repository_ready(memory, tenant_id=tenant_id, jira_project=key.split("-", 1)[0], repo_url=repo_url, base_branch=base_branch, ready=ready))
    body = f"# {key} {summary}\n\n{description}\n" if description else f"# {key} {summary}\n"

    # The program the ticket was filed from (Program: line), else the program running it.
    owner = str(pointer.program_id or "")
    owner_repositories: list[dict[str, Any]] = []
    planning: dict[str, Any] = {}
    refs: list[dict[str, Any]] = []
    try:
        if owner:
            artifacts = _program_artifacts(memory, owner)
            refs = [r for r in artifacts.get("design_refs") or [] if isinstance(r, dict) and r.get("id")]
            planning = {k: artifacts[k] for k in ("refinery_artifacts", "foundry_artifacts", "planner_artifacts") if artifacts.get(k)}
            if planning:
                # The coding job writes these into the planning program's own folder
                # (docs/planning/<name>-<id>), named after the program the ticket was planned in.
                planning["planner_artifacts"] = {
                    **dict(planning.get("planner_artifacts") or {}),
                    "source_program_id": owner,
                    "source_program_name": _program_name(memory, owner),
                }
            body = _with_work_order_design(body, artifacts, pointer.work_order_id, refs)
            body = _with_work_order_complexity(body, artifacts, pointer.work_order_id)
            owner_repositories = [r for r in artifacts.get("project_repositories") or [] if isinstance(r, dict)]
        if not refs:
            refs = _program_design_refs(memory, str(task.get("id") or ""))
    except Exception as exc:  # noqa: BLE001
        warnings.append(f"program design references unavailable: {exc}")
    attached: list[dict[str, Any]] = []
    try:
        from ts_harness.intake.gather import _design_store

        store = (store_factory or _design_store)()
        if store is not None:
            attached = _attachment_refs(jira, key, store, tenant_id)
    except Exception as exc:  # noqa: BLE001
        warnings.append(f"ticket image attachments unavailable: {exc}")
    if attached:
        # Program references are already D1..Dn in order, so they keep their ids (the ticket
        # names them); attachments follow and are named in the body.
        program_keys = {str(ref.get("object_key")) for ref in refs}
        refs = number_refs([*refs, *attached])[: max_design_refs()]
        body = _with_design_line(body, [str(r["id"]) for r in refs if str(r.get("object_key")) not in program_keys])

    # Other tickets in the queue or program that build parts of the same frames: this ticket's
    # design check judges only its own part (implementation/frame_scope.py).
    shared_frames: list[dict[str, Any]] = []
    from ts_harness.implementation.frame_checklist import design_ids

    try:
        siblings = [] if not design_ids(body) else frame_siblings(
            memory, jira, task, key=key, tenant_id=tenant_id,
            artifacts=_program_artifacts(memory, owner) if owner else {}, work_order_id=pointer.work_order_id,
        )
        body, shared_frames = _with_shared_frames(body, siblings, key=key, title=summary, warnings=warnings)
    except Exception as exc:  # noqa: BLE001
        warnings.append(f"shared frame check failed: {exc}")

    # How the ticket is tested: its program's decision for the repository, else the project setting.
    body = _with_test_policy(body, memory, tenant_id=tenant_id, jira_project=key.split("-", 1)[0], repo_url=repo_url, owner_repositories=owner_repositories, warnings=warnings, inspect_repo=inspect_repo)

    onboarding: dict[str, Any] = {"checked": False}
    try:
        from ts_harness.workflows.repo_onboarding_gate import Target, inspect_repository

        found = (inspect or inspect_repository)(Target(repo_url, base_branch), ONBOARDING_ID)
        onboarding = {"checked": True, "needed": bool(found.needed), "reason": found.reason}
        if found.needed and found.body:
            body = (
                body.rstrip()
                + "\n\n## Repository setup (also in this PR)\n\n"
                + "This repository's CI runs a suite the harness cannot run yet. Before the ticket's "
                "change, do the following, so this PR also sets the repository up:\n\n"
                + found.body.strip()
                + "\n"
            )
    except Exception as exc:  # noqa: BLE001
        warnings.append(f"onboarding check failed: {exc}")
        onboarding = {"checked": False, "reason": str(exc)}

    # A ticket a person wrote (no pointer to a planning program): gather its context and check it is
    # ready before anything is built; a ticket that isn't waits for answers (StepBlocked).
    from ts_harness.jira.ticket_readiness import check_ready, hand_written

    if hand_written(pointer):
        readiness = (readiness_check or check_ready)(
            memory=memory, task=task, task_input=task_input, jira=jira, key=key, issue=issue, summary=summary,
            description=description, repo_url=repo_url, base_branch=base_branch,
        )
        if readiness:
            # The work order goes first; repository setup and test policy notes the step added stay.
            head = f"# {key} {summary}\n\n{description}\n" if description else f"# {key} {summary}\n"
            added = body[len(head):] if body.startswith(head) else ""
            body = readiness["body"].rstrip() + "\n" + (f"\n{added.strip()}\n" if added.strip() else "")
            warnings.append(readiness["note"])

    # What the team wrote on the ticket and the files attached to it (not images: those are design
    # references above). Both are appended after the readiness work order, so it keeps them.
    body = _with_ticket_comments(body, jira, key, warnings)
    ticket_files: list[dict[str, Any]] = []
    try:
        if callable(getattr(jira, "attachments", None)):
            from ts_harness.intake.gather import _design_store
            from ts_harness.jira.ticket_files import collect_ticket_files, public_file, with_attachments_section

            file_store = (store_factory or _design_store)()
            if file_store is None:
                warnings.append("ticket file attachments unavailable: no object store configured")
            else:
                found, skipped = collect_ticket_files(jira, key, file_store, tenant_id)
                warnings.extend(skipped)
                ticket_files = [public_file(item) for item in found]
                body = with_attachments_section(body, found)
    except Exception as exc:  # noqa: BLE001
        warnings.append(f"ticket file attachments unavailable: {exc}")

    # Jira shows the ticket is being worked on (program_defaults.jira_tracking).
    from ts_harness.jira.tracking import move_ticket

    moved = move_ticket(key, "start", jira=jira)
    if moved:
        warnings.append(moved)

    repo_name = repo_url.split("github.com/")[-1]
    lines = [f"{key}: {summary}", f"PR against `{base_branch}` on `{repo_name}` (from {repo_source})."]
    # Only the frames the ticket names reach the coding job and QA, so list only those.
    from ts_harness.intake.design import refs_named_by_work_order

    named_refs = refs_named_by_work_order(refs, body) if refs else []
    if named_refs:
        lines.append("Design: " + ", ".join(f"{r['id']} ({r.get('title') or r.get('source')})" for r in named_refs))
    elif refs:
        lines.append("Design: none (the ticket names no design frames)")
    for item in shared_frames:
        lines.append(
            f"{item['frame']} is shared with " + ", ".join(o["ref"] for o in item["siblings"])
            + ": this ticket's design check covers only its own part."
        )
    if onboarding.get("needed"):
        lines.append("The repository has no .ts-harness.yml yet; this PR also adds it.")
    if ticket_files:
        lines.append("Files for the coding run: " + ", ".join(str(f["name"]) for f in ticket_files))
    lines += [f"Note: {w}" for w in warnings]
    lines.append("Starting the coding job now.")

    return {
        "summary": "\n".join(lines),
        "work_order_id": key,
        "work_order_body": body,
        "jira_issue_key": key,
        # The ticket's own title, for the Live page (live_view.ticket_title).
        "ticket_title": summary[:200],
        "repo_url": repo_url,
        "base_branch": base_branch,
        "owner_program_id": owner or None,
        "design_refs": refs,
        "ticket_attachments": ticket_files,
        "shared_frames": shared_frames,
        "onboarding": onboarding,
        "warnings": warnings,
        **planning,
    }
