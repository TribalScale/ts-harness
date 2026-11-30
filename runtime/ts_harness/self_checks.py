"""Harness self-checks: invariants the harness should always hold, checked every ten minutes.

The ``harness_self_checks`` system job runs each check below. A check returns ``ok`` or
``violation`` with evidence (or ``skipped`` when it cannot tell from this process, ``error``
when it failed, ``disabled`` when switched off). Violations become ops alerts through
``ops_alerts.post_alerts``, so they are de-duplicated, repeated and resolved like every other
alert, under their own state key (``runtime_kv`` ``ops-alerts/self-checks``). The latest results
are kept in ``runtime_kv`` (namespace ``self-checks``, key ``latest``) for the admin System page.

Every check only reads. A check that raises is reported as ``error`` and never stops the others;
its earlier alerts are kept rather than reported as resolved. Thresholds come from
``TS_HARNESS_SELF_CHECK_*`` environment variables; ``TS_HARNESS_SELF_CHECKS_DISABLE`` takes a
comma-separated list of check ids to skip. See docs/runbooks/ops-alerts.md.
"""

from __future__ import annotations

import logging
import math
import os
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Callable

from ts_harness.ops_alerts import Alert, AlertSettings, ops_target, post_alerts

logger = logging.getLogger(__name__)

RESULTS_NAMESPACE = "self-checks"
RESULTS_KEY = "latest"
ALERT_STATE_KEY = "self-checks"
SCHEDULER_LEASE = "runtime-scheduler"
MAX_ALERTS_PER_CHECK = 10
MAX_EVIDENCE = 20
EXIT_GRACE_SECONDS = 600  # coding.launcher.EXIT_GRACE_SECONDS: a finished job's worker may take this long to exit

CHECKS: tuple[tuple[str, str], ...] = (
    ("cron_once", "System cron jobs run once per period"),
    ("scheduler_lease", "One scheduler lease holder"),
    ("waiting_flag", "No moving step carries a waiting-for-a-person flag"),
    ("workers_match", "Coding workers match coding jobs"),
    ("stuck_heartbeats", "Silent coding jobs are marked lost"),
    ("no_way_forward", "Blocked steps have a way forward"),
)
CHECK_IDS = tuple(check_id for check_id, _ in CHECKS)

# Kept in this process too, for the System page while the memory API is down.
_local_results: dict[str, Any] = {}


@dataclass(frozen=True)
class SelfCheckSettings:
    window_minutes: float = 30
    cron_gap_fraction: float = 0.5
    cron_close_pairs: int = 2
    cron_extra_runs: int = 1
    lease_stale_seconds: float = 60
    worker_grace_seconds: float = 180
    max_describes: int = 40
    heartbeat_seconds: float = 300
    heartbeat_grace_seconds: float = 180
    stranded_hours: float = 2
    disabled: frozenset[str] = frozenset()

    @classmethod
    def from_env(cls, env: dict[str, str] | None = None) -> SelfCheckSettings:
        env = dict(os.environ if env is None else env)
        defaults = cls()

        def number(name: str, default: float, *, minimum: float = 0.0) -> float:
            raw = str(env.get(f"TS_HARNESS_SELF_CHECK_{name}") or "").strip()
            if not raw:
                return default
            try:
                return max(minimum, float(raw))
            except ValueError:
                logger.warning("TS_HARNESS_SELF_CHECK_%s=%r is not a number; using %s", name, raw, default)
                return default

        try:
            heartbeat = float(env.get("CODING_JOB_HEARTBEAT_TIMEOUT_SECONDS") or defaults.heartbeat_seconds)
        except ValueError:
            heartbeat = defaults.heartbeat_seconds
        disabled = {part.strip() for part in str(env.get("TS_HARNESS_SELF_CHECKS_DISABLE") or "").split(",") if part.strip()}
        unknown = disabled - set(CHECK_IDS)
        if unknown:
            logger.warning("TS_HARNESS_SELF_CHECKS_DISABLE names unknown checks: %s", ", ".join(sorted(unknown)))
        return cls(
            window_minutes=number("WINDOW_MINUTES", defaults.window_minutes, minimum=5),
            cron_gap_fraction=min(1.0, number("CRON_GAP_FRACTION", defaults.cron_gap_fraction)),
            cron_close_pairs=int(number("CRON_CLOSE_PAIRS", defaults.cron_close_pairs, minimum=1)),
            cron_extra_runs=int(number("CRON_EXTRA_RUNS", defaults.cron_extra_runs)),
            lease_stale_seconds=number("LEASE_STALE_SECONDS", defaults.lease_stale_seconds),
            worker_grace_seconds=number("WORKER_GRACE_SECONDS", defaults.worker_grace_seconds),
            max_describes=int(number("MAX_DESCRIBES", defaults.max_describes)),
            heartbeat_seconds=heartbeat,
            heartbeat_grace_seconds=number("HEARTBEAT_GRACE_SECONDS", defaults.heartbeat_grace_seconds),
            stranded_hours=number("STRANDED_HOURS", defaults.stranded_hours, minimum=0.1),
            disabled=frozenset(disabled & set(CHECK_IDS)),
        )


@dataclass
class CheckResult:
    id: str
    status: str  # ok | violation | skipped | error | disabled
    summary: str
    evidence: list[dict[str, Any]] = field(default_factory=list)
    alerts: list[Alert] = field(default_factory=list)

    @property
    def title(self) -> str:
        return dict(CHECKS).get(self.id, self.id)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "title": self.title,
            "status": self.status,
            "summary": self.summary,
            "evidence": [_json_safe(item) for item in self.evidence[:MAX_EVIDENCE]],
        }


def _json_safe(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(k): _json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(v) for v in value]
    if isinstance(value, datetime):
        return value.isoformat()
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    return str(value)


def _parse_time(value: Any) -> datetime | None:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=UTC)
    try:
        stamp = datetime.fromisoformat(str(value).strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return stamp if stamp.tzinfo else stamp.replace(tzinfo=UTC)


def _duration(seconds: float) -> str:
    seconds = max(0.0, float(seconds))
    if seconds >= 5400:
        return f"{seconds / 3600:.0f} h"
    if seconds >= 90:
        return f"{seconds / 60:.0f} min"
    return f"{seconds:.0f} s"


def _label(row: dict[str, Any]) -> str:
    for key in ("work_order_id", "jira_issue_key"):
        value = str(row.get(key) or "").strip()
        if value:
            return value
    return f"{row.get('workflow_type') or 'workflow'} {str(row.get('workflow_id') or '')[:8]}".strip()


def _job_label(job: dict[str, Any]) -> str:
    return str(job.get("work_order_id") or "").strip() or f"job {str(job.get('id') or '')[:8]}"


def _capped(alerts: list[Alert]) -> list[Alert]:
    return alerts[:MAX_ALERTS_PER_CHECK]


# ---------------------------------------------------------------------------
# Checks. Each takes plain inputs so it can be tested without a database.
# ---------------------------------------------------------------------------


def check_cron_once(
    runs: list[dict[str, Any]],
    schedule: dict[str, list[float]],
    settings: SelfCheckSettings,
    *,
    window_seconds: float,
    truncated: bool = False,
) -> CheckResult:
    """No system job ran more often than its schedule allows in the window.

    ``runs`` are ``{"handler", "at" (epoch seconds), "process"}`` from ``runtime_audit_events``;
    ``schedule`` maps a handler to the interval of each job using it. A handler used by one job is
    also flagged when ``cron_close_pairs`` or more runs came less than ``cron_gap_fraction`` of its
    interval after the previous run (two schedulers running the same job).
    """
    if not schedule:
        return CheckResult("cron_once", "skipped", "The scheduler has no system jobs.")
    if not runs:
        return CheckResult(
            "cron_once",
            "skipped",
            f"No system cron runs recorded in the last {_duration(window_seconds)} "
            "(audit events are kept locally, or the scheduler is not running).",
        )
    by_handler: dict[str, list[float]] = {}
    for run in runs:
        handler = str(run.get("handler") or "")
        if handler:
            by_handler.setdefault(handler, []).append(float(run.get("at") or 0))
    evidence: list[dict[str, Any]] = []
    alerts: list[Alert] = []
    minutes = _duration(window_seconds)
    for handler in sorted(by_handler):
        intervals = [max(1.0, float(i)) for i in schedule.get(handler) or []]
        if not intervals:
            continue
        times = sorted(by_handler[handler])
        expected = sum(math.floor(window_seconds / i) + 1 for i in intervals) + settings.cron_extra_runs
        gaps = [later - earlier for earlier, later in zip(times, times[1:])]
        close = 0
        if len(intervals) == 1:
            close = sum(1 for gap in gaps if gap < intervals[0] * settings.cron_gap_fraction)
        too_many = len(times) > expected
        if not too_many and close < settings.cron_close_pairs:
            continue
        every = _duration(intervals[0]) if len(intervals) == 1 else f"{len(intervals)} jobs"
        evidence.append(
            {
                "handler": handler,
                "runs": len(times),
                "expected_at_most": expected,
                "interval_seconds": intervals[0] if len(intervals) == 1 else intervals,
                "close_runs": close,
                "smallest_gap_seconds": round(min(gaps), 1) if gaps else None,
            }
        )
        detail = f"ran {len(times)} times in the last {minutes} (at most {expected} expected, every {every})"
        if close:
            detail += f"; {close} runs came less than {_duration(intervals[0] * settings.cron_gap_fraction)} after the previous one"
        alerts.append(
            Alert(
                key=f"cron_once:{handler}",
                text=f"System job `{handler}` {detail}. Two schedulers may both be running jobs.",
                resolved=f"System job `{handler}` runs once per period again.",
            )
        )
    note = " (more runs than could be read; the window was cut short)" if truncated else ""
    if alerts:
        return CheckResult("cron_once", "violation", f"{len(alerts)} system job(s) ran more often than scheduled{note}.",
                           evidence, _capped(alerts))
    return CheckResult("cron_once", "ok", f"{len(runs)} system cron runs in the last {minutes}, all within their schedules{note}.")


def check_scheduler_lease(
    lease: dict[str, Any] | None,
    runs: list[dict[str, Any]],
    settings: SelfCheckSettings,
    *,
    lease_in_use: bool = True,
    window_seconds: float = 1800,
) -> CheckResult:
    """``runtime-scheduler`` has one live, renewing holder, and no two processes ran jobs at once.

    ``lease`` is ``{"holder", "expires_at", "now"}`` (epoch seconds, from the database clock).
    Runs carry the ``process`` that dispatched them; two processes whose first-to-last run spans
    overlap were both running the scheduler. A clean handover (restart, new leader) does not overlap.
    """
    alerts: list[Alert] = []
    evidence: list[dict[str, Any]] = []
    if not lease_in_use:
        summary = "No session database, so one process runs the scheduler and no lease is used."
    elif not lease:
        evidence.append({"lease": SCHEDULER_LEASE, "holder": None})
        alerts.append(
            Alert(
                key="scheduler_lease:lease",
                text=f"No process holds the `{SCHEDULER_LEASE}` lease, so scheduled jobs may not be running.",
                resolved=f"A process holds the `{SCHEDULER_LEASE}` lease again.",
            )
        )
        summary = "No lease holder."
    else:
        left = float(lease.get("expires_at") or 0) - float(lease.get("now") or 0)
        evidence.append({"lease": SCHEDULER_LEASE, "holder": lease.get("holder"), "seconds_left": round(left, 1)})
        if left < -settings.lease_stale_seconds:
            alerts.append(
                Alert(
                    key="scheduler_lease:lease",
                    text=(
                        f"The `{SCHEDULER_LEASE}` lease expired {_duration(-left)} ago and nobody renewed it "
                        f"(last holder {lease.get('holder')}); scheduled jobs may not be running."
                    ),
                    resolved=f"The `{SCHEDULER_LEASE}` lease is being renewed again.",
                )
            )
        summary = f"Held by {lease.get('holder')}" + (f", renewed ({left:.0f} s left)." if left >= 0 else f", expired {-left:.0f} s ago.")
    spans: dict[str, list[float]] = {}
    for run in runs:
        process = str(run.get("process") or "")
        if process:
            at = float(run.get("at") or 0)
            span = spans.setdefault(process, [at, at, 0])
            span[0], span[1], span[2] = min(span[0], at), max(span[1], at), span[2] + 1
    overlapping: set[str] = set()
    names = sorted(spans)
    for i, first in enumerate(names):
        for second in names[i + 1:]:
            a, b = spans[first], spans[second]
            if a[0] < b[1] and b[0] < a[1]:
                overlapping.update({first, second})
    if overlapping:
        for process in sorted(overlapping):
            start, end, count = spans[process]
            evidence.append(
                {
                    "process": process,
                    "runs": int(count),
                    "first": datetime.fromtimestamp(start, UTC).isoformat(),
                    "last": datetime.fromtimestamp(end, UTC).isoformat(),
                }
            )
        alerts.append(
            Alert(
                key="scheduler_lease:processes",
                text=(
                    f"{len(overlapping)} processes ran scheduled system jobs at the same time in the last "
                    f"{_duration(window_seconds)} ({', '.join(sorted(overlapping))}); every job may be running twice."
                ),
                resolved="Only one process runs scheduled system jobs again.",
            )
        )
        summary += f" {len(overlapping)} processes ran jobs at the same time."
    if alerts:
        return CheckResult("scheduler_lease", "violation", summary, evidence, alerts)
    status = "ok" if lease_in_use else "skipped"
    return CheckResult("scheduler_lease", status, summary, evidence)


def check_waiting_flag(steps: list[dict[str, Any]]) -> CheckResult:
    """No running step, or step waiting on its coding job or CI, still carries ``_awaiting_human_decision``."""
    if not steps:
        return CheckResult("waiting_flag", "ok", "No moving step carries a waiting-for-a-person flag.")
    alerts = []
    for step in steps:
        error = str(step.get("error") or "")
        doing = "running" if step.get("status") == "running" else f"waiting on `{error.removeprefix('awaiting_external:')}`"
        label = _label(step)
        alerts.append(
            Alert(
                key=f"waiting_flag:{step.get('id')}",
                text=(
                    f"{label} step `{step.get('step_name')}` is {doing} but is still marked as waiting for a "
                    "person's decision, so the Inbox shows it though nothing is needed."
                ),
                resolved=f"{label} step `{step.get('step_name')}` no longer carries a stale waiting flag.",
            )
        )
    evidence = [
        {k: step.get(k) for k in ("id", "workflow_id", "step_name", "status", "error", "updated_at", "work_order_id")}
        for step in steps
    ]
    return CheckResult("waiting_flag", "violation", f"{len(steps)} moving step(s) still carry a waiting flag.", evidence,
                       _capped(alerts))


def _heartbeat_age(job: dict[str, Any], now: datetime) -> float | None:
    for key in ("heartbeat_at", "started_at", "claimed_at"):
        stamp = _parse_time(job.get(key))
        if stamp is not None:
            return (now - stamp).total_seconds()
    return None


def check_workers_match(
    active: list[dict[str, Any]],
    finished: list[dict[str, Any]],
    describer: Callable[[str], Any],
    settings: SelfCheckSettings,
    now: datetime,
) -> CheckResult:
    """Each starting or running job's worker is alive, and no finished job's worker still runs.

    ``describer(launcher_name)`` returns an object with ``describe(runner_ref)`` (or None when
    workers of that launcher cannot be looked up from here). At most ``max_describes`` lookups.
    A dead worker counts once the job has been silent ``worker_grace_seconds``; a leftover worker
    once the leftover sweep has had ``worker_grace_seconds`` to stop it.
    """
    launchers: dict[str, Any] = {}
    budget = settings.max_describes
    described = unavailable = failures = not_checked = 0
    errors: list[str] = []
    alerts: list[Alert] = []
    evidence: list[dict[str, Any]] = []

    def describe(job: dict[str, Any]) -> str | None:
        nonlocal budget, described, unavailable, failures, not_checked
        name = str(job.get("launcher") or "")
        if name not in launchers:
            try:
                launchers[name] = describer(name)
            except Exception as exc:  # noqa: BLE001
                errors.append(f"{name}: {type(exc).__name__}")
                launchers[name] = None
        launcher = launchers[name]
        if launcher is None:
            unavailable += 1
            return None
        if budget <= 0:
            not_checked += 1
            return None
        budget -= 1
        try:
            state = str(launcher.describe(str(job.get("runner_ref"))))
        except Exception as exc:  # noqa: BLE001
            failures += 1
            errors.append(f"{name}: {type(exc).__name__}: {str(exc)[:120]}")
            return None
        described += 1
        return state

    for job in active:
        status = str(job.get("status") or "")
        ref = str(job.get("runner_ref") or "")
        age = _heartbeat_age(job, now)
        if not ref:
            if status == "running":
                evidence.append({"job_id": job.get("id"), "status": status, "problem": "no worker reference"})
                alerts.append(
                    Alert(
                        key=f"workers_match:{job.get('id')}",
                        text=f"Coding job {_job_label(job)} is running but has no worker reference, so nothing can watch or stop its worker.",
                        resolved=f"Coding job {_job_label(job)} no longer runs without a worker reference.",
                    )
                )
            continue
        state = describe(job)
        if state is None or state == "running":
            continue
        if age is not None and age < settings.worker_grace_seconds:
            continue
        evidence.append({"job_id": job.get("id"), "status": status, "runner_ref": ref, "worker": state,
                         "silent_seconds": round(age) if age is not None else None})
        alerts.append(
            Alert(
                key=f"workers_match:{job.get('id')}",
                text=(
                    f"Coding job {_job_label(job)} is {status} but its worker is {state}"
                    + (f" (silent for {_duration(age)})" if age is not None else "")
                    + "; the job will only end when the sweep marks it lost."
                ),
                resolved=f"Coding job {_job_label(job)} no longer has a missing worker.",
            )
        )
    for job in finished:
        ref = str(job.get("runner_ref") or "")
        finished_at = _parse_time(job.get("finished_at"))
        if not ref or finished_at is None:
            continue
        status = str(job.get("status") or "")
        grace = settings.worker_grace_seconds + (EXIT_GRACE_SECONDS if status in {"succeeded", "failed"} else 0)
        since = (now - finished_at).total_seconds()
        if since < grace:
            continue
        if describe(job) != "running":
            continue
        evidence.append({"job_id": job.get("id"), "status": status, "runner_ref": ref, "finished_seconds_ago": round(since)})
        alerts.append(
            Alert(
                key=f"workers_match:{job.get('id')}",
                text=(
                    f"The worker for coding job {_job_label(job)} is still running {_duration(since)} after the job "
                    f"was {status}; the leftover-worker sweep has not stopped it."
                ),
                resolved=f"The leftover worker for coding job {_job_label(job)} has stopped.",
            )
        )
    notes = []
    if not_checked:
        notes.append(f"{not_checked} not looked up (limit {settings.max_describes})")
    if unavailable:
        notes.append(f"{unavailable} on a launcher this process cannot reach")
    if failures:
        notes.append(f"{failures} lookups failed")
    note = f" ({'; '.join(notes)})" if notes else ""
    if errors:
        evidence.append({"lookup_errors": sorted(set(errors))[:5]})
    if alerts:
        return CheckResult("workers_match", "violation", f"{len(alerts)} coding job(s) and workers disagree{note}.", evidence,
                           _capped(alerts))
    if not described and (unavailable or failures):
        return CheckResult("workers_match", "skipped", f"Workers could not be looked up from this process{note}.", evidence)
    return CheckResult("workers_match", "ok", f"{described} worker(s) checked, all match their jobs{note}.", evidence)


def check_stuck_heartbeats(active: list[dict[str, Any]], settings: SelfCheckSettings, now: datetime) -> CheckResult:
    """No running job has been silent past the lost threshold plus a sweep's grace without being marked lost."""
    limit = settings.heartbeat_seconds + settings.heartbeat_grace_seconds
    alerts: list[Alert] = []
    evidence: list[dict[str, Any]] = []
    for job in active:
        if str(job.get("status") or "") != "running":
            continue
        age = _heartbeat_age(job, now)
        if age is None or age <= limit:
            continue
        evidence.append({"job_id": job.get("id"), "heartbeat_at": job.get("heartbeat_at"), "silent_seconds": round(age)})
        alerts.append(
            Alert(
                key=f"stuck_heartbeats:{job.get('id')}",
                text=(
                    f"Coding job {_job_label(job)} last heartbeat was {_duration(age)} ago (lost after "
                    f"{_duration(settings.heartbeat_seconds)}) but it is still running; is the `sweep_coding_jobs` job running?"
                ),
                resolved=f"Coding job {_job_label(job)} is no longer stuck without a heartbeat.",
            )
        )
    if alerts:
        return CheckResult("stuck_heartbeats", "violation", f"{len(alerts)} running coding job(s) stopped heartbeating and were not marked lost.",
                           evidence, _capped(alerts))
    running = sum(1 for job in active if str(job.get("status") or "") == "running")
    return CheckResult("stuck_heartbeats", "ok", f"{running} running coding job(s), all heartbeating.")


def check_no_way_forward(steps: list[dict[str, Any]], settings: SelfCheckSettings, now: datetime) -> CheckResult:
    """No blocked step has sat longer than ``stranded_hours`` with nothing that will move it."""
    if not steps:
        return CheckResult("no_way_forward", "ok", f"No blocked step without a way forward for over {_duration(settings.stranded_hours * 3600)}.")
    alerts = []
    for step in steps:
        error = str(step.get("error") or "")
        if not error:
            why = "no reason recorded"
        elif error.startswith("awaiting_external:coding"):
            why = "it waits for a coding job that is gone"
        else:
            why = "it waits for child workflows and none is running"
        since = _parse_time(step.get("updated_at"))
        waited = f" for {_duration((now - since).total_seconds())}" if since else ""
        label = _label(step)
        alerts.append(
            Alert(
                key=f"no_way_forward:{step.get('id')}",
                text=(
                    f"{label} step `{step.get('step_name')}` has been blocked{waited} with nothing to move it ({why}); "
                    "the Inbox does not show it."
                ),
                resolved=f"{label} step `{step.get('step_name')}` is no longer blocked without a way forward.",
            )
        )
    evidence = [
        {k: step.get(k) for k in ("id", "workflow_id", "step_name", "error", "updated_at", "work_order_id")} for step in steps
    ]
    return CheckResult("no_way_forward", "violation", f"{len(steps)} blocked step(s) have no way forward.", evidence,
                       _capped(alerts))


# ---------------------------------------------------------------------------
# Gathering inputs and running the checks
# ---------------------------------------------------------------------------


def scheduler_schedule(now: datetime, scheduler: Any = None) -> dict[str, list[float]]:
    """Handler -> interval of each enabled system job, from the running scheduler's job list."""
    if scheduler is None:
        from ts_harness.gateway.server import get_runtime

        scheduler = get_runtime().scheduler
    schedule: dict[str, list[float]] = {}
    for job in list(getattr(scheduler, "jobs", []) or []):
        if getattr(job, "kind", "") != "system" or not getattr(job, "handler", None):
            continue
        try:
            interval = float(scheduler.expected_interval_seconds(job, now))
        except (ValueError, KeyError):
            continue
        schedule.setdefault(str(job.handler), []).append(interval)
    return schedule


def read_scheduler_lease() -> tuple[bool, dict[str, Any] | None]:
    """(lease in use, ``{"holder", "expires_at", "now"}`` or None), read from the session database."""
    from ts_harness.agent.sessions import shared_state_connection

    connect = shared_state_connection()
    if connect is None:
        return False, None
    with connect() as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT holder, extract(epoch FROM expires_at) AS expires_at, extract(epoch FROM now()) AS now "
            "FROM service_leases WHERE name = %s",
            (SCHEDULER_LEASE,),
        )
        row = cur.fetchone()
    if row is None:
        return True, None
    if not isinstance(row, dict):
        row = {"holder": row[0], "expires_at": row[1], "now": row[2]}
    return True, {"holder": str(row["holder"]), "expires_at": float(row["expires_at"]), "now": float(row["now"])}


def default_describer(name: str) -> Any:
    from ts_harness.coding.launcher import describe_only_launcher

    return describe_only_launcher(name)


class _Inputs:
    """Inputs fetched once and shared by the checks; a fetch that failed fails each check that needs it."""

    def __init__(self, fetchers: dict[str, Callable[[], Any]]):
        self._fetchers = fetchers
        self._values: dict[str, Any] = {}
        self._errors: dict[str, Exception] = {}

    def get(self, name: str) -> Any:
        if name in self._errors:
            raise self._errors[name]
        if name not in self._values:
            try:
                self._values[name] = self._fetchers[name]()
            except Exception as exc:  # noqa: BLE001
                self._errors[name] = exc
                raise
        return self._values[name]


def run_checks(
    *,
    memory: Any,
    settings: SelfCheckSettings,
    now: datetime,
    tenant_id: str = "default",
    schedule: Callable[[], dict[str, list[float]]] | None = None,
    lease_reader: Callable[[], tuple[bool, dict[str, Any] | None]] | None = None,
    describer: Callable[[str], Any] | None = None,
) -> list[CheckResult]:
    window = settings.window_minutes * 60
    inputs = _Inputs(
        {
            "facts": lambda: memory.self_check_facts(
                tenant_id=tenant_id, window_seconds=int(window), stranded_seconds=int(settings.stranded_hours * 3600)
            ),
            "schedule": schedule or (lambda: scheduler_schedule(now)),
            "lease": lease_reader or read_scheduler_lease,
            "active_jobs": lambda: memory.list_coding_jobs(status="starting,running", limit=200),
            "finished_jobs": lambda: (
                memory.list_coding_jobs(status="cancelled,lost", finished_within=86400, limit=200)
                + memory.list_coding_jobs(status="succeeded,failed", finished_within=86400, limit=200)
            ),
        }
    )

    def facts(key: str) -> Any:
        return (inputs.get("facts") or {}).get(key) or []

    def lease_check() -> CheckResult:
        in_use, lease = inputs.get("lease")
        return check_scheduler_lease(lease, facts("cron_runs"), settings, lease_in_use=in_use, window_seconds=window)

    checks: dict[str, Callable[[], CheckResult]] = {
        "cron_once": lambda: check_cron_once(
            facts("cron_runs"), inputs.get("schedule"), settings, window_seconds=window,
            truncated=bool((inputs.get("facts") or {}).get("cron_runs_truncated")),
        ),
        "scheduler_lease": lease_check,
        "waiting_flag": lambda: check_waiting_flag(facts("waiting_flag_steps")),
        "workers_match": lambda: check_workers_match(
            inputs.get("active_jobs"), inputs.get("finished_jobs"), describer or default_describer, settings, now
        ),
        "stuck_heartbeats": lambda: check_stuck_heartbeats(inputs.get("active_jobs"), settings, now),
        "no_way_forward": lambda: check_no_way_forward(facts("stranded_steps"), settings, now),
    }
    results: list[CheckResult] = []
    for check_id in CHECK_IDS:
        if check_id in settings.disabled:
            results.append(CheckResult(check_id, "disabled", "Turned off by TS_HARNESS_SELF_CHECKS_DISABLE."))
            continue
        try:
            results.append(checks[check_id]())
        except Exception as exc:  # noqa: BLE001 - one broken check never stops the others
            logger.warning("self-check %s failed: %s", check_id, exc)
            results.append(CheckResult(check_id, "error", f"The check could not run: {type(exc).__name__}: {str(exc)[:200]}"))
    return results


def _merge_results(previous: dict[str, Any], results: list[CheckResult], now: datetime) -> dict[str, Any]:
    earlier = {str(item.get("id")): item for item in (previous or {}).get("checks") or [] if isinstance(item, dict)}
    checks = []
    for result in results:
        entry = result.to_dict()
        if result.status == "violation":
            entry["last_violation"] = {"at": now.isoformat(), "summary": result.summary}
        else:
            entry["last_violation"] = (earlier.get(result.id) or {}).get("last_violation")
        checks.append(entry)
    return {"checked_at": now.isoformat(), "checks": checks}


def record_results(memory: Any, results: list[CheckResult], now: datetime) -> dict[str, Any]:
    """Store the latest results (with each check's last violation) for the System page."""
    global _local_results

    def change(previous: dict[str, Any]) -> dict[str, Any]:
        return _merge_results(previous, results, now)

    try:
        from ts_harness.storage.kv import kv_update

        _local_results = kv_update(RESULTS_NAMESPACE, RESULTS_KEY, change, default={}, client=memory)
    except Exception as exc:  # noqa: BLE001
        logger.warning("self-check results not stored, keeping this process's copy: %s", exc)
        _local_results = change(dict(_local_results))
    return _local_results


def latest_results(memory: Any = None) -> dict[str, Any]:
    """The last stored results, or this process's copy when the memory API cannot be read."""
    try:
        from ts_harness.storage.kv import kv_read

        stored = kv_read(RESULTS_NAMESPACE, RESULTS_KEY, default={}, client=memory)
        if isinstance(stored, dict) and stored:
            return stored
    except Exception as exc:  # noqa: BLE001
        logger.warning("self-check results unavailable: %s", exc)
    return dict(_local_results)


def harness_self_checks(
    *,
    tenant_id: str = "default",
    memory: Any = None,
    config: Any = None,
    notifier: Any = None,
    settings: SelfCheckSettings | None = None,
    alert_settings: AlertSettings | None = None,
    now: datetime | None = None,
    schedule: Callable[[], dict[str, list[float]]] | None = None,
    lease_reader: Callable[[], tuple[bool, dict[str, Any] | None]] | None = None,
    describer: Callable[[str], Any] | None = None,
) -> dict[str, Any]:
    """System job: run every self-check, store the results and raise or clear their ops alerts."""
    if memory is None:
        from ts_harness.memory.client import get_memory_client

        memory = get_memory_client()
    settings = settings or SelfCheckSettings.from_env()
    now = now or datetime.now(UTC)
    results = run_checks(
        memory=memory, settings=settings, now=now, tenant_id=tenant_id,
        schedule=schedule, lease_reader=lease_reader, describer=describer,
    )
    record_results(memory, results, now)
    alerts = [alert for result in results if result.status == "violation" for alert in result.alerts]
    # A check that could not tell keeps its earlier alerts; a disabled one lets them resolve.
    failed = {result.id for result in results if result.status in {"error", "skipped"}}
    for alert in alerts:
        logger.info("self-check violation key=%s", alert.key)
    if config is None:
        try:
            from ts_harness.gateway.server import get_runtime

            config = get_runtime().config
        except Exception:  # noqa: BLE001 - the env vars alone can configure the target
            config = None
    target = ops_target(config)
    lines: list[str] = []
    sent = 0
    if target:
        lines, sent = post_alerts(
            memory, alerts, failed, now, alert_settings or AlertSettings.from_env(), target,
            notifier=notifier, state_key=ALERT_STATE_KEY, title="TS Harness self-checks",
        )
    return {
        "status": "ok",
        "checks": {result.id: result.status for result in results},
        "violations": sorted(alert.key for alert in alerts),
        "alerts": "posted" if target else "no ops channel (with SLACK_BOT_TOKEN) or SLACK_OPS_WEBHOOK_URL",
        "posted": sent,
        "lines": lines,
    }
