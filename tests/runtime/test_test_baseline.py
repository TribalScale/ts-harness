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
        {"base_sha": "aaa", "date": "2026-11-28", "tests": {"t1": {"result": "fail", "check": "unit"}}},
        {"base_sha": "aaa", "date": "2026-11-30", "tests": {"t2": {"result": "pass", "check": "unit"}}},
        {"base_sha": "bbb", "date": "2026-11-27", "tests": {}},
    ]}

    def test_reuses_only_the_same_commit_and_date(self):
        self.assertEqual(bl.pick(self.CACHE, "aaa", "2026-11-30")["tests"], {"t2": {"result": "pass", "check": "unit"}})
        # Saturday's result on the same commit is not reused on Monday: a date-dependent test re-checks.
        self.assertIsNone(bl.pick({"entries": self.CACHE["entries"][:1]}, "aaa", "2026-11-30"))
        self.assertIsNone(bl.pick(self.CACHE, "ccc", "2026-11-30"))
        self.assertIsNone(bl.pick(None, "aaa", "2026-11-30"))

    def test_merge_unions_tests_of_the_same_commit_and_date(self):
        value = th.merge_baseline(None, {"base_sha": "aaa", "date": "2026-11-30", "source": "computed",
                                         "tests": {"t1": {"result": "fail", "check": "bdd"}}})
        value = th.merge_baseline(value, {"base_sha": "aaa", "date": "2026-11-30", "tests": {"t2": {"result": "pass"}}})
        value = th.merge_baseline(value, {"base_sha": "aaa", "date": "2026-12-01", "tests": {}})
        self.assertEqual(len(value["entries"]), 2)
        first = value["entries"][0]
        self.assertEqual(set(first["tests"]), {"t1", "t2"})
        self.assertEqual([k["id"] for k in first["known_failures"]], ["t1"])
        self.assertNotIn("source", first)

    def test_with_test_baseline_puts_cache_in_spec(self):
        memory = FakeKvMemory()
        memory.kv_put(th.BASELINE_NAMESPACE, th.baseline_key("org/web", "dev"), self.CACHE)
        spec = {"repo_url": "https://github.com/org/web.git", "base_branch": "dev"}
        with mock.patch.dict(os.environ, {"TS_HARNESS_TEST_BASELINE": "on", "TS_HARNESS_TEST_HEALTH": "on"}):
            self.assertEqual(th.with_test_baseline(spec, memory=memory)["test_baseline"], self.CACHE)
            broken = SimpleNamespace(kv_get=mock.Mock(side_effect=RuntimeError("down")))
            self.assertEqual(th.with_test_baseline(spec, memory=broken), spec)
        with mock.patch.dict(os.environ, {"TS_HARNESS_TEST_BASELINE": "off", "TS_HARNESS_TEST_HEALTH": "on"}):
            self.assertEqual(th.with_test_baseline(spec, memory=memory), spec)


class NarrowingTests(unittest.TestCase):
    def _repo(self, tmp, scripts):
        import json

        (Path(tmp) / "package.json").write_text(json.dumps({"scripts": scripts}), encoding="utf-8")
        return Path(tmp)

    def test_each_runner_selects_only_the_failing_tests(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = self._repo(tmp, {"test:bdd": "bddgen && playwright test", "test:features": "cucumber-js"})
            self.assertEqual(bl.rerun_command(repo, ["npm", "run", "test:bdd"], [REPORT_ID], 600),
                             ["npm", "run", "test:bdd", "--", ".features-gen/features/report.feature.spec.js"])
            self.assertEqual(bl.rerun_command(repo, ["npm", "run", "test:features"], ["features/r.feature › Weekly"], 600),
                             ["npm", "run", "test:features", "--", "features/r.feature"])
        self.assertEqual(bl.rerun_command(Path("/x"), ["python3", "-m", "pytest", "-q"], ["tests/a.py::t"], 600),
                         ["python3", "-m", "pytest", "-q", "tests/a.py::t"])
        self.assertEqual(bl.rerun_command(Path("/x"), ["python3", "-m", "behave"], ["features/a.feature › S"], 600),
                         ["python3", "-m", "behave", "features/a.feature"])
        # Nothing to select by: re-run whole only when the check is fast, else skip.
        self.assertEqual(bl.rerun_command(Path("/x"), ["make", "test"], ["x"], 30), ["make", "test"])
        self.assertIsNone(bl.rerun_command(Path("/x"), ["make", "test"], ["x"], 900))

    def test_commands_move_to_the_base_checkout(self):
        self.assertEqual(bl.on_base(["/w/repo/node_modules/.bin/vitest", "run"], Path("/w/repo"), Path("/w/.ts-harness/base-abc")),
                         ["/w/.ts-harness/base-abc/node_modules/.bin/vitest", "run"])


class CheckAgainstBaseTests(unittest.TestCase):
    def test_fails_twice_is_known_once_is_flaky_passing_is_the_tickets(self):
        calls: list[list[str]] = []
        first = "FAILED tests/test_dates.py::test_yesterday - AssertionError\nFAILED tests/test_net.py::test_retry - Timeout\n"
        second = "FAILED tests/test_dates.py::test_yesterday - AssertionError\n"

        def runner(command, **kwargs):
            calls.append(command)
            return subprocess.CompletedProcess(command, 1, stdout=first if len(calls) == 1 else second, stderr="")

        failing = [("unit", "python3 -m pytest", ["tests/test_dates.py::test_yesterday", "tests/test_net.py::test_retry",
                                                  "tests/test_login.py::test_invalid"], 20.0)]
        entry, notes = bl.check_against_base(Path("/w/repo"), Path("/w/base"), failing, bl.new_entry("abc123", "2026-11-28"),
                                             runner=runner, env=dict(os.environ))
        self.assertEqual(notes, [])
        self.assertEqual(entry["tests"]["tests/test_login.py::test_invalid"]["result"], "pass")
        self.assertEqual([k["id"] for k in entry["known_failures"]], ["tests/test_dates.py::test_yesterday"])
        self.assertEqual(entry["known_failures"][0]["base_sha"], "abc123")
        self.assertIn("AssertionError", entry["known_failures"][0]["excerpt"])
        self.assertEqual([f["id"] for f in entry["flaky"]], ["tests/test_net.py::test_retry"])
        # Only the failing tests ran on the base, then only the ones that failed there.
        self.assertEqual(calls[0][3:], ["tests/test_dates.py::test_yesterday", "tests/test_net.py::test_retry",
                                        "tests/test_login.py::test_invalid"])
        self.assertEqual(calls[1][3:], ["tests/test_dates.py::test_yesterday", "tests/test_net.py::test_retry"])

    def test_base_pass_and_timeout(self):
        ok = bl.check_against_base(Path("/r"), Path("/b"), [("unit", "python3 -m pytest", ["tests/a.py::t"], 5.0)],
                                   bl.new_entry("s", "d"), runner=lambda c, **k: subprocess.CompletedProcess(c, 0, "", ""))[0]
        self.assertEqual(ok["tests"]["tests/a.py::t"]["result"], "pass")
        self.assertEqual(ok["known_failures"], [])

        def slow(command, **kwargs):
            raise subprocess.TimeoutExpired(command, 5)

        timed, notes = bl.check_against_base(Path("/r"), Path("/b"), [("unit", "python3 -m pytest", ["tests/a.py::t"], 5.0)],
                                             bl.new_entry("s", "d"), runner=slow)
        self.assertEqual(timed["tests"], {})
        self.assertIn("timed out", notes[0])

    def test_only_undecided_failing_tests_are_checked(self):
        checks = [{"check": "unit", "command": "python3 -m pytest", "exit_code": 1, "failed_tests": ["a", "b"]},
                  {"check": "bdd", "command": "npm run test:bdd", "exit_code": 0},
                  {"check": "lint", "command": "eslint", "exit_code": 1, "failed_tests": ["c"]}]
        self.assertEqual(bl.failing_checks(checks, {"a"}), [("unit", "python3 -m pytest", ["b"], 0.0)])
        self.assertEqual(bl.failing_checks(checks, {"a", "b"}), [])


class BaseCheckoutTests(unittest.TestCase):
    def _git(self, repo, *args):
        subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True)

    def _repo(self, tmp):
        repo = Path(tmp) / "repo"
        repo.mkdir()
        self._git(repo, "init", "-q", "-b", "main")
        self._git(repo, "config", "user.email", "t@example.com")
        self._git(repo, "config", "user.name", "t")
        (repo / "package.json").write_text('{"name": "web"}', encoding="utf-8")
        (repo / "package-lock.json").write_text("{}", encoding="utf-8")
        self._git(repo, "add", "-A")
        self._git(repo, "commit", "-q", "-m", "base")
        (repo / "node_modules" / "left-pad").mkdir(parents=True)
        sha = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
        return repo, sha

    def test_same_lockfile_reuses_node_modules(self):
        from ts_harness.implementation import base_checkout

        installs: list[list[str]] = []

        def runner(command, **kwargs):
            if command[0] != "git":
                installs.append(command)
                return subprocess.CompletedProcess(command, 0, "", "")
            return subprocess.run(command, **kwargs)

        with tempfile.TemporaryDirectory() as tmp:
            repo, sha = self._repo(tmp)
            base = base_checkout.base_dir_for(Path(tmp), sha)
            ready, note = base_checkout.prepare(repo, base, sha, runner=runner)
            self.assertTrue(ready, note)
            self.assertTrue((base / "node_modules").is_symlink())
            self.assertTrue((base / "node_modules" / "left-pad").is_dir())
            self.assertEqual(installs, [])
            self.assertFalse(str(base).startswith(str(repo)))
            base_checkout.remove(repo, base, runner=runner)
            self.assertFalse(base.exists())

    def test_changed_lockfile_installs_on_the_base_or_skips(self):
        from ts_harness.implementation import base_checkout

        installs: list[list[str]] = []
        fail = {"value": False}

        def runner(command, **kwargs):
            if command[0] != "git":
                installs.append(command)
                return subprocess.CompletedProcess(command, 1 if fail["value"] else 0, "", "")
            return subprocess.run(command, **kwargs)

        with tempfile.TemporaryDirectory() as tmp:
            repo, sha = self._repo(tmp)
            (repo / "package-lock.json").write_text('{"changed": true}', encoding="utf-8")
            base = base_checkout.base_dir_for(Path(tmp), sha)
            ready, note = base_checkout.prepare(repo, base, sha, runner=runner)
            self.assertTrue(ready, note)
            self.assertEqual(installs, [["npm", "ci", "--no-audit", "--no-fund"]])
            self.assertFalse((base / "node_modules").exists())
            fail["value"] = True
            ready, note = base_checkout.prepare(repo, base, sha, runner=runner)
            self.assertFalse(ready)
            self.assertIn("failed or timed out", note)


class LazyBackendTests(unittest.TestCase):
    ENV = {"TS_HARNESS_TEST_BASELINE": "on"}

    def _backend(self, calls):
        from ts_harness.implementation.backends.opencode import OpenCodeBackend

        def runner(command, **kwargs):
            calls.append(command)
            return subprocess.CompletedProcess(command, 0, stdout="abc\n", stderr="")

        return OpenCodeBackend(runner=runner)

    def _request(self, **extra):
        values = {"base_branch": "dev", "test_baseline": None, "pr_url": None, "mode": "implement",
                  "work_order_id": "PROJ-12", "workspace_dir": "/tmp/ws"}
        return SimpleNamespace(**{**values, **extra})

    def test_no_base_run_when_checks_pass(self):
        calls: list[list[str]] = []
        backend = self._backend(calls)
        verify = SimpleNamespace(checks=[{"check": "unit", "command": "python3 -m pytest", "exit_code": 0}])
        with mock.patch.dict(os.environ, self.ENV), mock.patch("ts_harness.implementation.base_checkout.prepare") as prepare:
            self.assertFalse(backend._check_failures_on_base(Path("/r"), self._request(), verify, None))
        prepare.assert_not_called()
        self.assertEqual(calls, [["git", "rev-parse", "origin/dev"]])

    def test_failing_tests_checked_on_base_then_reused_from_cache(self):
        calls: list[list[str]] = []
        backend = self._backend(calls)
        verify = SimpleNamespace(checks=[{"check": "unit", "command": "python3 -m pytest", "exit_code": 1,
                                          "failed_tests": ["tests/a.py::t"], "seconds": 3}])

        def fake_check(repo_dir, base_dir, failing, entry, **kwargs):
            tests = {**entry["tests"], "tests/a.py::t": {"result": "fail", "check": "unit", "excerpt": "boom"}}
            return bl.summarize_entry({**entry, "tests": tests}), []

        with mock.patch.dict(os.environ, self.ENV), \
                mock.patch("ts_harness.implementation.base_checkout.prepare", return_value=(True, "reused")) as prepare, \
                mock.patch.object(bl, "check_against_base", side_effect=fake_check) as check, \
                mock.patch("ts_harness.implementation.backends.opencode.stop_stray_processes"):
            # A revision has the base ref too: the lazy check runs there as well.
            request = self._request(pr_url="https://github.com/org/web/pull/3")
            self.assertTrue(backend._check_failures_on_base(Path("/r"), request, verify, None))
            self.assertEqual(backend._known_failures[0]["id"], "tests/a.py::t")
            self.assertEqual(backend._baseline["source"], "computed")
            # Same run, same failure: decided already, nothing runs again.
            self.assertFalse(backend._check_failures_on_base(Path("/r"), request, verify, None))
        self.assertEqual(prepare.call_count, 1)
        self.assertEqual(check.call_count, 1)
        self.assertEqual(prepare.call_args.args[1], Path("/tmp/ws/.ts-harness/base-abc"))

        # A later run on the same base and date reuses the cached result without a base checkout.
        cache = th.merge_baseline(None, backend._baseline)
        later = self._backend([])
        with mock.patch.dict(os.environ, self.ENV), mock.patch("ts_harness.implementation.base_checkout.prepare") as prepare:
            later._baseline = later._test_baseline(Path("/r"), self._request(test_baseline=cache))
            later._known_failures = bl.known_failures(later._baseline)
            self.assertFalse(later._check_failures_on_base(Path("/r"), self._request(test_baseline=cache), verify, None))
        prepare.assert_not_called()
        self.assertEqual(later._known_failures[0]["id"], "tests/a.py::t")

    def test_checkout_failure_never_blocks(self):
        backend = self._backend([])
        verify = SimpleNamespace(checks=[{"check": "unit", "command": "python3 -m pytest", "exit_code": 1,
                                          "failed_tests": ["tests/a.py::t"]}])
        with mock.patch.dict(os.environ, self.ENV), \
                mock.patch("ts_harness.implementation.base_checkout.prepare", side_effect=OSError("disk full")):
            self.assertFalse(backend._check_failures_on_base(Path("/r"), self._request(), verify, None))
            self.assertFalse(backend._check_failures_on_base(Path("/r"), self._request(), verify, None))

    def test_off_does_nothing(self):
        calls: list[list[str]] = []
        backend = self._backend(calls)
        verify = SimpleNamespace(checks=[{"check": "unit", "command": "x", "exit_code": 1, "failed_tests": ["t"]}])
        with mock.patch.dict(os.environ, {"TS_HARNESS_TEST_BASELINE": "off"}):
            self.assertFalse(backend._check_failures_on_base(Path("/r"), self._request(), verify, None))
        self.assertEqual(calls, [])

    def test_known_failures_found_spend_no_fix_pass(self):
        from ts_harness.implementation import backends

        calls: list[list[str]] = []
        backend = self._backend(calls)
        failed = VerifyResult(ok=False, reasons=["unit_tests_failed"], summary="", log_tail="", checks=[
            {"check": "unit", "command": "python3 -m pytest", "exit_code": 1, "failed_tests": ["tests/a.py::t"]}])
        passed = VerifyResult(ok=True, reasons=[], summary="verification passed", log_tail="", checks=[
            {"check": "unit", "command": "python3 -m pytest", "exit_code": 1, "failed_tests": ["tests/a.py::t"],
             "result": "known_failure"}])
        seen_known: list = []

        def fake_verify(repo_dir, **kwargs):
            seen_known.append(list(kwargs.get("known_failures") or []))
            return failed if len(seen_known) == 1 else passed

        def found(repo_dir, request, verify, test_env):
            backend._known_failures = [{"id": "tests/a.py::t", "check": "unit"}]
            return True

        mod = backends.opencode
        request = SimpleNamespace(base_branch="dev", repo_has_pr_ci=None, work_order_id="PROJ-12",
                                  work_order_body="Add login validation", pr_url=None)
        with mock.patch.object(mod, "verify_implementation", side_effect=fake_verify), \
                mock.patch.object(mod, "list_changed_files", return_value=["src/a.py"]), \
                mock.patch.object(mod, "stop_stray_processes", return_value=[]), \
                mock.patch.object(backend, "_revert_undeclared", return_value=[]), \
                mock.patch.object(backend, "_check_failures_on_base", side_effect=found):
            failure, _log, passes, _changed, _sec, evidence = backend._verify_with_fixes(
                Path(tempfile.gettempdir()), request, binary="opencode", provider="p", env={}, branch="b", log="",
                log_path=Path("/tmp/x.log"), skills_materialized=False)
        self.assertIsNone(failure)
        self.assertEqual(passes, 0)
        self.assertEqual(seen_known, [[], [{"id": "tests/a.py::t", "check": "unit"}]])
        self.assertEqual(evidence["checks"][0]["result"], "known_failure")


class WorkerEnvTests(unittest.TestCase):
    def test_baseline_switch_reaches_local_and_ecs_workers(self):
        from ts_harness.coding.launcher import EcsConfig, EcsLauncher, worker_env_names

        environ = {"TS_HARNESS_TEST_BASELINE": "off", "TS_HARNESS_TEST_BASELINE_TIMEOUT": "300"}
        self.assertTrue({"TS_HARNESS_TEST_BASELINE", "TS_HARNESS_TEST_BASELINE_TIMEOUT"} <= set(worker_env_names(environ)))
        self.assertNotIn("TS_HARNESS_TEST_BASELINE", worker_env_names({}))
        config = EcsConfig(cluster="c", task_definition="t", subnets=["s"], security_groups=["g"], region="us-east-1")
        request = EcsLauncher(config, client=object(), environ=environ).run_task_request({"id": "job-1"}, "tok")
        env = {e["name"]: e["value"] for e in request["overrides"]["containerOverrides"][0]["environment"]}
        self.assertEqual(env["TS_HARNESS_TEST_BASELINE"], "off")
        self.assertEqual(env["TS_HARNESS_TEST_BASELINE_TIMEOUT"], "300")

    def test_instance_env_flows_to_the_launcher(self):
        common = (REPO / "scripts/phases/lib/common.sh").read_text()
        self.assertIn("    TS_HARNESS_TEST_BASELINE\n", common)
        self.assertIn('TS_HARNESS_TEST_BASELINE="${TS_HARNESS_TEST_BASELINE:-}"', common)
        self.assertIn('echo "export TS_HARNESS_TEST_BASELINE=', (REPO / "scripts/phases/12-compose-up.sh").read_text())
        self.assertIn("TS_HARNESS_TEST_BASELINE: ${TS_HARNESS_TEST_BASELINE:-}",
                      (REPO / "docker/docker-compose.coding-jobs.yml").read_text())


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
        tests = {}
        if known:
            tests[REPORT_ID] = {"result": "fail", "check": "bdd", "excerpt": "Expected Friday"}
        else:
            tests[REPORT_ID] = {"result": "pass", "check": "bdd"}
        if flaky:
            tests[CART_ID] = {"result": "flaky", "check": "bdd"}
        baseline = bl.summarize_entry({"source": "computed", "base_sha": sha, "date": date, "weekday": weekday, "tests": tests})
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

    def test_a_full_pass_on_the_same_base_another_day_counts_as_a_pass(self):
        state = th.update_tests({}, self._run(date="2026-11-28", weekday="Sat"), self.NOW)
        later = {"repo_url": "x", "work_order_id": "PROJ-14",
                 "test_baseline": {"source": "none", "base_sha": "abc", "date": "2026-11-30", "weekday": "Mon", "tests": {}},
                 "verification": {"checks": [{"check": "bdd", "exit_code": 0, "full": True, "seconds": 1.0}]}}
        state = th.update_tests(state, later, self.NOW + timedelta(days=2))
        self.assertEqual(state["tests"][REPORT_ID]["status"], "date_dependent")
        # A change that fixed the test (a base-branch fix) proves nothing about the base.
        fixed = {**later, "verification": {**later["verification"], "base_branch_fixes": [{"path": "f"}]}}
        state2 = th.update_tests(th.update_tests({}, self._run(), self.NOW), fixed, self.NOW + timedelta(days=2))
        self.assertEqual(state2["tests"][REPORT_ID]["status"], "known_failure")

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
