"""Do the ticket's failing tests also fail on the base branch? ("known failures")

A ticket's run once found a BDD scenario from an earlier ticket failing on weekends (its fixture
used "yesterday" without capping it at Friday). The agent fixed the fixture, code review called
the fix out of scope, reverting it broke the suite again, and the run looped seven times. Nothing
told anyone the test already failed on the base branch.

The check is lazy: it costs nothing while the ticket's checks pass. When host verification fails
on a unit, BDD or integration check, and before a fix pass is spent on it, the coding worker runs
ONLY the failing tests again on the base commit (:func:`check_against_base`), in a checkout beside
the repository (``base_checkout``) that reuses the installed dependencies. Each test that also
fails on the base is run once more, unchanged: failing twice makes it a **known failure**
(identifier, check, output excerpt, base SHA, date), passing the second time makes it **flaky**.
A test that passes on the base is the ticket's failure, as before. Narrowing uses each runner's
own selection: Playwright, Vitest and Jest by file, pytest by node id, Cucumber.js and behave by
feature file; anything else is re-run whole only when the check took under ``RERUN_FULL_SECONDS``,
otherwise it is skipped.

Known failures then reach:

- host verification: a check that fails only on known-failing tests is ``known_failure``, not a
  verification failure; one new failing test makes it the ticket's failure again;
- the agent's fix prompt (and the first prompt, when a cached result exists): don't fix them unless
  the work order asks; a minimal fix when they block the ticket's own checks, reported as a
  base-branch fix;
- code review and QA (``verify_summary``, the review precheck's ``prs[]``): fixing a known
  failure is not out of scope and a known failure is not this ticket's defect.

Results are kept per repository, base SHA and date, one entry with a result per test
(``tests: {id: {result: fail|pass|flaky}}``), cached by the runtime (``test_health``) and handed to
later jobs, so another ticket or a revision on the same base reuses them without running anything.
A new date checks again, which is how a time-dependent failure is caught. The check never blocks
a run: any error is logged and the run carries on. ``TS_HARNESS_TEST_BASELINE=off`` turns it off;
``TS_HARNESS_TEST_BASELINE_TIMEOUT`` (seconds, default 1200) caps each run on the base.
"""

from __future__ import annotations

import os
import subprocess
from datetime import datetime
from pathlib import Path
from typing import Any

from ts_harness.implementation import test_report

DEFAULT_TIMEOUT = 1200
# A check this fast (seconds) is re-run whole on the base when its failing tests cannot be selected.
RERUN_FULL_SECONDS = 180
MAX_KNOWN = 40
BASE_FIX_PREFIX = "base-branch fix:"
TEST_CHECKS = ("unit", "bdd", "integration", "integration (advisory)")


def enabled(env: dict[str, str] | None = None) -> bool:
    raw = str((env if env is not None else os.environ).get("TS_HARNESS_TEST_BASELINE") or "on").strip().lower()
    return raw not in {"0", "off", "false", "no", "none"}


def timeout_seconds(env: dict[str, str] | None = None) -> int:
    raw = str((env if env is not None else os.environ).get("TS_HARNESS_TEST_BASELINE_TIMEOUT") or "").strip()
    return int(raw) if raw.isdigit() and int(raw) > 0 else DEFAULT_TIMEOUT


def today(now: datetime | None = None) -> str:
    """The worker's local date: what a date-dependent test sees."""
    return (now or datetime.now()).date().isoformat()


def new_entry(base_sha: str, date: str, now: datetime | None = None) -> dict[str, Any]:
    moment = now or datetime.now()
    return {"base_sha": base_sha, "date": date, "weekday": moment.strftime("%a"), "tests": {},
            "known_failures": [], "flaky": []}


def pick(cached: Any, base_sha: str, date: str) -> dict[str, Any] | None:
    """The cached entry for this base commit and date (results of another date are not reused)."""
    entries = (cached or {}).get("entries") if isinstance(cached, dict) else None
    for entry in entries or []:
        if isinstance(entry, dict) and entry.get("base_sha") == base_sha and entry.get("date") == date:
            return entry
    return None


def known_failures(entry: dict[str, Any] | None) -> list[dict[str, Any]]:
    return [k for k in ((entry or {}).get("known_failures") or []) if isinstance(k, dict) and k.get("id")]


def summarize_entry(entry: dict[str, Any]) -> dict[str, Any]:
    """``known_failures`` and ``flaky`` rebuilt from the per-test results."""
    known, flaky = [], []
    for ident, item in sorted((entry.get("tests") or {}).items()):
        if not isinstance(item, dict):
            continue
        row = {"id": ident, "check": item.get("check"), "excerpt": item.get("excerpt", ""),
               "base_sha": entry.get("base_sha"), "date": entry.get("date")}
        if item.get("result") == "fail" and len(known) < MAX_KNOWN:
            known.append(row)
        elif item.get("result") == "flaky":
            flaky.append({**row, "reason": "failed on the base, then passed on an unchanged re-run"})
    return {**entry, "known_failures": known, "flaky": flaky}


def rerun_command(repo_dir: Path, command: list[str], failed: list[str], first_seconds: float) -> list[str] | None:
    """The command that runs only ``failed`` again, or the whole (fast) command, or None."""
    from ts_harness.implementation.test_parallelism import append_tool_args

    files = sorted({test_report.test_file(ident) for ident in failed if test_report.test_file(ident)})
    for tool in ("playwright", "vitest", "jest", "cucumber-js"):
        narrowed = append_tool_args(repo_dir, command, tool, files) if files else None
        if narrowed is not None:
            return narrowed
    if len(command) >= 3 and command[1] == "-m" and command[2] == "pytest":
        ids = [ident for ident in failed if ".py" in ident]
        if ids:
            return [*command, *ids]
    if len(command) >= 3 and command[1] == "-m" and command[2] == "behave":
        features = [f for f in files if f.endswith(".feature")]
        if features:
            return [*command, *features]
    if first_seconds and first_seconds <= RERUN_FULL_SECONDS:
        return list(command)
    return None


def on_base(command: list[str], repo_dir: Path, base_dir: Path) -> list[str]:
    """``command`` with the repository's path replaced by the base checkout's."""
    root, base = str(Path(repo_dir)), str(Path(base_dir))
    return [arg.replace(root, base) for arg in command]


def _output(result: subprocess.CompletedProcess) -> str:
    return "\n".join(part for part in (result.stdout, result.stderr) if part)


def failing_checks(checks: list[dict[str, Any]], decided: set[str]) -> list[tuple[str, str, list[str], float]]:
    """(check, command, failing tests not decided yet, seconds) of each failed test check."""
    out = []
    for check in checks or []:
        if check.get("check") not in TEST_CHECKS or check.get("kept") or check.get("result") == "known_failure":
            continue
        if check.get("exit_code") in (0, None) or not check.get("command"):
            continue
        ids = [str(t) for t in check.get("failed_tests") or [] if str(t) not in decided]
        if ids:
            out.append((str(check["check"]), str(check["command"]), ids, float(check.get("seconds") or 0.0)))
    return out


def check_against_base(
    repo_dir: Path,
    base_dir: Path,
    failing: list[tuple[str, str, list[str], float]],
    entry: dict[str, Any],
    *,
    runner=subprocess.run,
    env: dict[str, str] | None = None,
) -> tuple[dict[str, Any], list[str]]:
    """Run each failing test again in ``base_dir``; (entry with their results, notes)."""
    import shlex

    from ts_harness.implementation.verification import _run_command

    run_env = dict(env if env is not None else os.environ)
    run_env["TS_HARNESS_VERIFY_COMMAND_TIMEOUT"] = str(timeout_seconds(run_env))
    tests = dict(entry.get("tests") or {})
    notes: list[str] = []
    for label, command_text, ids, seconds in failing:
        command = on_base(shlex.split(command_text), repo_dir, base_dir)
        narrowed = rerun_command(Path(base_dir), command, ids, seconds)
        if narrowed is None:
            notes.append(f"{label}: the failing tests could not be selected and the suite is slow; not checked on the base")
            continue
        first = _run_command(runner, narrowed, Path(base_dir), env=run_env)
        if first.returncode == 124:
            notes.append(f"{label}: the run on the base timed out")
            continue
        if first.returncode == 0:
            for ident in ids:
                tests[ident] = {"result": "pass", "check": label}
            continue
        output = _output(first)
        failed = set(test_report.failed_tests(output))
        if not failed:
            notes.append(f"{label}: the run on the base failed, but its failing tests could not be read")
            continue
        also = [ident for ident in ids if ident in failed]
        for ident in ids:
            if ident not in failed:
                tests[ident] = {"result": "pass", "check": label}
        if not also:
            continue
        still, passed = _again(Path(base_dir), command, also, seconds, runner=runner, env=run_env)
        for ident in also:
            result = "flaky" if ident in passed else "fail" if ident in still else "unknown"
            if result != "unknown":
                tests[ident] = {"result": result, "check": label, "excerpt": test_report.excerpt(output, ident)}
    return summarize_entry({**entry, "tests": tests}), notes


def _again(base_dir: Path, command: list[str], ids: list[str], seconds: float, *, runner, env) -> tuple[set[str], set[str]]:
    """(still failing, passed this time) for one unchanged re-run on the base."""
    from ts_harness.implementation.verification import _run_command

    again = rerun_command(base_dir, command, ids, seconds)
    if again is None:
        return set(ids), set()
    result = _run_command(runner, again, base_dir, env=env)
    if result.returncode == 0:
        return set(), set(ids)
    second = set(test_report.failed_tests(_output(result)))
    if result.returncode == 124 or not second:
        return set(ids), set()
    still = {ident for ident in ids if ident in second}
    return still, set(ids) - still


def prompt_section(entry: dict[str, Any] | None, base_branch: str = "") -> str:
    """What the agent is told about the base branch's own failures (empty when there are none)."""
    known = known_failures(entry)
    flaky = [f for f in ((entry or {}).get("flaky") or []) if isinstance(f, dict) and f.get("id")]
    if not (known or flaky):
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
    if flaky:
        lines.append("These tests are flaky on the base branch (they failed, then passed unchanged); a failure in one is "
                     "probably not yours. Do not change them to make them pass:")
        lines += [f"- [{f.get('check')}] {f['id']}" for f in flaky[:10]]
    return "\n".join(lines) + "\n"
