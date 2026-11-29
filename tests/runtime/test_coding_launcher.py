"""LocalDockerLauncher commands and the launcher tick."""

from __future__ import annotations

import subprocess
import threading
import unittest
import unittest.mock

from ts_harness.coding import launcher as launcher_mod
from ts_harness.coding.launcher import LaunchError, LocalDockerConfig, LocalDockerLauncher, launcher_tick, worker_env_names

JOB = {"id": "6f1c1f9e-1111-4222-8333-444455556666"}


class FakeDocker:
    def __init__(self, *, run_rc=0, status="running"):
        self.calls = []
        self.run_rc = run_rc
        self.status = status

    def __call__(self, cmd, **kwargs):
        self.calls.append((cmd, kwargs))
        if cmd[:2] == ["docker", "run"]:
            return subprocess.CompletedProcess(cmd, self.run_rc, stdout="abc123\n", stderr="no such image")
        if cmd[:2] == ["docker", "inspect"]:
            rc = 0 if self.status != "missing" else 1
            return subprocess.CompletedProcess(cmd, rc, stdout=f"{self.status}\n", stderr="")
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")


ENV = {"GITHUB_TOKEN": "ghp_x", "ANTHROPIC_API_KEY": "sk", "CODING_BACKEND_MODEL": "m", "SLACK_BOT_TOKEN": "xoxb", "CODING_WORKER_ENV": "EXTRA_KEY", "EXTRA_KEY": "v", "EMPTY_KEY": ""}


class LocalDockerLauncherTests(unittest.TestCase):
    def test_worker_env_is_an_allowlist_of_names(self):
        self.assertEqual(worker_env_names(ENV), ["ANTHROPIC_API_KEY", "CODING_BACKEND_MODEL", "EXTRA_KEY", "GITHUB_TOKEN"])

    def test_start_runs_a_limited_labelled_container_without_secrets_in_argv(self):
        docker = FakeDocker()
        cfg = LocalDockerConfig(image="worker:1", network="container:abc", config_host_path="/data/rt.yaml")
        ref = LocalDockerLauncher(cfg, run=docker, environ=ENV).start(JOB, "cj1.token")
        self.assertEqual(ref, "abc123")
        cmd, kwargs = next(call for call in docker.calls if call[0][:2] == ["docker", "run"])
        joined = " ".join(cmd)
        for expected in (
            "--rm", "--label ts-harness.coding-job=" + JOB["id"], "--cpus 2", "--memory 2g", "--pids-limit 2048",
            "--network container:abc", "-v /data/rt.yaml:/config/ts-harness-runtime.yaml:ro", "-e JOB_TOKEN ", "-e GITHUB_TOKEN",
        ):
            self.assertIn(expected, joined)
        self.assertEqual(cmd[-1], "worker:1")
        self.assertNotIn("ghp_x", joined)
        self.assertNotIn("cj1.token", joined)
        self.assertNotIn("SLACK_BOT_TOKEN", joined)
        self.assertEqual(kwargs["env"]["JOB_TOKEN"], "cj1.token")

    def test_a_job_waits_until_its_memory_fits(self):
        class Busy(FakeDocker):
            def __call__(self, cmd, **kwargs):
                if cmd[:2] == ["docker", "ps"]:
                    self.calls.append((cmd, kwargs))
                    return subprocess.CompletedProcess(cmd, 0, stdout="c1\n", stderr="")
                if cmd[:3] == ["docker", "inspect", "-f"] and "HostConfig" in cmd[3]:
                    self.calls.append((cmd, kwargs))
                    return subprocess.CompletedProcess(cmd, 0, stdout=f"{2 * 2**30}\n", stderr="")
                return super().__call__(cmd, **kwargs)

        launcher = LocalDockerLauncher(LocalDockerConfig(), run=Busy(), environ={})
        with unittest.mock.patch.object(launcher_mod, "host_memory_bytes", return_value=7 * 2**30):
            with self.assertRaisesRegex(launcher_mod.CapacityError, "waiting for memory: 4096 MB wanted, 2048 MB in use"):
                launcher.start({**JOB, "worker_memory_mb": 4096}, "t")
            self.assertEqual(launcher.start(JOB, "t"), "abc123")  # a 2 GB job still fits

    def test_start_failure_raises_with_stderr(self):
        with self.assertRaisesRegex(LaunchError, "no such image"):
            LocalDockerLauncher(LocalDockerConfig(), run=FakeDocker(run_rc=1), environ={}).start(JOB, "t")

    def test_a_tickets_jobs_share_a_named_workspace_volume(self):
        job = {**JOB, "workflow_id": "wf-1", "work_order_id": "PROJ-6", "repo_url": "https://github.com/acme/api", "tenant_id": "default"}
        docker = FakeDocker()
        LocalDockerLauncher(LocalDockerConfig(), run=docker, environ={}).start(job, "t")
        volume = launcher_mod.workspace_volume(job, {})
        self.assertTrue(volume.startswith("ts-coding-ws-"))
        self.assertEqual(volume, launcher_mod.workspace_volume({**job, "id": "another-job"}, {}))
        self.assertNotEqual(volume, launcher_mod.workspace_volume({**job, "workflow_id": "wf-2"}, {}))
        create = next(cmd for cmd, _ in docker.calls if cmd[:3] == ["docker", "volume", "create"])
        self.assertEqual(create[-1], volume)
        run = next(cmd for cmd, _ in docker.calls if cmd[:2] == ["docker", "run"])
        self.assertIn(f"type=volume,src={volume},dst=/workspace", run)
        # Off, or a job with no delivery workflow: a fresh anonymous volume as before.
        self.assertEqual(launcher_mod.workspace_volume(job, {"CODING_WORKSPACE_REUSE": "off"}), "")
        self.assertIn("type=volume,dst=/workspace", LocalDockerLauncher(LocalDockerConfig(), run=FakeDocker(), environ={}).command(JOB))

    def test_old_workspaces_are_pruned_hourly(self):
        class Volumes(FakeDocker):
            def __call__(self, cmd, **kwargs):
                self.calls.append((cmd, kwargs))
                if cmd[:3] == ["docker", "volume", "ls"]:
                    return subprocess.CompletedProcess(cmd, 0, stdout="ts-coding-ws-old\nts-coding-ws-new\n", stderr="")
                if cmd[:3] == ["docker", "volume", "inspect"]:
                    return subprocess.CompletedProcess(
                        cmd, 0, stdout="ts-coding-ws-old 2026-11-01T00:00:00Z\nts-coding-ws-new 2026-11-21T23:00:00Z\n", stderr="")
                return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

        from datetime import datetime, timezone

        now = datetime(2026, 11, 22, tzinfo=timezone.utc).timestamp()
        docker = Volumes()
        launcher = LocalDockerLauncher(LocalDockerConfig(), run=docker, environ={})
        self.assertEqual(launcher.prune_workspaces(now=now), ["ts-coding-ws-old"])
        self.assertIn(["docker", "volume", "rm", "ts-coding-ws-old"], [cmd for cmd, _ in docker.calls])
        self.assertEqual(launcher.prune_workspaces(now=now + 60), [])

    def test_describe_and_stop(self):
        docker = FakeDocker(status="missing")
        launcher = LocalDockerLauncher(LocalDockerConfig(), run=docker, environ={})
        self.assertEqual(launcher.describe("abc"), "missing")
        launcher.stop("abc")
        self.assertEqual(docker.calls[-1][0], ["docker", "stop", "-t", "10", "abc"])

    def test_config_from_env_resolves_auto_network(self):
        cfg = LocalDockerConfig.from_env({"CODING_WORKER_NETWORK": "auto", "CODING_WORKER_IMAGE": "img", "MEMORY_API_URL": "http://m"})
        self.assertTrue(cfg.network.startswith("container:"))
        self.assertEqual((cfg.image, cfg.memory_api_url), ("img", "http://m"))

    def test_build_launcher_rejects_unknown_kind(self):
        with self.assertRaises(ValueError):
            launcher_mod.build_launcher({"CODING_LAUNCHER": "k8s"})


class FakeMemory:
    def __init__(self, jobs=None, finished=None):
        self.jobs = jobs or []
        self.finished = finished or []
        self.launches = []
        self.claims = []
        self.lease_calls = 0

    def claim_coding_jobs(self, *, launcher, max_running, quotas=None):
        self.claims.append((launcher, max_running))
        jobs, self.jobs = self.jobs, []
        return {"jobs": jobs}

    def record_coding_job_launch(self, job_id, *, runner_ref="", error="", retryable=False):
        self.launches.append((job_id, runner_ref, error) + (("retry",) if retryable else ()))

    def list_coding_jobs(self, **kwargs):
        self.list_calls = getattr(self, "list_calls", []) + [kwargs]
        wanted = set(str(kwargs.get("status") or "").split(","))
        return [job for job in self.finished if job.get("status") in wanted]

    def acquire_service_lease(self, name, *, holder, ttl_seconds):
        self.lease_calls += 1
        return {"leader": True}


class FakeLauncher:
    name = "local"

    def __init__(self, fail_ids=(), running=()):
        self.fail_ids = set(fail_ids)
        self.running = set(running)
        self.started = []
        self.stopped = []

    def start(self, job, token):
        if job["id"] in self.fail_ids:
            raise LaunchError("boom")
        self.started.append((job["id"], token))
        return f"c-{job['id']}"

    def stop(self, ref):
        self.stopped.append(ref)

    def describe(self, ref):
        return "running" if ref in self.running else "exited"


class LauncherTickTests(unittest.TestCase):
    def test_starts_jobs_records_refs_and_reports_failures(self):
        memory = FakeMemory(jobs=[{"id": "a", "token": "ta"}, {"id": "b", "token": "tb"}])
        launcher = FakeLauncher(fail_ids={"b"})
        result = launcher_tick(memory, launcher, max_running=3)
        self.assertEqual(result["started"], ["a"])
        self.assertEqual(result["failed"], ["b"])
        self.assertEqual(launcher.started, [("a", "ta")])
        self.assertEqual(memory.launches, [("a", "c-a", ""), ("b", "", "boom")])
        self.assertEqual(memory.claims, [("local", 3)])

    def test_stops_running_workers_of_cancelled_or_lost_jobs(self):
        finished = [
            {"id": "x", "status": "cancelled", "runner_ref": "c-x", "launcher": "local"},
            {"id": "y", "status": "lost", "runner_ref": "c-y", "launcher": "local"},
            {"id": "z", "status": "lost", "runner_ref": "c-z", "launcher": "ecs"},
            {"id": "w", "status": "cancelled", "runner_ref": "", "launcher": "local"},
        ]
        memory = FakeMemory(finished=finished)
        launcher = FakeLauncher(running={"c-x", "c-z"})
        result = launcher_tick(memory, launcher, max_running=3)
        self.assertEqual(result["stopped"], ["x"])
        self.assertEqual(launcher.stopped, ["c-x"])
        cancelled = next(c for c in memory.list_calls if c["status"] == "cancelled,lost")
        self.assertEqual(cancelled["finished_within"], 168 * 3600)  # a week, not an hour

    def test_a_week_old_lost_job_whose_worker_still_runs_is_stopped(self):
        # The launcher was down or held for hours: the old one-hour window missed these.
        memory = FakeMemory(finished=[{"id": "old", "status": "lost", "runner_ref": "c-old", "launcher": "local",
                                       "finished_at": "2026-01-01T00:00:00+00:00"}])
        launcher = FakeLauncher(running={"c-old"})
        self.assertEqual(launcher_tick(memory, launcher, max_running=3)["stopped"], ["old"])

    def test_a_finished_job_whose_worker_did_not_exit_is_stopped_after_the_grace(self):
        from datetime import datetime, timedelta, timezone

        now = datetime.now(timezone.utc)
        finished = [
            {"id": "hung", "status": "succeeded", "runner_ref": "c-hung", "launcher": "local",
             "finished_at": (now - timedelta(minutes=20)).isoformat()},
            {"id": "fresh", "status": "failed", "runner_ref": "c-fresh", "launcher": "local",
             "finished_at": (now - timedelta(minutes=2)).isoformat()},
        ]
        launcher = FakeLauncher(running={"c-hung", "c-fresh"})
        result = launcher_tick(FakeMemory(finished=finished), launcher, max_running=3)
        self.assertEqual(result["stopped"], ["hung"])  # the fresh one may still be exiting

    def test_a_worker_running_past_the_time_limit_is_stopped(self):
        from datetime import datetime, timedelta, timezone

        now = datetime.now(timezone.utc)
        running = [
            {"id": "long", "status": "running", "runner_ref": "c-long", "launcher": "local",
             "started_at": (now - timedelta(hours=6)).isoformat()},
            {"id": "ok", "status": "running", "runner_ref": "c-ok", "launcher": "local",
             "started_at": (now - timedelta(hours=1)).isoformat()},
        ]
        launcher = FakeLauncher(running={"c-long", "c-ok"})
        with unittest.mock.patch.dict("os.environ", {"CODING_JOB_MAX_RUNTIME_SECONDS": str(4 * 3600)}):
            result = launcher_tick(FakeMemory(finished=running), launcher, max_running=3)
        self.assertEqual(result["stopped"], ["long"])

    def test_a_worker_found_gone_is_looked_up_once(self):
        from ts_harness.coding import launcher as launcher_mod

        launcher_mod._confirmed_gone.pop("local", None)
        memory = FakeMemory(finished=[{"id": "x", "status": "cancelled", "runner_ref": "c-x", "launcher": "local"}])
        launcher = FakeLauncher()
        looked: list[str] = []
        launcher.describe = lambda ref: looked.append(ref) or "exited"
        launcher_tick(memory, launcher, max_running=3)
        launcher_tick(memory, launcher, max_running=3)
        self.assertEqual(looked, ["c-x"])
        launcher_mod._confirmed_gone.pop("local", None)

    def test_loop_ticks_only_while_holding_the_lease(self):
        memory = FakeMemory()
        memory.acquire_service_lease = lambda name, **kw: {"leader": False}
        stop = threading.Event()
        ticks = []
        original = launcher_mod.launcher_tick
        launcher_mod.launcher_tick = lambda *a, **k: ticks.append(1) or {}
        try:
            stop.set()
            launcher_mod.run_launcher_loop(memory, FakeLauncher(), max_running=1, holder="h", stop=stop)
            stop.clear()
            calls = []

            def lease(name, **kw):
                calls.append(name)
                stop.set()
                return {"leader": True}

            memory.acquire_service_lease = lease
            launcher_mod.run_launcher_loop(memory, FakeLauncher(), max_running=1, holder="h", stop=stop, interval_seconds=0)
        finally:
            launcher_mod.launcher_tick = original
        self.assertEqual(calls, ["coding-launcher"])
        self.assertEqual(ticks, [1])


if __name__ == "__main__":
    unittest.main()


class CodingScheduleTests(unittest.TestCase):
    def test_defaults_without_config(self):
        quotas, global_limit = launcher_mod.coding_schedule({})
        self.assertEqual(quotas, {"per_user": 2, "per_program": 3, "per_team": 8})
        self.assertIsNone(global_limit)

    def test_reads_runtime_config_and_env_overrides(self):
        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "runtime.yaml"
            path.write_text("scheduling:\n  coding:\n    per_user: 1\n    per_team: 0\n    global: 12\n")
            quotas, global_limit = launcher_mod.coding_schedule(
                {"TS_HARNESS_CONFIG": str(path), "CODING_QUOTA_PER_PROGRAM": "5"}
            )
        self.assertEqual(quotas, {"per_user": 1, "per_program": 5, "per_team": 0})
        self.assertEqual(global_limit, 12)

    def test_invalid_config_values_are_rejected(self):
        from ts_harness.config.schema import parse_scheduling

        with self.assertRaisesRegex(ValueError, "per_user"):
            parse_scheduling({"coding": {"per_user": -1}})

    def test_tick_passes_quotas_to_the_claim(self):
        memory = unittest.mock.MagicMock()
        memory.claim_coding_jobs.return_value = {"jobs": []}
        memory.list_coding_jobs.return_value = []
        launcher_tick(memory, unittest.mock.MagicMock(name="local"), max_running=4, quotas={"per_user": 2})
        self.assertEqual(memory.claim_coding_jobs.call_args.kwargs["quotas"], {"per_user": 2})
