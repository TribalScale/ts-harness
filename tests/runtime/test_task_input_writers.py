"""Writers of a step's input change only their own keys, as stored now (not from an older copy)."""

from __future__ import annotations

import copy
import importlib.util
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from ts_harness.memory.client import MemoryApiConflict
from ts_harness.memory.task_input import CONFLICT_CODE

REPO_ROOT = Path(__file__).resolve().parents[2]
PR1, PR2, PR3 = (f"https://github.com/o/r/pull/{n}" for n in (1, 2, 3))


class StoredStep:
    """One stored step behind a memory client, with the gateway's merge and version rules."""

    def __init__(self, task_input: dict, version: int = 0):
        self.input = copy.deepcopy(task_input)
        self.version = version
        self.merges: list[dict] = []

    def task(self) -> dict:
        return {"id": "t1", "workflow_id": "wf", "input": copy.deepcopy(self.input), "input_version": self.version}

    def get_workflow(self, _workflow_id):
        return {"tasks": [self.task()]}

    def merge_task_input(self, task_id, set=None, remove=None, *, actor, expected_version=None):  # noqa: A002
        self.merges.append({"set": copy.deepcopy(set), "remove": remove, "expected_version": expected_version})
        if expected_version is not None and expected_version != self.version:
            raise MemoryApiConflict("changed", {"code": CONFLICT_CODE, "version": self.version})
        updated = {k: v for k, v in {**self.input, **copy.deepcopy(set or {})}.items() if k not in (remove or [])}
        if updated != self.input:
            self.input, self.version = updated, self.version + 1
        return {"id": task_id, "input": copy.deepcopy(self.input), "input_version": self.version}

    def resume_external(self, workflow_id, **kwargs):
        self.resumed = kwargs
        return {"status": "resumed"}


class MatchAllMergeTests(unittest.TestCase):
    """Two PRs of a set merge at once: each webhook read the wait before the other wrote."""

    def _resume(self, step: StoredStep, stale: dict, incoming: str, expected: list[str]):
        from ts_harness.workflows.hooks import wait_external

        ctx = SimpleNamespace(memory_client=step, actor="github-webhook", workflow_id="wf")
        with mock.patch.object(wait_external, "resolve_match_all_urls", return_value=expected):
            return wait_external._resume_match_all(
                ctx, task=stale, match_all_cfg={"x": 1}, tasks=[], workflow={},
                event_type="github.merge", payload={"pr_url": incoming},
            )

    def test_the_second_merge_keeps_the_first(self):
        step = StoredStep({"_merge_received": []})
        stale = step.task()
        step.merge_task_input("t1", {"_merge_received": [PR1]}, actor="other webhook")
        result = self._resume(step, stale, PR2, [PR1, PR2, PR3])
        self.assertEqual(step.input["_merge_received"], [PR1, PR2])
        self.assertEqual((result["received"], result["remaining"]), ([PR1, PR2], [PR3]))
        self.assertEqual([m["expected_version"] for m in step.merges[1:]], [0, 1])  # conflict, re-read, retry

    def test_the_last_merge_resumes_even_from_a_stale_read(self):
        step = StoredStep({"_merge_received": []})
        stale = step.task()
        step.merge_task_input("t1", {"_merge_received": [PR1]}, actor="other webhook")
        result = self._resume(step, stale, PR2, [PR1, PR2])
        self.assertEqual(result["status"], "resumed")
        self.assertEqual(step.resumed["task_output"]["merged_pr_urls"], [PR1, PR2])


class IntakeAnswerTests(unittest.TestCase):
    def test_two_quick_replies_both_stay(self):
        from ts_harness.gateway import channel_confirmations as cc

        step = StoredStep({"summary": "bug", "answers": ["first"]}, version=2)
        stale = step.task()
        step.merge_task_input("t1", {"answers": ["first", "second"]}, actor="other reply")
        session = SimpleNamespace(metadata={})
        with mock.patch("ts_harness.memory.client.get_memory_client", return_value=step):
            result = cc.record_intake_answer(session, stale, "third")
        self.assertEqual(step.input["answers"], ["first", "second", "third"])
        self.assertEqual(step.input["summary"], "bug")
        self.assertEqual(result["answers"], 3)


class HumanDecisionWriterTests(unittest.TestCase):
    def test_a_decision_log_entry_is_merged_as_one_key(self):
        from ts_harness.workflows import human_decisions

        step = StoredStep({"work_order_id": "WO-1", "_awaiting_human_decision": {"reason": "x"}})
        stale = step.task()
        step.merge_task_input("t1", remove=["_awaiting_human_decision"], actor="retry")
        engine = SimpleNamespace(client=step)
        human_decisions._record_decision(engine, stale, "retry", "dana@example.com", "")
        self.assertNotIn("_awaiting_human_decision", step.input)
        self.assertEqual(step.input[human_decisions.DECISION_LOG_KEY][-1]["action"], "retry")


class RunnerFillTests(unittest.TestCase):
    def test_filled_inputs_write_only_the_keys_that_changed(self):
        spec = importlib.util.spec_from_file_location("workflow_runner_fill", REPO_ROOT / "scripts" / "workflow-runner.py")
        runner = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(runner)
        client = mock.MagicMock()
        stored = {"a": 1, "keep": "x"}
        task = {"id": "t1", "workflow_id": "wf", "input": stored}
        with mock.patch.object(runner, "_workflow_engine", return_value=SimpleNamespace(client=client)), \
                mock.patch("ts_harness.workflows.hooks.hydrate_input.fill_missing_inputs",
                           return_value={"a": 1, "keep": "x", "repo_url": "https://github.com/o/r"}):
            filled = runner.WorkflowRunner._fill_stage_inputs(mock.MagicMock(), task, mock.MagicMock(), dict(stored))
        self.assertEqual(filled["repo_url"], "https://github.com/o/r")
        client.merge_task_input.assert_called_once_with("t1", {"repo_url": "https://github.com/o/r"}, actor="workflow-runner")
        client.patch_task_input.assert_not_called()


if __name__ == "__main__":
    unittest.main()
