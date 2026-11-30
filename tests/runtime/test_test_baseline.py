"""Base-branch test baseline: known failures, flaky and date-dependent tests, suite growth digest."""

from __future__ import annotations

import os
import subprocess
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from ts_harness.implementation import baseline as bl
from ts_harness.implementation import test_health as th
from ts_harness.implementation import test_report as tr
from ts_harness.implementation.verification import (
    VerifyResult,
    build_verification_fix_prompt,
    only_known_failures,
    rerun_flaky,
    verification_evidence,
    verification_summary,
    verify_implementation,
)

REPO = Path(__file__).resolve().parents[2]

PLAYWRIGHT = """
Running 12 tests using 2 workers
  ✓  1 [chromium] › .features-gen/features/orders.feature.spec.js:8:7 › Orders › Lists orders (2.4s)
  ✓  2 [chromium] › .features-gen/features/cart.feature.spec.js:5:3 › Cart › Adds an item (850ms)
  ✘  3 [chromium] › .features-gen/features/report.feature.spec.js:12:3 › Report › Shows yesterday's totals (5.1s)

  1) [chromium] › .features-gen/features/report.feature.spec.js:12:3 › Report › Shows yesterday's totals ──────

    Error: expect(received).toBe(expected)
    Expected: "Friday"

  1 failed
    [chromium] › .features-gen/features/report.feature.spec.js:12:3 › Report › Shows yesterday's totals
  1 flaky
    [chromium] › .features-gen/features/cart.feature.spec.js:5:3 › Cart › Adds an item
  10 passed (40.2s)
"""

REPORT_ID = ".features-gen/features/report.feature.spec.js › Report › Shows yesterday's totals"
CART_ID = ".features-gen/features/cart.feature.spec.js › Cart › Adds an item"


class FakeKvMemory:
    def __init__(self):
        self.store: dict[tuple[str, str], tuple[object, int]] = {}

    def kv_get(self, namespace, key):
        value, version = self.store.get((namespace, key), (None, 0))
        return {"value": value, "version": version}

    def kv_put(self, namespace, key, value, *, expected_version=None):
        _, version = self.store.get((namespace, key), (None, 0))
        self.store[(namespace, key)] = (value, version + 1)
        return version + 1


class FakeService:
    def __init__(self):
        self.created: list[dict] = []

    def create_program(self, **kwargs):
        self.created.append(kwargs)
        return SimpleNamespace(program_id=f"prog-{len(self.created)}")


class TestReportParsingTests(unittest.TestCase):
    def test_playwright_failures_flaky_and_durations(self):
        self.assertEqual(tr.failed_tests(PLAYWRIGHT), [REPORT_ID])
        self.assertEqual(tr.flaky_tests(PLAYWRIGHT), [CART_ID])
        slow = tr.slowest(PLAYWRIGHT)
        self.assertEqual(slow[0]["test"], ".features-gen/features/orders.feature.spec.js › Orders › Lists orders")
        self.assertEqual(slow[0]["seconds"], 2.4)
        self.assertIn("Expected", tr.excerpt(PLAYWRIGHT, REPORT_ID) + PLAYWRIGHT)

    def test_cucumber_vitest_jest_pytest_behave(self):
        cucumber = "Failures:\n\n1) Scenario: Weekly report # features/report.feature:10\n   ✖ Then totals show\n"
        self.assertEqual(tr.failed_tests(cucumber), ["features/report.feature › Weekly report"])
        vitest = " FAIL  src/date.test.ts > lastWorkingDay > caps to Friday\n ✓ src/cart.test.ts (4 tests) 1250ms\n"
        self.assertEqual(tr.failed_tests(vitest), ["src/date.test.ts › lastWorkingDay › caps to Friday"])
        self.assertEqual(tr.slowest(vitest), [{"test": "src/cart.test.ts", "seconds": 1.25}])
        jest = "FAIL src/a.test.js\n  ● totals › adds up\n\n    expect(1).toBe(2)\nPASS src/b.test.js (6.2 s)\n"
        self.assertEqual(tr.failed_tests(jest), ["src/a.test.js › totals › adds up"])
        self.assertEqual(tr.slowest(jest), [{"test": "src/b.test.js", "seconds": 6.2}])
        pytest_out = "FAILED tests/test_dates.py::test_yesterday - AssertionError\nERROR tests/test_db.py::test_conn\n"
        self.assertEqual(tr.failed_tests(pytest_out), ["tests/test_dates.py::test_yesterday", "tests/test_db.py::test_conn"])
        behave = "Failing scenarios:\n  features/report.feature:12  Weekly totals\n\n0 features passed"
        self.assertEqual(tr.failed_tests(behave), ["features/report.feature › Weekly totals"])

    def test_unknown_output_reads_nothing(self):
        self.assertEqual(tr.failed_tests("something broke"), [])
        self.assertEqual(tr.summarize("all good"), {})


class BaselineCacheTests(unittest.TestCase):
    CACHE = {"entries": [
        {"base_sha": "aaa", "date": "2026-11-28", "computed_at": "2026-11-28T09:00:00", "known_failures": [{"id": "t1"}]},
        {"base_sha": "aaa", "date": "2026-11-30", "computed_at": "2026-11-30T09:00:00", "known_failures": []},
        {"base_sha": "bbb", "date": "2026-11-27", "computed_at": "2026-11-27T09:00:00", "known_failures": []},
    ]}

    def test_reuses_only_the_same_commit_and_date(self):
        entry, freshness = bl.pick(self.CACHE, "aaa", "2026-11-30")
        self.assertEqual((entry["date"], freshness), ("2026-11-30", "fresh"))

    def test_a_new_date_is_not_fresh(self):
        # Saturday's result on the same commit is not reused on Monday: a date-dependent test re-checks.
        entry, freshness = bl.pick({"entries": self.CACHE["entries"][:1]}, "aaa", "2026-11-30")
        self.assertEqual(freshness, "same_commit")
        self.assertEqual(entry["date"], "2026-11-28")

    def test_other_commit_falls_back_to_newest(self):
        entry, freshness = bl.pick(self.CACHE, "ccc", "2026-11-30")
        self.assertEqual(freshness, "older_commit")
        self.assertEqual(entry["computed_at"], "2026-11-30T09:00:00")
        self.assertEqual(bl.pick(None, "aaa", "2026-11-30"), (None, ""))

    def test_merge_keys_by_commit_and_date(self):
        value = th.merge_baseline(None, {"base_sha": "aaa", "date": "2026-11-29", "computed_at": "1", "source": "computed"})
        value = th.merge_baseline(value, {"base_sha": "aaa", "date": "2026-11-30", "computed_at": "2"})
        value = th.merge_baseline(value, {"base_sha": "aaa", "date": "2026-11-30", "computed_at": "3"})
        self.assertEqual([(e["date"], e["computed_at"]) for e in value["entries"]], [("2026-11-29", "1"), ("2026-11-30", "3")])
        self.assertNotIn("source", value["entries"][0])

    def test_with_test_baseline_puts_cache_in_spec(self):
        memory = FakeKvMemory()
        memory.kv_put(th.BASELINE_NAMESPACE, th.baseline_key("org/web", "dev"), self.CACHE)
        spec = {"repo_url": "https://github.com/org/web.git", "base_branch": "dev"}
        with mock.patch.dict(os.environ, {"TS_HARNESS_TEST_BASELINE": "on", "TS_HARNESS_TEST_HEALTH": "on"}):
            self.assertEqual(th.with_test_baseline(spec, memory=memory)["test_baseline"], self.CACHE)
            broken = SimpleNamespace(kv_get=mock.Mock(side_effect=RuntimeError("down")))
            self.assertEqual(th.with_test_baseline(spec, memory=broken), spec)


class ComputeBaselineTests(unittest.TestCase):
    def test_fails_twice_is_known_fails_once_is_flaky(self):
        calls: list[list[str]] = []
        first = "FAILED tests/test_dates.py::test_yesterday - AssertionError\nFAILED tests/test_net.py::test_retry - Timeout\n"
        second = "FAILED tests/test_dates.py::test_yesterday - AssertionError\n"

        def runner(command, **kwargs):
            calls.append(command)
            return subprocess.CompletedProcess(command, 1, stdout=first if len(calls) == 1 else second, stderr="")

        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "pytest.ini").write_text("[pytest]\n", encoding="utf-8")
            entry = bl.compute(Path(tmp), base_sha="abc123", date="2026-11-28", runner=runner, env=dict(os.environ),
                               now=datetime(2026, 11, 28, 9, 0))
        self.assertEqual([k["id"] for k in entry["known_failures"]], ["tests/test_dates.py::test_yesterday"])
        self.assertEqual(entry["known_failures"][0]["base_sha"], "abc123")
        self.assertIn("AssertionError", entry["known_failures"][0]["excerpt"])
        self.assertEqual([f["id"] for f in entry["flaky"]], ["tests/test_net.py::test_retry"])
        self.assertEqual(entry["weekday"], "Sat")
        # The re-run ran only the failing tests.
        self.assertEqual(calls[1][-2:], ["tests/test_dates.py::test_yesterday", "tests/test_net.py::test_retry"])

    def test_timeout_is_incomplete_not_known(self):
        def runner(command, **kwargs):
            raise subprocess.TimeoutExpired(command, 5)

        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "pytest.ini").write_text("[pytest]\n", encoding="utf-8")
            entry = bl.compute(Path(tmp), base_sha="abc", date="2026-11-30", runner=runner, env=dict(os.environ))
        self.assertFalse(entry["complete"])
        self.assertEqual(entry["known_failures"], [])

    def test_backend_baseline_never_blocks(self):
        from ts_harness.implementation.backends.opencode import OpenCodeBackend

        def runner(command, **kwargs):
            raise OSError("git is gone")

        backend = OpenCodeBackend(runner=runner)
        request = SimpleNamespace(base_branch="dev", test_baseline=None, pr_url=None, mode="implement", work_order_id="PROJ-12")
        with mock.patch.dict(os.environ, {"TS_HARNESS_TEST_BASELINE": "on"}):
            self.assertIsNone(backend._test_baseline(Path("/nonexistent"), request, None))

    def test_backend_reuses_a_fresh_cache_without_running_tests(self):
        from ts_harness.implementation.backends.opencode import OpenCodeBackend

        calls: list[list[str]] = []

        def runner(command, **kwargs):
            calls.append(command)
            return subprocess.CompletedProcess(command, 0, stdout="abc\n", stderr="")

        cache = {"entries": [{"base_sha": "abc", "date": bl.today(), "known_failures": [{"id": "t", "check": "unit"}]}]}
        request = SimpleNamespace(base_branch="dev", test_baseline=cache, pr_url=None, mode="implement", work_order_id="PROJ-12")
        with mock.patch.dict(os.environ, {"TS_HARNESS_TEST_BASELINE": "on"}):
            entry = OpenCodeBackend(runner=runner)._test_baseline(Path("/tmp"), request, None)
        self.assertEqual(entry["source"], "cache")
        self.assertEqual(calls, [["git", "rev-parse", "origin/dev"]])


class KnownFailureVerificationTests(unittest.TestCase):
    WO = "Add login validation for invalid credentials"
    KNOWN = [{"id": "tests/test_dates.py::test_yesterday", "check": "unit", "base_sha": "abc", "date": "2026-11-28"}]

    def _verify(self, output, known):
        def runner(command, **kwargs):
            return subprocess.CompletedProcess(command, 1, stdout=output, stderr="")

        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "pytest.ini").write_text("[pytest]\n", encoding="utf-8")
            return verify_implementation(Path(tmp), work_order_body=self.WO, runner=runner, known_failures=known)

    def test_only_known_failures_is_not_the_tickets_failure(self):
        result = self._verify("FAILED tests/test_dates.py::test_yesterday - AssertionError\n", self.KNOWN)
        self.assertTrue(result.ok, result.reasons)
        self.assertEqual(result.checks[0]["result"], "known_failure")
        evidence = verification_evidence(result)
        self.assertEqual(evidence["known_failures"][0]["id"], "tests/test_dates.py::test_yesterday")
        summary = verification_summary(evidence)
        self.assertIn("Known failures on the base branch", summary)
        self.assertIn("known failure: only tests that already fail on the base branch", summary)

    def test_a_new_failure_still_fails(self):
        output = "FAILED tests/test_dates.py::test_yesterday - x\nFAILED tests/test_login.py::test_invalid - y\n"
        result = self._verify(output, self.KNOWN)
        self.assertFalse(result.ok)
        self.assertIn("unit_tests_failed", result.reasons)
        self.assertNotIn("result", result.checks[0])

    def test_without_baseline_or_unreadable_output_fails_as_before(self):
        self.assertFalse(self._verify("FAILED tests/test_dates.py::test_yesterday - x\n", None).ok)
        self.assertFalse(self._verify("segfault", self.KNOWN).ok)
        self.assertEqual(only_known_failures({"failed_tests": []}, {"a"}), [])

    def test_known_failure_counts_as_passed_for_the_targeted_recheck(self):
        from ts_harness.implementation.recheck import _record

        record = _record([{"check": "bdd", "exit_code": 1, "result": "known_failure"}], "bdd")
        self.assertEqual(record["exit_code"], 0)

    def test_fix_prompt_names_known_failures(self):
        verify = VerifyResult(ok=False, reasons=["lint_failed"], summary="", log_tail="", known_failures=self.KNOWN)
        prompt = build_verification_fix_prompt("PROJ-12", verify)
        self.assertIn("already fail on the base branch", prompt)
        self.assertIn("tests/test_dates.py::test_yesterday", prompt)
        self.assertIn(bl.BASE_FIX_PREFIX, prompt)

    def test_rerun_after_a_no_change_fix_pass_is_flaky(self):
        previous = SimpleNamespace(checks=[{"check": "unit", "exit_code": 1, "failed_tests": ["t1"]}])
        current = SimpleNamespace(checks=[{"check": "unit", "exit_code": 0}])
        self.assertEqual(rerun_flaky(previous, current, [])[0]["id"], "t1")
        self.assertEqual(rerun_flaky(previous, current, ["src/a.ts"]), [])
        self.assertEqual(rerun_flaky(previous, current, None), [])


class PromptAndSkillTests(unittest.TestCase):
    ENTRY = {"base_sha": "abcdef1234567", "date": "2026-11-28",
             "known_failures": [{"id": REPORT_ID, "check": "bdd"}], "flaky": [{"id": CART_ID, "check": "bdd"}]}

    def test_agent_prompt_lists_known_failures(self):
        from ts_harness.implementation.backends.opencode import build_implement_prompt

        note = bl.prompt_section(self.ENTRY, "dev")
        self.assertIn("already fail on the base branch (dev at abcdef1234", note)
        self.assertIn("Do not fix them unless the work order asks", note)
        self.assertIn(bl.BASE_FIX_PREFIX, note)
        self.assertIn("flaky", note)
        prompt = build_implement_prompt("PROJ-12", "Build the report", base_branch_note=note)
        self.assertIn(REPORT_ID, prompt)
        self.assertEqual(bl.prompt_section({"known_failures": []}), "")

    def test_pre_push_review_prompt_says_base_fix_is_in_scope(self):
        from ts_harness.implementation.pre_push_review import build_review_prompt

        prompt = build_review_prompt(work_order_id="PROJ-12", work_order_body="x", base_ref="origin/dev",
                                     output_path=Path("/tmp/r.json"), known_failures=self.ENTRY["known_failures"])
        self.assertIn(REPORT_ID, prompt)
        self.assertIn("not out of scope", prompt)

    def test_gate_skills_mention_known_failures(self):
        review = (REPO / "skills/review/governed-code-review/SKILL.md").read_text()
        qa = (REPO / "skills/qa/governed-qa-gate/SKILL.md").read_text()
        self.assertIn("known_base_failures", review)
        self.assertIn("is **not** out of scope", review)
        self.assertIn("known failures on the base branch", qa)
        self.assertIn("not a defect of this ticket", qa)

    def test_review_precheck_marks_base_fix_files(self):
        from ts_harness.workflows.code_review import with_base_branch_context

        tasks = [{"step_name": "deliver_work_order", "updated_at": "2026-11-30T10:00:00Z", "output": {"verification": {
            "known_failures": [{"id": REPORT_ID, "check": "bdd", "base_sha": "abc", "date": "2026-11-28", "excerpt": "long"}],
            "base_branch_fixes": [{"path": "features/support/dates.ts", "reason": "base-branch fix: cap yesterday to Friday"}],
        }}}]
        findings = [{"severity": "minor", "category": "scope", "file": "features/support/dates.ts", "message": "outside"}]
        prs, out = with_base_branch_context([{"pr_url": "u"}], findings, tasks)
        self.assertEqual(prs[0]["known_base_failures"][0]["id"], REPORT_ID)
        self.assertNotIn("excerpt", prs[0]["known_base_failures"][0])
        self.assertIn("base-branch fix", out[0]["message"])
        self.assertEqual(with_base_branch_context([{"pr_url": "u"}], findings, []), ([{"pr_url": "u"}], findings))


class TestHealthRecordTests(unittest.TestCase):
    NOW = datetime(2026, 11, 28, 12, 0, tzinfo=timezone.utc)

    def _run(self, *, sha="abc", date="2026-11-28", weekday="Sat", known=True, flaky=False, seconds=300.0):
        baseline = {"source": "computed", "base_sha": sha, "date": date, "weekday": weekday,
                    "checks": [{"check": "bdd", "exit_code": 1 if known else 0, "seconds": seconds,
                                "failed_tests": [REPORT_ID] if known else []}],
                    "known_failures": [{"id": REPORT_ID, "check": "bdd", "excerpt": "Expected Friday"}] if known else [],
                    "flaky": [{"id": CART_ID, "check": "bdd", "reason": "failed, then passed on an unchanged re-run"}] if flaky else []}
        return {"repo_url": "https://github.com/org/web.git", "base_branch": "dev", "work_order_id": "PROJ-12",
                "test_baseline": baseline, "verification": {"checks": [
                    {"check": "bdd", "exit_code": 0, "seconds": seconds, "full": True,
                     "slowest": [{"test": "features/a.feature › A", "seconds": 30.0}]}]}}

    def test_known_failure_bug_proposed_once(self):
        memory, service = FakeKvMemory(), FakeService()
        with mock.patch.object(th, "jira_configured", return_value=True):
            out = th.record_run(self._run(), memory=memory, service=service, now=self.NOW)
            again = th.record_run(self._run(), memory=memory, service=service, now=self.NOW + timedelta(hours=1))
        self.assertEqual(out["bugs"], {REPORT_ID: "proposed"})
        self.assertEqual(again["bugs"], {})
        self.assertEqual(len(service.created), 1)
        self.assertIn(REPORT_ID, service.created[0]["summary"])
        self.assertIn("abc", service.created[0]["summary"])
        self.assertEqual(service.created[0]["program_type"], "bug_to_jira_work_orders")
        cache = memory.kv_get(th.BASELINE_NAMESPACE, th.baseline_key("org/web", "dev"))["value"]
        self.assertEqual(cache["entries"][0]["base_sha"], "abc")
        self.assertEqual(memory.kv_get(th.HEALTH_NAMESPACE, th.INDEX_KEY)["value"]["repos"], ["org/web"])

    def test_without_jira_the_bug_is_only_recorded(self):
        memory, service = FakeKvMemory(), FakeService()
        with mock.patch.object(th, "jira_configured", return_value=False):
            out = th.record_run(self._run(), memory=memory, service=service, now=self.NOW)
        self.assertEqual(out["bugs"], {REPORT_ID: "recorded"})
        self.assertEqual(service.created, [])
        test = memory.kv_get(th.HEALTH_NAMESPACE, "org--web")["value"]["tests"][REPORT_ID]
        self.assertEqual(test["bug"]["reason"], "Jira is not configured")

    def test_failed_proposal_is_released_for_a_later_run(self):
        memory = FakeKvMemory()
        service = SimpleNamespace(create_program=mock.Mock(side_effect=RuntimeError("down")))
        with mock.patch.object(th, "jira_configured", return_value=True):
            out = th.record_run(self._run(), memory=memory, service=service, now=self.NOW)
        self.assertEqual(out["bugs"], {REPORT_ID: "retry"})
        test = memory.kv_get(th.HEALTH_NAMESPACE, "org--web")["value"]["tests"][REPORT_ID]
        self.assertIsNone(test["bug"])
        self.assertIn(REPORT_ID, th.bug_candidates(memory.kv_get(th.HEALTH_NAMESPACE, "org--web")["value"]))

    def test_weekend_only_failure_is_date_dependent(self):
        state: dict = {}
        state = th.update_tests(state, self._run(date="2026-11-28", weekday="Sat"), self.NOW)
        self.assertEqual(state["tests"][REPORT_ID]["status"], "known_failure")
        state = th.update_tests(state, self._run(date="2026-11-30", weekday="Mon", known=False), self.NOW + timedelta(days=2))
        test = state["tests"][REPORT_ID]
        self.assertEqual(test["status"], "date_dependent")
        self.assertIn("weekends only", th.date_pattern(test))
        self.assertIn("Date-dependent", th.bug_summary("org/web", REPORT_ID, test))

    def test_flaky_in_baseline_and_runner_retry(self):
        state = th.update_tests({}, self._run(known=False, flaky=True), self.NOW)
        self.assertEqual(state["tests"][CART_ID]["status"], "flaky")
        self.assertNotIn(CART_ID, th.bug_candidates(state))
        run = {"work_order_id": "PROJ-13", "verification": {"checks": [{"check": "bdd", "flaky_tests": [CART_ID]}]}}
        state = th.update_tests(state, run, self.NOW + timedelta(days=1))
        self.assertEqual(len(state["tests"][CART_ID]["flaky_events"]), 2)
        self.assertIn(CART_ID, th.bug_candidates(state))
        self.assertIn("Flaky", th.bug_summary("org/web", CART_ID, state["tests"][CART_ID]))

    def test_record_run_safely_never_raises(self):
        with mock.patch.dict(os.environ, {"TS_HARNESS_TEST_HEALTH": "on"}):
            with mock.patch.object(th, "record_run", side_effect=RuntimeError("kv down")):
                self.assertEqual(th.record_run_safely(self._run())["status"], "error")
            self.assertEqual(th.record_run_safely({"repo_url": "x"})["status"], "skipped")


class SuiteDigestTests(unittest.TestCase):
    NOW = datetime(2026, 11, 30, 8, 0, tzinfo=timezone.utc)

    def _state(self, last_week: float, this_week: float) -> dict:
        runs = []
        for days_ago, seconds in ((12, last_week), (10, last_week), (9, last_week), (3, this_week), (1, this_week)):
            runs.append({"at": th._iso(self.NOW - timedelta(days=days_ago)), "work_order_id": "PROJ-12", "checks": [
                {"check": "bdd", "seconds": seconds, "full": True, "passed": True,
                 "slowest": [{"test": "features/report.feature › Totals", "seconds": 45.0}]},
                {"check": "bdd", "seconds": 5.0, "full": False, "passed": True},  # a narrowed re-check is not a full pass
            ]})
        return {"runs": runs, "tests": {CART_ID: {"status": "flaky", "flaky_events": ["a", "b"], "flaky_reasons": ["re-run passed"]}}}

    def test_trend_and_growth(self):
        trend = th.suite_trend(self._state(300.0, 720.0)["runs"], self.NOW)["bdd"]
        self.assertEqual(trend["median_seconds"], 720.0)
        self.assertEqual(trend["previous_median_seconds"], 300.0)
        self.assertEqual(trend["growth_percent"], 140.0)
        self.assertEqual(len(trend["per_day"]), 2)
        self.assertEqual(trend["slowest"][0]["test"], "features/report.feature › Totals")

    def test_alert_only_above_threshold(self):
        lines, alerts = th.repo_digest("org/web", self._state(300.0, 720.0), self.NOW, 30.0)
        self.assertEqual(len(alerts), 1)
        self.assertIn("grew 140%", alerts[0])
        self.assertTrue(any("flaky" in line and CART_ID in line for line in lines))
        _, quiet = th.repo_digest("org/web", self._state(300.0, 330.0), self.NOW, 30.0)
        self.assertEqual(quiet, [])

    def test_run_digest_posts_weekly(self):
        memory = FakeKvMemory()
        memory.kv_put(th.HEALTH_NAMESPACE, th.INDEX_KEY, {"repos": ["org/web"]})
        memory.kv_put(th.HEALTH_NAMESPACE, "org--web", self._state(300.0, 720.0))
        notifier = SimpleNamespace(post_thread_text=mock.Mock(return_value={"ok": True}))
        env = {"TS_HARNESS_TEST_HEALTH": "on", "SLACK_OPS_CHANNEL": "C1", "SLACK_BOT_TOKEN": "x"}
        with mock.patch.dict(os.environ, env):
            out = th.run_digest(memory=memory, notifier=notifier, config=SimpleNamespace(budgets=None), now=self.NOW)
            again = th.run_digest(memory=memory, notifier=notifier, config=SimpleNamespace(budgets=None), now=self.NOW + timedelta(days=1))
        self.assertTrue(out["posted"])
        self.assertEqual(len(out["alerts"]), 1)
        texts = [call.kwargs["text"] for call in notifier.post_thread_text.call_args_list]
        self.assertIn("*Test suite digest*", texts[0])
        self.assertIn("*TS Harness alerts*", texts[1])
        self.assertEqual(again["status"], "skipped")

    def test_system_job_registered(self):
        from ts_harness.gateway.system_jobs import SYSTEM_HANDLERS

        self.assertIn("test_suite_digest", SYSTEM_HANDLERS)
        self.assertIn('"handler": "test_suite_digest"', (REPO / "scripts/phases/15-automation-cron.sh").read_text())


if __name__ == "__main__":
    unittest.main()
