"""Tests for admin inbox aggregate and auth config."""

from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest import mock

from ts_harness.agent.sessions import SessionRecord
from ts_harness.gateway.admin_bff import (
    auth_config_payload,
    build_inbox,
    is_admin,
    session_messages_admin,
)
from ts_harness.gateway.auth import AuthContext


class AdminBffTests(unittest.TestCase):
    def test_auth_config_static(self):
        runtime = SimpleNamespace(config=SimpleNamespace(identity=SimpleNamespace(provider="static")))
        payload = auth_config_payload(runtime)
        self.assertEqual(payload["mode"], "static")

    def test_auth_config_oidc(self):
        runtime = SimpleNamespace(
            config=SimpleNamespace(
                identity=SimpleNamespace(
                    provider="oidc",
                    issuer="https://idp.example",
                    audience="ec",
                    jwks_url="https://idp.example/jwks",
                )
            )
        )
        payload = auth_config_payload(runtime)
        self.assertEqual(payload["mode"], "oidc")
        self.assertEqual(payload["authorization_endpoint"], "https://idp.example/authorize")

    def test_is_admin_without_roles(self):
        auth = AuthContext(actor_id="ops", tenant_id="default", roles=None)
        runtime = SimpleNamespace(policy=SimpleNamespace())
        self.assertTrue(is_admin(auth, runtime))

    def test_build_inbox_merges_sources(self):
        approval = SimpleNamespace(
            approval_id="appr-1",
            tool_name="gmail.send",
            agent_id="pm-agent",
            status="pending",
            requested_at="2026-08-01T00:00:00Z",
        )
        queue = SimpleNamespace(list_pending=lambda **_kw: [approval])
        memory = mock.Mock()
        memory.list_programs.return_value = {
            "programs": [
                {
                    "id": "prog-1",
                    "status": "blocked",
                    "display_name": "Delivery",
                    "summary": "Delivery",
                }
            ]
        }
        memory.get_program_status.return_value = {
            "waiting_on": {
                "kind": "approval",
                "since": "2026-08-01T01:00:00Z",
                "match": {"task_id": "task-1", "step_name": "approve_prd"},
            },
            "recommended_action": "approve_or_reject_pending_gate",
        }
        memory.list_knowledge_notes.return_value = {"notes": []}
        runtime = SimpleNamespace(
            policy=SimpleNamespace(
                evaluate_identity=mock.Mock(return_value=SimpleNamespace(decision="allow"))
            )
        )
        auth = AuthContext(actor_id="admin", tenant_id="default", roles=["admin"])
        with mock.patch(
            "ts_harness.skills.authoring.list_drafts",
            return_value=[{"id": "draft/a", "approval_status": "draft"}],
        ), mock.patch(
            "ts_harness.gateway.admin_bff.get_approval_queue", return_value=queue
        ):
            result = build_inbox(runtime, auth, memory=memory, skills_root="skills")
        types = {item["type"] for item in result["items"]}
        self.assertIn("skill_draft", types)
        self.assertIn("tool_approval", types)
        self.assertIn("workflow_gate", types)

    def test_build_inbox_finds_gates_from_the_raw_memory_api_status(self):
        from ts_harness.memory.client import MemoryClient

        raw_status = {
            "program_id": "prog-1",
            "status": "running",
            "active_workflow_id": "wf-1",
            "artifacts": {},
            "active_workflow": {"id": "wf-1", "definition_version": "2.0.0"},
            "active_tasks": [
                {"id": "draft", "step_name": "draft_prd", "status": "succeeded"},
                {
                    "id": "task-1",
                    "step_name": "approve_prd",
                    "status": "pending",
                    "approval_required": True,
                    "approval_status": "pending",
                    "created_at": "2026-08-01T01:00:00Z",
                },
            ],
        }
        programs = {"programs": [{"id": "prog-1", "status": "running", "display_name": "Delivery"}]}
        client = MemoryClient("http://memory.test")

        def request(method, path, body=None, **_):
            return raw_status if path.endswith("/status") else programs

        auth = AuthContext(actor_id="admin", tenant_id="default", roles=["admin"])
        runtime = SimpleNamespace(
            policy=SimpleNamespace(evaluate_identity=mock.Mock(return_value=SimpleNamespace(decision="allow")))
        )
        with (
            mock.patch.object(client, "_request", side_effect=request),
            mock.patch.object(client, "list_stuck_tasks", return_value=[], create=True),
            mock.patch("ts_harness.gateway.admin_bff.get_approval_queue", return_value=SimpleNamespace(list_pending=lambda **_kw: [])),
            mock.patch("ts_harness.skills.authoring.list_drafts", return_value=[]),
        ):
            result = build_inbox(runtime, auth, memory=client, skills_root="skills")

        [gate] = [item for item in result["items"] if item["type"] == "workflow_gate"]
        self.assertEqual((gate["id"], gate["title"]), ("task-1", "approve_prd"))
        self.assertEqual(gate["meta"]["waiting_on"]["kind"], "approval")

    def test_build_inbox_lists_a_release_tracks_promote_gate(self):
        # deploy_release waits for its release tracks; the gate a human decides is on the track.
        from ts_harness.memory.client import MemoryClient

        raw_status = {
            "program_id": "prog-1",
            "status": "running",
            "active_workflow_id": "wf-release",
            "artifacts": {},
            "active_workflow": {"id": "wf-release", "definition_version": "2.0.0"},
            "active_tasks": [
                {"id": "plan", "step_name": "plan_release_tracks", "status": "succeeded"},
                {
                    "id": "join",
                    "step_name": "join_tracks",
                    "status": "blocked",
                    "error": "awaiting_external:workflow.child_terminal",
                },
            ],
            "active_child_tasks": [
                {"id": "ci", "workflow_id": "track-1", "workflow_type": "release_track",
                 "step_name": "await_ci_on_sha", "status": "succeeded"},
                {"id": "gate-staging", "workflow_id": "track-1", "workflow_type": "release_track",
                 "step_name": "approve_promote_staging", "status": "pending", "approval_required": True,
                 "updated_at": "2026-11-17T16:00:00Z"},
            ],
        }
        programs = {"programs": [{"id": "prog-1", "status": "running", "display_name": "Categories"}]}
        client = MemoryClient("http://memory.test")

        def request(method, path, body=None, **_):
            return raw_status if path.endswith("/status") else programs

        auth = AuthContext(actor_id="admin", tenant_id="default", roles=["admin"])
        runtime = SimpleNamespace(
            policy=SimpleNamespace(evaluate_identity=mock.Mock(return_value=SimpleNamespace(decision="allow")))
        )
        with (
            mock.patch.object(client, "_request", side_effect=request),
            mock.patch.object(client, "list_stuck_tasks", return_value=[], create=True),
            mock.patch("ts_harness.gateway.admin_bff.get_approval_queue", return_value=SimpleNamespace(list_pending=lambda **_kw: [])),
            mock.patch("ts_harness.skills.authoring.list_drafts", return_value=[]),
        ):
            result = build_inbox(runtime, auth, memory=client, skills_root="skills")

        [gate] = [item for item in result["items"] if item["type"] == "workflow_gate"]
        self.assertEqual((gate["id"], gate["title"]), ("gate-staging", "approve_promote_staging"))
        self.assertEqual(gate["href"], "/#/inbox/workflow_gate/gate-staging")
        self.assertEqual(gate["created_at"], "2026-11-17T16:00:00Z")
        self.assertEqual(gate["meta"]["workflow_type"], "release_track")
        self.assertEqual(gate["meta"]["program_id"], "prog-1")

    def _gate_inbox(self, tasks):
        memory = mock.Mock()
        memory.list_programs.return_value = {"programs": [{"id": "prog-1", "status": "running", "display_name": "PRD"}]}
        memory.get_program_status.return_value = {
            "active_workflow_id": "wf-1",
            "waiting_on": {"kind": "approval", "since": "2026-11-14T01:00:00Z",
                           "match": {"task_id": "gate-2", "step_name": "approve_prd"}},
        }
        memory.get_workflow.return_value = {"workflow": {"id": "wf-1"}, "tasks": tasks}
        memory.list_knowledge_notes.return_value = {"notes": []}
        runtime = SimpleNamespace(
            policy=SimpleNamespace(evaluate_identity=mock.Mock(return_value=SimpleNamespace(decision="allow")))
        )
        auth = AuthContext(actor_id="admin", tenant_id="default", roles=["admin"])
        with (
            mock.patch("ts_harness.skills.authoring.list_drafts", return_value=[]),
            mock.patch("ts_harness.gateway.admin_bff.get_approval_queue", return_value=SimpleNamespace(list_pending=lambda **_kw: [])),
        ):
            result = build_inbox(runtime, auth, memory=memory, skills_root="skills")
        [gate] = [item for item in result["items"] if item["type"] == "workflow_gate"]
        memory.get_workflow.assert_called_once_with("wf-1")
        return gate["meta"]

    def test_prd_gate_carries_the_checks_of_the_draft_under_review(self):
        meta = self._gate_inbox([
            {"id": "d1", "step_name": "draft_prd", "updated_at": "2026-11-14T00:10:00Z",
             "output": {"prd_checks": ["No priority (Must, Should or Could) on FR-1."]}},
            {"id": "r1", "step_name": "revise_prd", "updated_at": "2026-11-14T00:50:00Z",
             "output": {"prd_checks": []}},
            {"id": "gate-2", "step_name": "approve_prd", "updated_at": "2026-11-14T01:00:00Z", "output": None},
        ])
        # The revision is the draft in front of the reviewer, and it passed.
        self.assertEqual(meta["prd_checks"], [])

    def test_other_gates_have_no_checks(self):
        meta = self._gate_inbox([{"id": "plan", "step_name": "plan_stories", "output": {"plan_markdown": "x"}}])
        self.assertNotIn("prd_checks", meta)

    def test_build_inbox_lists_steps_waiting_for_a_human_decision(self):
        from ts_harness.workflows.engine import WorkflowEngine
        from ts_harness.workflows.hooks import build_default_registry

        stuck = {
            "id": "finalize-4",
            "workflow_id": "wf-d",
            "workflow_type": "deliver_work_order",
            "step_name": "finalize_code_review",
            "error": "barrier_blocked: code_review_blocked: 1 blocking findings",
            "input": {"_awaiting_human_decision": {"reason": "revision_limit"}},
            "output": {"review_feedback": "Fix the persistence bug."},
            "updated_at": "2026-10-22T17:34:10Z",
            "parent_workflow_id": "wf-impl",
        }
        deliver = {
            "id": "deliver-1",
            "step_name": "deliver_work_order",
            "status": "succeeded",
            "input": {"work_order_id": "WO-003"},
            "output": {"pr_url": "https://github.com/org/app/pull/18"},
        }
        memory = mock.Mock()
        memory.list_programs.return_value = {"programs": []}
        memory.list_stuck_tasks.return_value = [stuck]
        memory.list_knowledge_notes.return_value = {"notes": []}
        payloads = {
            "wf-d": {"workflow": {"id": "wf-d", "workflow_type": "deliver_work_order", "parent_workflow_id": "wf-impl"}, "tasks": [deliver, {**stuck, "status": "blocked"}]},
            "wf-impl": {"workflow": {"id": "wf-impl", "program_id": "prog-1"}, "tasks": []},
        }
        memory.get_workflow.side_effect = lambda workflow_id: payloads[workflow_id]
        engine = WorkflowEngine(client=memory, registry=build_default_registry())
        auth = AuthContext(actor_id="ops", tenant_id="acme", roles=None)
        runtime = SimpleNamespace(policy=SimpleNamespace())
        with (
            mock.patch("ts_harness.gateway.admin_bff.get_approval_queue", return_value=SimpleNamespace(list_pending=lambda **_kw: [])),
            mock.patch("ts_harness.workflows.engine.get_workflow_engine", return_value=engine),
            mock.patch("ts_harness.skills.authoring.list_drafts", return_value=[]),
        ):
            result = build_inbox(runtime, auth, memory=memory, skills_root="skills")

        memory.list_stuck_tasks.assert_called_once_with(tenant_id="acme")
        [item] = [item for item in result["items"] if item["type"] == "stuck_step"]
        self.assertEqual(item["id"], "finalize-4")
        self.assertEqual(item["title"], "WO-003 · finalize_code_review")
        meta = item["meta"]
        self.assertEqual(meta["decisions"], ["retry", "revise", "accept", "stop"])
        self.assertEqual((meta["workflow_id"], meta["program_id"]), ("wf-d", "prog-1"))
        self.assertEqual(meta["pr_url"], "https://github.com/org/app/pull/18")
        self.assertIn("Fix the persistence bug.", meta["feedback"])
        self.assertEqual(meta["status"], "blocked")
        # No ticket recorded on these steps: the console falls back to the step.
        self.assertEqual((meta["ticket_key"], meta["ticket_title"], meta["ticket_url"]), ("", "", ""))
        self.assertEqual(meta["waiting_since"], "")

    def test_stuck_ticket_carries_its_title_link_and_wait_start(self):
        from ts_harness.workflows.engine import WorkflowEngine
        from ts_harness.workflows.hooks import build_default_registry

        stuck = {
            "id": "deliver-2",
            "workflow_id": "wf-t",
            "workflow_type": "deliver_work_order",
            "step_name": "deliver_work_order",
            "error": "coding run failed",
            "input": {"_awaiting_human_decision": {"reason": "failed_run", "since": "2026-12-08T09:50:00Z"}},
            "updated_at": "2026-12-08T09:50:00Z",
        }
        prepare = {
            "id": "prepare-1",
            "step_name": "prepare_ticket",
            "status": "succeeded",
            "output": {
                "summary": "PROJ-56: Move a run between days\nPR against `dev`.",
                "work_order_id": "PROJ-56",
                "jira_issue_key": "PROJ-56",
                "work_order_body": "# PROJ-56 Move a run between days\n\nBody",
            },
        }
        memory = mock.Mock()
        memory.list_programs.return_value = {"programs": []}
        memory.list_stuck_tasks.return_value = [stuck]
        memory.list_knowledge_notes.return_value = {"notes": []}
        memory.get_workflow.return_value = {
            "workflow": {"id": "wf-t", "workflow_type": "deliver_work_order", "program_id": "prog-1"},
            "tasks": [prepare, {**stuck, "status": "blocked", "input": {**stuck["input"], "work_order_id": "PROJ-56"}}],
        }
        engine = WorkflowEngine(client=memory, registry=build_default_registry())
        auth = AuthContext(actor_id="ops", tenant_id="acme", roles=None)
        with (
            mock.patch.dict("os.environ", {"ATLASSIAN_SITE_URL": "example.atlassian.net"}),
            mock.patch("ts_harness.gateway.admin_bff.get_approval_queue", return_value=SimpleNamespace(list_pending=lambda **_kw: [])),
            mock.patch("ts_harness.workflows.engine.get_workflow_engine", return_value=engine),
            mock.patch("ts_harness.skills.authoring.list_drafts", return_value=[]),
        ):
            result = build_inbox(SimpleNamespace(policy=SimpleNamespace()), auth, memory=memory, skills_root="skills")

        [item] = [item for item in result["items"] if item["type"] == "stuck_step"]
        meta = item["meta"]
        self.assertEqual(item["title"], "PROJ-56 · deliver_work_order")  # unchanged
        self.assertEqual(meta["ticket_key"], "PROJ-56")
        self.assertEqual(meta["ticket_title"], "Move a run between days")
        self.assertEqual(meta["ticket_url"], "https://example.atlassian.net/browse/PROJ-56")
        self.assertEqual(meta["waiting_since"], "2026-12-08T09:50:00Z")
        self.assertEqual(meta["reason"], "failed_run")

    def test_gate_names_its_program_for_people(self):
        meta = self._gate_inbox([{"id": "plan", "step_name": "plan_stories", "output": {}}])
        self.assertEqual(meta["program_label"], "PRD")


class TicketFactsTests(unittest.TestCase):
    def test_title_from_the_summary_line_when_there_is_no_body(self):
        from ts_harness.workflows.human_decisions import ticket_facts

        tasks = [{"output": {"summary": "WO-003: Persist the empty portfolio\nmore"}}]
        self.assertEqual(ticket_facts(tasks, "WO-003"), {"ticket_key": "", "ticket_title": "Persist the empty portfolio"})

    def test_nothing_recorded_gives_empty_strings(self):
        from ts_harness.workflows.human_decisions import ticket_facts

        self.assertEqual(ticket_facts([{"output": {"summary": "Something else"}}], "WO-1"), {"ticket_key": "", "ticket_title": ""})


class SessionMessagesTenantScopeTests(unittest.TestCase):
    def setUp(self):
        self.session = SessionRecord(
            session_id="session-1",
            routing_key="tenant-a:web",
            tenant_id="tenant-a",
            agent_id="ops-agent",
            source="web",
        )
        store = mock.Mock()
        store.get.return_value = self.session
        transcript = mock.Mock()
        transcript.load_messages.return_value = [{"role": "user", "content": "hello"}]
        patches = [
            mock.patch(
                "ts_harness.agent.sessions.get_session_store",
                return_value=store,
            ),
            mock.patch(
                "ts_harness.agent.transcript.get_transcript_store",
                return_value=transcript,
            ),
        ]
        for patcher in patches:
            patcher.start()
            self.addCleanup(patcher.stop)
        self.store = store

    def test_same_tenant_reads_transcript(self):
        auth = AuthContext(actor_id="admin", tenant_id="tenant-a", roles=["admin"])

        result = session_messages_admin("session-1", auth)

        self.assertEqual(result["session_id"], "session-1")
        self.assertEqual(result["agent_id"], "ops-agent")
        self.assertEqual(result["messages"], [{"role": "user", "content": "hello"}])
        self.assertNotIn("program_id", result)

    def test_program_id_comes_from_session_metadata(self):
        self.session.metadata = {"program_id": "program-1"}
        auth = AuthContext(actor_id="admin", tenant_id="tenant-a", roles=["admin"])

        result = session_messages_admin("session-1", auth)

        self.assertEqual(result["program_id"], "program-1")

    def test_cross_tenant_read_is_not_found(self):
        auth = AuthContext(actor_id="admin", tenant_id="tenant-b", roles=["admin"])

        with self.assertRaises(KeyError):
            session_messages_admin("session-1", auth)

    def test_unknown_session_is_not_found(self):
        self.store.get.return_value = None
        auth = AuthContext(actor_id="admin", tenant_id="tenant-a", roles=["admin"])

        with self.assertRaises(KeyError):
            session_messages_admin("missing", auth)


if __name__ == "__main__":
    unittest.main()
