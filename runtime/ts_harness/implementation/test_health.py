"""The runtime's record of each repository's tests: base-branch baselines, known failures, flaky and
date-dependent tests, suite durations, and the weekly digest of them.

Coding workers hold only their job token, so they cannot read or write ``runtime_kv``. The runtime
does it on their behalf, around each job:

- before: :func:`with_test_baseline` puts the cached baselines of the job's repository and base
  branch into its spec (``test_baseline``); the worker reuses the one for its base commit and date
  or runs a new one (``implementation/baseline.py``);
- after: :func:`record_run` (the workflow runner, for a finished job; ``run_coding_request`` for an
  in-process run) caches the baseline the run computed, updates the per-test record, proposes a bug
  for each new known failure, and appends the run's check durations.

State in ``runtime_kv``:

- ``test-baseline`` / ``<repo>@<branch>``: ``{"entries": [baseline, ...]}``, newest ``MAX_ENTRIES``
  (one per base commit and date);
- ``test-health`` / ``<repo>``: ``{"tests": {id: record}, "runs": [run, ...]}``;
- ``test-health`` / ``_repos``: the repositories recorded, for the digest; ``_digest``: when it last ran.

Heuristics, kept simple enough to explain in a bug report:

- **known failure**: failed on the base branch, and failed again on an unchanged re-run;
- **flaky**: failed and then passed with nothing changed, in the same run (the baseline's re-run,
  Playwright's own retry, or a fix pass that changed no file before the re-check passed it);
- **date-dependent**: on the same base commit it failed on some dates and passed on others (the
  baseline runs again when the date changes); "weekends only" when every failing date was a
  Saturday or Sunday and it passed on a weekday.

Bugs: each known failure, date-dependent test, and test flaky in two or more runs gets ONE proposed
bug (deduplicated by repository + test identifier), through the same path as the nightly smoke
run's failures: a ``bug_to_jira_work_orders`` program whose gates wait for a person before
anything reaches Jira. Without Jira credentials (or with ``TS_HARNESS_TEST_BASELINE_BUGS=off``)
the bug is only recorded here. At most ``MAX_BUGS_PER_RUN`` are proposed per run; the rest wait for
the next run.

The weekly digest (:func:`run_digest`, the ``test_suite_digest`` system job) posts to the ops channel
per repository: the median full-pass duration per day and week over week, the slowest scenarios or
test files the runner output named, and the flaky and date-dependent tests. A repository whose full
pass grew by more than ``TS_HARNESS_SUITE_GROWTH_ALERT_PERCENT`` (default 30) week over week also
gets an ops alert. ``TS_HARNESS_TEST_HEALTH=off`` turns all of this off.
"""

from __future__ import annotations

import hashlib
import logging
import os
import re
import statistics
from datetime import datetime, timedelta, timezone
from typing import Any

logger = logging.getLogger(__name__)

BASELINE_NAMESPACE = "test-baseline"
HEALTH_NAMESPACE = "test-health"
INDEX_KEY = "_repos"
DIGEST_KEY = "_digest"
MAX_ENTRIES = 8
MAX_OBSERVATIONS = 30
MAX_RUNS = 250
RUN_DAYS = 21
TEST_DAYS = 60
MAX_BUGS_PER_RUN = 3
FLAKY_BUG_RUNS = 2
DEFAULT_GROWTH_PERCENT = 30.0
MIN_RUNS_FOR_TREND = 2
CADENCE_SECONDS = 7 * 86400 - 3600
ACTOR = "test-baseline"
TEST_CHECKS = ("unit", "bdd", "integration", "integration (advisory)")
WEEKEND = {"Sat", "Sun"}


def enabled(env: dict[str, str] | None = None) -> bool:
    raw = str((env if env is not None else os.environ).get("TS_HARNESS_TEST_HEALTH") or "on").strip().lower()
    return raw not in {"0", "off", "false", "no"}


def bugs_enabled(env: dict[str, str] | None = None) -> bool:
    raw = str((env if env is not None else os.environ).get("TS_HARNESS_TEST_BASELINE_BUGS") or "on").strip().lower()
    return raw not in {"0", "off", "false", "no"}


def growth_threshold(env: dict[str, str] | None = None) -> float:
    raw = str((env if env is not None else os.environ).get("TS_HARNESS_SUITE_GROWTH_ALERT_PERCENT") or "").strip()
    try:
        return max(0.0, float(raw)) if raw else DEFAULT_GROWTH_PERCENT
    except ValueError:
        return DEFAULT_GROWTH_PERCENT


def repo_slug(repo_url: str) -> str:
    from ts_harness.config.bindings import github_repo_slug

    return str(github_repo_slug(repo_url) or repo_url or "").strip().lower()


def _key(text: str) -> str:
    return re.sub(r"[^a-z0-9_.-]+", "--", str(text or "").lower()).strip("-") or "unknown"


def baseline_key(slug: str, branch: str) -> str:
    return f"{_key(slug)}@{_key(branch)}"


def _memory(memory: Any) -> Any:
    if memory is not None:
        return memory
    from ts_harness.memory.client import get_memory_client

    return get_memory_client()


def _iso(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse(value: Any) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


# ---------------------------------------------------------------------------
# Before a job: the cached baselines for its spec
# ---------------------------------------------------------------------------


def cached_baselines(repo_url: str, base_branch: str, *, memory: Any = None) -> dict[str, Any] | None:
    value = _memory(memory).kv_get(BASELINE_NAMESPACE, baseline_key(repo_slug(repo_url), base_branch)).get("value")
    return value if isinstance(value, dict) and value.get("entries") else None


def with_test_baseline(spec: dict[str, Any], *, memory: Any = None) -> dict[str, Any]:
    """``spec`` with the cached baselines of its repository and branch; unchanged on any error."""
    from ts_harness.implementation import baseline as bl

    if not enabled() or not bl.enabled() or spec.get("test_baseline") or not spec.get("repo_url"):
        return spec
    try:
        cached = cached_baselines(str(spec["repo_url"]), str(spec.get("base_branch") or ""), memory=memory)
    except Exception as exc:  # noqa: BLE001 - the worker runs its own baseline instead
        logger.info("test baseline cache unavailable: %s", exc)
        return spec
    return {**spec, "test_baseline": cached} if cached else spec


# ---------------------------------------------------------------------------
# After a job: cache, per-test record, bugs, durations
# ---------------------------------------------------------------------------


def merge_baseline(value: Any, entry: dict[str, Any]) -> dict[str, Any]:
    """The cache with ``entry`` added (replacing the one for the same commit and date), newest kept."""
    clean = {k: v for k, v in entry.items() if k not in {"source", "stale"}}
    entries = [
        e for e in ((value or {}).get("entries") or [])
        if isinstance(e, dict) and (e.get("base_sha"), e.get("date")) != (clean.get("base_sha"), clean.get("date"))
    ]
    entries.append(clean)
    entries.sort(key=lambda e: str(e.get("computed_at") or e.get("date") or ""))
    return {**(value or {}), "entries": entries[-MAX_ENTRIES:]}


def _observe(test: dict[str, Any], sha: str, date: str, weekday: str, failed: bool) -> None:
    observations = [o for o in test.get("observations") or [] if (o.get("sha"), o.get("date")) != (sha, date)]
    observations.append({"sha": sha, "date": date, "weekday": weekday, "failed": failed})
    test["observations"] = observations[-MAX_OBSERVATIONS:]


def _flaky_event(test: dict[str, Any], key: str, reason: str) -> None:
    events = list(test.get("flaky_events") or [])
    if key not in events:
        events.append(key)
    test["flaky_events"] = events[-20:]
    reasons = list(test.get("flaky_reasons") or [])
    if reason and reason not in reasons:
        reasons.append(reason)
    test["flaky_reasons"] = reasons[-3:]


def date_pattern(test: dict[str, Any]) -> str:
    """How a test depends on the date, from its base-branch observations ("" when it does not)."""
    by_sha: dict[str, list[dict[str, Any]]] = {}
    for obs in test.get("observations") or []:
        by_sha.setdefault(str(obs.get("sha")), []).append(obs)
    for observations in by_sha.values():
        failed = [o for o in observations if o.get("failed")]
        passed = [o for o in observations if not o.get("failed")]
        if failed and passed and {o.get("date") for o in failed} != {o.get("date") for o in passed}:
            if all(o.get("weekday") in WEEKEND for o in failed) and any(o.get("weekday") not in WEEKEND for o in passed):
                return "fails on weekends only (same base commit passed on a weekday)"
            dates = ", ".join(sorted({str(o.get("date")) for o in failed})[:5])
            return f"same base commit failed on {dates} and passed on other dates"
    return ""


def classify(test: dict[str, Any]) -> str:
    """``date_dependent``, ``flaky``, ``known_failure`` or ``passing``."""
    if date_pattern(test):
        return "date_dependent"
    if test.get("flaky_events"):
        return "flaky"
    observations = test.get("observations") or []
    if observations and observations[-1].get("failed"):
        return "known_failure"
    return "passing"


def update_tests(state: dict[str, Any], run: dict[str, Any], now: datetime) -> dict[str, Any]:
    """The per-test record after ``run`` (pure)."""
    tests: dict[str, dict[str, Any]] = {k: dict(v) for k, v in (state.get("tests") or {}).items() if isinstance(v, dict)}
    stamp = _iso(now)

    def entry(ident: str, check: str, excerpt: str = "") -> dict[str, Any]:
        test = tests.setdefault(ident, {"check": check, "first_seen": stamp})
        test["last_seen"] = stamp
        if excerpt and not test.get("excerpt"):
            test["excerpt"] = excerpt[:600]
        return test

    baseline = run.get("test_baseline") if isinstance(run.get("test_baseline"), dict) else {}
    if baseline.get("base_sha") and baseline.get("source") == "computed":
        sha, date, weekday = str(baseline["base_sha"]), str(baseline.get("date") or ""), str(baseline.get("weekday") or "")
        failing = set()
        for item in baseline.get("known_failures") or []:
            if isinstance(item, dict) and item.get("id"):
                failing.add(item["id"])
                test = entry(item["id"], str(item.get("check") or ""), str(item.get("excerpt") or ""))
                test["base_sha"] = sha
                _observe(test, sha, date, weekday, True)
        for item in baseline.get("flaky") or []:
            if isinstance(item, dict) and item.get("id"):
                test = entry(item["id"], str(item.get("check") or ""), str(item.get("excerpt") or ""))
                _flaky_event(test, f"baseline:{sha[:12]}:{date}", str(item.get("reason") or ""))
        # A tracked test the base ran cleanly this time passed on this commit and date.
        completed = {
            str(c.get("check")) for c in baseline.get("checks") or []
            if isinstance(c, dict) and "exit_code" in c and not c.get("incomplete") and not c.get("unidentified")
        }
        flaky_now = {item.get("id") for item in baseline.get("flaky") or [] if isinstance(item, dict)}
        for ident, test in tests.items():
            if ident not in failing and ident not in flaky_now and test.get("check") in completed and test.get("observations"):
                _observe(test, sha, date, weekday, False)
    run_key = f"run:{run.get('work_order_id') or ''}:{now.date().isoformat()}"
    verification = run.get("verification") if isinstance(run.get("verification"), dict) else {}
    for check in _checks(verification):
        for ident in check.get("flaky_tests") or []:
            _flaky_event(entry(str(ident), str(check.get("check") or "")), f"{run_key}:retry", "the test runner's own retry passed it")
    for item in [*(run.get("flaky_tests") or []), *(verification.get("flaky") or [])]:
        if isinstance(item, dict) and item.get("id"):
            _flaky_event(entry(item["id"], str(item.get("check") or "")), f"{run_key}:rerun", str(item.get("reason") or ""))
    cutoff = now - timedelta(days=TEST_DAYS)
    for ident, test in list(tests.items()):
        test["status"] = classify(test)
        seen = _parse(test.get("last_seen"))
        if seen is not None and seen < cutoff and not test.get("bug"):
            del tests[ident]
    return {**state, "tests": tests}


def _checks(verification: dict[str, Any]) -> list[dict[str, Any]]:
    return [c for c in verification.get("checks") or [] if isinstance(c, dict)]


def run_record(run: dict[str, Any], now: datetime) -> dict[str, Any] | None:
    """The durations of ``run``'s test checks (and of its baseline's), or None when it has none."""
    checks: list[dict[str, Any]] = []
    verification = run.get("verification") if isinstance(run.get("verification"), dict) else {}
    for check in _checks(verification):
        if check.get("check") not in TEST_CHECKS or not isinstance(check.get("seconds"), (int, float)):
            continue
        checks.append({
            "check": str(check["check"]).replace(" (advisory)", ""),
            "seconds": float(check["seconds"]),
            "full": bool(check.get("full", True)),
            "passed": check.get("exit_code") == 0 or check.get("result") == "known_failure",
            "slowest": list(check.get("slowest") or [])[:5],
        })
    baseline = run.get("test_baseline") if isinstance(run.get("test_baseline"), dict) else {}
    if baseline.get("source") == "computed":
        for check in baseline.get("checks") or []:
            if isinstance(check, dict) and isinstance(check.get("seconds"), (int, float)) and not check.get("incomplete"):
                checks.append({
                    "check": str(check.get("check")),
                    "seconds": float(check["seconds"]),
                    "full": True,
                    # The base's whole suite ran to the end (its failures are the known ones).
                    "passed": check.get("exit_code") == 0 or bool(check.get("failed_tests")),
                    "slowest": list(check.get("slowest") or [])[:5],
                    "baseline": True,
                })
    if not checks:
        return None
    return {"at": _iso(now), "work_order_id": str(run.get("work_order_id") or ""), "checks": checks}


def append_run(state: dict[str, Any], record: dict[str, Any] | None, now: datetime) -> dict[str, Any]:
    runs = [r for r in state.get("runs") or [] if isinstance(r, dict)]
    if record is not None and not any(r.get("at") == record["at"] and r.get("work_order_id") == record["work_order_id"] for r in runs):
        runs.append(record)
    cutoff = now - timedelta(days=RUN_DAYS)
    runs = [r for r in runs if (_parse(r.get("at")) or now) >= cutoff]
    return {**state, "runs": runs[-MAX_RUNS:]}


def bug_candidates(state: dict[str, Any]) -> list[str]:
    """Tests that should have a bug and have none yet."""
    out = []
    for ident, test in (state.get("tests") or {}).items():
        if test.get("bug"):
            continue
        status = test.get("status")
        if status in {"known_failure", "date_dependent"} or (status == "flaky" and len(test.get("flaky_events") or []) >= FLAKY_BUG_RUNS):
            out.append(ident)
    return sorted(out)


def jira_configured() -> bool:
    try:
        from ts_harness.integrations.atlassian_auth import AtlassianAuth

        AtlassianAuth.from_env()
        return True
    except Exception:  # noqa: BLE001
        return False


def bug_summary(slug: str, ident: str, test: dict[str, Any]) -> str:
    status = test.get("status")
    lines = [f"A test in {slug} fails on its base branch, before any ticket changes it.", "",
             f"Test: {ident}", f"Check: {test.get('check') or 'unknown'}"]
    if test.get("base_sha"):
        lines.append(f"Base commit: {test['base_sha']}")
    if status == "date_dependent":
        lines.append(f"Date-dependent: {date_pattern(test)}. It likely computes a date (\"yesterday\", \"this week\") "
                     "without pinning the clock or capping it to a working day.")
    elif status == "flaky":
        lines.append("Flaky: it failed and then passed with nothing changed ("
                     + "; ".join(test.get("flaky_reasons") or ["re-run passed"]) + f"), in {len(test.get('flaky_events') or [])} runs.")
    else:
        lines.append("Known failure: it failed on the unmodified base branch and again on an unchanged re-run.")
    failed_dates = sorted({str(o.get("date")) for o in test.get("observations") or [] if o.get("failed")})
    if failed_dates:
        lines.append("Failed on: " + ", ".join(failed_dates[-7:]))
    if test.get("excerpt"):
        lines += ["", "Output excerpt:", str(test["excerpt"])[:1500]]
    lines += ["", "Found by the harness's base-branch test baseline: ticket runs no longer count this test against "
              "their change, so it stays broken until fixed here. Proposed automatically: approve the repository, "
              "the diagnosis and the bug before anything is filed in Jira."]
    return "\n".join(lines)


def _propose(slug: str, ident: str, test: dict[str, Any], *, service: Any, tenant_id: str, now: datetime) -> dict[str, Any]:
    if not bugs_enabled():
        return {"status": "recorded", "reason": "TS_HARNESS_TEST_BASELINE_BUGS is off", "at": _iso(now)}
    if not jira_configured():
        return {"status": "recorded", "reason": "Jira is not configured", "at": _iso(now)}
    from ts_harness.workflows.nightly_smoke import ENTRY_NODE, PROGRAM_TYPE

    if service is None:
        from ts_harness.workflows.delivery_program import get_delivery_program_service

        service = get_delivery_program_service()
    from ts_harness.workflows.delivery_program import resolve_program_tenant

    digest = hashlib.sha256(f"{slug}|{ident}".encode()).hexdigest()[:12]
    result = service.create_program(
        entry_node=ENTRY_NODE,
        program_type=PROGRAM_TYPE,
        summary=bug_summary(slug, ident, test),
        tenant_id=resolve_program_tenant(tenant_id),
        binding_key=f"web:web:test-baseline-{_key(slug)}-{digest}",
        requester_actor_id=ACTOR,
        artifacts={"repo_url": f"https://github.com/{slug}"},
        actor=ACTOR,
    )
    return {"status": "proposed", "program_id": str(getattr(result, "program_id", "") or ""), "at": _iso(now)}


def record_run(
    run: dict[str, Any],
    *,
    memory: Any = None,
    service: Any = None,
    tenant_id: str = "default",
    now: datetime | None = None,
) -> dict[str, Any]:
    """Record one coding run's baseline, flaky tests and durations; propose bugs for new known failures."""
    from ts_harness.storage.kv import kv_update

    slug = repo_slug(str(run.get("repo_url") or ""))
    if not slug:
        return {"status": "skipped", "reason": "no repository"}
    memory = _memory(memory)
    now = now or datetime.now(timezone.utc)
    baseline = run.get("test_baseline") if isinstance(run.get("test_baseline"), dict) else {}
    out: dict[str, Any] = {"status": "ok", "repo": slug}
    if baseline.get("source") == "computed" and baseline.get("base_sha"):
        kv_update(BASELINE_NAMESPACE, baseline_key(slug, str(run.get("base_branch") or "")),
                  lambda value: merge_baseline(value, baseline), default={}, client=memory)
        out["baseline_cached"] = True
    record = run_record(run, now)
    claimed: list[str] = []

    def change(value: Any) -> Any:
        state = append_run(update_tests(dict(value or {}), run, now), record, now)
        claimed.clear()
        for ident in bug_candidates(state)[:MAX_BUGS_PER_RUN]:
            state["tests"][ident] = {**state["tests"][ident], "bug": {"status": "filing", "at": _iso(now)}}
            claimed.append(ident)
        return state

    state = kv_update(HEALTH_NAMESPACE, _key(slug), change, default={}, client=memory)
    kv_update(HEALTH_NAMESPACE, INDEX_KEY,
              lambda value: {"repos": sorted({*((value or {}).get("repos") or []), slug})}, default={}, client=memory)
    bugs: dict[str, dict[str, Any]] = {}
    for ident in claimed:
        try:
            bugs[ident] = _propose(slug, ident, state["tests"][ident], service=service, tenant_id=tenant_id, now=now)
        except Exception as exc:  # noqa: BLE001 - released below, proposed on a later run
            logger.warning("test baseline bug for %s %s not proposed: %s", slug, ident, exc)
            bugs[ident] = {}
    if claimed:
        def settle(value: Any) -> Any:
            current = dict(value or {})
            tests = dict(current.get("tests") or {})
            for ident, bug in bugs.items():
                if ident in tests:
                    tests[ident] = {**tests[ident], "bug": bug or None}
            return {**current, "tests": tests}

        kv_update(HEALTH_NAMESPACE, _key(slug), settle, default={}, client=memory)
    out["bugs"] = {ident: bug.get("status", "retry") for ident, bug in bugs.items()}
    out["runs_recorded"] = 1 if record else 0
    return out


def record_run_safely(run: dict[str, Any], **kwargs: Any) -> dict[str, Any]:
    """:func:`record_run` that never raises (a coding run's outcome never depends on it)."""
    if not enabled() or not isinstance(run, dict):
        return {"status": "skipped"}
    verification = run.get("verification") if isinstance(run.get("verification"), dict) else {}
    if not (run.get("test_baseline") or run.get("flaky_tests") or _checks(verification)):
        return {"status": "skipped", "reason": "nothing to record"}
    try:
        return record_run(run, **kwargs)
    except Exception as exc:  # noqa: BLE001
        logger.warning("test health not recorded: %s", exc)
        return {"status": "error", "error": str(exc)[:300]}


# ---------------------------------------------------------------------------
# Weekly digest
# ---------------------------------------------------------------------------


def _full_passes(runs: list[dict[str, Any]], start: datetime, end: datetime) -> dict[str, list[tuple[datetime, float]]]:
    out: dict[str, list[tuple[datetime, float]]] = {}
    for run in runs:
        at = _parse(run.get("at"))
        if at is None or not (start <= at < end):
            continue
        for check in run.get("checks") or []:
            if check.get("full") and check.get("passed") and isinstance(check.get("seconds"), (int, float)):
                out.setdefault(str(check.get("check")), []).append((at, float(check["seconds"])))
    return out


def suite_trend(runs: list[dict[str, Any]], now: datetime) -> dict[str, dict[str, Any]]:
    """Per check: this week's and last week's median full-pass seconds, growth, per-day medians, slowest."""
    this_week = _full_passes(runs, now - timedelta(days=7), now + timedelta(seconds=1))
    last_week = _full_passes(runs, now - timedelta(days=14), now - timedelta(days=7))
    out: dict[str, dict[str, Any]] = {}
    for check, points in sorted(this_week.items()):
        days: dict[str, list[float]] = {}
        for at, seconds in points:
            days.setdefault(at.date().isoformat(), []).append(seconds)
        current = statistics.median(s for _, s in points)
        previous_points = last_week.get(check) or []
        previous = statistics.median(s for _, s in previous_points) if previous_points else None
        growth = None
        if previous and len(points) >= MIN_RUNS_FOR_TREND and len(previous_points) >= MIN_RUNS_FOR_TREND:
            growth = round((current - previous) / previous * 100, 1)
        out[check] = {
            "median_seconds": round(current, 1),
            "previous_median_seconds": round(previous, 1) if previous else None,
            "growth_percent": growth,
            "runs": len(points),
            "per_day": {day: round(statistics.median(values), 1) for day, values in sorted(days.items())},
            "slowest": _slowest(runs, check, now - timedelta(days=7)),
        }
    return out


def _slowest(runs: list[dict[str, Any]], check: str, since: datetime, limit: int = 5) -> list[dict[str, Any]]:
    worst: dict[str, float] = {}
    for run in runs:
        at = _parse(run.get("at"))
        if at is None or at < since:
            continue
        for item in run.get("checks") or []:
            if item.get("check") != check:
                continue
            for slow in item.get("slowest") or []:
                if isinstance(slow, dict) and slow.get("test") and isinstance(slow.get("seconds"), (int, float)):
                    worst[slow["test"]] = max(worst.get(slow["test"], 0.0), float(slow["seconds"]))
    return [{"test": t, "seconds": round(s, 1)} for t, s in sorted(worst.items(), key=lambda kv: -kv[1])[:limit]]


def _duration(seconds: float | None) -> str:
    if seconds is None:
        return "n/a"
    minutes, rest = divmod(int(round(seconds)), 60)
    return f"{minutes}m {rest:02d}s" if minutes else f"{rest}s"


def repo_digest(slug: str, state: dict[str, Any], now: datetime, threshold: float) -> tuple[list[str], list[str]]:
    """(digest lines, alert lines) for one repository."""
    lines: list[str] = [f"*{slug}*"]
    alerts: list[str] = []
    trend = suite_trend([r for r in state.get("runs") or [] if isinstance(r, dict)], now)
    for check, info in trend.items():
        growth = info["growth_percent"]
        versus = (
            f" ({_duration(info['previous_median_seconds'])} last week, {growth:+.0f}%)" if growth is not None
            else f" ({_duration(info['previous_median_seconds'])} last week)" if info["previous_median_seconds"] else ""
        )
        lines.append(f"• {check} full pass: median {_duration(info['median_seconds'])}{versus}, {info['runs']} runs")
        if info["per_day"]:
            lines.append("  per day: " + " · ".join(f"{day[5:]} {_duration(sec)}" for day, sec in info["per_day"].items()))
        if info["slowest"]:
            lines.append("  slowest: " + "; ".join(f"{s['test']} ({_duration(s['seconds'])})" for s in info["slowest"]))
        if threshold and growth is not None and growth > threshold:
            alerts.append(
                f"{slug}: the {check} suite's full pass grew {growth:.0f}% week over week "
                f"({_duration(info['previous_median_seconds'])} → {_duration(info['median_seconds'])}); "
                "see the test suite digest for the slowest tests"
            )
    if not trend:
        lines.append("• no full test pass recorded this week")
    tests = state.get("tests") or {}
    for status, label in (("flaky", "flaky"), ("date_dependent", "date-dependent"), ("known_failure", "fails on the base branch")):
        named = sorted(ident for ident, test in tests.items() if test.get("status") == status)
        for ident in named[:10]:
            test = tests[ident]
            why = date_pattern(test) if status == "date_dependent" else (
                "; ".join(test.get("flaky_reasons") or []) + f" ({len(test.get('flaky_events') or [])} runs)" if status == "flaky" else "")
            bug = test.get("bug") or {}
            bug_note = " [bug proposed]" if bug.get("status") == "proposed" else " [recorded]" if bug.get("status") == "recorded" else ""
            lines.append(f"• {label}: {ident}" + (f" ({why})" if why else "") + bug_note)
        if len(named) > 10:
            lines.append(f"• and {len(named) - 10} more {label}")
    return lines, alerts


def run_digest(
    *,
    memory: Any = None,
    notifier: Any = None,
    config: Any = None,
    now: datetime | None = None,
    force: bool = False,
) -> dict[str, Any]:
    """System job: once a week, post each repository's suite trend and flaky tests; alert on growth."""
    from ts_harness.ops_alerts import ops_target, post_ops_text

    if not enabled():
        return {"status": "skipped", "reason": "TS_HARNESS_TEST_HEALTH is off"}
    memory = _memory(memory)
    now = now or datetime.now(timezone.utc)
    current = memory.kv_get(HEALTH_NAMESPACE, DIGEST_KEY) or {}
    last = _parse((current.get("value") or {}).get("last_run_at")) if isinstance(current.get("value"), dict) else None
    if not force and last is not None and (now - last).total_seconds() < CADENCE_SECONDS:
        return {"status": "skipped", "reason": "ran this week", "last_run_at": _iso(last)}
    repos = list(((memory.kv_get(HEALTH_NAMESPACE, INDEX_KEY) or {}).get("value") or {}).get("repos") or [])
    threshold = growth_threshold()
    sections: list[str] = []
    alerts: list[str] = []
    for slug in sorted(repos):
        try:
            state = (memory.kv_get(HEALTH_NAMESPACE, _key(slug)) or {}).get("value") or {}
            lines, repo_alerts = repo_digest(slug, state, now, threshold)
        except Exception as exc:  # noqa: BLE001 - one repository's bad record does not stop the digest
            logger.warning("test suite digest for %s failed: %s", slug, exc)
            continue
        sections.append("\n".join(lines))
        alerts += repo_alerts
    text = f"*Test suite digest* (week to {now.date().isoformat()})\n" + ("\n\n".join(sections) or "No repository recorded test runs.")
    if config is None:
        try:
            from ts_harness.gateway.server import get_runtime

            config = get_runtime().config
        except Exception:  # noqa: BLE001
            config = None
    target = ops_target(config)
    posted = False
    if target and sections:
        posted = bool(post_ops_text(text, target, notifier=notifier).get("ok"))
        if alerts:
            post_ops_text("*TS Harness alerts*\n" + "\n".join(f"• {line}" for line in alerts), target, notifier=notifier)
    try:
        memory.kv_put(HEALTH_NAMESPACE, DIGEST_KEY, {"last_run_at": _iso(now), "repos": len(sections), "alerts": len(alerts)},
                      expected_version=int(current.get("version") or 0))
    except Exception as exc:  # noqa: BLE001 - another replica recorded the run
        logger.info("test suite digest state not saved: %s", exc)
    return {"status": "ok", "repos": len(sections), "alerts": alerts, "posted": posted,
            "target": bool(target), "text": text}
