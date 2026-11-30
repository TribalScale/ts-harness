"""A revision that keeps the reviewed code on purpose goes back to the reviewer, not to failure.

The flow: the coding agent disputes a blocking finding (``.ts-harness/disputed-findings.json``,
or its summary) and leaves the branch identical to the reviewed head; the coding step completes
with the dispute; code review (or QA) re-judges it on the same head; if the gate upholds it, no
further revision starts and the stuck-step arbiter rules on the disagreement. A no-change with
no explanation still fails, and such an outcome is never retried more than once.
"""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from ts_harness.implementation import disputed_findings as df
from ts_harness.implementation.backends.base import CodingRequest
from ts_harness.implementation.backends.opencode import OpenCodeBackend, build_implement_prompt
from ts_harness.implementation.test_env import TestEnvironment
from ts_harness.implementation.verification import VerifyResult
from ts_harness.workflows import carry_forward, coding_job_stage
from ts_harness.workflows import stuck_arbiter as sa
from ts_harness.workflows.engine import WorkflowEngine
from ts_harness.workflows.hooks import build_default_registry
from ts_harness.workflows.hooks import revise_on_reject as ror
from ts_harness.workflows.work_order_waves import HUMAN_DECISION_KEY

PR = "https://github.com/org/web/pull/7"
DISPUTE = [{"finding": "packaging.steps.ts is out of scope",
            "reason": "Restoring it makes 'Scenario: weekend packaging date' fail on Saturdays: expected Friday, got Saturday"}]
SUMMARY = (
    "I reverted features/step_definitions/packaging.steps.ts as the review finding asked, ran the suite and the "
    "weekend scenario failed.\n\n"
    "I kept the fix deliberately because restoring the base version breaks the existing BDD scenario on weekends; "
    "the scope finding conflicts with the tests."
)


class HelperTests(unittest.TestCase):
    def test_reads_the_agents_dispute_file(self):
        with tempfile.TemporaryDirectory() as repo:
            (Path(repo) / ".ts-harness").mkdir()
            (Path(repo) / df.DISPUTE_FILE).write_text(json.dumps(DISPUTE))
            self.assertEqual(df.collect(repo), DISPUTE)
            df.clear_dispute_file(repo)
            self.assertEqual(df.collect(repo), [])

    def test_falls_back_to_a_summary_that_clearly_says_the_code_was_kept_and_why(self):
        with tempfile.TemporaryDirectory() as repo:
            found = df.collect(repo, SUMMARY)
        self.assertEqual(len(found), 1)
        self.assertIn("kept the fix deliberately", found[0]["reason"])
        self.assertEqual(df.summary_dispute("Implemented the change and all tests pass."), "")
        self.assertEqual(df.summary_dispute("I kept the import order."), "")

    def test_no_change_outcomes_are_recognised(self):
        self.assertTrue(df.no_change_outcome("deliver_work_order cannot succeed when run_coding_backend failed: "
                                             "revision produced no changes: the branch is identical to the reviewed head"))
        self.assertTrue(df.no_change_outcome("no changes to commit after OpenCode run"))
        self.assertEqual(df.no_change_outcome("opencode exit 1"), "")

    def test_the_revision_prompt_says_how_to_dispute_a_finding(self):
        prompt = build_implement_prompt("PROJ-12", "body", review_feedback="- [major/scope] restore the fixture")
        self.assertIn(df.DISPUTE_FILE, prompt)
        self.assertNotIn(df.DISPUTE_FILE, build_implement_prompt("PROJ-12", "body"))


class OpenCodeNoChangeTests(unittest.TestCase):
    def _run(self, repo: Path, stdout: str = "", committed: bool = False):
        def runner(cmd, **_kwargs):
            completed = MagicMock(returncode=0, stdout="", stderr="")
            if cmd[:2] == ["git", "rev-parse"]:
                completed.stdout = "abc123\n"
            return completed

        backend = OpenCodeBackend(runner=runner, verification_fix_passes=0)
        request = CodingRequest(
            repo_url="https://github.com/org/web.git", base_branch="main", work_order_id="PROJ-12",
            work_order_body="weekend dates", workspace_dir=Path("/tmp/ws"), provider="anthropic",
            pr_url=PR, review_feedback="- [major/scope] restore packaging.steps.ts",
        )
        pushed: list[str] = []

        def opencode(_cmd, **_k):
            disputes = Path(repo) / df.DISPUTE_FILE
            if getattr(self, "write_dispute", False):
                disputes.parent.mkdir(exist_ok=True)
                disputes.write_text(json.dumps(DISPUTE))
            return MagicMock(returncode=0, stdout=stdout, stderr="")

        with (
            patch("ts_harness.implementation.backends.opencode.resolve_coding_backend_credentials", return_value=("anthropic", "key")),
            patch.dict(os.environ, {"GITHUB_TOKEN": "ghp_test"}),
            patch.object(backend, "_revision_target", return_value=("", "")),
            patch("ts_harness.implementation.backends.opencode.set_pull_request_draft", return_value=False),
            patch("ts_harness.implementation.backends.opencode.ensure_repo_clone", return_value=repo),
            patch("ts_harness.implementation.backends.opencode.create_work_branch"),
            patch.object(backend, "_prepare_test_env", return_value=(TestEnvironment(python="python3"), "")),
            patch("ts_harness.implementation.backends.opencode.install_declared_dependencies", return_value=""),
            patch("ts_harness.implementation.backends.opencode.resolve_opencode_binary", return_value="opencode"),
            patch.object(backend, "_run_opencode", side_effect=opencode),
            patch("ts_harness.implementation.backends.opencode.verify_implementation",
                  return_value=VerifyResult(ok=True, reasons=[], summary="ok", log_tail="")),
            patch("ts_harness.implementation.backends.opencode.commit_all_changes", return_value=committed),
            patch("ts_harness.implementation.backends.opencode.list_changed_files",
                  return_value=["features/step_definitions/packaging.steps.ts"] if committed else []),
            patch("ts_harness.implementation.backends.opencode.push_branch", side_effect=lambda *a, **k: pushed.append("pushed")),
        ):
            result = backend.implement(request)
        return result, pushed

    def test_a_disputed_no_change_revision_reports_the_dispute_and_pushes_nothing(self):
        self.write_dispute = True
        with tempfile.TemporaryDirectory() as repo:
            result, pushed = self._run(Path(repo))
        self.assertFalse(result.ok)
        self.assertTrue(str(result.error).startswith(df.REVISION_DISPUTED), result.error)
        self.assertEqual(result.disputed_findings, DISPUTE)
        self.assertEqual(result.pr_url, PR)
        self.assertEqual(pushed, [])

    def test_a_revision_identical_to_the_reviewed_head_with_a_dispute_reports_it(self):
        # Reverted and restored: a commit, but no net change against the head the gate reviewed.
        self.write_dispute = True
        with tempfile.TemporaryDirectory() as repo:
            result, pushed = self._run(Path(repo), committed=True)
        self.assertTrue(str(result.error).startswith(df.REVISION_DISPUTED), result.error)
        self.assertEqual(pushed, [])

    def test_identical_to_the_reviewed_head_without_an_explanation_still_fails(self):
        with tempfile.TemporaryDirectory() as repo:
            result, pushed = self._run(Path(repo), committed=True)
        self.assertIn("revision produced no changes", str(result.error))
        self.assertEqual(pushed, [])

    def test_the_agents_summary_is_used_when_it_wrote_no_file(self):
        with tempfile.TemporaryDirectory() as repo:
            result, _ = self._run(Path(repo), stdout=SUMMARY)
        self.assertTrue(str(result.error).startswith(df.REVISION_DISPUTED), result.error)
        self.assertEqual(result.disputed_findings[0]["source"], "summary")

    def test_an_unexplained_no_change_still_fails(self):
        with tempfile.TemporaryDirectory() as repo:
            result, pushed = self._run(Path(repo), stdout="Done.")
        self.assertFalse(result.ok)
        self.assertEqual(result.error, "no changes to commit after OpenCode run")
        self.assertEqual(result.disputed_findings, [])
        self.assertEqual(pushed, [])


def _job(error, disputes=None):
    result = {"ok": False, "error": error, "pr_url": PR, "work_order_id": "PROJ-12", "changed_files": []}
    if disputes is not None:
        result["disputed_findings"] = disputes
    return {"id": "job-1", "status": "succeeded", "result": result}


DISPUTED_ERROR = f"{df.REVISION_DISPUTED}: the revision left the branch identical to the reviewed head"


class CodingStepTests(unittest.TestCase):
    def test_a_review_revision_that_disputes_completes_with_the_dispute(self):
        result = coding_job_stage.dispatch_result(_job(DISPUTED_ERROR, DISPUTE), None, {"_revision_source": "finalize_code_review"})
        self.assertEqual(result["status"], "succeeded")
        self.assertEqual(result["output"]["disputed_findings"], DISPUTE)
        self.assertNotIn("error", result["output"])

    def test_the_contract_accepts_it_with_the_existing_pr(self):
        contract = {"output_schema": {"type": "object", "required": ["work_order_id", "pr_url"]},
                    "semantic_validators": ["validate_coding_backend_pr_url"]}
        result = coding_job_stage.dispatch_result(_job(DISPUTED_ERROR, DISPUTE), contract, {"_revision_source": "qa_gate"})
        self.assertEqual(result["status"], "succeeded", result.get("error"))
        self.assertEqual(result["output"]["pr_url"], PR)

    def test_other_revisions_and_unexplained_no_changes_still_block(self):
        # A CI-failure revision has no reviewer to re-judge a dispute: it fails as before.
        ci = coding_job_stage.dispatch_result(_job(DISPUTED_ERROR, DISPUTE), None, {"_revision_source": "await_pr_checks"})
        self.assertEqual(ci["status"], "blocked")
        plain = coding_job_stage.dispatch_result(
            _job("revision produced no changes: the branch is identical to the reviewed head"), None,
            {"_revision_source": "finalize_code_review"})
        self.assertEqual(plain["status"], "blocked")
        self.assertIn("revision produced no changes", plain["error"])


def _deliver(i, status="succeeded", source="", disputes=None):
    output = {"pr_url": PR, "work_order_id": "PROJ-12"}
    if disputes:
        output["disputed_findings"] = disputes
    return {"id": f"deliver-{i}", "workflow_id": "wf-d", "workflow_type": "deliver_work_order", "step_name": "deliver_work_order",
            "status": status, "input": {"work_order_id": "PROJ-12", **({"_revision_source": source} if source else {})},
            "output": output, "created_at": f"2026-01-0{i}"}


class GateInputTests(unittest.TestCase):
    def tasks(self):
        return [_deliver(1), _deliver(2, source="finalize_code_review", disputes=DISPUTE)]

    def test_code_review_after_the_dispute_gets_it_to_re_judge(self):
        review = {"id": "cr-3", "step_name": "code_review", "created_at": "2026-01-03"}
        self.assertEqual(df.gate_input(review, self.tasks())["disputed_findings"], DISPUTE)

    def test_qa_does_not_get_a_review_dispute_and_a_newer_run_replaces_it(self):
        qa = {"id": "qa-3", "step_name": "qa_gate", "created_at": "2026-01-03"}
        self.assertEqual(df.gate_input(qa, self.tasks()), {})
        review = {"id": "cr-4", "step_name": "code_review", "created_at": "2026-01-05"}
        self.assertEqual(df.gate_input(review, [*self.tasks(), _deliver(3, source="finalize_code_review")]), {})

    def test_a_disputed_gate_never_reuses_its_old_verdict(self):
        self.assertIsNone(carry_forward.carried_output({"step_name": "code_review"}, {"disputed_findings": DISPUTE}, []))


ERROR = "barrier_blocked: code_review_blocked: 1 blocking findings"


def _finalize():
    return {"id": "finalize-4", "workflow_id": "wf-d", "workflow_type": "deliver_work_order", "step_name": "finalize_code_review",
            "status": "blocked", "error": ERROR, "input": {},
            "output": {"review_feedback": "- [major/scope] restore packaging.steps.ts", "verdict": "block"},
            "created_at": "2026-01-05"}


class UpheldDisputeTests(unittest.TestCase):
    def setUp(self):
        self.client = MagicMock()
        self.engine = WorkflowEngine(client=self.client, registry=build_default_registry())
        self.notified: list[dict] = []
        notify = patch.object(self.engine, "_maybe_notify", side_effect=lambda ctx, event: self.notified.append(dict(ctx.extras)) or {})
        notify.start()
        self.addCleanup(notify.stop)
        phase = patch.object(self.engine, "_maybe_complete_program_phase", return_value=None)
        phase.start()
        self.addCleanup(phase.stop)

    def test_review_upholding_a_dispute_goes_to_the_arbiter_without_a_new_revision(self):
        finalize = _finalize()
        self.client.get_workflow.return_value = {
            "workflow": {"id": "wf-d", "workflow_type": "deliver_work_order"},
            "tasks": [_deliver(1), _deliver(2, source="finalize_code_review", disputes=DISPUTE), finalize],
        }
        result = self.engine.on_task_transition(finalize, "blocked", dispatch_result={"output": finalize["output"]}, error=ERROR)

        self.assertEqual((result["status"], result["reason"]), ("revision_limit", df.UPHELD))
        self.client.create_tasks_bulk.assert_not_called()
        task_id, patched = self.client.merge_task_input.call_args.args
        self.assertEqual((task_id, patched[HUMAN_DECISION_KEY]["reason"]), ("finalize-4", df.UPHELD))
        self.assertIn("Saturdays", self.notified[-1]["channel_text"])

    def test_without_a_dispute_the_ordinary_revision_runs(self):
        tasks = [_deliver(1), _deliver(2, source="finalize_code_review"), _finalize()]
        self.assertIsNone(df.upheld(tasks, "finalize_code_review", "deliver_work_order"))

    def test_a_persons_revise_after_an_upheld_dispute_still_goes_through(self):
        tasks = [_deliver(1), _deliver(2, source="finalize_code_review", disputes=DISPUTE)]
        memory = MagicMock()
        memory.get_workflow.return_value = {"workflow": {"id": "wf-d"}, "tasks": tasks}
        stage = SimpleNamespace(on_block={"hook": "revise_on_reject", "max_revisions": 3,
                                          "revise": {"step_name": "deliver_work_order", "agent_id": "dev-agent"}})
        ctx = SimpleNamespace(task={"id": "finalize-4", "step_name": "finalize_code_review"}, stage=stage,
                              runner_event="blocked", extras={"error": ERROR, "grant": {"actor": "a person"}},
                              memory_client=memory, workflow_id="wf-d", actor="a person", reject_comments="x", workflow={})
        with self.assertRaisesRegex(ValueError, "no succeeded source task"):
            ror.handle(ctx)  # it builds a revision (this fixture has no source step configured)


def _summary(step="finalize_code_review", reason=df.UPHELD, error=ERROR, decisions=("retry", "revise", "accept", "stop")):
    return {"workflow_id": "wf-d", "task_id": "finalize-4", "step_name": step, "work_order": "PROJ-12",
            "decisions": list(decisions), "error": error, "feedback": "", "pr_url": PR, "reason": reason}


SCOPE = {"severity": "major", "category": "scope", "file": "features/step_definitions/packaging.steps.ts",
         "message": "Out of scope: restore the base version"}


def _task(step="finalize_code_review", findings=(SCOPE,), arbiter=None):
    data = {HUMAN_DECISION_KEY: {"reason": df.UPHELD, "since": "2026-01-06"}}
    if arbiter:
        data[sa.ARBITER_KEY] = arbiter
    return {"id": "finalize-4", "workflow_id": "wf-d", "step_name": step, "status": "blocked", "input": data,
            "output": {"findings": list(findings)}, "created_at": "2026-01-05"}


def _verdict(**fields):
    return {"category": "reviewer_wrong", "action": "override", "confidence": 0.85,
            "override": [{"finding": "Out of scope", "grounds": "conflicts_with_tests",
                          "evidence": "Scenario: weekend packaging date fails on Saturdays when the fixture is restored"}],
            "reason": "The scope finding conflicts with an existing BDD scenario.", **fields}


class ArbiterTests(unittest.TestCase):
    def decide(self, verdict, summary=None, task=None, taken=0, reruns=0):
        return sa.decide(verdict, summary=summary or _summary(), task=task or _task(), taken=taken,
                         autonomy="autonomous", reruns=reruns)

    def test_a_reviewer_vs_tests_conflict_is_overridden_with_a_note(self):
        plan = self.decide(_verdict())
        self.assertEqual(plan["do"], "accept")
        self.assertIn("weekend packaging date", plan["guidance"])

    def test_the_tests_ground_needs_a_dispute_and_never_covers_security(self):
        no_dispute = _summary(reason="revision_limit")
        self.assertIsNone(self.decide(_verdict(), summary=no_dispute)["do"])
        security = {**SCOPE, "category": "security"}
        self.assertIsNone(self.decide(_verdict(), task=_task(findings=(security,)))["do"])

    def test_it_never_retries_a_no_change_or_an_upheld_dispute(self):
        retry = _verdict(category="agent_off_track", action="retry")
        self.assertIsNone(self.decide(retry)["do"])
        coding = _summary(step="deliver_work_order", reason="failed_run", decisions=("retry", "revise", "stop"),
                          error="deliver_work_order cannot succeed when run_coding_backend failed: revision produced no changes")
        plan = self.decide(retry, summary=coding, task=_task("deliver_work_order", findings=()))
        self.assertIsNone(plan["do"])
        self.assertIn("ends the same way", plan["why"])

    def test_a_no_change_is_re_run_at_most_once(self):
        coding = _summary(step="deliver_work_order", reason="failed_run", decisions=("retry", "revise", "stop"),
                          error="revision produced no changes: the branch is identical to the reviewed head")
        revise = _verdict(category="agent_off_track", action="revise", guidance="Keep the fix and add a comment why.")
        self.assertEqual(self.decide(revise, summary=coding, task=_task("deliver_work_order", findings=()))["do"], "revise")
        again = self.decide(revise, summary=coding, task=_task("deliver_work_order", findings=()), taken=1, reruns=1)
        self.assertIsNone(again["do"])

    def test_the_judge_sees_the_dispute_and_the_action_is_marked(self):
        task = _task()
        tasks = [_deliver(1), _deliver(2, source="finalize_code_review", disputes=DISPUTE), task]
        engine = MagicMock()
        engine.client.get_workflow.return_value = {"workflow": {"id": "wf-d"}, "tasks": tasks}
        memory = MagicMock()
        memory.list_coding_jobs.return_value = []
        prompts: list[str] = []
        with patch("ts_harness.workflows.human_decisions.stuck_summary", return_value=_summary()), \
                patch.object(sa.triage, "project_autonomy", return_value="autonomous"), \
                patch.object(sa, "_comment_on_pr"):
            out = sa.arbitrate_one(engine, task, memory=memory,
                                   model_call=lambda p: prompts.append(p) or json.dumps(_verdict()))
        self.assertEqual(out["acted"], "override")
        self.assertIn("Saturdays", prompts[0])
        self.assertIn("reviewer-vs-tests", prompts[0])
        saved = engine.client.merge_task_input.call_args_list[-1].args[1][sa.ARBITER_KEY]
        self.assertTrue(saved["actions"][-1]["no_change"])


if __name__ == "__main__":
    unittest.main()
