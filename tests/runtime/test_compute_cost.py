"""Compute cost of coding workers: size x minutes x price, totals per ticket and program, budgets."""

from __future__ import annotations

import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

from tests.pg_support import PgTestCase, requires_pg

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "scripts"))

from memory_routes import budgets, coding_jobs  # noqa: E402
from memory_routes import compute_cost as cc  # noqa: E402

from ts_harness.config import schema  # noqa: E402
from ts_harness.gateway.budgets_bff import PROGRAM_FIELDS, program_budget_admin  # noqa: E402
from ts_harness.workflows import ticket_story  # noqa: E402

START = datetime(2026, 11, 2, 10, 0, tzinfo=timezone.utc)
SPEC = {"spec_version": 1, "repo_url": "https://github.com/org/web", "base_branch": "main", "work_order_id": "PROJ-12"}


def job(minutes: float, *, launcher: str = "ecs", worker: dict | None = None, **extra):
    return {
        "launcher": launcher,
        "started_at": START.isoformat(),
        "finished_at": (START + timedelta(minutes=minutes)).isoformat(),
        "result": {"worker": worker} if worker else {},
        **extra,
    }


class ComputeCostTests(unittest.TestCase):
    def test_defaults_are_fargate_list_prices_on_the_reported_size(self):
        detail = cc.compute_cost(job(30, worker={"cpus": 2, "memory_mb": 4096}))
        # 0.5 h x (2 x 0.04048 + 4 x 0.004445)
        self.assertAlmostEqual(detail["cost_usd"], 0.0494, places=4)
        self.assertEqual((detail["cpus"], detail["memory_mb"], detail["size_source"]), (2.0, 4096, "worker"))
        self.assertEqual((detail["seconds"], detail["queued_seconds"], detail["pricing"]), (1800, 0, "cloud"))
        self.assertEqual((detail["price_vcpu_hour"], detail["price_gb_hour"]), (0.04048, 0.004445))

    def test_configured_prices_override_the_defaults(self):
        detail = cc.compute_cost(job(60, worker={"cpus": 4, "memory_mb": 8192}), {"vcpu_hour": 0.1, "gb_hour": 0.01})
        self.assertAlmostEqual(detail["cost_usd"], 4 * 0.1 + 8 * 0.01, places=4)

    def test_local_workers_cost_nothing_unless_priced(self):
        self.assertEqual(cc.compute_cost(job(60, launcher="local"))["cost_usd"], 0.0)
        priced = cc.compute_cost(job(60, launcher="local"), {"local_vcpu_hour": 0.02, "local_gb_hour": 0.0})
        self.assertAlmostEqual(priced["cost_usd"], 2 * 0.02, places=4)  # LocalDockerConfig default 2 CPUs
        self.assertEqual(priced["pricing"], "local")

    def test_size_falls_back_to_the_job_then_the_install_default(self):
        sized = cc.worker_size({"launcher": "ecs", "worker_cpu": 4096, "worker_memory_mb": 8192, "result": {}})
        self.assertEqual((sized["cpus"], sized["memory_mb"], sized["size_source"]), (4.0, 8192, "job"))
        mixed = cc.worker_size({"launcher": "ecs", "worker_memory_mb": 6144, "result": {"worker": {"cpus": 2}}})
        self.assertEqual((mixed["cpus"], mixed["memory_mb"]), (2.0, 6144))
        self.assertEqual(mixed["size_source"], "cpu: worker, memory: job")
        self.assertEqual(cc.worker_size({"launcher": "ecs"})["memory_mb"], 4096)
        self.assertEqual(cc.worker_size({"launcher": "local"})["memory_mb"], 2048)
        preset = cc.worker_size({"launcher": "ecs"}, {"CODING_WORKER_SIZE": "large"})
        self.assertEqual((preset["cpus"], preset["memory_mb"]), (4.0, 8192))
        explicit = cc.worker_size({"launcher": "local"}, {"CODING_WORKER_CPUS": "3", "CODING_WORKER_MEMORY": "6g"})
        self.assertEqual((explicit["cpus"], explicit["memory_mb"]), (3.0, 6144))

    def test_cloud_bills_at_least_a_minute_and_a_job_that_never_started_costs_nothing(self):
        short = cc.compute_cost(job(0.25, worker={"cpus": 2, "memory_mb": 4096}))
        self.assertEqual((short["seconds"], short["billed_seconds"]), (15, 60))
        never = cc.compute_cost({"launcher": "ecs", "started_at": None, "finished_at": START.isoformat()})
        self.assertEqual((never["cost_usd"], never["seconds"], never["billed_seconds"]), (0.0, 0, 0))

    def test_runtime_defaults_match_the_memory_api(self):
        self.assertEqual((schema.FARGATE_VCPU_HOUR, schema.FARGATE_GB_HOUR), (cc.FARGATE_VCPU_HOUR, cc.FARGATE_GB_HOUR))
        self.assertEqual(schema.ComputePricingConfig().payload(), cc.pricing_from_settings(None))

    def test_config_block_and_env_overrides(self):
        parsed = schema.parse_compute_pricing({"vcpu_hour": 0.05, "include_in_budgets": False}, {})
        self.assertEqual((parsed.vcpu_hour, parsed.gb_hour, parsed.include_in_budgets), (0.05, 0.004445, False))
        env = {"TS_HARNESS_PRICE_VCPU_HOUR": "0.07", "TS_HARNESS_LOCAL_PRICE_GB_HOUR": "0.001",
               "TS_HARNESS_COMPUTE_IN_BUDGETS": "off"}
        parsed = schema.parse_compute_pricing({"vcpu_hour": 0.05}, env)
        self.assertEqual((parsed.vcpu_hour, parsed.local_gb_hour, parsed.include_in_budgets), (0.07, 0.001, False))
        with self.assertRaises(ValueError):
            schema.parse_compute_pricing({"gb_hour": -1}, {})
        with self.assertRaises(ValueError):
            schema.parse_compute_pricing({}, {"TS_HARNESS_PRICE_GB_HOUR": "cheap"})
        budgets_config = schema.parse_budgets({}, {"local_vcpu_hour": 0.01}, {})
        self.assertEqual(budgets_config.settings_payload()["compute_pricing"]["local_vcpu_hour"], 0.01)
        self.assertTrue(budgets_config.settings_payload()["compute_pricing"]["include_in_budgets"])


class TicketStoryCostTests(unittest.TestCase):
    def story(self, jobs):
        tasks = [{"id": "t1", "workflow_id": "wf", "step_name": "deliver_work_order", "agent_id": "dev-agent",
                  "status": "succeeded", "created_at": START.isoformat(), "claimed_at": START.isoformat(),
                  "completed_at": (START + timedelta(minutes=40)).isoformat()}]
        memory = SimpleNamespace(list_coding_jobs=lambda **_: jobs)
        return ticket_story.ticket_story(memory, {"id": "wf", "tasks": tasks}, now=START + timedelta(hours=1))

    def test_run_and_ticket_show_model_compute_and_total(self):
        compute = {"cost_usd": 0.0494, "cpus": 2.0, "memory_mb": 4096, "seconds": 1800, "billed_seconds": 1800,
                   "size_source": "worker", "launcher": "ecs", "pricing": "cloud", "price_vcpu_hour": 0.04048,
                   "price_gb_hour": 0.004445, "note": "Estimate"}
        jobs = [
            {"id": "j1", "task_id": "t1", "status": "succeeded", "created_at": START.isoformat(),
             "started_at": START.isoformat(), "finished_at": (START + timedelta(minutes=30)).isoformat(),
             "result": {"ok": True, "usage": [{"model": "m", "cost_usd": 1.25}]},
             "compute_cost_usd": 0.0494, "compute": compute},
            {"id": "j2", "task_id": "t1", "status": "failed", "created_at": (START + timedelta(minutes=31)).isoformat(),
             "result": {"ok": False, "usage": [{"model": "m", "cost_usd": 0.5}]}},
        ]
        story = self.story(jobs)
        runs = [e for e in story["events"] if e["kind"] == "coding"]
        self.assertEqual((runs[0]["model_cost_usd"], runs[0]["compute_cost_usd"], runs[0]["total_cost_usd"]), (1.25, 0.0494, 1.3))
        self.assertEqual(runs[0]["compute"]["memory_mb"], 4096)
        self.assertEqual(runs[0]["cost_usd"], 1.25)  # unchanged meaning: the model cost
        self.assertIsNone(runs[1]["compute_cost_usd"])  # older jobs carry no compute
        self.assertEqual((story["model_cost_usd"], story["compute_cost_usd"], story["total_cost_usd"]), (1.75, 0.05, 1.8))
        self.assertEqual((story["cost_usd"], story["compute_minutes"], story["compute_runs"]), (1.75, 30.0, 1))


class BffFieldTests(unittest.TestCase):
    def test_program_budget_carries_the_model_and_compute_parts(self):
        self.assertTrue({"model_spent_usd", "compute_spent_usd", "compute_in_budgets"} <= set(PROGRAM_FIELDS))
        program = {"budget_usd": 10.0, "spent_usd": 3.0, "model_spent_usd": 2.0, "compute_spent_usd": 1.0,
                   "compute_in_budgets": True, "status": "ok"}
        memory = SimpleNamespace(get_program_budget=lambda _id: {"tenant_id": "default", "team": None, "program": program})
        auth = SimpleNamespace(is_service=True, tenant_id="default", teams=[])
        payload = program_budget_admin(memory, auth, SimpleNamespace(), "p1")
        self.assertEqual((payload["program"]["model_spent_usd"], payload["program"]["compute_spent_usd"]), (2.0, 1.0))
        self.assertTrue(payload["program"]["compute_in_budgets"])


class _Pg(PgTestCase):
    def setUp(self):
        with self.db.connect() as conn:
            for table in ("coding_jobs", "workflow_tasks", "workflows", "llm_usage", "program_budget_alerts",
                          "team_budget_alerts", "budget_settings", "projects", "delivery_programs", "teams"):
                conn.execute(f"DELETE FROM {table}")
            conn.commit()

    def call(self, fn, *args):
        with self.db.connect() as conn:
            return fn(conn, *args)

    def program(self) -> str:
        with self.db.connect() as conn:
            row = conn.execute(
                "INSERT INTO delivery_programs (summary, display_name, entry_phase, current_phase) "
                "VALUES ('p', 'Checkout', 'prd', 'prd') RETURNING id"
            ).fetchone()
            conn.commit()
        return str(row["id"])

    def team_task(self, program: str) -> tuple[str, str, str]:
        with self.db.connect() as conn:
            team = conn.execute("INSERT INTO teams (slug, display_name) VALUES ('web', 'Web') RETURNING id").fetchone()["id"]
            wf = conn.execute("INSERT INTO workflows (workflow_type, program_id) VALUES ('deliver_work_order', %s) RETURNING id",
                              (program,)).fetchone()["id"]
            task = conn.execute(
                "INSERT INTO workflow_tasks (workflow_id, step_name, agent_id, team_id) VALUES (%s, 's', 'dev-agent', %s) RETURNING id",
                (wf, team),
            ).fetchone()["id"]
            conn.commit()
        return str(team), str(wf), str(task)

    def running_job(self, wf: str, task: str, *, launcher: str = "ecs", minutes: int = 30) -> str:
        created = self.call(coding_jobs.create_coding_job, {"spec": SPEC, "workflow_id": wf, "task_id": task})
        with self.db.connect() as conn:
            conn.execute(
                "UPDATE coding_jobs SET status = 'running', launcher = %s, started_at = now() - make_interval(mins => %s) WHERE id = %s",
                (launcher, minutes, created["id"]),
            )
            conn.commit()
        return created["id"]

    def finish(self, job_id: str, worker: dict | None = None) -> dict:
        result = {"ok": True, "worker": worker or {"cpus": 2, "memory_mb": 4096}}
        return self.call(coding_jobs.complete_coding_job, job_id, {"result": result})


@requires_pg
class RecordedComputeTests(_Pg):
    def test_a_finished_job_records_its_compute_cost_team_and_program(self):
        program = self.program()
        team, wf, task = self.team_task(program)
        job_id = self.running_job(wf, task)
        finished = self.finish(job_id)
        self.assertAlmostEqual(finished["compute_cost_usd"], 0.0494, places=3)
        self.assertEqual((finished["compute"]["cpus"], finished["compute"]["memory_mb"]), (2.0, 4096))
        with self.db.connect() as conn:
            row = conn.execute("SELECT compute_team_id, compute_program_id FROM coding_jobs WHERE id = %s", (job_id,)).fetchone()
        self.assertEqual((row["compute_team_id"], row["compute_program_id"]), (team, program))
        listed = self.call(coding_jobs.list_coding_jobs, {"workflow_id": wf})
        jobs = listed["jobs"] if isinstance(listed, dict) else listed
        self.assertAlmostEqual(jobs[0]["compute_cost_usd"], 0.0494, places=3)

    def test_configured_prices_and_local_launcher(self):
        program = self.program()
        _, wf, task = self.team_task(program)
        self.call(budgets.put_budget_settings, {"compute_pricing": {"vcpu_hour": 0.1, "gb_hour": 0, "local_vcpu_hour": 0}})
        cloud = self.finish(self.running_job(wf, task, minutes=60))
        self.assertAlmostEqual(cloud["compute_cost_usd"], 0.2, places=2)
        local = self.finish(self.running_job(wf, task, launcher="local", minutes=60))
        self.assertEqual(local["compute_cost_usd"], 0.0)

    def test_cancelled_and_lost_jobs_record_what_they_ran(self):
        program = self.program()
        _, wf, task = self.team_task(program)
        job_id = self.running_job(wf, task, minutes=10)
        cancelled = self.call(coding_jobs.cancel_coding_jobs, {"job_ids": [job_id]})["cancelled"][0]
        self.assertGreater(cancelled["compute_cost_usd"], 0)

    def test_program_and_team_spend_include_compute_unless_excluded(self):
        program = self.program()
        team, wf, task = self.team_task(program)
        with self.db.connect() as conn:
            conn.execute("INSERT INTO llm_usage (program_id, team_id, provider, model, cost_usd) VALUES (%s, %s, 'a', 'm', 2)",
                         (program, team))
            conn.commit()
        self.call(budgets.put_budget_settings, {"program_default_usd": 10, "compute_pricing": {"vcpu_hour": 1, "gb_hour": 0}})
        self.finish(self.running_job(wf, task, minutes=60))  # 2 vCPU x 1 h x 1.0 = 2.00
        status = self.call(budgets.program_budget, program)
        self.assertEqual((status["spent_usd"], status["model_spent_usd"], status["compute_spent_usd"]), (4.0, 2.0, 2.0))
        self.assertTrue(status["compute_in_budgets"])
        self.assertEqual(status["spent_month_usd"], 4.0)
        web = self.call(budgets.list_team_budgets, {})["teams"][0]
        self.assertEqual((web["spent_usd"], web["model_spent_usd"], web["compute_spent_usd"]), (4.0, 2.0, 2.0))
        self.call(budgets.put_budget_settings, {"program_default_usd": 10,
                                                "compute_pricing": {"vcpu_hour": 1, "gb_hour": 0, "include_in_budgets": False}})
        status = self.call(budgets.program_budget, program)
        self.assertEqual((status["spent_usd"], status["compute_spent_usd"], status["compute_in_budgets"]), (2.0, 2.0, False))
        web = self.call(budgets.list_team_budgets, {})["teams"][0]
        self.assertEqual((web["spent_usd"], web["model_spent_usd"], web["compute_spent_usd"]), (2.0, 2.0, 2.0))

    def test_compute_can_reach_a_stop_budget(self):
        program = self.program()
        _, wf, task = self.team_task(program)
        self.call(budgets.put_budget_settings, {"program_default_usd": 1, "program_action": "stop",
                                                "compute_pricing": {"vcpu_hour": 1, "gb_hour": 0}})
        self.finish(self.running_job(wf, task, minutes=60))
        self.assertEqual(self.call(budgets.program_budget, program)["status"], "reached")

    def test_settings_validate_prices(self):
        with self.assertRaises(ValueError):
            self.call(budgets.put_budget_settings, {"compute_pricing": {"vcpu_hour": -1}})
        saved = self.call(budgets.put_budget_settings, {})
        self.assertEqual(saved["compute_pricing"], cc.pricing_from_settings(None))


if __name__ == "__main__":
    unittest.main()
