# flake8: noqa
from __future__ import annotations

import unittest
from unittest.mock import MagicMock, patch

from ts_harness.agent.sessions import SessionRecord, get_session_store, reset_session_store
from ts_harness.gateway.channel_confirmations import (
    classify_approval_gate_response,
    execute_confirmed_program_advance,
    execute_confirmed_program_start,
    execute_confirmed_workflow_start,
    execute_governed_workflow_proposal,
    execute_intake_response,
    execute_program_advance_proposal,
    execute_workflow_gate_response,
    execute_workflow_artifact_query,
    execute_workflow_status_query,
    format_intake_response_ack,
    format_program_advance_proposal_message,
    format_program_advanced_message,
    format_program_started_message,
    format_workflow_gate_response_ack,
    format_workflow_artifact_message,
    format_workflow_proposal_message,
    format_workflow_started_message,
    format_workflow_status_message,
    is_workflow_artifact_query,
    is_workflow_artifact_provenance_query,
    is_workflow_status_query,
    should_auto_explain_workflow_artifact,
    should_auto_handle_intake_response,
    should_auto_handle_workflow_gate_response,
    should_auto_propose_workflow,
    should_auto_report_workflow_status,
    should_auto_show_workflow_artifact,
    should_intercept_approval_gate_reply,
)
from ts_harness.gateway.confirmation_classifier import (
    classify_confirmation,
    classify_confirmation_deterministic,
)
from ts_harness.agent.provider import FakeProvider
from ts_harness.gateway.delegate_confirmation import (
    resolve_program_advance_confirmation,
    resolve_program_confirmation,
    set_pending_program,
    set_pending_program_advance,
    set_pending_workflow,
)
from ts_harness.routing.intents import ChannelIntent


class ChannelConfirmationExecutionTests(unittest.TestCase):
    def setUp(self):
        reset_session_store()
        self.session = SessionRecord(
            session_id="slack:C123:thread-1",
            routing_key="rk",
            tenant_id="default",
            agent_id="orchestrator",
            source="slack",
            metadata={
                "channel": "slack",
                "channel_id": "C123",
                "thread_id": "thread-1",
            },
        )
        get_session_store().save(self.session)

    def test_execute_confirmed_workflow_start_promotes_session(self):
        set_pending_workflow(
            self.session,
            workflow_type="prd_request",
            summary="PRD for online multiplayer checker game",
            input_data={"topic": "checkers"},
        )
        session = get_session_store().get(self.session.session_id)
        assert session is not None

        with patch("ts_harness.tools.workflow_tools.WorkflowPromotionService") as service_cls:
            service_cls.return_value.start.return_value = MagicMock(
                workflow_id="wf-1",
                workflow_type="prd_request",
                task_ids=["t1", "t2", "t3"],
                first_step="intake",
                binding_key="slack:C123:thread-1",
            )
            result = execute_confirmed_workflow_start(
                session,
                tenant_id="default",
                agent_id="orchestrator",
                source="slack",
            )

        self.assertIsNotNone(result)
        assert result is not None
        self.assertEqual(result["workflow_id"], "wf-1")
        service_cls.return_value.start.assert_called_once()

    def test_execute_confirmed_workflow_start_without_pending_returns_none(self):
        result = execute_confirmed_workflow_start(
            self.session,
            tenant_id="default",
            agent_id="orchestrator",
            source="slack",
        )
        self.assertIsNone(result)

    @patch("ts_harness.workflows.delivery_program.get_delivery_program_service")
    def test_execute_confirmed_program_start_creates_program(self, service_factory):
        service = MagicMock()
        service.create_program.return_value = MagicMock(
            program_id="prog-1",
            workflow_id="wf-jira",
            workflow_type="jira_from_prd",
            entry_phase="jira",
            task_ids=["t1"],
            first_step="create_jira",
        )
        service_factory.return_value = service
        set_pending_program(
            self.session,
            entry_phase="jira",
            summary="File Jira from PRD",
            artifacts={"approved_prd": {"title": "PRD"}},
        )
        session = get_session_store().get(self.session.session_id)
        assert session is not None

        result = execute_confirmed_program_start(
            session,
            tenant_id="default",
            agent_id="orchestrator",
            source="slack",
        )

        self.assertIsNotNone(result)
        assert result is not None
        self.assertEqual(result["program_id"], "prog-1")
        self.assertEqual(result["workflow_id"], "wf-jira")
        service.create_program.assert_called_once()

    @patch("ts_harness.gateway.server.get_runtime")
    @patch("ts_harness.workflows.delivery_program.get_delivery_program_service")
    def test_confirmed_program_start_passes_actor_department(self, service_factory, get_runtime):
        service = MagicMock()
        service.create_program.return_value = MagicMock(
            program_id="prog-1",
            workflow_id="wf-jira",
            workflow_type="jira_from_prd",
            entry_phase="jira",
            task_ids=["t1"],
            first_step="create_jira",
        )
        service_factory.return_value = service
        get_runtime.return_value.config.identity.departments = {"ada@example.com": "engineering"}
        set_pending_program(
            self.session,
            entry_phase="jira",
            summary="File Jira from PRD",
            artifacts={"approved_prd": {"title": "PRD"}},
        )
        session = get_session_store().get(self.session.session_id)
        assert session is not None
        execute_confirmed_program_start(
            session,
            tenant_id="default",
            agent_id="orchestrator",
            source="slack",
            actor_email="Ada@example.com",
        )
        self.assertEqual(service.create_program.call_args.kwargs["department"], "engineering")

    def test_execute_confirmed_program_start_without_pending_returns_none(self):
        result = execute_confirmed_program_start(
            self.session,
            tenant_id="default",
            agent_id="orchestrator",
            source="slack",
        )
        self.assertIsNone(result)

    def _bug_program_session(self):
        self.session.metadata = {
            **(self.session.metadata or {}),
            "program_id": "prog-1",
            "program_type": "bug_to_jira_work_orders",
            "program_phase": "work_order",
            "workflow_id": "wf-wo",
            "workflow_type": "bug_work_order",
            "mode": "bridge_linked",
        }
        get_session_store().save(self.session)
        return ChannelIntent(
            kind="program_advance",
            program_type="bug_to_jira_work_orders",
            entry_phase="file_jira",
            summary="file these tickets",
        )

    def test_program_advance_proposal_waits_for_yes(self):
        intent = self._bug_program_session()
        with patch("ts_harness.workflows.engine.get_workflow_engine") as engine_cls:
            engine_cls.return_value.get_status.return_value = {"status": "succeeded", "tasks": []}
            result = execute_program_advance_proposal(
                self.session, intent, tenant_id="default", agent_id="orchestrator", source="slack"
            )
        self.assertEqual(result["status"], "awaiting_confirmation")
        pending = (get_session_store().get(self.session.session_id).metadata or {})["pending_program_advance"]
        self.assertEqual(pending["target_node"], "file_jira")
        self.assertEqual(pending["source_node"], "work_order")
        self.assertEqual(
            format_program_advance_proposal_message(result),
            "Continue to file jira? Reply yes to continue, or no to stay.",
        )

    def test_program_advance_proposal_needs_a_finished_phase(self):
        intent = self._bug_program_session()
        with patch("ts_harness.workflows.engine.get_workflow_engine") as engine_cls:
            engine_cls.return_value.get_status.return_value = {"status": "running", "tasks": []}
            result = execute_program_advance_proposal(
                self.session, intent, tenant_id="default", agent_id="orchestrator", source="slack"
            )
        self.assertEqual(result, {"status": "not_ready"})
        self.assertNotIn("pending_program_advance", get_session_store().get(self.session.session_id).metadata or {})

    def test_advanced_message_says_when_the_first_step_waits_for_a_reply(self):
        message = format_program_advanced_message(
            {"target_phase": "file_jira", "workflow_type": "file_work_orders_as_jira", "first_step": "choose_epic"}
        )
        self.assertIn("waiting for you. Reply ready to continue.", message)
        started = format_program_started_message(
            {"entry_phase": "bug_intake", "workflow_type": "bug_to_plan", "first_step": "pick_repo"}
        )
        self.assertIn("(pick repo) is waiting for you. Reply with the repo to use.", started)

    @patch("ts_harness.workflows.delivery_program.get_delivery_program_service")
    def test_execute_confirmed_program_advance_advances_program(self, service_factory):
        service = MagicMock()
        service.advance_program.return_value = {
            "program_id": "prog-1",
            "target_phase": "jira",
            "workflow_id": "wf-jira",
            "workflow_type": "jira_from_prd",
            "first_step": "create_jira",
            "task_ids": ["t1"],
        }
        service_factory.return_value = service
        self.session.metadata = {
            **(self.session.metadata or {}),
            "program_id": "prog-1",
            "workflow_id": "wf-prd",
            "workflow_type": "prd_request",
            "channel": "slack",
            "channel_id": "C123",
            "thread_id": "thread-1",
        }
        get_session_store().save(self.session)
        set_pending_program_advance(
            self.session,
            program_id="prog-1",
            summary="Continue to Jira",
            target_phase="jira",
        )
        session = get_session_store().get(self.session.session_id)
        assert session is not None

        result = execute_confirmed_program_advance(
            session,
            tenant_id="default",
            agent_id="orchestrator",
            source="slack",
        )

        self.assertIsNotNone(result)
        assert result is not None
        self.assertEqual(result["workflow_id"], "wf-jira")
        service.advance_program.assert_called_once()
        self.assertEqual(service.advance_program.call_args.kwargs["source_workflow_id"], "wf-prd")
        relinked = get_session_store().get(self.session.session_id).metadata or {}
        self.assertEqual(relinked["workflow_id"], "wf-jira")
        self.assertEqual(relinked["active_workflow_id"], "wf-jira")
        self.assertEqual(relinked["program_phase"], "jira")
        self.assertNotIn("pending_program_advance", relinked)

    def test_resolve_program_confirmation_proceed(self):
        set_pending_program(
            self.session,
            entry_phase="prd",
            summary="New PRD",
        )
        session = get_session_store().get(self.session.session_id)
        assert session is not None
        result = resolve_program_confirmation(session, "yes")
        self.assertTrue(result.confirmed)

    def test_resolve_program_advance_confirmation_proceed(self):
        set_pending_program_advance(
            self.session,
            program_id="prog-1",
            summary="Continue delivery",
        )
        session = get_session_store().get(self.session.session_id)
        assert session is not None
        result = resolve_program_advance_confirmation(session, "proceed")
        self.assertTrue(result.confirmed)

    def test_format_program_started_message(self):
        message = format_program_started_message(
            {
                "entry_phase": "jira",
                "workflow_type": "jira_from_prd",
                "first_step": "create_jira",
            }
        )
        self.assertIn("jira", message.lower())
        self.assertIn("create jira", message.lower())

    def test_format_program_advanced_message(self):
        message = format_program_advanced_message(
            {
                "target_phase": "jira",
                "workflow_type": "jira_from_prd",
                "first_step": "create_jira",
            }
        )
        self.assertIn("advanced", message.lower())
        self.assertIn("jira", message.lower())

    def test_format_workflow_started_message(self):
        message = format_workflow_started_message(
            {"workflow_type": "prd_request", "first_step": "intake"}
        )
        self.assertIn("prd request", message.lower())
        self.assertIn("intake", message.lower())

    def test_should_auto_propose_for_governed_prd_intent(self):
        intent = ChannelIntent(
            kind="governed_prd",
            workflow_type="prd_request",
            summary="PRD for checker game",
        )
        self.assertTrue(should_auto_propose_workflow(intent, {}))
        self.assertFalse(
            should_auto_propose_workflow(
                intent,
                {"workflow_id": "wf-1", "mode": "workflow_linked"},
            )
        )
        self.assertTrue(
            should_auto_propose_workflow(
                intent,
                {"pending_workflow": {"workflow_type": "prd_request"}},
            )
        )

    def test_auto_propose_sets_pending_workflow(self):
        intent = ChannelIntent(
            kind="governed_prd",
            workflow_type="prd_request",
            summary="PRD for checker game",
        )
        self.assertTrue(should_auto_propose_workflow(intent, {}))
        result = execute_governed_workflow_proposal(
            self.session,
            tenant_id="default",
            agent_id="orchestrator",
            source="slack",
            workflow_type="prd_request",
            summary="PRD for checker game",
        )
        self.assertEqual(result.get("status"), "awaiting_confirmation")
        saved = get_session_store().get(self.session.session_id)
        assert saved is not None
        self.assertEqual(saved.metadata.get("pending_workflow", {}).get("workflow_type"), "prd_request")

    def test_format_workflow_proposal_message(self):
        message = format_workflow_proposal_message(
            {
                "workflow_type": "prd_request",
                "summary": "online multiplayer checker game",
            }
        )
        self.assertIn("prd request", message.lower())
        self.assertIn("online multiplayer checker game", message)
        self.assertIn("yes", message.lower())

    def test_format_workflow_proposal_message_shortens_long_summary(self):
        long_summary = (
            "Build a crypto portfolio dashboard that tracks wallets, taxes, and alerts. "
            + ("Include holdings, performance, and export. " * 30)
        )
        message = format_workflow_proposal_message(
            {
                "workflow_type": "prd_request",
                "summary": long_summary,
            }
        )
        self.assertIn("I've prepared a prd request workflow for:", message)
        self.assertIn("Build a crypto portfolio dashboard", message)
        self.assertNotIn(long_summary, message)
        self.assertLess(len(message), len(long_summary))
        self.assertIn("Reply yes to start, or no to cancel.", message)

    def test_is_workflow_status_query_matches_common_phrases(self):
        self.assertTrue(is_workflow_status_query("okay, whats the status?"))
        self.assertTrue(is_workflow_status_query("what's the status"))
        self.assertTrue(is_workflow_status_query("workflow status"))
        self.assertFalse(is_workflow_status_query("yes"))
        self.assertFalse(is_workflow_status_query("Create a PRD for checkers"))

    def test_should_auto_report_workflow_status_requires_linked_or_pending(self):
        metadata = {
            "workflow_id": "wf-1",
            "mode": "workflow_linked",
            "workflow_type": "prd_request",
        }
        self.assertTrue(should_auto_report_workflow_status(metadata, "what's the status?"))
        self.assertFalse(should_auto_report_workflow_status({}, "what's the status?"))

    def test_format_workflow_status_message_lists_task_states(self):
        message = format_workflow_status_message(
            {
                "workflow_type": "prd_request",
                "status": "running",
                "tasks": [
                    {"id": "t1", "step_name": "intake", "status": "succeeded"},
                    {"id": "t2", "step_name": "draft_prd", "status": "running"},
                    {
                        "id": "t3",
                        "step_name": "approve_prd",
                        "status": "pending",
                        "approval_required": True,
                        "approval_status": "pending",
                        "depends_on": ["t2"],
                    },
                ],
            }
        )
        self.assertIn("intake: succeeded", message)
        self.assertIn("draft prd: running", message)
        self.assertIn("approve prd: pending", message)
        self.assertNotIn("awaiting your approval", message)

    def test_format_workflow_status_message_shows_actionable_gate(self):
        message = format_workflow_status_message(
            {
                "workflow_type": "prd_request",
                "status": "running",
                "tasks": [
                    {"id": "t1", "step_name": "intake", "status": "succeeded"},
                    {"id": "t2", "step_name": "draft_prd", "status": "succeeded"},
                    {
                        "id": "t3",
                        "step_name": "approve_prd",
                        "status": "pending",
                        "approval_required": True,
                        "approval_status": "pending",
                        "depends_on": ["t2"],
                    },
                ],
            }
        )
        self.assertIn("awaiting your approval", message)
        self.assertIn("Reply yes to approve", message)

    def test_should_auto_handle_workflow_gate_response_accepts_approved(self):
        tasks = [
            {"id": "t1", "step_name": "draft_prd", "status": "succeeded"},
            {
                "id": "gate-1",
                "step_name": "approve_prd",
                "status": "pending",
                "approval_required": True,
                "approval_status": "pending",
                "depends_on": ["t1"],
            },
        ]
        self.assertTrue(
            should_auto_handle_workflow_gate_response(
                {"workflow_id": "wf-1"},
                "approved",
                tasks=tasks,
            )
        )

    def test_execute_workflow_gate_response_approves_current_gate(self):
        self.session.metadata = {
            "workflow_id": "wf-1",
            "workflow_type": "prd_request",
            "mode": "workflow_linked",
        }
        with patch("ts_harness.workflows.engine.get_workflow_engine") as engine_cls:
            engine = engine_cls.return_value
            engine.get_status.return_value = {
                "tasks": [
                    {
                        "id": "draft-1",
                        "step_name": "draft_prd",
                        "status": "succeeded",
                    },
                    {
                        "id": "gate-1",
                        "workflow_id": "wf-1",
                        "workflow_type": "prd_request",
                        "step_name": "approve_prd",
                        "status": "pending",
                        "approval_required": True,
                        "approval_status": "pending",
                        "depends_on": ["draft-1"],
                    },
                ],
            }
            engine.handle_approve.return_value = {
                "id": "gate-1",
                "approval_status": "approved",
            }

            result = execute_workflow_gate_response(
                self.session,
                tenant_id="default",
                agent_id="orchestrator",
                source="slack",
                user_text="approved",
            )

        engine.handle_approve.assert_called_once()
        self.assertEqual(result["status"], "approved")
        self.assertIn("approved", format_workflow_gate_response_ack(result).lower())

    def test_intake_ready_reply_approves_without_asking_the_llm(self):
        self.session.metadata = {
            "workflow_id": "wf-1",
            "workflow_type": "bug_to_plan",
            "mode": "workflow_linked",
        }
        provider = MagicMock()
        provider.chat.side_effect = AssertionError("llm should not classify a ready reply")
        reply = "Steps: the report already lists them.\nready, draft the bug."
        with patch("ts_harness.workflows.engine.get_workflow_engine") as engine_cls:
            engine = engine_cls.return_value
            engine.get_status.return_value = {
                "tasks": [
                    {"id": "clarify-1", "step_name": "clarify", "status": "succeeded"},
                    {
                        "id": "gate-1",
                        "workflow_id": "wf-1",
                        "workflow_type": "bug_to_plan",
                        "step_name": "await_ready",
                        "status": "pending",
                        "approval_required": True,
                        "approval_status": "pending",
                        "depends_on": ["clarify-1"],
                    },
                ],
            }
            engine.handle_approve.return_value = {"id": "gate-1", "approval_status": "approved"}
            result = execute_workflow_gate_response(
                self.session,
                tenant_id="default",
                agent_id="orchestrator",
                source="web",
                user_text=reply,
                provider=provider,
                use_llm_fallback=True,
            )
        self.assertEqual(result["status"], "approved")
        provider.chat.assert_not_called()
        engine.handle_approve.assert_called_once()
        self.assertEqual(engine.handle_approve.call_args.kwargs["reply_text"], reply)

    def _intake_reply(self, text: str, gate_input: dict | None = None):
        self.session.metadata = {
            "workflow_id": "wf-1",
            "workflow_type": "bug_to_plan",
            "mode": "workflow_linked",
        }
        with patch("ts_harness.workflows.engine.get_workflow_engine") as engine_cls, patch(
            "ts_harness.memory.client.get_memory_client"
        ) as memory_factory:
            engine = engine_cls.return_value
            engine.get_status.return_value = {
                "tasks": [
                    {"id": "clarify-1", "step_name": "clarify", "status": "succeeded"},
                    {
                        "id": "gate-1",
                        "workflow_id": "wf-1",
                        "workflow_type": "bug_to_plan",
                        "step_name": "await_ready",
                        "status": "pending",
                        "approval_required": True,
                        "approval_status": "pending",
                        "depends_on": ["clarify-1"],
                        "input": dict(gate_input or {"summary": "bug"}),
                    },
                ],
            }
            engine.handle_approve.return_value = {"id": "gate-1", "approval_status": "approved"}
            result = execute_workflow_gate_response(
                self.session,
                tenant_id="default",
                agent_id="orchestrator",
                source="web",
                user_text=text,
                use_llm_fallback=False,
            )
        return result, engine, memory_factory.return_value

    def test_intake_not_ready_is_not_an_approval(self):
        result, engine, _ = self._intake_reply("not ready, I need another pass")
        self.assertNotEqual(result.get("status"), "approved")
        engine.handle_approve.assert_not_called()

    def test_intake_ready_after_a_leading_no_approves(self):
        result, engine, _ = self._intake_reply("No design docs to add. Ready, draft the plan.")
        self.assertEqual(result["status"], "approved")
        engine.handle_reject.assert_not_called()

    def test_intake_answer_is_recorded_and_never_rejected(self):
        for text in ("No, the bug only happens on Safari", "not yet, wait for the logs", "don't draft yet"):
            with self.subTest(text=text):
                result, engine, memory = self._intake_reply(text, {"summary": "bug", "answers": ["first"]})
                self.assertEqual(result["status"], "answer_recorded")
                engine.handle_approve.assert_not_called()
                engine.handle_reject.assert_not_called()
                task_id, patched = memory.merge_task_input.call_args.args
                self.assertEqual(task_id, "gate-1")
                self.assertEqual(patched, {"answers": ["first", text]})
                self.assertEqual(format_workflow_gate_response_ack(result), "Got it. Say ready when you want a draft.")

    def test_jira_gate_approves_on_a_named_epic(self):
        result, engine, _ = self._intake_reply(
            "file under THD-17",
            {"jira_allowed_projects": ["THD"], "jira_project_key": "THD"},
        )
        self.assertEqual(result["status"], "approved")
        engine.handle_approve.assert_called_once()

    def test_classify_approval_gate_response_looks_good(self):
        result = classify_approval_gate_response("looks good", use_llm_fallback=False)
        self.assertEqual(result.decision, "approve")
        self.assertEqual(result.source, "deterministic")

    def test_classify_approval_gate_response_lgtm(self):
        result = classify_approval_gate_response("lgtm", use_llm_fallback=False)
        self.assertEqual(result.decision, "approve")

    def test_classify_approval_gate_response_not_yet_with_feedback(self):
        result = classify_approval_gate_response(
            "not yet, add audio chat",
            use_llm_fallback=False,
        )
        self.assertEqual(result.decision, "reject")
        self.assertEqual(result.feedback, "add audio chat")

    def test_classify_approval_gate_response_maybe_is_ambiguous(self):
        result = classify_approval_gate_response("maybe", use_llm_fallback=False)
        self.assertEqual(result.decision, "ambiguous")

    def test_classify_approval_gate_response_more_verbose_is_reject(self):
        result = classify_approval_gate_response(
            "Can you make the draft more verbose",
            use_llm_fallback=False,
        )
        self.assertEqual(result.decision, "reject")
        self.assertIn("verbose", result.feedback.lower())

    def test_format_workflow_gate_response_ack_includes_bridge_cta(self):
        ack = format_workflow_gate_response_ack(
            {"status": "approved"},
            workflow_type="prd_request",
        )
        self.assertIn("work orders", ack.lower())
        self.assertIn("jira", ack.lower())

    def test_should_auto_explain_workflow_artifact_provenance(self):
        metadata = {
            "workflow_id": "wf-1",
            "specialist_handoff": {
                "step_name": "draft_prd",
                "agent_id": "pm-agent",
                "output": {"result": {"prd_markdown": "# PRD"}},
            },
        }
        self.assertTrue(
            should_auto_explain_workflow_artifact(metadata, "is this from draft_prd?")
        )
        self.assertTrue(is_workflow_artifact_provenance_query("where did this come from?"))

    def test_should_auto_handle_workflow_gate_response_accepts_looks_good(self):
        tasks = [
            {"id": "t1", "step_name": "draft_prd", "status": "succeeded"},
            {
                "id": "gate-1",
                "step_name": "approve_prd",
                "status": "pending",
                "approval_required": True,
                "approval_status": "pending",
                "depends_on": ["t1"],
            },
        ]
        self.assertTrue(
            should_auto_handle_workflow_gate_response(
                {"workflow_id": "wf-1"},
                "looks good",
                tasks=tasks,
            )
        )

    def test_should_intercept_approval_gate_reply_for_ambiguous_text(self):
        tasks = [
            {"id": "t1", "step_name": "draft_prd", "status": "succeeded"},
            {
                "id": "gate-1",
                "step_name": "approve_prd",
                "status": "pending",
                "approval_required": True,
                "approval_status": "pending",
                "depends_on": ["t1"],
            },
        ]
        self.assertTrue(
            should_intercept_approval_gate_reply(
                {"workflow_id": "wf-1"},
                "maybe",
                tasks=tasks,
            )
        )
        self.assertFalse(
            should_auto_handle_workflow_gate_response(
                {"workflow_id": "wf-1"},
                "maybe",
                tasks=tasks,
            )
        )

    def test_execute_workflow_gate_response_rejects_with_feedback(self):
        self.session.metadata = {
            "workflow_id": "wf-1",
            "workflow_type": "prd_request",
            "mode": "workflow_linked",
        }
        with patch("ts_harness.workflows.engine.get_workflow_engine") as engine_cls:
            engine = engine_cls.return_value
            engine.get_status.return_value = {
                "tasks": [
                    {"id": "draft-1", "step_name": "draft_prd", "status": "succeeded"},
                    {
                        "id": "gate-1",
                        "workflow_id": "wf-1",
                        "workflow_type": "prd_request",
                        "step_name": "approve_prd",
                        "status": "pending",
                        "approval_required": True,
                        "approval_status": "pending",
                        "depends_on": ["draft-1"],
                    },
                ],
            }
            engine.handle_reject.return_value = {
                "id": "gate-1",
                "approval_status": "rejected",
            }

            result = execute_workflow_gate_response(
                self.session,
                tenant_id="default",
                agent_id="orchestrator",
                source="slack",
                user_text="not yet, add audio chat",
                use_llm_fallback=False,
            )

        engine.handle_reject.assert_called_once()
        self.assertEqual(result["status"], "rejected")
        self.assertEqual(
            engine.handle_reject.call_args.kwargs["comments"],
            "add audio chat",
        )

    def test_execute_workflow_gate_response_revision_phrase_routes_to_reject(self):
        self.session.metadata = {
            "workflow_id": "wf-1",
            "workflow_type": "prd_request",
            "mode": "workflow_linked",
        }
        with patch("ts_harness.workflows.engine.get_workflow_engine") as engine_cls:
            engine = engine_cls.return_value
            engine.get_status.return_value = {
                "tasks": [
                    {"id": "draft-1", "step_name": "draft_prd", "status": "succeeded"},
                    {
                        "id": "gate-1",
                        "workflow_id": "wf-1",
                        "workflow_type": "prd_request",
                        "step_name": "approve_prd",
                        "status": "pending",
                        "approval_required": True,
                        "approval_status": "pending",
                        "depends_on": ["draft-1"],
                    },
                ],
            }
            engine.handle_reject.return_value = {
                "id": "gate-1",
                "approval_status": "rejected",
            }

            result = execute_workflow_gate_response(
                self.session,
                tenant_id="default",
                agent_id="orchestrator",
                source="slack",
                user_text="Can you make the draft more verbose",
                use_llm_fallback=False,
            )

        engine.handle_reject.assert_called_once()
        self.assertEqual(result["status"], "rejected")
        self.assertIn("verbose", engine.handle_reject.call_args.kwargs["comments"].lower())

    def test_execute_workflow_gate_response_ambiguous_returns_clarification(self):
        self.session.metadata = {
            "workflow_id": "wf-1",
            "workflow_type": "prd_request",
            "mode": "workflow_linked",
        }
        result = execute_workflow_gate_response(
            self.session,
            tenant_id="default",
            agent_id="orchestrator",
            source="slack",
            user_text="maybe",
            use_llm_fallback=False,
        )
        self.assertEqual(result["status"], "ambiguous")
        self.assertIn("approve this PRD", result["summary"])

    def test_llm_classifier_fallback_for_gate(self):
        provider = FakeProvider(
            [
                {
                    "choices": [
                        {
                            "message": {
                                "content": '{"decision":"approve","feedback":""}',
                            }
                        }
                    ]
                }
            ]
        )
        result = classify_confirmation(
            "sounds reasonable to me",
            context="approval_gate",
            provider=provider,
        )
        self.assertEqual(result.decision, "approve")
        self.assertEqual(result.source, "llm")
        self.assertEqual(len(provider.calls), 1)
        self.assertIsNone(provider.calls[0]["tools"])

    def test_deterministic_workflow_start_context(self):
        approved = classify_confirmation_deterministic("go ahead", context="workflow_start")
        rejected = classify_confirmation_deterministic("no thanks", context="workflow_start")
        self.assertEqual(approved.decision, "approve")
        self.assertEqual(rejected.decision, "reject")

    def test_deterministic_does_not_treat_mention_prefixed_approve_as_approve(self):
        result = classify_confirmation_deterministic(
            "<@U123> approve",
            context="workflow_start",
        )
        self.assertEqual(result.decision, "none")

    def test_format_workflow_status_message_notes_queued_work(self):
        message = format_workflow_status_message(
            {
                "workflow_type": "prd_request",
                "status": "running",
                "tasks": [
                    {"id": "t1", "step_name": "intake", "status": "pending"},
                    {"id": "t2", "step_name": "draft_prd", "status": "pending", "depends_on": ["t1"]},
                ],
            }
        )
        self.assertIn("still queued", message.lower())
        self.assertNotIn("awaiting your approval", message)

    def test_format_workflow_status_message_for_pending_proposal(self):
        message = format_workflow_status_message(
            {
                "status": "awaiting_confirmation",
                "workflow_type": "prd_request",
                "summary": "checker game",
            }
        )
        self.assertIn("not started yet", message.lower())
        self.assertIn("checker game", message)

    def test_execute_workflow_status_query_uses_linked_workflow(self):
        self.session.metadata["workflow_id"] = "wf-1"
        self.session.metadata["mode"] = "workflow_linked"
        get_session_store().save(self.session)
        session = get_session_store().get(self.session.session_id)
        assert session is not None

        with patch("ts_harness.tools.workflow_tools.get_workflow_engine") as engine_cls:
            engine_cls.return_value.get_status.return_value = {
                "workflow_id": "wf-1",
                "workflow_type": "prd_request",
                "status": "running",
                "tasks": [{"step_name": "intake", "status": "pending"}],
            }
            result = execute_workflow_status_query(
                session,
                tenant_id="default",
                agent_id="orchestrator",
                source="slack",
            )

        self.assertEqual(result["workflow_id"], "wf-1")
        engine_cls.return_value.get_status.assert_called_once_with("wf-1")

    def test_is_workflow_artifact_query_matches_common_phrases(self):
        self.assertTrue(is_workflow_artifact_query("where's the PRD?"))
        self.assertTrue(is_workflow_artifact_query("show me the draft"))
        self.assertFalse(is_workflow_artifact_query("what's the status?"))
        self.assertFalse(is_workflow_artifact_query("yes"))

    def test_should_auto_show_workflow_artifact_requires_linked_workflow(self):
        metadata = {"workflow_id": "wf-1", "mode": "workflow_linked"}
        self.assertTrue(should_auto_show_workflow_artifact(metadata, "where's the PRD?"))
        self.assertFalse(should_auto_show_workflow_artifact({}, "where's the PRD?"))

    def test_format_workflow_artifact_message_renders_prd_markdown(self):
        message = format_workflow_artifact_message(
            {
                "display_name": "PRD review",
                "artifact_step": "draft_prd",
                "artifact": {
                    "prd_title": "Online Multiplayer Checker Game",
                    "prd_markdown": "# Overview\n\nReal-time checkers.",
                },
                "pending_approvals": [{"id": "gate-1"}],
            }
        )
        self.assertIn("Online Multiplayer Checker Game", message)
        self.assertIn("Real-time checkers.", message)
        self.assertIn("Reply yes to approve", message)

    def test_format_workflow_artifact_message_notes_in_progress(self):
        message = format_workflow_artifact_message(
            {
                "display_name": "PRD review",
                "artifact_steps": ["draft_prd"],
                "tasks": [
                    {"step_name": "intake", "status": "succeeded"},
                    {"step_name": "draft_prd", "status": "running"},
                ],
            }
        )
        self.assertIn("still being prepared", message.lower())

    def test_execute_workflow_artifact_query_uses_linked_workflow(self):
        self.session.metadata["workflow_id"] = "wf-1"
        self.session.metadata["mode"] = "workflow_linked"
        self.session.metadata["workflow_type"] = "prd_request"
        get_session_store().save(self.session)
        session = get_session_store().get(self.session.session_id)
        assert session is not None

        with patch("ts_harness.tools.workflow_tools.get_workflow_engine") as engine_cls:
            engine_cls.return_value.get_status.return_value = {
                "workflow_id": "wf-1",
                "workflow_type": "prd_request",
                "status": "running",
                "tasks": [
                    {
                        "id": "draft-1",
                        "step_name": "draft_prd",
                        "status": "succeeded",
                        "created_at": "2026-01-01",
                        "output": {"prd_markdown": "# Draft"},
                    }
                ],
                "pending_approvals": [],
            }
            result = execute_workflow_artifact_query(
                session,
                tenant_id="default",
                agent_id="orchestrator",
                source="slack",
            )

        self.assertEqual(result["artifact"]["prd_markdown"], "# Draft")
        self.assertEqual(result["artifact_step"], "draft_prd")


class IntakeResponseTests(unittest.TestCase):
    def setUp(self):
        reset_session_store()
        self.session = SessionRecord(
            session_id="slack:C123:thread-2",
            routing_key="rk",
            tenant_id="default",
            agent_id="orchestrator",
            source="slack",
            metadata={
                "channel": "slack",
                "channel_id": "C123",
                "thread_id": "thread-2",
                "workflow_id": "wf-1",
                "mode": "workflow_linked",
                "pending_workflow": {"summary": "Checker game PRD"},
            },
        )
        get_session_store().save(self.session)

    def test_should_auto_handle_intake_response_when_awaiting(self):
        tasks = [
            {"step_name": "intake", "status": "succeeded"},
            {
                "id": "wait-1",
                "step_name": "await_intake_answers",
                "status": "blocked",
                "error": "awaiting_external:channel.intake_response",
            },
        ]
        self.assertTrue(
            should_auto_handle_intake_response(
                self.session.metadata or {},
                "Web and mobile",
                tasks=tasks,
            )
        )

    def test_should_auto_handle_intake_response_when_wait_setup_failed(self):
        tasks = [
            {"step_name": "intake", "status": "succeeded"},
            {
                "id": "wait-1",
                "step_name": "await_intake_answers",
                "status": "blocked",
                "error": "wait_external setup failed: memory api unavailable",
            },
        ]
        self.assertTrue(
            should_auto_handle_intake_response(
                self.session.metadata or {},
                "looks good",
                tasks=tasks,
            )
        )

    def test_should_auto_handle_intake_response_when_wait_task_not_blocked_yet(self):
        tasks = [
            {"step_name": "intake", "status": "succeeded"},
            {
                "id": "wait-1",
                "step_name": "await_intake_answers",
                "status": "pending",
                "error": "",
            },
        ]
        self.assertTrue(
            should_auto_handle_intake_response(
                self.session.metadata or {},
                "Casual gamers\nWeb\nChat and leaderboards",
                tasks=tasks,
            )
        )

    def test_should_not_auto_handle_intake_when_not_waiting(self):
        tasks = [{"step_name": "draft_prd", "status": "running"}]
        self.assertFalse(
            should_auto_handle_intake_response(
                self.session.metadata or {},
                "Web and mobile",
                tasks=tasks,
            )
        )

    def test_execute_intake_response_resumes_workflow(self):
        session = get_session_store().get(self.session.session_id)
        assert session is not None
        with patch("ts_harness.workflows.engine.get_workflow_engine") as engine_cls:
            engine_cls.return_value.get_status.return_value = {
                "workflow_id": "wf-1",
                "tasks": [
                    {
                        "step_name": "intake",
                        "status": "succeeded",
                        "output": {"questions": ["Platform?"]},
                    },
                    {
                        "id": "wait-1",
                        "step_name": "await_intake_answers",
                        "status": "blocked",
                        "error": "awaiting_external:channel.intake_response",
                    },
                ],
            }
            engine_cls.return_value.resume_external.return_value = {
                "workflow_id": "wf-1",
                "task_id": "wait-1",
                "status": "running",
            }
            result = execute_intake_response(
                session,
                tenant_id="default",
                agent_id="orchestrator",
                source="slack",
                user_text="Web and mobile",
            )
        engine_cls.return_value.resume_external.assert_called_once()
        self.assertEqual(result["workflow_id"], "wf-1")
        self.assertNotIn("error", result)

    def test_execute_intake_response_recovers_failed_wait_setup(self):
        session = get_session_store().get(self.session.session_id)
        assert session is not None
        with patch("ts_harness.workflows.engine.get_workflow_engine") as engine_cls:
            engine = engine_cls.return_value
            engine.get_status.return_value = {
                "workflow_id": "wf-1",
                "tasks": [
                    {
                        "step_name": "intake",
                        "status": "succeeded",
                        "output": {"questions": ["Confirm?"]},
                    },
                    {
                        "id": "wait-1",
                        "workflow_id": "wf-1",
                        "workflow_type": "prd_request",
                        "step_name": "await_intake_answers",
                        "status": "blocked",
                        "error": "wait_external setup failed: memory api unavailable",
                    },
                ],
            }
            engine.client.resume_external.return_value = {
                "status": "resumed",
                "task_id": "wait-1",
            }
            engine.client.get_workflow.return_value = {
                "tasks": [
                    {
                        "id": "wait-1",
                        "workflow_id": "wf-1",
                        "workflow_type": "prd_request",
                        "step_name": "await_intake_answers",
                        "status": "succeeded",
                        "output": {"user_response": "looks good"},
                    },
                ],
            }
            result = execute_intake_response(
                session,
                tenant_id="default",
                agent_id="orchestrator",
                source="slack",
                user_text="looks good",
            )

        engine.resume_external.assert_not_called()
        engine.client.resume_external.assert_called_once()
        engine.client.complete_task_api.assert_not_called()
        engine.on_task_transition.assert_called_once()
        self.assertEqual(result["status"], "resumed")
        self.assertEqual(result["task_id"], "wait-1")

    def test_intake_answers_wait_for_ready_or_yes(self):
        from ts_harness.gateway.channel_confirmations import (
            UNANSWERED_NOTE,
            intake_answers_for_draft,
            intake_reply_goes_ahead,
            keep_intake_answer,
        )

        # The reply that sent the Project Fact Sheet alone must not start the draft.
        for text in ("attached is the Project Fact Sheet", "1. Yes, follow Nov 18.\n2. Employee number.", "Shared files are attached."):
            self.assertFalse(intake_reply_goes_ahead(text), msg=text)
        for text in ("ready", "yes", "Ready", "3. Weekly is fine.\nready", "ok"):
            self.assertTrue(intake_reply_goes_ahead(text), msg=text)
        self.assertFalse(intake_reply_goes_ahead("not ready yet"))

        waiting = {"id": "t-wait", "step_name": "await_intake_answers", "status": "blocked",
                   "error": "awaiting_external:channel.intake_response", "input": {}}
        engine = MagicMock()
        engine.get_status.side_effect = lambda _wid: {"tasks": [waiting]}
        memory = MagicMock()
        memory.merge_task_input.side_effect = lambda _tid, data, **_kw: waiting.update(input={**waiting["input"], **data})
        session = SessionRecord(session_id="s-int", routing_key="rk", tenant_id="t", agent_id="orchestrator",
                                source="web", metadata={"workflow_id": "wf-1"})
        with patch("ts_harness.workflows.engine.get_workflow_engine", return_value=engine), \
                patch("ts_harness.memory.client.get_memory_client", return_value=memory), \
                patch("ts_harness.workflows.intake.task_awaiting_intake_response", side_effect=lambda tasks: tasks[0] if tasks else None):
            kept = keep_intake_answer(session, "attached is the Project Fact Sheet\n\n<intake_sources>...fact sheet...</intake_sources>")
            self.assertEqual((kept["status"], kept["answers"]), ("answer_recorded", 1))
            self.assertIn("say **ready**", format_intake_response_ack(kept))
            keep_intake_answer(session, "1. Yes.")
            draft = intake_answers_for_draft(session, "2. Employee number.\nready")
            self.assertTrue(draft.startswith("attached is the Project Fact Sheet"))
            self.assertIn("1. Yes.", draft)
            self.assertIn("2. Employee number.\nready", draft)
            self.assertTrue(draft.endswith(UNANSWERED_NOTE))
            self.assertEqual(intake_answers_for_draft(session, "ready").count("1. Yes."), 1)
            waiting["input"] = {}
            self.assertTrue(intake_answers_for_draft(session, "yes").startswith("Accept the recommended answers."))

    def test_format_intake_response_ack(self):
        self.assertIn("queued the PRD draft", format_intake_response_ack({}))
        self.assertIn(
            "couldn't record",
            format_intake_response_ack({"error": "not waiting"}).lower(),
        )


if __name__ == "__main__":
    unittest.main()


class DetachFinishedProgramTests(unittest.TestCase):
    CONTENT_REQUEST = "Plan work from this content.\n\nGoal: add a Last workflow line."

    @classmethod
    def setUpClass(cls):
        from pathlib import Path

        from ts_harness.config.schema import load_runtime_config

        root = Path(__file__).resolve().parents[2]
        cls.config = load_runtime_config(root / "config" / "ts-harness-runtime.test.yaml")

    def setUp(self):
        reset_session_store()
        self.session = SessionRecord(
            session_id="web:live-content-5",
            routing_key="rk",
            tenant_id="default",
            agent_id="orchestrator",
            source="web",
            metadata={
                "channel": "web",
                "thread_id": "web:live-content-5",
                "binding_key": "web:web:web:live-content-5",
                "mode": "bridge_linked",
                "program_id": "prog-1",
                "program_type": "content_to_jira_work_orders",
                "program_phase": "file_jira",
                "program_artifacts": {"program_status": "succeeded"},
                "workflow_id": "wf-3",
                "active_workflow_id": "wf-3",
                "workflow_type": "file_work_orders_as_jira",
                "workflow_phase": "approved",
                "source_workflow_id": "wf-2",
                "approved_artifact": {"x": 1},
                "review_artifact": {"x": 1},
                "specialist_handoff": {"x": 1},
                "presentation_doc_url": "https://docs.example/d",
            },
        )
        get_session_store().save(self.session)

    def _memory(self, status: str) -> MagicMock:
        memory = MagicMock()
        memory.get_program.return_value = {"program": {"id": "prog-1", "status": status}, "workflows": []}
        return memory

    def _detach(self, text: str, memory: MagicMock):
        from ts_harness.gateway.channel_confirmations import detach_finished_program_for_new_request

        return detach_finished_program_for_new_request(self.session, text, config=self.config, memory=memory)

    def test_a_new_request_detaches_a_finished_program(self):
        from ts_harness.gateway.channel_confirmations import should_auto_propose_program
        from ts_harness.routing.intents import classify_channel_intent

        self.assertEqual(self._detach(self.CONTENT_REQUEST, self._memory("succeeded")), "prog-1")
        saved = get_session_store().get(self.session.session_id)
        self.assertEqual(
            saved.metadata,
            {
                "channel": "web",
                "thread_id": "web:live-content-5",
                "binding_key": "web:web:web:live-content-5",
                "previous_program_id": "prog-1",
            },
        )
        intent = classify_channel_intent(self.CONTENT_REQUEST, saved.metadata, config=self.config)
        self.assertEqual(intent.program_type, "content_to_jira_work_orders")
        self.assertTrue(should_auto_propose_program(intent, saved.metadata))

    def test_cancelled_and_failed_programs_also_detach(self):
        for status in ("cancelled", "failed"):
            self.setUp()
            self.assertEqual(self._detach(self.CONTENT_REQUEST, self._memory(status)), "prog-1")

    def test_a_running_or_blocked_program_stays_linked(self):
        for status in ("running", "blocked"):
            self.assertIsNone(self._detach(self.CONTENT_REQUEST, self._memory(status)))
            self.assertEqual(get_session_store().get(self.session.session_id).metadata["program_id"], "prog-1")

    def test_status_questions_and_plain_chat_keep_the_finished_program(self):
        for text in ("what's the status?", "show me the prd", "thanks, looks good"):
            memory = self._memory("succeeded")
            self.assertIsNone(self._detach(text, memory))
            memory.get_program.assert_not_called()
        self.assertEqual(get_session_store().get(self.session.session_id).metadata["program_id"], "prog-1")

    def test_an_unreachable_memory_api_keeps_the_program(self):
        memory = MagicMock()
        memory.get_program.side_effect = RuntimeError("connection refused")
        self.assertIsNone(self._detach(self.CONTENT_REQUEST, memory))
        self.assertEqual(get_session_store().get(self.session.session_id).metadata["program_id"], "prog-1")
