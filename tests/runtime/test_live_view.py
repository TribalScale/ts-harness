"""The Live page and the program board: what runs now, who it waits on, and where the time went."""

from __future__ import annotations

import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock

from ts_harness.workflows import live_view as lv

NOW = datetime(2026, 1, 2, 12, 0, tzinfo=timezone.utc)


def at(minutes):
    return (NOW - timedelta(minutes=minutes)).isoformat()


def ticket(key="PROJ-3", *, stage="review"):
    tasks = [
        {"id": "prep", "step_name": "prepare_ticket_delivery", "agent_id": "orchestrator", "status": "succeeded",
         "created_at": at(120), "started_at": at(120), "completed_at": at(119), "input": {"jira_issue_key": key}},
        {"id": "dev1", "step_name": "deliver_work_order", "agent_id": "dev-agent", "status": "succeeded", "depends_on": ["prep"],
         "created_at": at(120), "started_at": at(119), "completed_at": at(90), "output": {"pr_url": "https://github.com/o/r/pull/7"}},
        {"id": "ci1", "step_name": "await_pr_checks", "agent_id": "orchestrator", "status": "succeeded", "depends_on": ["dev1"],
         "created_at": at(120), "started_at": at(90), "completed_at": at(80)},
    ]
    if stage == "review":
        tasks.append({"id": "rev1", "step_name": "code_review", "agent_id": "review-agent", "status": "running", "depends_on": ["ci1"],
                      "created_at": at(120), "started_at": at(80)})
    if stage == "merge":
        tasks.append({"id": "merge", "step_name": "await_human_merge", "agent_id": "orchestrator", "status": "blocked",
                      "error": "awaiting_external:github.merge", "depends_on": ["ci1"], "created_at": at(120), "started_at": at(30)})
    return {"id": f"wf-{key}", "status": "running", "workflow_type": "implement_jira_ticket", "tasks": tasks}


class TimelineTests(unittest.TestCase):
    def test_each_run_has_its_duration_and_category(self):
        bars = lv.step_timeline(ticket()["tasks"], now=NOW)
        self.assertEqual([(b["step_name"], b["category"], b["seconds"]) for b in bars], [
            ("prepare_ticket_delivery", "other", 60), ("deliver_work_order", "coding", 29 * 60),
            ("await_pr_checks", "ci", 600), ("code_review", "review", 80 * 60)])
        self.assertTrue(bars[-1]["open"])

    def test_a_revision_starts_when_it_was_created_not_when_the_attempt_it_revises_ended(self):
        tasks = ticket(stage="none")["tasks"] + [
            # The decision took 40 minutes; the revision was created and claimed after it.
            {"id": "dev2", "step_name": "deliver_work_order", "agent_id": "dev-agent", "status": "blocked",
             "error": "awaiting_external:coding.finished", "depends_on": ["dev1"], "created_at": at(10), "started_at": at(10)},
        ]
        bars = lv.step_timeline(tasks, now=NOW)
        self.assertEqual((bars[-1]["step_name"], bars[-1]["seconds"]), ("deliver_work_order", 600))

    def test_who_it_waits_on(self):
        memory = MagicMock()
        memory.list_coding_jobs.return_value = []
        review = lv.item_view(memory, ticket(), now=NOW)
        self.assertEqual((review["waiting_on"], review["in_step_seconds"], review["jira_issue_key"]), ("agent", 80 * 60, "PROJ-3"))
        merge = lv.item_view(memory, ticket(stage="merge"), now=NOW)
        # The merge wait started when CI finished (80 minutes ago), not at its last claim.
        self.assertEqual((merge["waiting_on"], merge["in_step_seconds"]), ("you", 80 * 60))
        self.assertEqual(lv.waiting_on({"kind": "waiting", "current_step": "await_pr_checks", "state": "Waiting for PR checks"}), "ci")
        self.assertEqual(lv.waiting_on({"kind": "stuck", "current_step": "finalize_code_review"}), "you")


class BoardTests(unittest.TestCase):
    def test_columns_blockers_and_totals(self):
        memory = MagicMock()
        memory.list_coding_jobs.return_value = []
        memory.get_program.return_value = {
            "program": {"metadata": {"artifacts": {"jira_issue_keys": ["PROJ-2", "PROJ-3", "PROJ-4", "PROJ-5"],
                                                   "completed_jira_issue_keys": ["PROJ-2"], "max_parallel_tickets": 2}}},
            "workflows": [{"id": "wf-PROJ-3", "workflow_type": "implement_jira_ticket", "status": "running", "created_at": at(120)}],
        }
        memory.get_workflow_children.return_value = []
        record = ticket(stage="merge")
        memory.get_workflow.return_value = {"workflow": {k: v for k, v in record.items() if k != "tasks"}, "tasks": record["tasks"]}
        jira = MagicMock()

        def issue(key):
            links = [{"type": {"inward": "is blocked by"}, "inwardIssue": {"key": "PROJ-3", "fields": {"status": {"name": "To Do"}}}}] if key == "PROJ-4" else []
            return {"fields": {"summary": f"title {key}", "issuelinks": links,
                               "status": {"statusCategory": {"key": "done" if key == "PROJ-2" else "new"}}}}

        jira.get_issue.side_effect = issue
        board = lv.program_board(memory, "prog-1", jira=jira, now=NOW)
        columns = {item["key"]: item["column"] for item in board["items"]}
        self.assertEqual(columns, {"PROJ-2": "done", "PROJ-3": "waiting_for_you", "PROJ-4": "waiting_on_blockers", "PROJ-5": "ready"})
        self.assertEqual(board["items"][2]["blocked_by"], ["PROJ-3"])
        self.assertEqual(board["parallel_limit"], 2)
        shares = {t["category"]: t["seconds"] for t in board["totals"]}
        self.assertEqual(shares["merge"], 80 * 60)
        self.assertEqual(shares["coding"], 29 * 60)


class LiveTests(unittest.TestCase):
    def test_running_items_across_programs_waiting_for_you_first(self):
        memory = MagicMock()
        memory.list_programs.return_value = {"programs": [{"id": "p1", "display_name": "Alpha"}, {"id": "p2", "display_name": "Hidden"}]}
        memory.get_program.return_value = {"workflows": [{"id": "wf-A", "workflow_type": "implement_jira_ticket", "status": "running"},
                                                         {"id": "wf-B", "workflow_type": "implement_jira_ticket", "status": "running"}]}
        memory.get_workflow_children.return_value = []
        records = {"wf-A": ticket("PROJ-3"), "wf-B": ticket("PROJ-4", stage="merge")}
        memory.get_workflow.side_effect = lambda wid: {"workflow": {"id": wid, "status": "running", "workflow_type": "implement_jira_ticket"},
                                                       "tasks": records[wid]["tasks"]}
        memory.list_coding_jobs.return_value = [{"status": "running"}, {"status": "queued"}]
        out = lv.live(memory, allowed=lambda pid: pid == "p1", now=NOW)
        self.assertEqual([(i["jira_issue_key"], i["waiting_on"], i["program_label"]) for i in out["items"]],
                         [("PROJ-4", "you", "Alpha"), ("PROJ-3", "agent", "Alpha")])
        self.assertEqual((out["capacity"]["running"], out["capacity"]["queued"]), (1, 1))


    def test_finished_in_the_last_day_and_next_in_line(self):
        memory = MagicMock()
        memory.list_coding_jobs.return_value = []
        memory.list_programs.return_value = {"programs": [{"id": "p1", "display_name": "Alpha", "updated_at": at(5)}]}
        merged = ticket("PROJ-3", stage="merge")
        for t in merged["tasks"]:
            t.update({"status": "succeeded", "completed_at": at(10), "error": ""})
        merged["tasks"][0]["output"] = {"ticket_title": "Preview a plan"}
        old = ticket("PROJ-2", stage="none")
        for t in old["tasks"]:
            t.update({"status": "succeeded", "completed_at": at(60 * 30)})
        records = {"wf-PROJ-3": {"workflow": {"id": "wf-PROJ-3", "status": "succeeded", "completed_at": at(10)}, "tasks": merged["tasks"]},
                   "wf-PROJ-2": {"workflow": {"id": "wf-PROJ-2", "status": "succeeded", "completed_at": at(60 * 30)}, "tasks": old["tasks"]}}
        memory.get_workflow.side_effect = lambda wid: records[wid]
        memory.get_workflow_children.return_value = []
        memory.get_program.return_value = {
            "program": {"metadata": {"artifacts": {"jira_issue_keys": ["PROJ-2", "PROJ-3", "PROJ-7", "PROJ-8"],
                                                   "completed_jira_issue_keys": ["PROJ-2"]}}},
            "workflows": [{"id": "wf-PROJ-3", "workflow_type": "implement_jira_ticket", "status": "succeeded"},
                          {"id": "wf-PROJ-2", "workflow_type": "implement_jira_ticket", "status": "succeeded"}]}
        out = lv.live(memory, now=NOW)
        self.assertEqual(out["items"], [])
        self.assertEqual([(f["jira_issue_key"], f["title"], f["outcome"], f["finished_at"]) for f in out["finished"]],
                         [("PROJ-3", "Preview a plan", "merged", at(10))])
        self.assertEqual([(n["jira_issue_key"], n["program_label"]) for n in out["up_next"]], [("PROJ-7", "Alpha"), ("PROJ-8", "Alpha")])

    def test_extras_never_break_the_page(self):
        memory = MagicMock()
        memory.list_programs.side_effect = [{"programs": []}, RuntimeError("down")]
        out = lv.live(memory, now=NOW)
        self.assertEqual((out["items"], out["finished"]), ([], []))


def coding_job(phase="verification", detail="re-checking 2 fixed tests", status="running"):
    return {"id": "j1", "status": status, "last_output": "\x1b[32mok\x1b[0m 12 passed [0m", "started_at": at(5), "created_at": at(6),
            "model": "claude-opus-5-5", "progress": {"phase": phase, "phase_seconds": 60, "detail": detail, "done": {}}}


def coding_ticket(key="PROJ-60", *, body=True):
    tasks = ticket(key, stage="none")["tasks"][:1]
    if body:
        tasks[0]["output"] = {"work_order_id": key, "work_order_body": f"# {key} Preview a plan before publishing it\n\nDetails"}
    tasks.append({"id": "dev1", "step_name": "deliver_work_order", "agent_id": "dev-agent", "status": "blocked",
                  "error": "awaiting_external:coding.finished", "depends_on": ["prep"], "created_at": at(110), "started_at": at(10)})
    return {"id": f"wf-{key}", "status": "running", "workflow_type": "implement_jira_ticket", "tasks": tasks}


def gate_round(n, *, finding="The lane drop handler ignores the target lane.", file="src/Lane.tsx", line=40, passed=False):
    """Revision ``n`` then a code review verdict on it (blocked, unless ``passed``)."""
    rev = {"id": f"dev{n}", "step_name": "deliver_work_order", "agent_id": "dev-agent", "status": "succeeded",
           "created_at": at(100 - n * 10), "started_at": at(100 - n * 10), "completed_at": at(96 - n * 10)}
    gate = {"id": f"fin{n}", "step_name": "finalize_code_review", "agent_id": "orchestrator",
            "status": "succeeded" if passed else "cancelled", "created_at": at(95 - n * 10), "started_at": at(95 - n * 10),
            "completed_at": at(94 - n * 10),
            "output": {} if passed else {"verdict": "block", "findings": [{"file": file, "line": line, "message": finding, "severity": "major"}]}}
    return [rev, gate]


class NowTabTests(unittest.TestCase):
    def setUp(self):
        self.memory = MagicMock()
        self.memory.list_coding_jobs.return_value = []

    def test_the_tickets_own_title_not_the_programs_request(self):
        self.assertEqual(lv.ticket_title(coding_ticket()["tasks"]), "Preview a plan before publishing it")
        self.assertEqual(lv.ticket_title([{"output": {"ticket_title": "From Jira"}},
                                          {"input": {"work_order_body": "# WO-2: Other"}}]), "From Jira")
        self.assertEqual(lv.ticket_title([{"input": {"work_order_id": "WO-2", "work_order_body": "## WO-2: Carry-over panel\nx"}}]),
                         "Carry-over panel")
        self.assertEqual(lv.ticket_title([{"input": {"work_order_body": "No heading here"}}]), "")
        self.assertEqual(lv.ticket_title(coding_ticket(body=False)["tasks"]), "")

    def test_a_running_ticket_is_on_track_in_the_testing_step(self):
        self.memory.list_coding_jobs.return_value = [coding_job()]
        view = lv.item_view(self.memory, coding_ticket(), now=NOW)
        self.assertEqual((view["title"], view["health"], view["stage"], view["stage_label"], view["attempt"]),
                         ("Preview a plan before publishing it", "ok", 1, "Testing", 1))
        self.assertEqual(view["status_line"], "Running tests · re-checking 2 fixed tests")
        self.assertNotIn("OpenCode", view["status_line"])

    def test_terminal_codes_are_stripped(self):
        self.memory.list_coding_jobs.return_value = [coding_job(phase="coding", detail="\x1b[1mwriting\x1b[0m [0m")]
        view = lv.item_view(self.memory, coding_ticket(), now=NOW)
        self.assertEqual(view["coding_job"]["last_output"], "ok 12 passed ")
        self.assertEqual(view["status_line"], "Writing code · writing")
        self.assertEqual(view["stage"], 0)
        self.assertEqual(lv.strip_ansi("a\x1b[31mb\x1b[0m[0m"), "ab")

    def test_queued_before_the_first_run(self):
        self.memory.list_coding_jobs.return_value = [coding_job(status="queued")]
        view = lv.item_view(self.memory, coding_ticket(), now=NOW)
        self.assertEqual((view["health"], view["stage"], view["stage_label"]), ("queued", -1, ""))
        self.assertEqual(view["status_line"], "Waiting for a free builder; starts when one is free")

    def test_waiting_for_you(self):
        merge = lv.item_view(self.memory, ticket(stage="merge"), now=NOW)
        self.assertEqual((merge["health"], merge["stage"], merge["status_line"]),
                         ("you", 4, "Ready to merge; waiting for you to merge the pull request"))
        stuck = ticket(stage="none")
        stuck["tasks"].append({"id": "fin1", "step_name": "finalize_code_review", "agent_id": "orchestrator", "status": "blocked",
                               "error": "conflicting", "created_at": at(70), "started_at": at(70),
                               "input": {"_awaiting_human_decision": {"reason": "conflicting_feedback", "since": at(60)}}})
        view = lv.item_view(self.memory, stuck, now=NOW)
        self.assertEqual((view["health"], view["stage_label"]), ("you", "Code review"))
        self.assertEqual(view["status_line"], "Code review and QA ask for opposite changes; needs your decision")

    def test_going_in_circles_on_the_same_point(self):
        workflow = coding_ticket()
        workflow["tasks"] = workflow["tasks"][:1]
        for n in (1, 2, 3):
            workflow["tasks"] += gate_round(n)
        workflow["tasks"].append({"id": "dev4", "step_name": "deliver_work_order", "agent_id": "dev-agent", "status": "blocked",
                                  "error": "awaiting_external:coding.finished", "created_at": at(55), "started_at": at(55)})
        self.memory.list_coding_jobs.return_value = [coding_job(phase="coding", detail="")]
        view = lv.item_view(self.memory, workflow, now=NOW)
        self.assertEqual((view["health"], view["attempt"]), ("loop", 4))
        self.assertEqual(view["health_reason"], "Code review raised the same point in attempts 1, 2 and 3")
        self.assertEqual(view["status_line"], "Attempt 4 on the same code review point · writing code")

    def test_different_points_or_a_pass_in_between_are_not_circles(self):
        tasks = coding_ticket()["tasks"][:1]
        tasks += gate_round(1, finding="Missing aria label on the toggle.", file="src/Toggle.tsx", line=3)
        tasks += gate_round(2)
        tasks += gate_round(3)
        self.assertIsNone(lv.circling(tasks, attempt=4))
        passed = coding_ticket()["tasks"][:1] + gate_round(1) + gate_round(2, passed=True) + gate_round(3) + gate_round(4)
        self.assertIsNone(lv.circling(passed, attempt=5))

    def test_going_in_circles_after_many_attempts(self):
        tasks = coding_ticket()["tasks"][:1]
        notes = ["Missing aria label on the toggle.", "The lane query runs twice per render.", "Dates use the server zone.",
                 "Drag preview flickers on drop.", "Test name says nothing about the case."]
        for n, note in enumerate(notes, start=1):
            tasks += gate_round(n, finding=note, file=f"src/F{n}.tsx")
        loop = lv.circling(tasks, attempt=lv.LOOP_ATTEMPTS)
        self.assertEqual(loop["rule"], "attempts")
        self.assertEqual(loop["reason"], "6 attempts so far and code review still sends it back")
        self.assertIsNone(lv.circling(tasks, attempt=lv.LOOP_ATTEMPTS - 1))

    def test_attempt_detail_keeps_the_numbers(self):
        tasks = coding_ticket()["tasks"][:1] + gate_round(1) + gate_round(2)
        tasks.append({"id": "dev9", "step_name": "deliver_work_order", "agent_id": "dev-agent", "status": "running",
                      "created_at": at(1), "input": {"_revision_grant": {"actor": "ada"}}})
        tasks.append({"id": "dev10", "step_name": "deliver_work_order", "agent_id": "dev-agent", "status": "running",
                      "created_at": at(0.5), "input": {"_revision_budget": "checks"}})
        self.assertEqual(lv.attempt_detail(tasks),
                         {"review_revisions": 2, "check_revisions": 1, "revision_ceiling": 8, "person_runs": 2})

    def test_paused_is_its_own_health(self):
        self.assertEqual(lv.health("paused", None), "paused")
        self.assertEqual(lv.health("you", {"reason": "x"}), "you")  # a decision outranks the loop
        self.assertEqual(lv.health("agent", {"reason": "x"}), "loop")
        self.assertEqual(lv.health("queue", None), "queued")
        self.assertEqual(lv.health("ci", None), "ok")


if __name__ == "__main__":
    unittest.main()


class HistoryTests(unittest.TestCase):
    def _record(self, key, *, status, tasks_extra=(), reason=""):
        base = ticket(key, stage="merge")
        tasks = [dict(t) for t in base["tasks"]]
        for t in tasks:
            if t["status"] in {"running", "blocked"}:
                t["status"], t["completed_at"], t["error"] = "succeeded", at(10), ""
        if status == "cancelled":
            tasks[-1]["status"] = "cancelled"  # cancelled before the merge
        tasks += list(tasks_extra)
        return {"workflow": {"id": base["id"], "status": status, "workflow_type": "implement_jira_ticket",
                             "completed_at": at(10), "cancellation_reason": reason}, "tasks": tasks}

    def test_outcomes(self):
        merged = self._record("PROJ-3", status="succeeded")
        merged["tasks"][-1]["output"] = {"external_event": {"merged_by": "dana"}}
        self.assertEqual(lv.outcome(merged["workflow"], merged["tasks"])["outcome"], "merged")
        self.assertEqual(lv.outcome(merged["workflow"], merged["tasks"])["decided_by"], "dana")
        stopped = {"id": "s", "status": "running"}
        self.assertEqual(lv.outcome(stopped, [{"step_name": "qa_gate", "error": "stopped_by_human: ana@example.com: x"}]),
                         {"outcome": "stopped", "decided_by": "ana@example.com", "finished_at": ""})
        accepted = [{"step_name": "finalize_code_review", "status": "succeeded", "input": {"_human_accept": {"actor": "harness-triage"}}}]
        self.assertEqual(lv.outcome({"status": "succeeded"}, accepted)["decided_by"], "harness")
        self.assertEqual(lv.outcome({"status": "cancelled", "cancellation_reason": "cancelled by dana"}, [])["decided_by"], "dana")
        self.assertEqual(lv.outcome({"status": "superseded"}, [])["outcome"], "replaced")

    def test_history_lists_finished_runs_with_filters_and_search(self):
        memory = MagicMock()
        memory.list_coding_jobs.return_value = []
        memory.list_programs.return_value = {"programs": [{"id": "p1", "display_name": "Alpha", "project_id": "PAY", "updated_at": at(5)}]}
        memory.get_program.return_value = {"workflows": [
            {"id": "wf-PROJ-3", "workflow_type": "implement_jira_ticket", "status": "succeeded"},
            {"id": "wf-PROJ-4", "workflow_type": "implement_jira_ticket", "status": "cancelled"},
            {"id": "wf-PROJ-5", "workflow_type": "implement_jira_ticket", "status": "running"}]}
        memory.get_workflow_children.return_value = []
        records = {"wf-PROJ-3": self._record("PROJ-3", status="succeeded"),
                   "wf-PROJ-4": self._record("PROJ-4", status="cancelled", reason="cancelled by dana")}
        memory.get_workflow.side_effect = lambda wid: records[wid]
        out = lv.history(memory, now=NOW)
        # A finished run's total stops at its last step (10 minutes ago), not now.
        self.assertEqual(out["items"][0]["elapsed_seconds"], (120 - 10) * 60)
        self.assertEqual(sorted((i["jira_issue_key"], i["outcome"]) for i in out["items"]), [("PROJ-3", "merged"), ("PROJ-4", "cancelled")])
        self.assertEqual(out["facets"]["projects"], ["PAY"])
        self.assertEqual(out["facets"]["repos"], ["o/r"])
        self.assertEqual([i["jira_issue_key"] for i in lv.history(memory, outcome_filter="cancelled", now=NOW)["items"]], ["PROJ-4"])
        self.assertEqual([i["jira_issue_key"] for i in lv.history(memory, q="proj-3", now=NOW)["items"]], ["PROJ-3"])
        self.assertEqual(lv.history(memory, project="OTHER", now=NOW)["items"], [])

    def test_history_rows_carry_the_ticket_title_and_cost_and_search_finds_the_title(self):
        memory = MagicMock()
        memory.list_programs.return_value = {"programs": [{"id": "p1", "display_name": "Build the reading list", "project_id": "PAY", "updated_at": at(5)}]}
        memory.get_program.return_value = {"workflows": [
            {"id": "wf-PROJ-3", "workflow_type": "implement_jira_ticket", "status": "succeeded"},
            {"id": "wf-PROJ-4", "workflow_type": "implement_jira_ticket", "status": "succeeded"}]}
        memory.get_workflow_children.return_value = []
        records = {"wf-PROJ-3": self._record("PROJ-3", status="succeeded"), "wf-PROJ-4": self._record("PROJ-4", status="succeeded")}
        records["wf-PROJ-3"]["tasks"][0]["output"] = {"ticket_title": "Add a due-date reminder"}
        memory.get_workflow.side_effect = lambda wid: records[wid]
        jobs = {"wf-PROJ-3": [{"status": "succeeded", "result": {"usage": [{"cost_usd": 1.25}, {"cost_usd": 0.5}]}},
                              {"status": "lost", "result": {}}],
                "wf-PROJ-4": []}
        memory.list_coding_jobs.side_effect = lambda workflow_id=None, **_: jobs.get(workflow_id, [])
        out = lv.history(memory, now=NOW)
        by_key = {i["jira_issue_key"]: i for i in out["items"]}
        # The ticket's own title (as on the Now tab), not the program's request text.
        self.assertEqual(by_key["PROJ-3"]["title"], "Add a due-date reminder")
        self.assertEqual(by_key["PROJ-3"]["program_label"], "Build the reading list")
        self.assertEqual(by_key["PROJ-3"]["cost_usd"], 1.75)
        self.assertIsNone(by_key["PROJ-4"]["cost_usd"])  # no job recorded usage: unknown, not $0
        self.assertEqual([i["jira_issue_key"] for i in lv.history(memory, q="due-date", now=NOW)["items"]], ["PROJ-3"])

    def test_file_events_carry_their_tickets_title_reading_each_workflow_once(self):
        memory = MagicMock()
        record = self._record("PROJ-3", status="running")
        record["tasks"][0]["output"] = {"ticket_title": "Add a due-date reminder"}
        memory.get_workflow.side_effect = lambda wid: record if wid == "wf-PROJ-3" else (_ for _ in ()).throw(KeyError(wid))
        events = [{"id": 2, "workflow_id": "wf-PROJ-3"}, {"id": 1, "workflow_id": "wf-PROJ-3"},
                  {"id": 3, "workflow_id": "wf-gone"}, {"id": 4, "workflow_id": None}]
        out = lv.with_ticket_titles(memory, events)
        self.assertEqual([e["ticket_title"] for e in out], ["Add a due-date reminder", "Add a due-date reminder", "", ""])
        self.assertEqual(memory.get_workflow.call_count, 2)

    def test_the_board_keeps_earlier_attempts(self):
        memory = MagicMock()
        memory.list_coding_jobs.return_value = []
        memory.get_program.return_value = {"program": {"metadata": {"artifacts": {"jira_issue_keys": ["PROJ-3"]}}},
                                           "workflows": [{"id": "old", "workflow_type": "implement_jira_ticket", "status": "cancelled", "created_at": at(200)},
                                                         {"id": "new", "workflow_type": "implement_jira_ticket", "status": "running", "created_at": at(100)}]}
        memory.get_workflow_children.return_value = []
        old = self._record("PROJ-3", status="cancelled")
        new = ticket("PROJ-3")
        memory.get_workflow.side_effect = lambda wid: old if wid == "old" else {"workflow": {"id": "new", "status": "running"}, "tasks": new["tasks"]}
        board = lv.program_board(memory, "p1", jira=MagicMock(get_issue=lambda key: {}), now=NOW)
        entry = board["items"][0]
        self.assertEqual(entry["item"]["workflow_id"], "new")
        self.assertEqual([a["outcome"] for a in entry["attempts"]], ["cancelled"])
