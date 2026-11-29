"""Faster test checks: worker size presets, test workers from the real CPU allowance, and the
targeted re-check after a verification fix pass when CI runs the full suite."""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from ts_harness.coding import worker_size
from ts_harness.coding.launcher import EcsConfig, EcsLauncher, LocalDockerConfig
from ts_harness.implementation import cgroup, recheck
from ts_harness.implementation.backends.base import CodingRequest
from ts_harness.implementation.backends.opencode import OpenCodeBackend
from ts_harness.implementation.test_env import TestEnvironment
from ts_harness.implementation.test_parallelism import append_tool_args, test_workers, with_test_workers
from ts_harness.implementation.verification import (
    VerifyResult,
    verification_evidence,
    verification_summary,
    verify_implementation,
    with_targeted_recheck,
)

GWT = "# WO-1\n\nGiven a cart, when I add an item, then the badge shows 1."


def _repo(root: Path, scripts: dict, *, versions: dict | None = None, bins: tuple = ()) -> Path:
    deps = {name: f"^{version}" for name, version in (versions or {}).items()}
    (root / "package.json").write_text(json.dumps({"scripts": scripts, "devDependencies": deps}), encoding="utf-8")
    for name, version in (versions or {}).items():
        pkg = root / "node_modules" / name
        pkg.mkdir(parents=True, exist_ok=True)
        (pkg / "package.json").write_text(json.dumps({"name": name, "version": version}), encoding="utf-8")
    for name in bins:
        path = root / "node_modules" / ".bin" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("#!/bin/sh\n", encoding="utf-8")
    return root


class CgroupCpuTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_cgroup_v2_quota(self):
        (self.root / "cpu.max").write_text("200000 100000\n")
        self.assertEqual(cgroup.cgroup_cpu_quota(self.root), 2.0)
        self.assertEqual(cgroup.usable_cpus(self.root, visible=16), 2.0)
        self.assertEqual(cgroup.usable_cpus(self.root, visible=1), 1.0)  # never more than it can run on

    def test_cgroup_v2_unlimited_falls_back_to_visible_cpus(self):
        (self.root / "cpu.max").write_text("max 100000\n")
        self.assertIsNone(cgroup.cgroup_cpu_quota(self.root))
        self.assertEqual(cgroup.usable_cpus(self.root, visible=8), 8.0)

    def test_cgroup_v1_quota(self):
        (self.root / "cpu").mkdir()
        (self.root / "cpu" / "cpu.cfs_quota_us").write_text("150000\n")
        (self.root / "cpu" / "cpu.cfs_period_us").write_text("100000\n")
        self.assertEqual(cgroup.cgroup_cpu_quota(self.root), 1.5)
        (self.root / "cpu" / "cpu.cfs_quota_us").write_text("-1\n")
        self.assertIsNone(cgroup.cgroup_cpu_quota(self.root))

    def test_no_cgroup_files(self):
        self.assertIsNone(cgroup.cgroup_cpu_quota(self.root))
        self.assertGreaterEqual(cgroup.usable_cpus(self.root), 1)

    def test_memory_limit(self):
        (self.root / "memory.max").write_text(str(4096 * 2**20))
        self.assertEqual(cgroup.memory_limit_mb(self.root), 4096)


class TestWorkersTests(unittest.TestCase):
    def test_count_leaves_a_cpu_for_the_app_server(self):
        self.assertEqual([test_workers({}, cpus=c) for c in (1, 1.5, 2, 4, 8)], [1, 1, 1, 3, 7])

    def test_override(self):
        self.assertIsNone(test_workers({"TS_HARNESS_TEST_WORKERS": "off"}, cpus=8))
        self.assertEqual(test_workers({"TS_HARNESS_TEST_WORKERS": "5"}, cpus=2), 5)
        self.assertEqual(test_workers({"TS_HARNESS_TEST_WORKERS": "auto"}, cpus=4), 3)


class WorkersFlagTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_playwright_flag_reaches_a_script_that_ends_with_it(self):
        repo = _repo(self.root, {"test:bdd": "bddgen && playwright test"})
        self.assertEqual(with_test_workers(repo, ["npm", "run", "test:bdd"], "bdd", 3),
                         ["npm", "run", "test:bdd", "--", "--workers=3"])
        self.assertEqual(with_test_workers(repo, ["pnpm", "run", "test:bdd"], "bdd", 3),
                         ["pnpm", "run", "test:bdd", "--workers=3"])

    def test_other_script_shapes_are_left_alone(self):
        for script in ("node scripts/e2e.js", "playwright test && node report.js", "playwright test --workers=2",
                       "cucumber-js", "playwright test > out.txt"):
            repo = _repo(self.root, {"test:bdd": script})
            self.assertEqual(with_test_workers(repo, ["npm", "run", "test:bdd"], "bdd", 3), ["npm", "run", "test:bdd"], script)
        self.assertEqual(with_test_workers(self.root, ["python3", "-m", "behave"], "bdd", 3), ["python3", "-m", "behave"])
        self.assertEqual(with_test_workers(self.root, ["npm", "run", "test:bdd"], "bdd", None), ["npm", "run", "test:bdd"])

    def test_vitest_gets_max_workers_only_on_a_known_version(self):
        repo = _repo(self.root, {"test": "vitest run --coverage"}, versions={"vitest": "3.2.4"}, bins=("vitest",))
        self.assertEqual(with_test_workers(repo, ["npm", "test"], "unit", 3), ["npm", "test", "--", "--maxWorkers=3"])
        related = [str(repo / "node_modules/.bin/vitest"), "related", "--run", "src/a.ts"]
        self.assertEqual(with_test_workers(repo, related, "unit", 3), [*related, "--maxWorkers=3"])
        old = _repo(self.root, {"test": "vitest run"}, versions={"vitest": "0.34.6"})
        self.assertEqual(with_test_workers(old, ["npm", "test"], "unit", 3), ["npm", "test"])
        (self.root / "node_modules" / "vitest" / "package.json").unlink()
        self.assertEqual(with_test_workers(old, ["npm", "test"], "unit", 3), ["npm", "test"])  # unknown version

    def test_jest(self):
        repo = _repo(self.root, {"test": "jest --ci"})
        self.assertEqual(with_test_workers(repo, ["yarn", "test"], "unit", 2), ["yarn", "test", "--maxWorkers=2"])
        repo = _repo(self.root, {"test": "jest --maxWorkers=50%"})
        self.assertEqual(with_test_workers(repo, ["npm", "test"], "unit", 2), ["npm", "test"])

    def test_append_tool_args(self):
        repo = _repo(self.root, {"test:bdd": "bddgen && npx playwright test --project=chromium"})
        self.assertEqual(append_tool_args(repo, ["npm", "run", "test:bdd"], "playwright", ["--last-failed"]),
                         ["npm", "run", "test:bdd", "--", "--last-failed"])
        repo = _repo(self.root, {"test:bdd": "cucumber-js"})
        self.assertIsNone(append_tool_args(repo, ["npm", "run", "test:bdd"], "playwright", ["--last-failed"]))


class WorkerSizeTests(unittest.TestCase):
    def test_presets_and_aliases(self):
        self.assertEqual(worker_size.install_preset({"CODING_WORKER_SIZE": "large"}), (4096, 8192))
        self.assertEqual(worker_size.install_preset({"CODING_WORKER_SIZE": "X-Large"}), (8192, 16384))
        self.assertEqual(worker_size.install_preset({"CODING_WORKER_SIZE": " Standard "}), (2048, 4096))
        self.assertIsNone(worker_size.install_preset({"CODING_WORKER_SIZE": "huge"}))
        self.assertIsNone(worker_size.install_preset({}))

    def test_presets_pass_the_project_validation(self):
        import importlib.util
        import sys

        path = Path(__file__).resolve().parents[2] / "scripts" / "memory_routes" / "projects.py"
        spec = importlib.util.spec_from_file_location("projects_for_presets", path)
        projects = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = projects
        spec.loader.exec_module(projects)
        for cpu, memory in worker_size.WORKER_SIZES.values():
            self.assertEqual(projects._sizing({"worker_cpu": cpu, "worker_memory_mb": memory}), (cpu, memory))
            self.assertTrue(worker_size.fargate_valid(cpu, memory))

    def test_local_launcher_default(self):
        self.assertEqual((LocalDockerConfig.from_env({}).cpus, LocalDockerConfig.from_env({}).memory), ("2", "2g"))
        large = LocalDockerConfig.from_env({"CODING_WORKER_SIZE": "large"})
        self.assertEqual((large.cpus, large.memory), ("4", "8192m"))
        explicit = LocalDockerConfig.from_env({"CODING_WORKER_SIZE": "large", "CODING_WORKER_CPUS": "3", "CODING_WORKER_MEMORY": "5g"})
        self.assertEqual((explicit.cpus, explicit.memory), ("3", "5g"))

    def test_ecs_sizing(self):
        config = EcsConfig(cluster="c", task_definition="td", subnets=["s"], security_groups=["g"])
        plain = EcsLauncher(config, client=MagicMock(), environ={})
        self.assertEqual(plain._sizing({}), {})  # the task definition's size
        large = EcsLauncher(config, client=MagicMock(), environ={"CODING_WORKER_SIZE": "large"})
        self.assertEqual(large._sizing({}), {"cpu": "4096", "memory": "8192"})
        self.assertEqual(large._sizing({"worker_cpu": 2048, "worker_memory_mb": 4096}), {"cpu": "2048", "memory": "4096"})
        # An out-of-memory retry carries memory only: the install's CPU when Fargate allows the pair.
        self.assertEqual(large._sizing({"worker_memory_mb": 16384}), {"cpu": "4096", "memory": "16384"})
        self.assertEqual(large._sizing({"worker_memory_mb": 4096}), {"memory": "4096"})
        request = large.run_task_request({"id": "job-1"}, "tok")
        self.assertEqual((request["overrides"]["cpu"], request["overrides"]["memory"]), ("4096", "8192"))

    def test_default_memory_for_the_out_of_memory_retry(self):
        self.assertEqual(worker_size.default_memory_mb({}), 2048)
        self.assertEqual(worker_size.default_memory_mb({"CODING_WORKER_SIZE": "large"}), 8192)
        self.assertEqual(worker_size.default_memory_mb({"CODING_WORKER_SIZE": "large", "CODING_WORKER_MEMORY": "3g"}), 3072)


VITEST_OUTPUT = """
 ✓ src/ok.test.ts (3 tests) 12ms
 ❯ src/cart.test.tsx (4 tests | 1 failed) 40ms
 FAIL  src/cart.test.tsx > Cart > shows the badge
 FAIL  |web| src/badge.test.ts > Badge > renders
 FAIL  src/gone.test.ts > not in the repo
"""
PLAYWRIGHT_OUTPUT = """
  1) [chromium] › .features-gen/default/features/cart.feature.spec.js:6:7 › Cart › Add an item
  2) [chromium] › .features-gen/default/features/login.feature.spec.js:9:3 › Login › Sign in
  2 failed
"""


class FailureParsingTests(unittest.TestCase):
    def test_unit_failures(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "src").mkdir()
            for name in ("cart.test.tsx", "badge.test.ts", "ok.test.ts"):
                (root / "src" / name).write_text("")
            self.assertEqual(recheck.failed_unit_files(VITEST_OUTPUT, root), ["src/cart.test.tsx", "src/badge.test.ts"])
            # A coverage threshold or an unhandled error is not reproduced by the failed files alone.
            self.assertEqual(recheck.failed_unit_files(VITEST_OUTPUT + "\nERROR: Coverage for lines (70%) does not meet global threshold (80%)", root), [])
            self.assertEqual(recheck.failed_unit_files(VITEST_OUTPUT + "\nUnhandled Errors\n", root), [])

    def test_playwright_failures(self):
        self.assertEqual(recheck.failed_playwright_files(PLAYWRIGHT_OUTPUT), [
            ".features-gen/default/features/cart.feature.spec.js",
            ".features-gen/default/features/login.feature.spec.js",
        ])
        self.assertEqual(recheck.failed_playwright_files("Error: webServer exited early"), [])

    def test_last_run_file_must_list_failures_from_that_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            started = time.time()
            (root / "test-results").mkdir()
            last = root / "test-results" / ".last-run.json"
            last.write_text(json.dumps({"status": "failed", "failedTests": ["abc-123"]}))
            self.assertEqual(recheck.last_run_file(root, since=started), last)
            self.assertIsNone(recheck.last_run_file(root, since=started + 3600))  # stale: an older run
            last.write_text(json.dumps({"status": "passed", "failedTests": []}))
            self.assertIsNone(recheck.last_run_file(root, since=started))

    def test_bdd_failure_info_needs_a_playwright_that_has_last_failed(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            started = time.time()
            (root / "test-results").mkdir()
            (root / "test-results" / ".last-run.json").write_text(json.dumps({"failedTests": ["x"]}))
            _repo(root, {}, versions={"@playwright/test": "1.59.1"})
            self.assertTrue(recheck.bdd_failure_info(root, PLAYWRIGHT_OUTPUT, started=started)["last_failed"])
            _repo(root, {}, versions={"@playwright/test": "1.40.0"})
            info = recheck.bdd_failure_info(root, PLAYWRIGHT_OUTPUT, started=started)
            self.assertFalse(info["last_failed"])
            self.assertEqual(len(info["files"]), 2)

    def test_changed_by_fix(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "a.ts").write_text("1")
            (root / "b.ts").write_text("1")
            before = recheck.file_digests(root, ["a.ts", "b.ts"])
            (root / "a.ts").write_text("2")
            (root / "c.ts").write_text("new")
            self.assertEqual(recheck.changed_by_fix(root, before, ["a.ts", "b.ts", "c.ts"]), ["a.ts", "c.ts"])


def _failed(checks, reasons, failures=None, **kw) -> VerifyResult:
    return VerifyResult(ok=False, reasons=reasons, summary="verification failed", log_tail="", checks=checks,
                        test_failures=failures or {}, bdd_command=["npm", "run", "test:bdd"], **kw)


UNIT_FAIL = {"check": "unit", "command": "npm test", "exit_code": 1}
UNIT_OK = {"check": "unit", "command": "npm test", "exit_code": 0}
BDD_FAIL = {"check": "bdd", "command": "npm run test:bdd", "exit_code": 1}
BDD_OK = {"check": "bdd", "command": "npm run test:bdd", "exit_code": 0}
LINT_FAIL = {"check": "lint", "command": "eslint src/a.ts", "exit_code": 1}


class PlanRecheckTests(unittest.TestCase):
    root = Path("/repo")

    def test_failed_tests_are_narrowed(self):
        previous = _failed([UNIT_FAIL, BDD_FAIL], ["unit_tests_failed", "bdd_tests_failed"], {
            "unit": {"files": ["src/cart.test.tsx"]},
            "bdd": {"files": ["features/cart.feature.spec.js"], "last_failed": True},
        }, screenshots=["cart.png"])
        plan = recheck.plan_recheck(self.root, previous, ["src/cart.tsx"], fix_pass=1)
        self.assertEqual((plan.unit, plan.unit_files), ("targeted", ["src/cart.test.tsx"]))
        self.assertEqual(plan.bdd, "last_failed")
        self.assertEqual(plan.screenshots, ["cart.png"])
        self.assertTrue(plan.integration)

    def test_falls_back_to_spec_files_then_to_the_whole_suite(self):
        files = _failed([UNIT_OK, BDD_FAIL], ["bdd_tests_failed"], {"bdd": {"files": ["f.spec.js"], "last_failed": False}})
        self.assertEqual((recheck.plan_recheck(self.root, files, [], fix_pass=1).bdd,
                          recheck.plan_recheck(self.root, files, [], fix_pass=1).bdd_files), ("files", ["f.spec.js"]))
        unknown = _failed([UNIT_FAIL, BDD_FAIL], ["unit_tests_failed", "bdd_tests_failed"], {"unit": {"files": []}, "bdd": {"files": []}})
        plan = recheck.plan_recheck(self.root, unknown, [], fix_pass=1)
        self.assertEqual((plan.unit, plan.bdd), ("full", "full"))
        self.assertEqual(len(plan.notes), 2)

    def test_passed_checks_rerun_only_when_the_fix_touched_their_inputs(self):
        previous = _failed([UNIT_OK, BDD_OK, LINT_FAIL], ["lint_failed"])
        plan = recheck.plan_recheck(self.root, previous, ["README.md"], fix_pass=1)
        self.assertEqual((plan.unit, plan.bdd), ("skip", "skip"))
        plan = recheck.plan_recheck(self.root, previous, ["src/a.ts"], fix_pass=1)
        self.assertEqual((plan.unit, plan.bdd), ("targeted", "skip"))  # unit: tests related to the fix
        plan = recheck.plan_recheck(self.root, previous, ["features/cart.feature"], fix_pass=1)
        self.assertEqual((plan.bdd, plan.bdd_files), ("files", ["features/cart.feature"]))
        plan = recheck.plan_recheck(self.root, previous, ["features/steps/cart.steps.ts"], fix_pass=1)
        self.assertEqual(plan.bdd, "full")
        # src/features/ is application code, not a step definition.
        self.assertEqual(recheck.plan_recheck(self.root, previous, ["src/features/cart/Cart.tsx"], fix_pass=1).bdd, "skip")

    def test_a_changed_feature_joins_the_failed_files(self):
        previous = _failed([UNIT_OK, BDD_FAIL], ["bdd_tests_failed"], {"bdd": {"files": ["a.spec.js"], "last_failed": True}})
        plan = recheck.plan_recheck(self.root, previous, ["features/b.feature"], fix_pass=1)
        self.assertEqual((plan.bdd, plan.bdd_files), ("files", ["a.spec.js", "features/b.feature"]))

    def test_unnarrowable_reasons_mean_a_full_run(self):
        for reason in ("no_test_runner", "missing_toolchain:go", "out_of_memory", "no_bdd_runner_or_features", "shadowed_test_runner:behave/"):
            self.assertIsNone(recheck.plan_recheck(self.root, _failed([UNIT_FAIL], ["unit_tests_failed", reason]), [], fix_pass=1), reason)
        self.assertIsNone(recheck.plan_recheck(self.root, _failed([], []), [], fix_pass=1))

    def test_a_check_that_never_ran_runs_in_full(self):
        plan = recheck.plan_recheck(self.root, _failed([LINT_FAIL], ["lint_failed"]), [], fix_pass=1)
        self.assertEqual((plan.unit, plan.bdd, plan.integration), ("full", "full", True))

    def test_kept_checks_count_as_passed_in_a_chain(self):
        kept = {"check": "unit", "command": "npm test", "kept": True, "skipped": "passed before the fix"}
        integration = {"check": "integration", "kept": True, "skipped": "passed before the fix"}
        plan = recheck.plan_recheck(self.root, _failed([kept, BDD_FAIL, integration], ["bdd_tests_failed"],
                                                       {"bdd": {"files": ["a.spec.js"]}}), [], fix_pass=2)
        self.assertEqual((plan.unit, plan.bdd, plan.integration), ("skip", "files", False))


def _ok(command, **_kwargs):
    return subprocess.CompletedProcess(command, 0, "ok", "")


class TargetedVerifyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name) / "repo"
        root.mkdir()
        self.repo = _repo(root, {"test": "vitest run", "test:bdd": "bddgen && playwright test"},
                          versions={"vitest": "3.2.4", "@playwright/test": "1.59.1"}, bins=("vitest",))
        (root / "features").mkdir()
        (root / "features" / "wo-1-cart.feature").write_text("Feature: cart\n")
        (root / "src").mkdir()
        (root / "src" / "cart.tsx").write_text("")
        (root / "src" / "cart.test.tsx").write_text("")
        self.changed = ["features/wo-1-cart.feature", "src/cart.tsx", "src/cart.test.tsx"]
        self.seen: list[list[str]] = []

    def tearDown(self):
        self.tmp.cleanup()

    def runner(self, command, **kwargs):
        self.seen.append(list(command))
        return _ok(command, **kwargs)

    def _plan(self, **kw) -> recheck.RecheckPlan:
        base = {"fix_pass": 1, "fix_changed": ["src/cart.tsx"], "bdd_full_command": ["npm", "run", "test:bdd"]}
        return recheck.RecheckPlan(**{**base, **kw})

    def test_only_the_failed_tests_run_with_the_workers_flag(self):
        plan = self._plan(unit="targeted", unit_files=["src/cart.test.tsx"], bdd="last_failed")
        with patch.dict(os.environ, {"TS_HARNESS_TEST_WORKERS": "3"}):
            result = verify_implementation(self.repo, work_order_body=GWT, work_order_id="WO-1",
                                           changed_files=self.changed, runner=self.runner, targeted=plan)
        unit = next(c for c in self.seen if "vitest" in c[0])
        self.assertEqual(unit[1:3], ["related", "--run"])
        self.assertIn("src/cart.test.tsx", unit)
        self.assertIn("src/cart.tsx", unit)
        self.assertEqual(unit[-1], "--maxWorkers=3")
        self.assertIn(["npm", "run", "test:bdd", "--", "--last-failed", "--workers=3"], self.seen)
        self.assertTrue(result.ok, result.reasons)
        self.assertEqual(result.recheck["bdd"], "last_failed")
        self.assertEqual(verification_evidence(result)["targeted"]["fix_pass"], 1)
        self.assertEqual(verification_evidence(result)["test_workers"], 3)

    def test_failed_files_when_last_failed_is_not_available(self):
        plan = self._plan(unit="skip", bdd="files", bdd_files=["features/cart.feature.spec.js"])
        verify_implementation(self.repo, work_order_body=GWT, work_order_id="WO-1",
                              changed_files=self.changed, runner=self.runner, targeted=plan)
        self.assertIn(["npm", "run", "test:bdd", "--", "features/cart.feature.spec.js"], self.seen)
        self.assertFalse(any("vitest" in c[0] for c in self.seen))

    def test_a_script_that_cannot_be_narrowed_runs_the_whole_suite(self):
        (self.repo / "package.json").write_text(json.dumps({"scripts": {"test": "vitest run", "test:bdd": "node e2e.js"}}))
        plan = self._plan(unit="skip", bdd="last_failed")
        result = verify_implementation(self.repo, work_order_body=GWT, work_order_id="WO-1",
                                       changed_files=self.changed, runner=self.runner, targeted=plan)
        self.assertIn(["npm", "run", "test:bdd"], self.seen)
        self.assertTrue(any("could not be narrowed" in w for w in result.warnings))

    def test_checks_that_passed_are_kept_and_screenshots_survive(self):
        state = Path(self.tmp.name) / "state"
        (state / "screenshots").mkdir(parents=True)
        (state / "screenshots" / "cart.png").write_bytes(b"png")
        plan = self._plan(unit="skip", bdd="skip", integration=False, screenshots=["cart.png"])
        env = TestEnvironment(python="python3", state_dir=state)
        with patch("ts_harness.implementation.test_services.capture_bdd_screenshots") as capture, \
                patch("ts_harness.implementation.frame_checklist.frames_to_capture", return_value=[]):
            result = verify_implementation(self.repo, work_order_body=GWT, work_order_id="WO-1", changed_files=self.changed,
                                           runner=self.runner, targeted=plan, test_env=env)
        capture.assert_not_called()
        self.assertEqual(self.seen, [])  # nothing re-ran: no static checks configured in this repo
        self.assertEqual(result.screenshots, ["cart.png"])
        self.assertTrue((state / "screenshots" / "cart.png").exists())
        kept = {c["check"]: c for c in result.checks if c.get("kept")}
        self.assertEqual(sorted(kept), ["bdd", "integration", "unit"])

    def test_a_passing_recheck_captures_screenshots_when_none_were_kept(self):
        state = Path(self.tmp.name) / "state"
        plan = self._plan(unit="skip", bdd="last_failed", integration=False)
        env = TestEnvironment(python="python3", state_dir=state)
        with patch("ts_harness.implementation.test_services.capture_bdd_screenshots", return_value="captured") as capture, \
                patch("ts_harness.implementation.test_services.uses_playwright_bdd", return_value=True), \
                patch("ts_harness.implementation.frame_checklist.frames_to_capture", return_value=[]):
            verify_implementation(self.repo, work_order_body=GWT, work_order_id="WO-1", changed_files=self.changed,
                                  runner=self.runner, targeted=plan, test_env=env)
        capture.assert_called_once()

    def test_a_failure_is_recorded_for_the_next_recheck(self):
        def runner(command, **kwargs):
            self.seen.append(list(command))
            if "vitest" in command[0] or command[:2] == ["npm", "test"]:
                return subprocess.CompletedProcess(command, 1, VITEST_OUTPUT.replace("src/badge.test.ts", "src/nope.test.ts"), "")
            if "test:bdd" in command:
                return subprocess.CompletedProcess(command, 1, PLAYWRIGHT_OUTPUT, "")
            return _ok(command)

        (self.repo / "src" / "cart.test.tsx").write_text("")
        result = verify_implementation(self.repo, work_order_body=GWT, work_order_id="WO-1", changed_files=self.changed, runner=runner)
        self.assertEqual(result.test_failures["unit"]["files"], ["src/cart.test.tsx"])
        self.assertEqual(len(result.test_failures["bdd"]["files"]), 2)


class EvidenceTests(unittest.TestCase):
    FULL = {"result": "failed", "reasons": ["unit_tests_failed", "bdd_tests_failed"], "checks": [UNIT_FAIL, BDD_FAIL],
            "screenshots": [], "coverage": {}, "frame_captures": [], "skipped": [], "warnings": []}

    def test_full_run_with_the_targeted_rechecks_beside_it(self):
        first = {"result": "failed", "reasons": ["bdd_tests_failed"], "checks": [{**UNIT_OK, "command": "vitest related"}, BDD_FAIL],
                 "screenshots": [], "targeted": {"fix_pass": 1}}
        second = {"result": "passed", "reasons": [], "checks": [{"check": "unit", "kept": True, "skipped": "passed"}, BDD_OK],
                  "screenshots": ["cart.png"], "frame_captures": [{"id": "f1", "status": "captured"}], "targeted": {"fix_pass": 2}}
        merged = with_targeted_recheck(self.FULL, [first, second])
        self.assertEqual(merged["checks"], [UNIT_FAIL, BDD_FAIL])  # the full run stays
        self.assertEqual((merged["result"], merged["reasons"], merged["screenshots"]), ("passed", [], ["cart.png"]))
        self.assertEqual(merged["full_run"]["reasons"], ["unit_tests_failed", "bdd_tests_failed"])
        # unit as fix pass 1's re-check ran it, bdd as fix pass 2's
        self.assertEqual([(c["check"], c.get("exit_code")) for c in merged["recheck"]["checks"]], [("unit", 0), ("bdd", 0)])
        self.assertEqual(merged["recheck"]["targeted"]["fix_pass"], 2)
        summary = verification_summary(merged)
        self.assertIn("Full run (before the fix):", summary)
        self.assertIn("Targeted re-check after fix pass 2", summary)

    def test_pr_body_shows_both_tables(self):
        from ts_harness.implementation.pr_description import _verification

        merged = with_targeted_recheck(self.FULL, [{"result": "passed", "reasons": [], "targeted": {"fix_pass": 1},
                                                    "checks": [UNIT_OK, {"check": "bdd", "command": "npm run test:bdd", "kept": True, "skipped": "x"}]}])
        text = "\n".join(_verification(merged))
        self.assertIn("Full run:", text)
        self.assertIn("Targeted re-check after fix pass 1", text)
        self.assertIn("not re-run (passed before the fix)", text)


class FixLoopTests(unittest.TestCase):
    def _run(self, has_ci):
        backend = OpenCodeBackend(verification_fix_passes=2)
        request = CodingRequest(repo_url="https://github.com/org/web.git", base_branch="main", work_order_id="WO-1",
                                work_order_body=GWT, workspace_dir=Path("/tmp/ws"), provider="anthropic", repo_has_pr_ci=has_ci)
        failing = VerifyResult(ok=False, reasons=["bdd_tests_failed"], summary="verification failed", log_tail="",
                               checks=[UNIT_OK, BDD_FAIL], bdd_command=["npm", "run", "test:bdd"],
                               test_failures={"bdd": {"files": ["a.spec.js"], "last_failed": True}})
        passing = VerifyResult(ok=True, reasons=[], summary="verification passed", log_tail="", checks=[BDD_OK])
        calls: list[dict] = []
        labels: list[str] = []

        def fake_verify(repo_dir, **kwargs):
            calls.append(kwargs)
            return failing if len(calls) == 1 else passing

        with tempfile.TemporaryDirectory() as repo_dir, \
                patch("ts_harness.implementation.backends.opencode.verify_implementation", side_effect=fake_verify), \
                patch("ts_harness.implementation.backends.opencode.list_changed_files", return_value=["src/a.ts"]), \
                patch("ts_harness.implementation.backends.opencode.build_opencode_command", return_value=["opencode"]), \
                patch("ts_harness.implementation.backends.opencode.progress.detail", side_effect=labels.append), \
                patch.object(backend, "_run_opencode", return_value=subprocess.CompletedProcess([], 0, "", "")), \
                patch.object(backend, "_checkpoint", return_value=""), \
                patch.object(backend, "_revert_undeclared", return_value=[]):
            failure, _log, passes, _changed, _security, evidence = backend._verify_with_fixes(
                Path(repo_dir), request, binary="opencode", provider="anthropic", env={}, branch="wo/WO-1",
                log="", log_path=Path(repo_dir) / "log", skills_materialized=False,
            )
        return failure, passes, calls, labels, evidence

    def test_with_ci_the_run_after_a_fix_pass_is_targeted(self):
        failure, passes, calls, labels, evidence = self._run(True)
        self.assertIsNone(failure)
        self.assertEqual(passes, 1)
        self.assertIsNone(calls[0]["targeted"])
        self.assertEqual(calls[1]["targeted"].bdd, "last_failed")
        self.assertIn("re-checking failed tests after fix pass 1", labels)
        self.assertEqual(evidence["result"], "passed")
        self.assertEqual(evidence["checks"], [UNIT_OK, BDD_FAIL])
        self.assertEqual(evidence["recheck"]["checks"], [BDD_OK])

    def test_without_ci_or_unknown_every_pass_is_full(self):
        for has_ci in (False, None):
            failure, _passes, calls, labels, evidence = self._run(has_ci)
            self.assertIsNone(failure)
            self.assertIsNone(calls[1]["targeted"])
            self.assertIn("running checks after fix pass 1", labels)
            self.assertNotIn("recheck", evidence)


class RepoHasPrCiWithoutReviewTests(unittest.TestCase):
    def test_computed_with_the_review_off(self):
        from contextlib import ExitStack

        from ts_harness.implementation import coding_job
        from ts_harness.implementation.coding_job import build_coding_request

        sys_path_test = Path(__file__).resolve().parent
        import sys

        sys.path.insert(0, str(sys_path_test))
        try:
            from test_coding_job_request import configured
        finally:
            sys.path.remove(str(sys_path_test))
        with ExitStack() as stack, patch.dict(os.environ, {"TS_HARNESS_PRE_PUSH_REVIEW_MODEL": "off"}):
            configured(stack)
            checks = stack.enter_context(patch.object(coding_job, "repo_has_pr_ci", return_value=True))
            spec = build_coding_request({"work_order_id": "WO-1"}, delivery_workflow_id=None)
        self.assertFalse(spec.get("review_model"))
        self.assertIs(spec["repo_has_pr_ci"], True)
        checks.assert_called_once_with("https://github.com/example/app.git", "dev")


class WorkerRecordTests(unittest.TestCase):
    def test_result_records_cpus_memory_and_test_workers(self):
        from ts_harness.implementation import coding_job

        with patch("ts_harness.implementation.cgroup.usable_cpus", return_value=4.0), \
                patch("ts_harness.implementation.cgroup.memory_limit_mb", return_value=8192):
            self.assertEqual(coding_job.worker_resources({"test_workers": 3}), {"cpus": 4.0, "memory_mb": 8192, "test_workers": 3})
            with patch.dict(os.environ, {"TS_HARNESS_TEST_WORKERS": ""}):
                self.assertEqual(coding_job.worker_resources({})["test_workers"], 3)
        output = coding_job.coding_stage_output({"ok": True, "worker": {"cpus": 2.0}})
        self.assertEqual(output["worker"], {"cpus": 2.0})


if __name__ == "__main__":
    unittest.main()
