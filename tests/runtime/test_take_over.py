"""The Inbox's "Take over locally" panel: branch, PR, commands, findings, work order; never secrets."""

from __future__ import annotations

import json
import unittest
from types import SimpleNamespace
from unittest import mock

from starlette.testclient import TestClient

from ts_harness.gateway import asgi_app
from ts_harness.workflows import take_over as tk
from ts_harness.workflows.work_order_waves import HUMAN_DECISION_KEY

VERIFICATION = {
    "install_commands": ["npm ci"],
    "checks": [
        {"check": "unit", "command": "/work/repo/node_modules/.bin/vitest run", "exit_code": 1},
        {"check": "typecheck", "command": "npx tsc --noEmit", "exit_code": 0},
        {"check": "lint", "command": "npx tsc --noEmit", "exit_code": 0},
        {"check": "bdd", "command": "/opt/venv/bin/python3.12 -m pytest tests/bdd", "exit_code": 0},
    ],
}


def workflow(**review_output):
    tasks = [
        {"id": "code", "workflow_id": "wf-1", "step_name": "deliver_work_order", "agent_id": "dev-agent", "status": "succeeded",
         "updated_at": "2026-11-02T10:30:00+00:00",
         "input": {"repo_url": "https://github.com/org/web", "base_branch": "main", "work_order_id": "PROJ-12",
                   "work_order_body": "## PROJ-12\nAdd the empty state."},
         "output": {"pr_url": "https://github.com/org/web/pull/7", "branch": "ts/proj-12"}},
        {"id": "review", "workflow_id": "wf-1", "step_name": "finalize_code_review", "agent_id": "orchestrator",
         "status": "blocked", "updated_at": "2026-11-02T11:00:00+00:00", "error": "code_review_blocked: 1 blocking findings",
         "input": {HUMAN_DECISION_KEY: {"reason": "revision_limit", "since": "2026-11-02T11:00:00+00:00"}},
         "output": review_output or {"findings": [
             {"severity": "blocker", "category": "correctness", "file": "src/list.tsx", "line": 12, "message": "Empty list crashes"},
             {"severity": "minor", "category": "style", "message": "Rename the helper"},
         ]}},
    ]
    return {"id": "wf-1", "tenant_id": "default", "tasks": tasks}


def jobs():
    return [
        {"id": "j1", "created_at": "2026-11-02T10:00:00+00:00", "repo_url": "https://x-access-token:ghs_abcdefghijklmnopqrstuvwxyz0123@github.com/org/web",
         "base_branch": "main", "result": {"ok": True, "branch": "ts/proj-12", "pr_url": "https://github.com/org/web/pull/7",
                                           "head_sha": "abc123", "verification": VERIFICATION}},
    ]


class TakeOverTests(unittest.TestCase):
    def build(self, wf=None, job_list=None, decisions=("retry", "revise", "accept", "stop")):
        memory = SimpleNamespace(list_coding_jobs=lambda **_: list(job_list if job_list is not None else jobs()))
        with mock.patch("ts_harness.workflows.human_decisions.stuck_summary", return_value={"decisions": list(decisions)}), \
                mock.patch("ts_harness.workflows.engine.get_workflow_engine", return_value=mock.Mock()):
            return tk.take_over(memory, wf or workflow(), task_id="review")

    def test_branch_pr_and_copyable_commands(self):
        data = self.build()
        self.assertEqual((data["branch"], data["pr_url"], data["repo"]), ("ts/proj-12", "https://github.com/org/web/pull/7", "org/web"))
        commands = [c["command"] for c in data["commands"]]
        self.assertIn("git fetch origin ts/proj-12 && git checkout ts/proj-12", commands)
        self.assertIn("npm ci", commands)
        self.assertIn("npx vitest run", commands)
        self.assertIn("python -m pytest tests/bdd", commands)
        self.assertEqual(commands.count("npx tsc --noEmit"), 1)
        self.assertEqual(commands[-1], "git push origin ts/proj-12")
        self.assertEqual(data["checks"][0], {"label": "unit", "command": "npx vitest run", "passed": False})
        self.assertTrue(data["install_commands_known"])

    def test_no_credentials_reach_the_panel(self):
        data = self.build()
        text = json.dumps(data)
        self.assertNotIn("ghs_", text)
        self.assertNotIn("x-access-token", text)
        self.assertEqual(data["repo_url"], "https://github.com/org/web")
        self.assertEqual(tk.clean_command("deploy --token abc123 API_KEY=xyz ghp_" + "a" * 36),
                         "deploy --token '<redacted>' 'API_KEY=<redacted>' '<redacted>'")

    def test_latest_blocking_findings_and_the_work_order(self):
        data = self.build()
        self.assertEqual(data["findings_source"], "Code review")
        self.assertEqual([f["message"] for f in data["findings"]], ["Empty list crashes"])
        self.assertEqual(data["work_order"]["id"], "PROJ-12")
        self.assertIn("Add the empty state.", data["work_order"]["text"])

    def test_next_step_for_a_blocked_review_says_revise_because_retry_rereads_the_old_review(self):
        data = self.build()
        self.assertIn("Revise again", data["next_step"])
        self.assertIn("do not look at your push", data["next_step"])
        ci = tk.next_step_text("await_pr_checks", ["retry", "stop"], "ts/proj-12")
        self.assertIn("Retry", ci)
        self.assertIn("new CI run", ci)
        other = tk.next_step_text("plan_work", ["retry", "accept", "stop"], "")
        self.assertIn("Retry", other)

    def test_falls_back_to_step_outputs_and_pre_push_findings(self):
        wf = workflow(findings=[])
        job_list = [{"id": "j1", "created_at": "2026-11-02T10:00:00+00:00", "result": {
            "pre_push_review": {"open_blocking": [{"severity": "high", "message": "Missing test"}]}}}]
        data = self.build(wf, job_list)
        self.assertEqual(data["branch"], "ts/proj-12")  # from the coding step's output
        self.assertEqual(data["repo_url"], "https://github.com/org/web")
        self.assertEqual((data["findings_source"], data["findings"][0]["message"]), ("Pre-push review", "Missing test"))
        self.assertFalse(data["install_commands_known"])

    def test_unsafe_branch_names_get_no_command(self):
        job_list = [{"id": "j1", "created_at": "x", "result": {"branch": "x; rm -rf /"}}]
        data = self.build(workflow(), job_list)
        self.assertFalse(any("rm -rf" in c["command"] for c in data["commands"]))


class InstallCommandTests(unittest.TestCase):
    def test_verification_records_the_install_commands_a_person_types(self):
        import tempfile
        from pathlib import Path

        from ts_harness.implementation.test_env import install_command_labels
        from ts_harness.implementation.verification import VerifyResult, verification_evidence

        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            (repo / "package.json").write_text("{}")
            (repo / "package-lock.json").write_text("{}")
            (repo / "requirements.txt").write_text("pytest\n")
            labels = install_command_labels(repo)
        self.assertEqual(labels, ["python -m pip install -q -r requirements.txt", "npm ci --no-audit --no-fund"])
        evidence = verification_evidence(VerifyResult(ok=True, reasons=[], summary="", log_tail="", install_commands=labels))
        self.assertEqual(evidence["install_commands"], labels)


class TakeOverRouteTests(unittest.TestCase):
    def setUp(self):
        self.runtime = mock.Mock()
        self.runtime.config.gateway.default_tenant_id = "default"
        self.runtime.config.gateway.cors_origins = ["*"]
        self.auth = mock.Mock(actor_id="admin-1", roles=["admin"], tenant_id="default")
        self.runtime.policy.evaluate_identity.side_effect = lambda identity, required: mock.Mock(
            decision="allow" if set(identity["roles"]) & set(required) else "deny", reason="admin required"
        )
        self.memory = mock.MagicMock()
        wf = workflow()
        self.memory.get_workflow.return_value = {"workflow": {"id": "wf-1", "tenant_id": "default"}, "tasks": wf["tasks"]}
        self.memory.list_coding_jobs.return_value = jobs()
        self.memory.task_program.return_value = {"program_id": None}
        self.patches = [
            mock.patch.object(asgi_app, "get_runtime", return_value=self.runtime),
            mock.patch.object(asgi_app, "_auth", return_value=self.auth),
            mock.patch.object(asgi_app, "_check_origin", return_value=None),
            mock.patch.object(asgi_app, "get_memory_client", return_value=self.memory),
            mock.patch("ts_harness.workflows.engine.get_workflow_engine", return_value=mock.Mock()),
            mock.patch("ts_harness.workflows.human_decisions.stuck_summary", return_value={"decisions": ["retry", "revise"]}),
        ]
        for patch in self.patches:
            patch.start()
        self.client = TestClient(asgi_app.app)

    def tearDown(self):
        for patch in reversed(self.patches):
            patch.stop()

    def test_route_returns_the_panel_for_the_stuck_step(self):
        response = self.client.get("/admin/workflows/wf-1/take-over?task_id=review")
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual((body["branch"], body["task_id"], body["step_name"]), ("ts/proj-12", "review", "finalize_code_review"))

    def test_route_checks_tenant_and_step(self):
        self.assertEqual(self.client.get("/admin/workflows/wf-1/take-over?task_id=nope").status_code, 404)
        self.memory.get_workflow.return_value = {"workflow": {"id": "wf-1", "tenant_id": "other"}, "tasks": workflow()["tasks"]}
        self.assertEqual(self.client.get("/admin/workflows/wf-1/take-over").status_code, 404)


if __name__ == "__main__":
    unittest.main()
