"""A step's input merge and input_version (migration 059), against real Postgres."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

from tests.pg_support import PgTestCase, requires_pg

REPO_ROOT = Path(__file__).resolve().parents[2]
FLAG = "_awaiting_human_decision"


def _gateway():
    spec = importlib.util.spec_from_file_location("memory_gateway_input_version", REPO_ROOT / "scripts" / "memory-gateway.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@requires_pg
class TaskInputVersionTests(PgTestCase):
    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        cls.gw = _gateway()

    def _task(self, task_input: dict, *, status: str = "blocked", error: str = "review blocked") -> str:
        with self.db.connect() as conn, conn.cursor() as cur:
            cur.execute("INSERT INTO workflows (workflow_type, status) VALUES ('deliver_work_order', 'running') RETURNING id")
            workflow = str(cur.fetchone()["id"])
            cur.execute(
                "INSERT INTO workflow_tasks (workflow_id, step_name, agent_id, status, error, input, attempt) "
                "VALUES (%s, 'finalize', 'dev-agent', %s, %s, %s::jsonb, 0) RETURNING id",
                (workflow, status, error, json.dumps(task_input)),
            )
            task_id = str(cur.fetchone()["id"])
            conn.commit()
        return task_id

    def _stored(self, task_id: str) -> tuple[dict, int]:
        with self.db.connect() as conn, conn.cursor() as cur:
            cur.execute("SELECT input, input_version FROM workflow_tasks WHERE id = %s", (task_id,))
            row = cur.fetchone()
        return row["input"], row["input_version"]

    def _call(self, fn, *args):
        with self.db.connect() as conn:
            return fn(conn, *args)

    def test_merge_sets_and_removes_keys_and_keeps_the_rest(self):
        task_id = self._task({"a": 1, "b": {"x": 1}, FLAG: {"reason": "limit"}})
        result = self._call(self.gw.merge_workflow_task_input, task_id, {"set": {"b": {"y": 2}, "c": None}, "remove": [FLAG], "actor": "t"})
        self.assertEqual(result["input"], {"a": 1, "b": {"y": 2}, "c": None})
        self.assertEqual(result["input_version"], 1)
        self.assertEqual(self._stored(task_id), ({"a": 1, "b": {"y": 2}, "c": None}, 1))

    def test_merge_on_a_null_input_and_an_empty_merge(self):
        task_id = self._task({})
        with self.db.connect() as conn, conn.cursor() as cur:
            cur.execute("UPDATE workflow_tasks SET input = NULL WHERE id = %s", (task_id,))
            conn.commit()
        self.assertEqual(self._call(self.gw.merge_workflow_task_input, task_id, {"set": {"a": 1}})["input"], {"a": 1})
        before = self._stored(task_id)
        self.assertEqual(self._call(self.gw.merge_workflow_task_input, task_id, {})["input_version"], before[1])
        self.assertEqual(self._stored(task_id), before)

    def test_every_write_path_bumps_the_version(self):
        task_id = self._task({"a": 1})
        versions = [self._stored(task_id)[1]]

        def step(fn, *args):
            self._call(fn, *args)
            versions.append(self._stored(task_id)[1])

        step(self.gw.patch_workflow_task_input, task_id, {"input": {"a": 2, FLAG: {"reason": "x"}}})
        step(self.gw.merge_workflow_task_input, task_id, {"set": {"b": 1}})
        step(self.gw.resume_blocked_task, {"id": task_id, "input": {"qa_feedback": "go"}, "remove": [FLAG]})
        self.assertNotIn(FLAG, self._stored(task_id)[0])
        with self.db.connect() as conn, conn.cursor() as cur:  # park it again, then retry it
            cur.execute("UPDATE workflow_tasks SET status = 'failed', input = input || %s::jsonb WHERE id = %s",
                        (json.dumps({FLAG: {"reason": "y"}}), task_id))
            conn.commit()
        versions.append(self._stored(task_id)[1])
        step(self.gw.retry_workflow_task, {"id": task_id})
        self.assertNotIn(FLAG, self._stored(task_id)[0])
        step(self.gw.mark_wait_deadline, {"id": task_id, "kind": "expired", "recommended_action": "cancel"})
        self.assertEqual(versions, list(range(len(versions))))
        # A write that leaves the input as it is does not move the version.
        with self.db.connect() as conn, conn.cursor() as cur:
            cur.execute("UPDATE workflow_tasks SET error = 'x' WHERE id = %s", (task_id,))
            conn.commit()
        self.assertEqual(self._stored(task_id)[1], versions[-1])

    def test_a_stale_expected_version_is_refused_and_changes_nothing(self):
        task_id = self._task({"a": 1})
        self._call(self.gw.merge_workflow_task_input, task_id, {"set": {"a": 2}})
        for fn, body in (
            (self.gw.merge_workflow_task_input, {"set": {"a": 3}, "expected_version": 0}),
            (self.gw.patch_workflow_task_input, {"input": {"a": 3}, "expected_version": 0}),
        ):
            with self.subTest(fn=fn.__name__), self.assertRaises(self.gw.TaskInputConflict) as caught:
                self._call(fn, task_id, body)
            self.assertEqual(caught.exception.current, 1)
        self.assertEqual(self._stored(task_id), ({"a": 2}, 1))
        ok = self._call(self.gw.patch_workflow_task_input, task_id, {"input": {"a": 3}, "expected_version": 1})
        self.assertEqual(ok["input_version"], 2)

    def test_a_missing_task_is_not_found(self):
        with self.assertRaisesRegex(ValueError, "not found"):
            self._call(self.gw.merge_workflow_task_input, "00000000-0000-4000-8000-0000000000ff", {"set": {"a": 1}})

    def test_a_retry_then_a_stale_writer_does_not_bring_back_the_flag(self):
        # The incident: the arbiter read the parked step, a retry cleared the flag and re-queued it,
        # then the arbiter saved its note. Merging only its own key leaves the flag cleared.
        task_id = self._task({"work_order_id": "WO-1", FLAG: {"reason": "limit"}}, status="failed")
        stale_input, stale_version = self._stored(task_id)
        self._call(self.gw.retry_workflow_task, {"id": task_id})
        self._call(self.gw.merge_workflow_task_input, task_id, {"set": {"_arbiter": {"label": "judged"}}, "actor": "arbiter"})
        stored, _ = self._stored(task_id)
        self.assertNotIn(FLAG, stored)
        self.assertEqual(stored["_arbiter"], {"label": "judged"})
        # A full replace from the stale copy is refused when it says which version it read.
        with self.assertRaises(self.gw.TaskInputConflict):
            self._call(self.gw.patch_workflow_task_input, task_id,
                       {"input": {**stale_input, "_arbiter": {}}, "expected_version": stale_version})
        self.assertNotIn(FLAG, self._stored(task_id)[0])
