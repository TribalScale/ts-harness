"""Harness self-checks: each check clean and violating, alerts raised and cleared, the disable list,
a failing check not stopping the others, the facts route and the System page endpoint."""

from __future__ import annotations

import importlib.util
import json
import os
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from tests.pg_support import PgTestCase, requires_pg
from ts_harness import ops_alerts, self_checks
from ts_harness.config.schema import BudgetsConfig
from ts_harness.gateway import system_jobs
from ts_harness.ops_alerts import AlertSettings
from ts_harness.self_checks import (
    CHECK_IDS,
    SelfCheckSettings,
    check_cron_once,
    check_no_way_forward,
    check_scheduler_lease,
    check_stuck_heartbeats,
    check_waiting_flag,
    check_workers_match,
    harness_self_checks,
    run_checks,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
NOW = datetime(2026, 11, 30, 12, 0, tzinfo=UTC)
T0 = NOW.timestamp()
SETTINGS = SelfCheckSettings()


def ago(seconds: float) -> str:
    return (NOW - timedelta(seconds=seconds)).isoformat()


def runs(handler: str, offsets: list[float], process: str = "host:1:aaa") -> list[dict]:
    return [{"handler": handler, "at": T0 - offset, "process": process} for offset in offsets]


class FakeLauncher:
    def __init__(self, states: dict[str, str], fail: bool = False):
        self.states = states
        self.fail = fail
        self.calls: list[str] = []

    def describe(self, ref: str) -> str:
        self.calls.append(ref)
        if self.fail:
            raise FileNotFoundError("docker")
        return self.states.get(ref, "missing")

    def start(self, *args, **kwargs):  # pragma: no cover - must never be called
        raise AssertionError("self-checks must not start workers")

    def stop(self, *args, **kwargs):  # pragma: no cover - must never be called
        raise AssertionError("self-checks must not stop workers")


class CronOnceTests(unittest.TestCase):
    def test_clean_every_minute_job(self):
        result = check_cron_once(runs("sweep_coding_jobs", [i * 61 for i in range(29)]), {"sweep_coding_jobs": [60]},
                                 SETTINGS, window_seconds=1800)
        self.assertEqual(result.status, "ok")
        self.assertEqual(result.alerts, [])

    def test_two_runs_in_the_same_minute_are_flagged(self):
        offsets = []
        for i in range(10):
            offsets += [i * 120, i * 120 + 2]
        result = check_cron_once(runs("arbitrate_stuck_steps", offsets), {"arbitrate_stuck_steps": [120]},
                                 SETTINGS, window_seconds=1800)
        self.assertEqual(result.status, "violation")
        [alert] = result.alerts
        self.assertEqual(alert.key, "cron_once:arbitrate_stuck_steps")
        self.assertIn("Two schedulers", alert.text)
        self.assertEqual(result.evidence[0]["close_runs"], 10)
        self.assertEqual(result.evidence[0]["smallest_gap_seconds"], 2.0)

    def test_one_close_pair_is_tolerated_but_too_many_runs_are_not(self):
        offsets = [0, 5] + [i * 300 for i in range(1, 6)]
        self.assertEqual(check_cron_once(runs("check_alerts", offsets), {"check_alerts": [300]}, SETTINGS,
                                         window_seconds=1800).status, "ok")
        many = runs("check_alerts", [i * 100 for i in range(18)])
        result = check_cron_once(many, {"check_alerts": [300]}, SETTINGS, window_seconds=1800)
        self.assertEqual(result.status, "violation")
        self.assertEqual(result.evidence[0]["expected_at_most"], 8)

    def test_shared_handler_counts_every_job_and_skips_the_gap_rule(self):
        offsets = [0, 1, 2, 3]
        result = check_cron_once(runs("start_program", offsets), {"start_program": [86400] * 3}, SETTINGS, window_seconds=1800)
        self.assertEqual(result.status, "ok")

    def test_unscheduled_handlers_are_ignored_and_no_runs_is_skipped(self):
        self.assertEqual(check_cron_once(runs("gone", [0, 1, 2, 3]), {"other": [60]}, SETTINGS, window_seconds=1800).status, "ok")
        self.assertEqual(check_cron_once([], {"other": [60]}, SETTINGS, window_seconds=1800).status, "skipped")
        self.assertEqual(check_cron_once([], {}, SETTINGS, window_seconds=1800).status, "skipped")


class SchedulerLeaseTests(unittest.TestCase):
    LEASE = {"holder": "host:1:aaa", "expires_at": T0 + 25, "now": T0}

    def test_clean_live_lease_and_one_process(self):
        result = check_scheduler_lease(self.LEASE, runs("x", [0, 60, 120]), SETTINGS)
        self.assertEqual(result.status, "ok")
        self.assertIn("host:1:aaa", result.summary)

    def test_handover_after_a_restart_is_not_overlap(self):
        history = runs("x", [1500, 1440, 1380], "host:1:old") + runs("x", [600, 540], "host:1:new")
        self.assertEqual(check_scheduler_lease(self.LEASE, history, SETTINGS).status, "ok")

    def test_two_processes_running_at_once(self):
        history = runs("x", [600, 300, 0], "host:1:aaa") + runs("x", [590, 290], "host:1:bbb")
        result = check_scheduler_lease(self.LEASE, history, SETTINGS)
        self.assertEqual(result.status, "violation")
        self.assertEqual([a.key for a in result.alerts], ["scheduler_lease:processes"])
        self.assertIn("host:1:bbb", result.alerts[0].text)

    def test_missing_or_expired_lease(self):
        missing = check_scheduler_lease(None, [], SETTINGS)
        self.assertEqual((missing.status, missing.alerts[0].key), ("violation", "scheduler_lease:lease"))
        expired = check_scheduler_lease({"holder": "h", "expires_at": T0 - 300, "now": T0}, [], SETTINGS)
        self.assertEqual(expired.status, "violation")
        self.assertIn("expired 5 min ago", expired.alerts[0].text)
        recently = check_scheduler_lease({"holder": "h", "expires_at": T0 - 10, "now": T0}, [], SETTINGS)
        self.assertEqual(recently.status, "ok")

    def test_without_a_session_database_no_lease_is_needed(self):
        result = check_scheduler_lease(None, [], SETTINGS, lease_in_use=False)
        self.assertEqual(result.status, "skipped")


class WaitingFlagTests(unittest.TestCase):
    def test_clean(self):
        self.assertEqual(check_waiting_flag([]).status, "ok")

    def test_running_and_coding_wait_steps_with_the_flag(self):
        steps = [
            {"id": "t1", "workflow_id": "w1", "step_name": "deliver_work_order", "status": "running", "work_order_id": "WO-1"},
            {"id": "t2", "workflow_id": "w2", "step_name": "implement", "status": "blocked",
             "error": "awaiting_external:coding.finished", "workflow_type": "implement_jira_ticket"},
        ]
        result = check_waiting_flag(steps)
        self.assertEqual(result.status, "violation")
        self.assertEqual([a.key for a in result.alerts], ["waiting_flag:t1", "waiting_flag:t2"])
        self.assertIn("WO-1 step `deliver_work_order` is running", result.alerts[0].text)
        self.assertIn("waiting on `coding.finished`", result.alerts[1].text)


class WorkersMatchTests(unittest.TestCase):
    def test_clean(self):
        launcher = FakeLauncher({"task-1": "running", "task-2": "exited"})
        active = [{"id": "j1", "status": "running", "launcher": "ecs", "runner_ref": "task-1", "heartbeat_at": ago(10)}]
        finished = [{"id": "j2", "status": "cancelled", "launcher": "ecs", "runner_ref": "task-2", "finished_at": ago(3600)}]
        result = check_workers_match(active, finished, lambda name: launcher, SETTINGS, NOW)
        self.assertEqual(result.status, "ok")
        self.assertEqual(launcher.calls, ["task-1", "task-2"])

    def test_dead_worker_for_a_running_job_and_leftover_worker_for_a_finished_one(self):
        launcher = FakeLauncher({"task-1": "exited", "task-2": "running", "task-3": "running"})
        active = [
            {"id": "j1", "status": "running", "launcher": "ecs", "runner_ref": "task-1", "heartbeat_at": ago(400), "work_order_id": "WO-1"},
            {"id": "j0", "status": "running", "launcher": "ecs", "runner_ref": "", "heartbeat_at": ago(5)},
        ]
        finished = [
            {"id": "j2", "status": "lost", "launcher": "ecs", "runner_ref": "task-2", "finished_at": ago(1200)},
            # Succeeded 5 minutes ago: still inside the exit grace, not a leftover yet.
            {"id": "j3", "status": "succeeded", "launcher": "ecs", "runner_ref": "task-3", "finished_at": ago(300)},
        ]
        result = check_workers_match(active, finished, lambda name: launcher, SETTINGS, NOW)
        self.assertEqual(result.status, "violation")
        self.assertEqual(sorted(a.key for a in result.alerts), ["workers_match:j0", "workers_match:j1", "workers_match:j2"])
        self.assertNotIn("task-3", launcher.calls)

    def test_recently_silent_worker_is_within_grace(self):
        launcher = FakeLauncher({"task-1": "missing"})
        active = [{"id": "j1", "status": "running", "launcher": "local", "runner_ref": "task-1", "heartbeat_at": ago(30)}]
        self.assertEqual(check_workers_match(active, [], lambda name: launcher, SETTINGS, NOW).status, "ok")

    def test_describe_calls_are_bounded(self):
        launcher = FakeLauncher({f"t{i}": "running" for i in range(10)})
        active = [{"id": f"j{i}", "status": "running", "launcher": "ecs", "runner_ref": f"t{i}", "heartbeat_at": ago(5)}
                  for i in range(10)]
        result = check_workers_match(active, [], lambda name: launcher, SelfCheckSettings(max_describes=3), NOW)
        self.assertEqual(len(launcher.calls), 3)
        self.assertEqual(result.status, "ok")
        self.assertIn("7 not looked up", result.summary)

    def test_unreachable_launcher_is_skipped_not_a_violation(self):
        active = [{"id": "j1", "status": "running", "launcher": "local", "runner_ref": "c1", "heartbeat_at": ago(5)}]
        self.assertEqual(check_workers_match(active, [], lambda name: None, SETTINGS, NOW).status, "skipped")
        failing = FakeLauncher({}, fail=True)
        result = check_workers_match(active, [], lambda name: failing, SETTINGS, NOW)
        self.assertEqual(result.status, "skipped")
        self.assertIn("FileNotFoundError", json.dumps(result.evidence))


class StuckHeartbeatTests(unittest.TestCase):
    def test_clean(self):
        jobs = [{"id": "j1", "status": "running", "heartbeat_at": ago(60)},
                {"id": "j2", "status": "starting", "claimed_at": ago(3000)}]
        self.assertEqual(check_stuck_heartbeats(jobs, SETTINGS, NOW).status, "ok")

    def test_silent_running_job_past_the_threshold(self):
        jobs = [{"id": "j1", "status": "running", "heartbeat_at": ago(900), "work_order_id": "WO-9"}]
        result = check_stuck_heartbeats(jobs, SETTINGS, NOW)
        self.assertEqual(result.status, "violation")
        self.assertEqual(result.alerts[0].key, "stuck_heartbeats:j1")
        self.assertIn("WO-9", result.alerts[0].text)
        self.assertEqual(check_stuck_heartbeats(jobs, SelfCheckSettings(heartbeat_seconds=1200), NOW).status, "ok")


class NoWayForwardTests(unittest.TestCase):
    def test_clean(self):
        self.assertEqual(check_no_way_forward([], SETTINGS, NOW).status, "ok")

    def test_stranded_steps(self):
        steps = [
            {"id": "t1", "workflow_id": "w1", "step_name": "review", "error": "", "updated_at": ago(4 * 3600), "work_order_id": "WO-2"},
            {"id": "t2", "workflow_id": "w2", "step_name": "implement", "error": "awaiting_external:coding.finished",
             "updated_at": ago(3 * 3600)},
            {"id": "t3", "workflow_id": "w3", "step_name": "join_pool", "error": "awaiting_external:workflow.child_terminal",
             "updated_at": ago(3 * 3600)},
        ]
        result = check_no_way_forward(steps, SETTINGS, NOW)
        self.assertEqual(result.status, "violation")
        texts = [a.text for a in result.alerts]
        self.assertIn("WO-2 step `review` has been blocked for 4 h", texts[0])
        self.assertIn("no reason recorded", texts[0])
        self.assertIn("coding job that is gone", texts[1])
        self.assertIn("none is running", texts[2])


class FakeMemory:
    def __init__(self):
        self.facts = {"cron_runs": runs("sweep_coding_jobs", [0, 61, 122]), "waiting_flag_steps": [], "stranded_steps": []}
        self.jobs = {"starting,running": [], "cancelled,lost": [], "succeeded,failed": []}
        self.kv: dict = {}
        self.fail_facts = False
        self.writes: list = []

    def self_check_facts(self, **kwargs):
        if self.fail_facts:
            raise ConnectionError("memory api down")
        self.facts_query = kwargs
        return self.facts

    def list_coding_jobs(self, *, status=None, finished_within=None, limit=50, **_):
        return list(self.jobs.get(status, []))

    def kv_get(self, namespace, key):
        value, version = self.kv.get((namespace, key), (None, 0))
        return {"value": value, "version": version}

    def kv_put(self, namespace, key, value, *, expected_version=None):
        _, version = self.kv.get((namespace, key), (None, 0))
        self.kv[(namespace, key)] = (json.loads(json.dumps(value)), version + 1)
        self.writes.append((namespace, key))
        return version + 1


def _run(memory, **kwargs):
    defaults = dict(
        memory=memory,
        settings=SETTINGS,
        now=NOW,
        schedule=lambda: {"sweep_coding_jobs": [60]},
        lease_reader=lambda: (True, {"holder": "host:1:aaa", "expires_at": T0 + 20, "now": T0}),
        describer=lambda name: FakeLauncher({}),
    )
    defaults.update(kwargs)
    return defaults


class RunChecksTests(unittest.TestCase):
    def test_all_clean(self):
        results = run_checks(**_run(FakeMemory()))
        self.assertEqual([r.id for r in results], list(CHECK_IDS))
        self.assertEqual({r.status for r in results}, {"ok"})

    def test_disable_list(self):
        settings = SelfCheckSettings.from_env({"TS_HARNESS_SELF_CHECKS_DISABLE": "workers_match, cron_once,nonsense"})
        self.assertEqual(settings.disabled, frozenset({"workers_match", "cron_once"}))
        explode = mock.Mock(side_effect=AssertionError("disabled check ran"))
        results = {r.id: r.status for r in run_checks(**_run(FakeMemory(), settings=settings, describer=explode, schedule=explode))}
        self.assertEqual(results["workers_match"], "disabled")
        self.assertEqual(results["cron_once"], "disabled")
        self.assertEqual(results["waiting_flag"], "ok")

    def test_a_failing_check_does_not_stop_the_others(self):
        memory = FakeMemory()
        memory.fail_facts = True

        def broken_lease():
            raise RuntimeError("no database")

        results = {r.id: r for r in run_checks(**_run(memory, lease_reader=broken_lease))}
        for check_id in ("cron_once", "waiting_flag", "no_way_forward", "scheduler_lease"):
            self.assertEqual(results[check_id].status, "error", check_id)
        self.assertIn("ConnectionError", results["cron_once"].summary)
        self.assertEqual(results["workers_match"].status, "ok")
        self.assertEqual(results["stuck_heartbeats"].status, "ok")

    def test_thresholds_from_env(self):
        settings = SelfCheckSettings.from_env({
            "TS_HARNESS_SELF_CHECK_WINDOW_MINUTES": "60",
            "TS_HARNESS_SELF_CHECK_STRANDED_HOURS": "6",
            "TS_HARNESS_SELF_CHECK_MAX_DESCRIBES": "5",
            "TS_HARNESS_SELF_CHECK_CRON_CLOSE_PAIRS": "oops",
            "CODING_JOB_HEARTBEAT_TIMEOUT_SECONDS": "600",
        })
        self.assertEqual((settings.window_minutes, settings.stranded_hours, settings.max_describes), (60, 6, 5))
        self.assertEqual((settings.cron_close_pairs, settings.heartbeat_seconds), (2, 600))
        memory = FakeMemory()
        run_checks(**_run(memory, settings=settings))
        self.assertEqual(memory.facts_query, {"tenant_id": "default", "window_seconds": 3600, "stranded_seconds": 21600})


class JobTests(unittest.TestCase):
    def setUp(self):
        ops_alerts._local_state.clear()
        self_checks._local_results = {}
        self.memory = FakeMemory()
        self.notifier = mock.Mock()
        self.notifier.post_thread_text.return_value = {"ok": True}
        self.config = SimpleNamespace(budgets=BudgetsConfig(notify_channel="C-OPS"))
        env = mock.patch.dict(os.environ, {"SLACK_BOT_TOKEN": "xoxb-test", "SLACK_OPS_CHANNEL": "", "SLACK_OPS_WEBHOOK_URL": ""})
        env.start()
        self.addCleanup(env.stop)

    def job(self, now=NOW, **kwargs):
        args = _run(self.memory, now=now)
        args.pop("settings")
        args.update(kwargs)
        return harness_self_checks(config=self.config, notifier=self.notifier, settings=SETTINGS,
                                   alert_settings=AlertSettings(), **args)

    def test_raises_once_then_clears(self):
        self.memory.facts["waiting_flag_steps"] = [{"id": "t1", "step_name": "implement", "status": "running", "work_order_id": "WO-1"}]
        first = self.job()
        self.assertEqual(first["violations"], ["waiting_flag:t1"])
        self.assertEqual(first["posted"], 1)
        text = self.notifier.post_thread_text.call_args.kwargs["text"]
        self.assertIn("TS Harness self-checks", text)
        self.assertIn("WO-1 step `implement` is running", text)
        self.assertIn(("ops-alerts", "self-checks"), self.memory.kv)
        self.assertNotIn(("ops-alerts", "state"), self.memory.kv)

        self.assertEqual(self.job(now=NOW + timedelta(minutes=10))["posted"], 0)

        self.memory.facts["waiting_flag_steps"] = []
        cleared = self.job(now=NOW + timedelta(minutes=20))
        self.assertEqual(cleared["lines"], ["Resolved: WO-1 step `implement` no longer carries a stale waiting flag."])

    def test_results_are_recorded_with_the_last_violation(self):
        self.memory.facts["stranded_steps"] = [{"id": "t9", "step_name": "review", "error": "", "updated_at": ago(9000)}]
        self.job()
        self.memory.facts["stranded_steps"] = []
        self.job(now=NOW + timedelta(minutes=10))
        stored, _ = self.memory.kv[("self-checks", "latest")]
        by_id = {c["id"]: c for c in stored["checks"]}
        self.assertEqual(by_id["no_way_forward"]["status"], "ok")
        self.assertEqual(by_id["no_way_forward"]["last_violation"]["at"], NOW.isoformat())
        self.assertIsNone(by_id["waiting_flag"]["last_violation"])
        self.assertEqual(self_checks.latest_results(self.memory), stored)

    def test_a_check_that_errors_keeps_its_alert(self):
        self.memory.facts["waiting_flag_steps"] = [{"id": "t1", "step_name": "implement", "status": "running"}]
        self.job()
        self.memory.fail_facts = True
        later = self.job(now=NOW + timedelta(minutes=10))
        self.assertEqual(later["checks"]["waiting_flag"], "error")
        self.assertEqual(later["lines"], [])
        state, _ = self.memory.kv[("ops-alerts", "self-checks")]
        self.assertIn("waiting_flag:t1", state["active"])

    def test_disabling_a_check_resolves_its_alert(self):
        self.memory.facts["waiting_flag_steps"] = [{"id": "t1", "step_name": "implement", "status": "running"}]
        self.job()
        result = harness_self_checks(**{**_run(self.memory, now=NOW + timedelta(minutes=10)),
                                        "settings": SelfCheckSettings(disabled=frozenset({"waiting_flag"}))},
                                     config=self.config, notifier=self.notifier, alert_settings=AlertSettings())
        self.assertEqual(result["checks"]["waiting_flag"], "disabled")
        self.assertEqual(len(result["lines"]), 1)
        self.assertTrue(result["lines"][0].startswith("Resolved:"))

    def test_without_slack_results_are_still_recorded(self):
        self.config = SimpleNamespace(budgets=BudgetsConfig())
        self.memory.facts["waiting_flag_steps"] = [{"id": "t1", "step_name": "implement", "status": "running"}]
        result = self.job()
        self.assertEqual(result["posted"], 0)
        self.assertIn("no ops channel", result["alerts"])
        self.notifier.post_thread_text.assert_not_called()
        self.assertIn(("self-checks", "latest"), self.memory.kv)

    def test_nothing_but_results_and_alert_state_is_written(self):
        self.memory.facts["waiting_flag_steps"] = [{"id": "t1", "step_name": "implement", "status": "running"}]
        self.job()
        self.assertEqual(set(self.memory.writes), {("self-checks", "latest"), ("ops-alerts", "self-checks")})


class SystemJobRegistrationTests(unittest.TestCase):
    def test_settings_reach_the_runtime_env(self):
        common = (REPO_ROOT / "scripts" / "phases" / "lib" / "common.sh").read_text()
        writer = common[common.index("write_runtime_env_file() {"):common.index("enterprise_assets_commit()")]
        keys = common[common.index("INSTANCE_ENV_KEYS=("):common.index("instance_env_path()")]
        for name in ("TS_HARNESS_SELF_CHECKS_DISABLE", "TS_HARNESS_SELF_CHECK_STRANDED_HOURS", "TS_HARNESS_SELF_CHECK_MAX_DESCRIBES"):
            self.assertIn(f"        {name} \\\n", writer)
            self.assertIn(f"    {name}\n", keys)
        self.assertIn("        CODING_ECS_CLUSTER \\\n", writer)

    def test_dispatch_runs_the_self_checks(self):
        with mock.patch("ts_harness.self_checks.harness_self_checks", return_value={"status": "ok"}) as run:
            self.assertEqual(system_jobs.dispatch_system_job({"handler": "harness_self_checks"}), {"status": "ok"})
        run.assert_called_once_with()

    def test_dispatch_never_raises(self):
        with mock.patch("ts_harness.self_checks.harness_self_checks", side_effect=RuntimeError("boom")):
            self.assertEqual(system_jobs.dispatch_system_job({"handler": "harness_self_checks"}), {"status": "error", "error": "boom"})

    def test_scheduled_every_ten_minutes(self):
        cron = json.loads((REPO_ROOT / "config" / "runtime-cron-jobs.json").read_text())
        [job] = [j for j in cron["jobs"] if j["name"] == "harness-self-checks"]
        self.assertEqual((job["kind"], job["handler"], job["interval_seconds"]), ("system", "harness_self_checks", 600))
        self.assertIn('"handler": "harness_self_checks"', (REPO_ROOT / "scripts" / "phases" / "15-automation-cron.sh").read_text())

    def test_schedule_comes_from_the_scheduler_job_list(self):
        from ts_harness.gateway.scheduler import ScheduledJob

        jobs = [
            ScheduledJob(agent_id="a", kind="system", interval_seconds=60, prompt="", name="s", handler="sweep_coding_jobs"),
            ScheduledJob(agent_id="a", kind="system", interval_seconds=0, prompt="", name="p", handler="start_program",
                         cron="0 9 * * *"),
            ScheduledJob(agent_id="a", kind="heartbeat", interval_seconds=60, prompt=""),
        ]
        scheduler = SimpleNamespace(jobs=jobs, expected_interval_seconds=lambda job, now: 86400.0 if job.cron else job.interval_seconds)
        self.assertEqual(self_checks.scheduler_schedule(NOW, scheduler),
                         {"sweep_coding_jobs": [60.0], "start_program": [86400.0]})


class DescribeOnlyLauncherTests(unittest.TestCase):
    def test_ecs_needs_only_the_cluster(self):
        from ts_harness.coding.launcher import EcsLauncher, describe_only_launcher

        launcher = describe_only_launcher("ecs", {"CODING_ECS_CLUSTER": "coding", "CLOUD_REGION": "us-east-1"})
        self.assertIsInstance(launcher, EcsLauncher)
        launcher._client = mock.Mock()
        launcher._client.describe_tasks.return_value = {"tasks": [{"lastStatus": "RUNNING"}]}
        self.assertEqual(launcher.describe("arn:task/1"), "running")
        launcher._client.describe_tasks.assert_called_once_with(cluster="coding", tasks=["arn:task/1"])
        self.assertIsNone(describe_only_launcher("ecs", {}))
        self.assertIsNone(describe_only_launcher("other", {}))

    def test_local_needs_a_docker_cli(self):
        from ts_harness.coding.launcher import LocalDockerLauncher, describe_only_launcher

        with mock.patch("shutil.which", return_value=None):
            self.assertIsNone(describe_only_launcher("local", {}))
        with mock.patch("shutil.which", return_value="/usr/bin/docker"):
            self.assertIsInstance(describe_only_launcher("local", {}), LocalDockerLauncher)


class CronAuditPayloadTests(unittest.TestCase):
    def test_system_runs_record_the_process_and_forced_runs(self):
        from ts_harness.gateway.server import RuntimeState
        from ts_harness.gateway.service_lease import default_holder

        state = SimpleNamespace(audit=mock.Mock(), metrics=mock.Mock(),
                                config=SimpleNamespace(gateway=SimpleNamespace(default_tenant_id="default")))
        with mock.patch("ts_harness.gateway.system_jobs.dispatch_system_job", return_value={"status": "ok"}):
            RuntimeState._cron_dispatch(state, {"kind": "system", "handler": "check_alerts"})
            RuntimeState._cron_dispatch(state, {"kind": "system", "handler": "check_alerts", "forced": True})
        first, second = [c.kwargs["payload"] for c in state.audit.append.call_args_list]
        self.assertEqual(first["process"], default_holder())
        self.assertNotIn("forced", first)
        self.assertTrue(second["forced"])


def _gateway():
    spec = importlib.util.spec_from_file_location("memory_gateway_self_checks", REPO_ROOT / "scripts" / "memory-gateway.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class ScriptedCursor:
    def __init__(self, results):
        self.results = list(results)
        self.calls = []
        self.current = []

    def execute(self, sql, params=None):
        self.calls.append((" ".join(sql.split()), params))
        self.current = self.results.pop(0) if self.results else []

    def fetchone(self):
        return self.current[0] if self.current else None

    def fetchall(self):
        return list(self.current)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class FactsRouteTests(unittest.TestCase):
    def test_reads_cron_runs_and_steps_without_writing(self):
        from tests.test_workflow_contract import FakeConnection

        cursor = ScriptedCursor([
            [{"now": T0}],
            [{"handler": "check_alerts", "at": T0 - 5, "process": "h:1:a"}],
            [{"id": "t1", "workflow_id": "w1", "step_name": "implement", "status": "running"}],
            [],
        ])
        facts = _gateway().self_check_routes.self_check_facts(FakeConnection(cursor), {"tenant_id": "acme", "window_seconds": 1800, "stranded_seconds": 3600})
        self.assertEqual(facts["cron_runs"], [{"handler": "check_alerts", "at": T0 - 5, "process": "h:1:a"}])
        self.assertEqual(facts["waiting_flag_steps"][0]["id"], "t1")
        sqls = [sql for sql, _ in cursor.calls]
        self.assertTrue(all(sql.lstrip().upper().startswith("SELECT") for sql in sqls))
        self.assertIn("action_type = 'system_cron_job'", sqls[1])
        self.assertIn("'forced'", sqls[1])
        self.assertIn("_awaiting_human_decision' IS NOT NULL", sqls[2])
        self.assertIn("t.wait_token IS NULL", sqls[3])
        self.assertEqual(cursor.calls[3][1], ("acme", 3600, 100))
        with self.assertRaises(ValueError):
            _gateway().self_check_routes.self_check_facts(FakeConnection(ScriptedCursor([])), {"window_seconds": 5})


@requires_pg
class FactsPgTests(PgTestCase):
    def test_finds_stale_flags_and_stranded_steps(self):
        with self.db.connect() as conn, conn.cursor() as cur:
            cur.execute("INSERT INTO workflows (workflow_type, status) VALUES ('deliver_work_order', 'running') RETURNING id")
            wf = str(cur.fetchone()["id"])
            rows = {
                "flag_running": ("running", None, '{"_awaiting_human_decision": {"reason": "x"}}', "0"),
                "flag_coding": ("blocked", "awaiting_external:coding.finished", '{"_awaiting_human_decision": {}}', "0"),
                "flag_decision": ("blocked", "review failed", '{"_awaiting_human_decision": {}}', "0"),
                "stranded_empty": ("blocked", "", "{}", "5 hours"),
                "stranded_coding": ("blocked", "awaiting_external:coding.finished", "{}", "5 hours"),
                "fresh_empty": ("blocked", "", "{}", "0"),
                "github_wait": ("blocked", "awaiting_external:github.merge", "{}", "5 hours"),
            }
            ids = {}
            for name, (status, error, task_input, age) in rows.items():
                cur.execute(
                    "INSERT INTO workflow_tasks (workflow_id, step_name, agent_id, status, error, input, updated_at) "
                    "VALUES (%s, %s, 'dev-agent', %s, %s, %s::jsonb, now() - %s::interval) RETURNING id",
                    (wf, name, status, error, task_input, age),
                )
                ids[name] = str(cur.fetchone()["id"])
            for offset in (0, 2):
                cur.execute(
                    "INSERT INTO runtime_audit_events (event_id, tenant_id, action_type, actor_id, payload, occurred_at) "
                    "VALUES (gen_random_uuid(), 'default', 'system_cron_job', 'scheduler', %s::jsonb, now() - %s * interval '1 second')",
                    (json.dumps({"handler": "sweep_coding_jobs", "process": "h:1:a"}), offset),
                )
            cur.execute(
                "INSERT INTO runtime_audit_events (event_id, tenant_id, action_type, actor_id, payload) "
                "VALUES (gen_random_uuid(), 'default', 'system_cron_job', 'scheduler', '{\"handler\": \"x\", \"forced\": true}')"
            )
            conn.commit()
        with self.db.connect() as conn:
            facts = _gateway().self_check_routes.self_check_facts(conn, {"tenant_id": "default", "window_seconds": 600, "stranded_seconds": 3600})
        self.assertEqual([r["handler"] for r in facts["cron_runs"]], ["sweep_coding_jobs", "sweep_coding_jobs"])
        self.assertEqual({r["step_name"] for r in facts["waiting_flag_steps"]}, {"flag_running", "flag_coding"})
        self.assertEqual({r["step_name"] for r in facts["stranded_steps"]}, {"stranded_empty", "stranded_coding"})


class AdminEndpointTests(unittest.TestCase):
    def setUp(self):
        from starlette.testclient import TestClient

        from ts_harness.gateway import asgi_app
        from ts_harness.gateway.auth import AuthError

        self.granted = {"view"}

        def require_admin(runtime, auth, permission="edit_config"):
            if permission not in self.granted:
                raise AuthError(f"missing permission {permission}", 403)

        patches = [
            mock.patch.object(asgi_app, "get_runtime", return_value=mock.MagicMock()),
            mock.patch.object(asgi_app, "_auth", return_value=mock.MagicMock(actor_id="u-1", tenant_id="default")),
            mock.patch.object(asgi_app, "_check_origin", return_value=None),
            mock.patch.object(asgi_app, "_require_admin", side_effect=require_admin),
        ]
        for item in patches:
            item.start()
            self.addCleanup(item.stop)
        self.client = TestClient(asgi_app.app)

    def test_lists_every_check_without_evidence(self):
        stored = {
            "checked_at": NOW.isoformat(),
            "checks": [{"id": "waiting_flag", "title": "x", "status": "violation", "summary": "1 moving step(s) still carry a waiting flag.",
                        "evidence": [{"work_order_id": "WO-1"}], "last_violation": {"at": NOW.isoformat(), "summary": "1"}}],
        }
        with mock.patch("ts_harness.self_checks.latest_results", return_value=stored):
            response = self.client.get("/admin/self-checks")
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual([c["id"] for c in body["checks"]], list(CHECK_IDS))
        by_id = {c["id"]: c for c in body["checks"]}
        self.assertEqual(by_id["waiting_flag"]["status"], "violation")
        self.assertEqual(by_id["cron_once"]["status"], "pending")
        self.assertNotIn("WO-1", response.text)

    def test_needs_view(self):
        self.granted = set()
        self.assertEqual(self.client.get("/admin/self-checks").status_code, 403)


if __name__ == "__main__":
    unittest.main()
