"""The base branch's own test results, before a ticket changes anything ("known failures").

A ticket's run once found a BDD scenario from an earlier ticket failing on weekends (its fixture
used "yesterday" without capping it at Friday). The agent fixed the fixture, code review called
the fix out of scope, reverting it broke the suite again, and the run looped seven times. Nothing
told anyone the test already failed on the base branch.

So on the first coding run of a ticket the coding worker runs the repository's own unit and BDD
commands on the unmodified base commit, after dependencies are installed and before the agent
edits anything (:func:`compute`), and commits nothing. Each failing test is run once more,
unchanged: a test that passes the second time is **flaky**, one that fails twice is a **known
failure** (identifier, check, output excerpt, base SHA, date). The result travels with the run:

- the agent's prompt lists the known failures (:func:`prompt_section`): don't fix them unless the
  work order asks; a minimal fix when they block the ticket's own checks, reported as a
  base-branch fix;
- host verification passes a check that fails only on known-failing tests (``known_failure``,
  not a verification failure); one new failing test makes it the ticket's failure again;
- code review and QA see the list (``verify_summary``, the review precheck's ``prs[]``): fixing a
  known failure is not out of scope and a known failure is not this ticket's defect.

The runtime caches the result per repository, base SHA and date (``ts_harness.implementation.
test_health``) and hands it to the next job's spec, so tickets on the same base reuse it; a new
date runs it again, which is how a time-dependent failure is caught. The baseline never blocks a
run: any error is logged and the run carries on without it. ``TS_HARNESS_TEST_BASELINE=off`` turns
it off; ``TS_HARNESS_TEST_BASELINE_TIMEOUT`` (seconds per command, default 1200) bounds its cost.
"""

from __future__ import annotations

import os
import subprocess
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from ts_harness.implementation import test_report

DEFAULT_TIMEOUT = 1200
# A check this fast (seconds) is re-run whole when its failing tests cannot be selected.
RERUN_FULL_SECONDS = 180
MAX_KNOWN = 40
BASE_FIX_PREFIX = "base-branch fix:"


def enabled(env: dict[str, str] | None = None) -> bool:
    raw = str((env if env is not None else os.environ).get("TS_HARNESS_TEST_BASELINE") or "on").strip().lower()
    return raw not in {"0", "off", "false", "no", "none"}


def timeout_seconds(env: dict[str, str] | None = None) -> int:
    raw = str((env if env is not None else os.environ).get("TS_HARNESS_TEST_BASELINE_TIMEOUT") or "").strip()
    return int(raw) if raw.isdigit() and int(raw) > 0 else DEFAULT_TIMEOUT


def today(now: datetime | None = None) -> str:
    """The worker's local date: what a date-dependent test sees."""
    return (now or datetime.now()).date().isoformat()


def pick(cached: Any, base_sha: str, date: str) -> tuple[dict[str, Any] | None, str]:
    """The cached entry to use and how fresh it is.

    ``fresh``: same base commit and date, reuse it. ``same_commit``: same commit, another date.
    ``older_commit``: the newest entry for the branch. ``""``: nothing cached.
    """
    entries = [e for e in ((cached or {}).get("entries") or []) if isinstance(e, dict)] if isinstance(cached, dict) else []
    if not entries:
        return None, ""
    for entry in entries:
        if entry.get("base_sha") == base_sha and entry.get("date") == date and entry.get("complete", True):
            return entry, "fresh"
    same = [e for e in entries if e.get("base_sha") == base_sha]
    if same:
        return max(same, key=lambda e: str(e.get("date") or "")), "same_commit"
    return max(entries, key=lambda e: str(e.get("computed_at") or e.get("date") or "")), "older_commit"


def known_failures(entry: dict[str, Any] | None) -> list[dict[str, Any]]:
    return [k for k in ((entry or {}).get("known_failures") or []) if isinstance(k, dict) and k.get("id")]


def rerun_command(repo_dir: Path, command: list[str], failed: list[str], first_seconds: float) -> list[str] | None:
    """The command that runs only ``failed`` again, or the whole (fast) command, or None."""
    from ts_harness.implementation.test_parallelism import append_tool_args

    files = sorted({test_report.test_file(ident) for ident in failed if test_report.test_file(ident)})
    for tool in ("playwright", "vitest", "jest"):
        narrowed = append_tool_args(repo_dir, command, tool, files) if files else None
        if narrowed is not None:
            return narrowed
    if len(command) >= 3 and command[1] == "-m" and command[2] == "pytest":
        ids = [ident for ident in failed if ".py" in ident]
        if ids:
            return [*command, *ids]
    if first_seconds <= RERUN_FULL_SECONDS:
        return list(command)
    return None


def _output(result: subprocess.CompletedProcess) -> str:
    return "\n".join(part for part in (result.stdout, result.stderr) if part)


def compute(
    repo_dir: Path,
    *,
    base_sha: str,
    date: str,
    test_env: Any = None,
    runner=subprocess.run,
    env: dict[str, str] | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Run the repository's unit and BDD commands on the current (unmodified) tree."""
    from ts_harness.implementation.test_env import missing_tools, repo_runs_bdd
    from ts_harness.implementation.test_parallelism import test_workers, with_test_workers
    from ts_harness.implementation.verification import (
        _run_command,
        detect_bdd_command,
        detect_unit_test_command,
        repo_has_feature_files,
    )

    started = time.monotonic()
    repo_dir = Path(repo_dir)
    python = getattr(test_env, "python", None) or "python3"
    run_env = dict(env if env is not None else (test_env.merged_env() if test_env is not None else os.environ))
    run_env["TS_HARNESS_VERIFY_COMMAND_TIMEOUT"] = str(timeout_seconds(run_env))
    workers = test_workers(run_env)
    commands: list[tuple[str, list[str]]] = []
    unit = detect_unit_test_command(repo_dir, python=python)
    if unit:
        commands.append(("unit", unit))
    if repo_runs_bdd(repo_dir) and repo_has_feature_files(repo_dir):
        bdd = detect_bdd_command(repo_dir, python=python)
        if bdd and bdd != unit:
            commands.append(("bdd", bdd))
    checks: list[dict[str, Any]] = []
    known: list[dict[str, Any]] = []
    flaky: list[dict[str, Any]] = []
    complete = True
    for label, command in commands:
        if test_env is not None and missing_tools(command, run_env):
            checks.append({"check": label, "command": " ".join(command), "skipped": "missing toolchain"})
            continue
        command = with_test_workers(repo_dir, command, label, workers) or command
        result = _run_command(runner, command, repo_dir, env=run_env)
        output = _output(result)
        seconds = round(float(getattr(result, "seconds", 0.0) or 0.0), 1)
        record: dict[str, Any] = {"check": label, "command": " ".join(command), "exit_code": result.returncode, "seconds": seconds}
        if result.returncode == 124:
            record["incomplete"] = "timed out"
            complete = False
            checks.append(record)
            continue
        summary = test_report.summarize(output)
        if summary.get("slowest"):
            record["slowest"] = summary["slowest"]
        for ident in summary.get("flaky_tests") or []:
            flaky.append({"id": ident, "check": label, "reason": "the test runner's own retry passed it",
                          "excerpt": test_report.excerpt(output, ident)})
        if result.returncode != 0:
            failed = list(summary.get("failed_tests") or [])
            record["failed_tests"] = failed
            if not failed:
                record["unidentified"] = True
                record["excerpt"] = test_report.clean(output)[-test_report.EXCERPT_CHARS:].strip()
            else:
                still, passed, note = _rerun(repo_dir, command, failed, seconds, runner=runner, env=run_env)
                if note:
                    record["rerun"] = note
                for ident in failed:
                    item = {"id": ident, "check": label, "excerpt": test_report.excerpt(output, ident)}
                    if ident in passed:
                        flaky.append({**item, "reason": "failed, then passed on an unchanged re-run"})
                    elif ident in still and len(known) < MAX_KNOWN:
                        known.append({**item, "base_sha": base_sha, "date": date})
        checks.append(record)
    moment = now or datetime.now()
    return {
        "base_sha": base_sha,
        "date": date,
        "weekday": moment.strftime("%a"),
        "computed_at": moment.isoformat(timespec="seconds"),
        "seconds": round(time.monotonic() - started, 1),
        "checks": checks,
        "known_failures": known,
        "flaky": flaky,
        "complete": complete,
    }


def _rerun(
    repo_dir: Path, command: list[str], failed: list[str], seconds: float, *, runner, env: dict[str, str]
) -> tuple[set[str], set[str], str]:
    """(still failing, passed this time, note) for one unchanged re-run of the failing tests."""
    from ts_harness.implementation.verification import _run_command

    again = rerun_command(repo_dir, command, failed, seconds)
    if again is None:
        return set(failed), set(), "not re-run: the failing tests could not be selected and the suite is slow"
    result = _run_command(runner, again, repo_dir, env=env)
    if result.returncode == 0:
        return set(), set(failed), "re-run passed"
    if result.returncode == 124:
        return set(failed), set(), "re-run timed out"
    second = set(test_report.failed_tests(_output(result)))
    if not second:
        return set(failed), set(), "re-run failed (tests not identified)"
    still = {ident for ident in failed if ident in second}
    return still, set(failed) - still, ""


def prompt_section(entry: dict[str, Any] | None, base_branch: str = "") -> str:
    """What the agent is told about the base branch's own failures (empty when there are none)."""
    known = known_failures(entry)
    flaky = [f for f in ((entry or {}).get("flaky") or []) if isinstance(f, dict) and f.get("id")]
    unidentified = [c for c in ((entry or {}).get("checks") or []) if isinstance(c, dict) and c.get("unidentified")]
    if not (known or flaky or unidentified):
        return ""
    where = f"{base_branch or 'the base branch'} at {str((entry or {}).get('base_sha') or '')[:10]}, checked {(entry or {}).get('date') or 'recently'}"
    lines: list[str] = []
    if known:
        lines.append(f"These tests already fail on the base branch ({where}), before any change of yours:")
        lines += [f"- [{k.get('check')}] {k['id']}" for k in known[:20]]
        lines.append(
            "Do not fix them unless the work order asks you to. If one blocks this work order's own checks, "
            "make the minimal fix and report it as a base-branch fix: list each file that fix changes in "
            f'.ts-harness/extra-files.json as {{"path": ..., "reason": "{BASE_FIX_PREFIX} <test> <why>"}}. '
            "Host verification does not count these tests against this change unless it makes them worse, and "
            "code review and QA are told they fail on the base branch."
        )
    for check in unidentified:
        lines.append(
            f"The {check.get('check')} check also fails on the base branch ({where}); the failing tests could not "
            "be read from its output. Do not chase failures there that have nothing to do with this work order."
        )
    if flaky:
        lines.append("These tests are flaky on the base branch (they failed, then passed unchanged); a failure in one is "
                     "probably not yours. Do not change them to make them pass:")
        lines += [f"- [{f.get('check')}] {f['id']}" for f in flaky[:10]]
    return "\n".join(lines) + "\n"
