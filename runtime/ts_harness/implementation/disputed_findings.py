"""A revision that keeps the reviewed code on purpose: the coding agent disputes a finding.

A blocking review (or QA) finding can be wrong: restoring a file the reviewer called out of
scope makes an existing test fail, or the finding asks for something the work order rules out.
Before, the agent reverted, saw the test fail, put its fix back, and the run failed with
``revision produced no changes``; running it again ended the same way every time.

Now a revision whose agent believes a finding is wrong writes, instead of making that change,
``.ts-harness/disputed-findings.json`` (excluded from commits) as
``[{"finding": "...", "reason": "... evidence: test name, failing output ..."}]``. When it
writes none, the end of its own summary is used, but only when it plainly says it kept the code
on purpose and why. A revision that ends with no net change and such a dispute:

* goes back to the gate that raised the finding (code review or QA) on the same head, with the
  dispute as ``input.disputed_findings``, so the gate re-judges it with the agent's evidence
  (``coding_job_stage.dispatch_result`` completes the coding step instead of failing it);
* when the gate upholds a finding again, no further revision starts: the step waits for a
  decision (``disputed_upheld``) and the stuck-step arbiter rules on the disagreement.

A no-change revision with no explanation still fails as before. Every helper here works on
plain task dicts and never raises on malformed input.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

DISPUTE_FILE = ".ts-harness/disputed-findings.json"
# Error prefix of a revision that ended with no net change and a dispute.
REVISION_DISPUTED = "revision_disputed"
# Why a gate step waits for a decision after it upheld a disputed finding.
UPHELD = "disputed_upheld"
# Outcomes of a coding run that a rerun with the same input repeats exactly.
NO_CHANGE_ERRORS = (
    "revision produced no changes",
    "no changes to commit after OpenCode run",
    REVISION_DISPUTED,
)
# The gates a dispute goes back to, by the kind of feedback they give.
DISPUTE_GATES = {"finalize_code_review": "review", "code_review": "review", "qa_gate": "qa"}
MAX_ITEMS = 10
REASON_LIMIT = 1500
SUMMARY_LIMIT = 1500


def dispute_rule(path: str = DISPUTE_FILE) -> str:
    """The revision prompt's instruction for a finding the agent believes is wrong."""
    return (
        "If you believe a blocking finding is wrong, or applying it conflicts with the existing tests or the "
        "work order (for example, restoring a file makes an existing test fail), do not make a change you "
        "believe is wrong. Leave that code as it is and write your reason as JSON to "
        f'{path} (it is not committed): [{{"finding": "<the finding, short>", "reason": "<why, with '
        'evidence: the test name and its failing output, or the work order line>"}]. Fix every other finding '
        "as usual. The reviewer re-judges the disputed findings with your evidence.\n"
    )


def _clean(entry: Any) -> dict[str, str] | None:
    if isinstance(entry, str) and entry.strip():
        return {"finding": "", "reason": entry.strip()[:REASON_LIMIT]}
    if not isinstance(entry, dict):
        return None
    finding = str(entry.get("finding") or entry.get("id") or "").strip()
    reason = str(entry.get("reason") or entry.get("evidence") or "").strip()
    if not reason:
        return None
    return {"finding": finding[:500], "reason": reason[:REASON_LIMIT]}


def read_dispute_file(repo_dir: Any) -> list[dict[str, str]]:
    """The disputes the agent wrote, or [] (no file, empty, or not the expected JSON)."""
    try:
        text = (Path(repo_dir) / DISPUTE_FILE).read_text(encoding="utf-8").strip()
    except (OSError, TypeError, ValueError):
        return []
    if not text:
        return []
    try:
        data = json.loads(text)
    except ValueError:
        return []
    if isinstance(data, dict):
        data = data.get("disputes") or data.get("findings") or [data]
    if not isinstance(data, list):
        return []
    cleaned = [item for item in (_clean(entry) for entry in data[:MAX_ITEMS]) if item]
    return cleaned


def clear_dispute_file(repo_dir: Any) -> None:
    """Remove a report a reused workspace kept from an earlier run."""
    try:
        (Path(repo_dir) / DISPUTE_FILE).unlink(missing_ok=True)
    except (OSError, TypeError, ValueError):
        pass


_KEPT = re.compile(
    r"\b(kept|keep(?:ing)? (?:the|my|this|it)|left (?:it |the \w+ )?(?:as is|unchanged)|did(?: not|n't) (?:apply|revert|restore|change)"
    r"|not (?:applied|reverted|restored)|restored (?:the|my) (?:fix|change)|put (?:the|my) (?:fix|change) back"
    r"|intentionally|deliberately|on purpose|disagree|dispute)",
    re.IGNORECASE,
)
_WHY = re.compile(
    r"\b(because|since|would (?:fail|break)|fails?\b|failing|breaks?\b|conflicts?|contradicts?|regress)",
    re.IGNORECASE,
)
_ABOUT = re.compile(r"\b(finding|review|reviewer|scope|feedback|QA)\b", re.IGNORECASE)


def summary_dispute(text: str) -> str:
    """The part of the agent's closing text that says it kept the code on purpose and why, or "".

    Conservative: a paragraph counts only when it says the code was kept (or a finding not
    applied), gives a reason, and refers to the review. Only the end of the text is read.
    """
    tail = str(text or "")[-8000:]
    paragraphs = [part.strip() for part in re.split(r"\n\s*\n", tail) if part.strip()]
    for part in reversed(paragraphs):
        if _KEPT.search(part) and _WHY.search(part) and _ABOUT.search(part):
            return part[-SUMMARY_LIMIT:]
    return ""


def collect(repo_dir: Any, agent_text: str = "") -> list[dict[str, str]]:
    """The agent's disputes: its file, else its summary when that clearly explains the kept code."""
    found = read_dispute_file(repo_dir)
    if found:
        return found
    excerpt = summary_dispute(agent_text)
    if excerpt:
        return [{"finding": "", "reason": excerpt, "source": "summary"}]
    return []


def dispute_text(disputes: list[dict[str, Any]] | None) -> str:
    """The disputes as lines for a prompt or a message."""
    lines = []
    for item in disputes or []:
        if not isinstance(item, dict):
            continue
        finding = str(item.get("finding") or "").strip()
        reason = str(item.get("reason") or "").strip()
        lines.append(f"- {finding}: {reason}" if finding else f"- {reason}")
    return "\n".join(lines)


def no_change_outcome(error: Any) -> str:
    """The deterministic no-change marker in a coding run's error, or "".

    Such a run ends the same way when it runs again with the same input.
    """
    text = str(error or "")
    for marker in NO_CHANGE_ERRORS:
        if marker in text:
            return marker
    return ""


# --- workflow side ------------------------------------------------------------------------------


def _input(task: dict[str, Any] | None) -> dict[str, Any]:
    raw = (task or {}).get("input")
    return raw if isinstance(raw, dict) else {}


def _output(task: dict[str, Any] | None) -> dict[str, Any]:
    raw = (task or {}).get("output")
    return raw if isinstance(raw, dict) else {}


def gate_kind(step: str) -> str:
    return DISPUTE_GATES.get(str(step or ""), "")


def accepted_dispute(run: dict[str, Any] | None, task_input: dict[str, Any] | None) -> list[dict[str, Any]]:
    """The disputes of a finished coding run that go back to the gate instead of failing it, or [].

    Only a revision a code review or QA gate asked for (``_revision_source``) that ended with
    no net change, a dispute, and its PR qualifies; anything else keeps today's failure.
    """
    run = run if isinstance(run, dict) else {}
    if not str(run.get("error") or "").startswith(REVISION_DISPUTED):
        return []
    if not gate_kind(str((task_input or {}).get("_revision_source") or "")):
        return []
    if not str(run.get("pr_url") or "").startswith("https://"):
        return []
    return [item for item in run.get("disputed_findings") or [] if isinstance(item, dict) and item.get("reason")]


def _created(task: dict[str, Any]) -> str:
    return str(task.get("created_at") or "")


def latest_run(tasks: list[dict[str, Any]], step: str) -> dict[str, Any] | None:
    runs = [t for t in tasks if t.get("step_name") == step and t.get("status") != "cancelled"]
    return max(runs, key=_created) if runs else None


def latest_dispute(tasks: list[dict[str, Any]], gate_step: str, *, before: str = "") -> dict[str, Any] | None:
    """The newest coding run that disputed findings this gate raised, when it is its step's newest run.

    ``{"task_id", "step", "source", "disputed_findings"}`` or None. ``before`` limits it to runs
    created before that time (the gate task being dispatched).
    """
    kind = gate_kind(gate_step)
    if not kind:
        return None
    candidates = [
        t for t in tasks
        if t.get("status") == "succeeded" and _output(t).get("disputed_findings")
        and (not before or _created(t) < before)
    ]
    if not candidates:
        return None
    run = max(candidates, key=_created)
    newest = latest_run(tasks, str(run.get("step_name") or ""))
    if newest is not None and str(newest.get("id")) != str(run.get("id")):
        return None  # a later run of the coding step replaced it
    source = str(_input(run).get("_revision_source") or "")
    if gate_kind(source) != kind:
        return None
    return {
        "task_id": str(run.get("id") or ""),
        "step": str(run.get("step_name") or ""),
        "source": source,
        "disputed_findings": list(_output(run).get("disputed_findings") or []),
    }


def gate_input(task: dict[str, Any], tasks: list[dict[str, Any]]) -> dict[str, Any]:
    """``{"disputed_findings": [...]}`` for a code review or QA step re-judging a dispute, else {}."""
    step = str(task.get("step_name") or "")
    if step not in {"code_review", "qa_gate"}:
        return {}
    dispute = latest_dispute(tasks, step, before=_created(task))
    if not dispute:
        return {}
    return {"disputed_findings": dispute["disputed_findings"], "disputed_by_task": dispute["task_id"]}


def upheld(tasks: list[dict[str, Any]], gate_step: str, implement_step: str) -> dict[str, Any] | None:
    """The dispute a gate that is blocking again has just re-judged, or None.

    The newest run of the coding step disputed this gate's findings and nothing ran since: a
    further revision would be the same disagreement again, so the arbiter or a person decides.
    """
    if not gate_kind(gate_step):
        return None
    newest = latest_run(tasks, implement_step)
    if newest is None or newest.get("status") != "succeeded" or not _output(newest).get("disputed_findings"):
        return None
    dispute = latest_dispute(tasks, gate_step)
    if not dispute or dispute["task_id"] != str(newest.get("id")):
        return None
    return dispute


def evidence_text(tasks: list[dict[str, Any]]) -> str:
    """The newest dispute in the workflow (or a no-change run's own explanation), for the arbiter."""
    disputed = [t for t in tasks if _output(t).get("disputed_findings")]
    if not disputed:
        return ""
    run = max(disputed, key=_created)
    source = str(_input(run).get("_revision_source") or "")
    text = dispute_text(_output(run).get("disputed_findings"))
    return (f"The coding agent kept the reviewed code and disputes findings from {source or 'a gate'}:\n" + text)[:4000]
