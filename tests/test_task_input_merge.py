"""Atomic merge of a step's input and the input version (migration 059), without a database."""

from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import sys
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "runtime"))

from ts_harness.memory import task_input as ti  # noqa: E402
from ts_harness.memory.client import MemoryApiConflict, MemoryClient  # noqa: E402

TASK_ID = "00000000-0000-4000-8000-000000000001"
MIGRATION = REPO_ROOT / "database" / "migrations" / "059_task_input_version.sql"


def load(name: str, relative: str):
    spec = importlib.util.spec_from_file_location(name, REPO_ROOT / relative)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class FakeCursor:
    def __init__(self, rows=None):
        self.rows = list(rows or [])
        self.calls = []

    def execute(self, sql, params=None):
        self.calls.append((" ".join(sql.split()), params))

    def fetchone(self):
        return self.rows.pop(0) if self.rows else None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class FakeConnection:
    def __init__(self, cursor):
        self._cursor = cursor
        self.committed = False

    def cursor(self):
        return self._cursor

    def commit(self):
        self.committed = True


class MigrationTests(unittest.TestCase):
    def test_every_input_change_bumps_the_version(self):
        sql = MIGRATION.read_text()
        self.assertIn("ADD COLUMN IF NOT EXISTS input_version INTEGER NOT NULL DEFAULT 0", sql)
        self.assertIn("BEFORE UPDATE ON workflow_tasks", sql)
        self.assertIn("WHEN (NEW.input IS DISTINCT FROM OLD.input)", sql)
        self.assertIn("NEW.input_version := COALESCE(OLD.input_version, 0) + 1", sql)

    def test_it_runs_after_058(self):
        script = (REPO_ROOT / "scripts" / "ops" / "migrate-db.sh").read_text()
        self.assertLess(script.index("058_task_output_patch_audit.sql"), script.index("059_task_input_version.sql"))


class GatewayMergeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.gw = load("memory_gateway_merge", "scripts/memory-gateway.py")

    def test_merge_sets_and_removes_in_one_update_and_audits(self):
        cursor = FakeCursor(rows=[{"input": {"a": 1, "b": 2}, "input_version": 4}])
        conn = FakeConnection(cursor)
        result = self.gw.merge_workflow_task_input(
            conn, TASK_ID, {"set": {"b": 2}, "remove": ["_awaiting_human_decision"], "actor": "arbiter"}
        )
        self.assertEqual(result, {"id": TASK_ID, "input": {"a": 1, "b": 2}, "input_version": 4})
        self.assertTrue(conn.committed)
        sql, params = cursor.calls[0]
        self.assertIn("SET input = (COALESCE(input, '{}'::jsonb) || %s::jsonb) - %s::text[]", sql)
        self.assertIn("(%s::integer IS NULL OR input_version = %s::integer)", sql)
        self.assertIn("RETURNING input, input_version", sql)
        self.assertEqual(params, (json.dumps({"b": 2}), ["_awaiting_human_decision"], TASK_ID, None, None))
        audit_sql, audit_params = cursor.calls[1]
        self.assertIn("INSERT INTO session_audit_log", audit_sql)
        self.assertEqual(audit_params[1:3], ("arbiter", "workflow_task_input_patched"))
        self.assertEqual(json.loads(audit_params[4])["remove"], ["_awaiting_human_decision"])

    def test_merge_passes_the_expected_version(self):
        cursor = FakeCursor(rows=[{"input": {}, "input_version": 8}])
        self.gw.merge_workflow_task_input(FakeConnection(cursor), TASK_ID, {"set": {"a": 1}, "expected_version": 7})
        self.assertEqual(cursor.calls[0][1][-2:], (7, 7))

    def test_a_stale_expected_version_is_a_conflict_with_the_current_version(self):
        cursor = FakeCursor(rows=[None, {"input_version": 9}])
        conn = FakeConnection(cursor)
        with self.assertRaises(self.gw.TaskInputConflict) as caught:
            self.gw.merge_workflow_task_input(conn, TASK_ID, {"set": {"a": 1}, "expected_version": 3})
        self.assertEqual(caught.exception.current, 9)
        self.assertFalse(conn.committed)

    def test_a_missing_task_is_not_found(self):
        with self.assertRaisesRegex(ValueError, "not found"):
            self.gw.merge_workflow_task_input(FakeConnection(FakeCursor()), TASK_ID, {"set": {"a": 1}})

    def test_bad_bodies_are_rejected(self):
        for body in (
            {"set": []},
            {"remove": "a"},
            {"remove": [1]},
            {"set": {"a": 1}, "remove": ["a"]},
            {"set": {"a": 1}, "expected_version": "x"},
            {"set": {"a": 1}, "expected_version": True},
        ):
            with self.subTest(body=body), self.assertRaises(ValueError):
                self.gw.merge_workflow_task_input(FakeConnection(FakeCursor()), TASK_ID, body)

    def test_replace_returns_the_version_and_honours_expected_version(self):
        cursor = FakeCursor(rows=[{"input_version": 2}])
        result = self.gw.patch_workflow_task_input(FakeConnection(cursor), TASK_ID, {"input": {"a": 1}})
        self.assertEqual(result, {"id": TASK_ID, "input_version": 2})
        self.assertIn("RETURNING input_version", cursor.calls[0][0])
        self.assertEqual(cursor.calls[0][1][-2:], (None, None))

        stale = FakeCursor(rows=[None, {"input_version": 5}])
        with self.assertRaises(self.gw.TaskInputConflict) as caught:
            self.gw.patch_workflow_task_input(FakeConnection(stale), TASK_ID, {"input": {"a": 1}, "expected_version": 4})
        self.assertEqual(caught.exception.current, 5)


class GatewayRouteTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.gw = load("memory_gateway_merge_routes", "scripts/memory-gateway.py")

    def _call(self, method: str, path: str, body: dict, target: str, effect):
        handler = self.gw.MemoryHandler.__new__(self.gw.MemoryHandler)
        handler.path = path
        handler.headers = {}
        handler.rfile = io.BytesIO(json.dumps(body).encode())
        captured: dict = {}
        handler._send_json = lambda status, payload: captured.update(status=status, payload=payload)
        handler._authorized = lambda: True
        handler._read_body = lambda: body

        @contextlib.contextmanager
        def fake_db():
            yield object()

        with mock.patch.object(self.gw, "connect_db", fake_db), mock.patch.object(self.gw, target, side_effect=effect) as fn:
            getattr(handler, method)()
        return captured, fn

    def test_post_merge_route(self):
        captured, fn = self._call(
            "do_POST", f"/workflow/task/{TASK_ID}/input/merge", {"set": {"a": 1}}, "merge_workflow_task_input",
            lambda conn, task_id, body: {"id": task_id, "input": {"a": 1}, "input_version": 1},
        )
        self.assertEqual(captured["status"], 200)
        self.assertEqual(fn.call_args.args[1], TASK_ID)

    def test_conflicts_are_409_on_merge_and_replace(self):
        for method, path, target in (
            ("do_POST", f"/workflow/task/{TASK_ID}/input/merge", "merge_workflow_task_input"),
            ("do_PATCH", f"/workflow/task/{TASK_ID}/input", "patch_workflow_task_input"),
        ):
            with self.subTest(target=target):
                captured, _ = self._call(method, path, {"expected_version": 1}, target, self.gw.TaskInputConflict(6))
                self.assertEqual(captured["status"], 409)
                self.assertEqual(captured["payload"]["code"], "input_version_conflict")
                self.assertEqual(captured["payload"]["version"], 6)


class ClientTests(unittest.TestCase):
    def test_merge_task_input_posts_set_remove_and_version(self):
        client = MemoryClient("http://memory")
        with mock.patch.object(client, "_request", return_value={"input_version": 3}) as request:
            client.merge_task_input("t1", {"a": 1}, remove=["b"], actor="me", expected_version=2)
        request.assert_called_once_with(
            "POST", "/workflow/task/t1/input/merge", {"set": {"a": 1}, "remove": ["b"], "actor": "me", "expected_version": 2}
        )

    def test_patch_task_input_still_replaces(self):
        client = MemoryClient("http://memory")
        with mock.patch.object(client, "_request", return_value={}) as request:
            client.patch_task_input("t1", {"a": 1})
            client.patch_task_input("t1", {"a": 1}, actor="x", expected_version=4)
        self.assertEqual(request.call_args_list[0].args, ("PATCH", "/workflow/task/t1/input", {"input": {"a": 1}, "actor": "orchestrator"}))
        self.assertEqual(request.call_args_list[1].args[2]["expected_version"], 4)

    def test_resume_blocked_task_sends_keys_to_remove(self):
        client = MemoryClient("http://memory")
        with mock.patch.object(client, "_request", return_value={}) as request:
            client.resume_blocked_task("t1", actor="a", input_patch={"x": 1}, input_remove=["k"], reason="r")
        self.assertEqual(request.call_args.args[2], {"id": "t1", "actor": "a", "input": {"x": 1}, "reason": "r", "remove": ["k"]})

    def test_runner_client_merges_and_raises_conflicts(self):
        runner = load("workflow_runner_merge", "scripts/workflow-runner.py")
        memory = runner.MemoryApiClient("http://memory", token="t")
        with mock.patch.object(memory, "_request", return_value={"input_version": 1}) as request:
            memory.merge_task_input("t1", {"a": 1}, actor="workflow-runner")
        request.assert_called_once_with(
            "POST", "/workflow/task/t1/input/merge", {"set": {"a": 1}, "remove": [], "actor": "workflow-runner"}
        )
        conflict = json.dumps({"error": "changed", "code": "input_version_conflict", "version": 5})
        with mock.patch.object(memory, "_request", side_effect=RuntimeError(conflict)):
            with self.assertRaises(MemoryApiConflict) as caught:
                memory.merge_task_input("t1", {"a": 1}, actor="workflow-runner", expected_version=4)
        self.assertEqual(caught.exception.detail["version"], 5)
        with mock.patch.object(memory, "_request", side_effect=RuntimeError("boom")):
            with self.assertRaisesRegex(RuntimeError, "boom"):
                memory.patch_task_input("t1", {}, expected_version=1)


class StoredStep:
    """A memory client over one stored step, with the gateway's merge and version semantics."""

    def __init__(self, task_input: dict, version: int = 0):
        self.input = dict(task_input)
        self.version = version
        self.merges: list[dict] = []
        self.before_write = None  # called once before the next write: another writer gets in first

    def task(self) -> dict:
        return {"id": "t1", "workflow_id": "wf", "input": dict(self.input), "input_version": self.version}

    def get_workflow(self, _workflow_id):
        return {"tasks": [self.task()]}

    def merge_task_input(self, task_id, set=None, remove=None, *, actor, expected_version=None):  # noqa: A002
        if self.before_write is not None:
            hook, self.before_write = self.before_write, None
            hook()
        self.merges.append({"set": set, "remove": remove, "expected_version": expected_version})
        if expected_version is not None and expected_version != self.version:
            raise MemoryApiConflict("changed", {"code": ti.CONFLICT_CODE, "version": self.version})
        updated = {k: v for k, v in {**self.input, **(set or {})}.items() if k not in (remove or [])}
        if updated != self.input:
            self.input, self.version = updated, self.version + 1
        return {"id": task_id, "input": dict(self.input), "input_version": self.version}


class UpdateTaskInputTests(unittest.TestCase):
    def test_it_recomputes_from_the_stored_input_when_the_version_moved(self):
        step = StoredStep({"answers": ["a"]}, version=3)
        stale = step.task()

        def someone_else():
            step.input = {**step.input, "answers": [*step.input["answers"], "b"]}
            step.version += 1

        step.before_write = someone_else
        ti.update_task_input(step, stale, lambda stored: {"answers": [*stored.get("answers", []), "c"]}, actor="me")
        self.assertEqual(step.input["answers"], ["a", "b", "c"])
        self.assertEqual([m["expected_version"] for m in step.merges], [3, 4])

    def test_it_gives_up_after_three_tries(self):
        step = StoredStep({}, version=1)
        step.get_workflow = lambda _wid: {"tasks": [{**step.task(), "input_version": 0}]}  # always stale
        with self.assertRaises(MemoryApiConflict):
            ti.update_task_input(step, {**step.task(), "input_version": 0}, lambda stored: {"a": 1}, actor="me")
        self.assertEqual(len(step.merges), 3)

    def test_nothing_to_write_writes_nothing(self):
        step = StoredStep({"a": 1})
        self.assertIsNone(ti.update_task_input(step, step.task(), lambda stored: {}, actor="me"))
        self.assertEqual(step.merges, [])

    def test_input_changes_are_the_new_or_different_keys(self):
        self.assertEqual(ti.input_changes({"a": 1, "b": 2}, {"a": 1, "b": 3, "c": None}), {"b": 3, "c": None})


class StaleWriterIncidentTests(unittest.TestCase):
    """A retry clears the decision flag; a writer that read the step earlier then saves its note."""

    def test_a_stale_merge_does_not_bring_back_a_removed_key(self):
        from ts_harness.workflows import stuck_arbiter
        from ts_harness.workflows.work_order_waves import HUMAN_DECISION_KEY

        step = StoredStep({"work_order_id": "WO-1", HUMAN_DECISION_KEY: {"reason": "limit"}})
        stale = step.task()  # what the arbiter read before judging
        step.merge_task_input("t1", remove=[HUMAN_DECISION_KEY], actor="retry")  # the retry runs meanwhile
        stuck_arbiter._save(step, stale, {"label": "judged"})
        self.assertNotIn(HUMAN_DECISION_KEY, step.input)
        self.assertEqual(step.input[stuck_arbiter.ARBITER_KEY], {"label": "judged"})
        self.assertEqual(step.input["work_order_id"], "WO-1")

    def test_mark_awaiting_does_not_undo_a_concurrent_change(self):
        from ts_harness.workflows import human_decisions
        from ts_harness.workflows.work_order_waves import HUMAN_DECISION_KEY

        step = StoredStep({"work_order_id": "WO-1"})
        stale = step.task()
        step.merge_task_input("t1", {"qa_feedback": "fix it"}, actor="other")
        human_decisions.mark_awaiting_human_decision(step, "t1", [stale], reason="failed_run")
        self.assertEqual(step.input["qa_feedback"], "fix it")
        self.assertEqual(step.input[HUMAN_DECISION_KEY]["reason"], "failed_run")


if __name__ == "__main__":
    unittest.main()
