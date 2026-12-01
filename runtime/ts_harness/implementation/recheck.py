"""The targeted re-check after a verification fix pass, for repositories whose CI runs the full suite.

The first verification runs everything. When it fails and OpenCode fixes it, the host used to
run everything again (a React repo: about 12 minutes a pass, up to three passes). When the
repository runs CI on its pull requests, the re-check now runs only:

- the checks that failed, and within them only the tests that failed: Playwright
  ``--last-failed`` (1.44+, when its last-run file lists the failures), else the failed spec or
  feature files read from the output, else the whole BDD suite; Vitest/Jest the failed test files
  plus the tests related to the files the fix changed, else the whole unit suite;
- every check whose inputs the fix plausibly touched: the unit tests related to changed source
  files even when unit passed; the whole BDD suite when the fix changed a step definition or
  support file (a changed feature file is added to the targeted run);
- the cheap static checks (type check, lint, format, build), generated files and the security scan;
- the integration suite when it failed or never ran;
- the evidence steps of a passing run (screenshots, frame captures, coverage), as after a full pass.

Anything it cannot narrow safely runs in full, so a repository without CI, or one whose output
it cannot read, gets today's behaviour.
"""

from __future__ import annotations

import hashlib
import json
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

# Reasons a re-check can narrow. Anything else (no runner, a shadowed runner, a missing
# toolchain, out of memory) means the next run is a full one.
TARGETABLE_REASONS = frozenset(
    {
        "unit_tests_failed",
        "bdd_tests_failed",
        "typecheck_failed",
        "lint_failed",
        "format_failed",
        "build_failed",
        "integration_tests_failed",
        "generated_files_failed",
        "secrets_detected",
        "vulnerable_dependency",
        "no_substantive_changes",
        "missing_code_or_test_changes",
        "missing_bdd_feature_for_work_order",
    }
)
_TARGETABLE_PREFIXES = ("work_order_files_untouched:",)

_ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
_UNIT_FAIL = re.compile(
    r"^\s*(?:FAIL|❯|×|✗)\s+(?:\|[^|]+\|\s+)?(?P<file>[^\s>]+\.(?:test|spec)\.[cm]?[jt]sx?)\b", re.MULTILINE
)
_PLAYWRIGHT_FAIL = re.compile(r"^\s*\d+\)\s+(?:\[[^\]]*\]\s+›\s+)?(?P<file>[^\s›:]+):\d+:\d+\s+›", re.MULTILINE)
# A unit run that failed for something besides test files (coverage thresholds, unhandled errors):
# the failed files alone would not reproduce it.
_UNIT_WHOLE_RUN = re.compile(r"coverage threshold|threshold for (?:lines|statements|functions|branches)|ERROR: Coverage|Unhandled (?:error|rejection)s?", re.IGNORECASE)
_CODE = (".ts", ".tsx", ".js", ".jsx", ".mts", ".cts", ".mjs", ".cjs")
LAST_FAILED_MIN = (1, 44)


def _clean(output: str) -> str:
    return _ANSI.sub("", output or "")


def failed_unit_files(output: str, repo_dir: Path) -> list[str]:
    """Test files a Vitest or Jest run reported failing, as paths in the repository (empty: unknown)."""
    text = _clean(output)
    if _UNIT_WHOLE_RUN.search(text):
        return []
    files: list[str] = []
    for match in _UNIT_FAIL.finditer(text):
        path = match.group("file").removeprefix("./")
        if path not in files and ".." not in Path(path).parts and (Path(repo_dir) / path).is_file():
            files.append(path)
    return files


def failed_playwright_files(output: str) -> list[str]:
    """Spec files (playwright-bdd: the generated ``.feature.spec.js``) a Playwright run reported failing."""
    files: list[str] = []
    for match in _PLAYWRIGHT_FAIL.finditer(_clean(output)):
        path = match.group("file")
        if path not in files and ".." not in Path(path).parts and not path.startswith("/"):
            files.append(path)
    return files


def last_run_file(repo_dir: Path, *, since: float = 0.0) -> Path | None:
    """Playwright's ``.last-run.json`` from the run that started at ``since``, when it lists failures."""
    repo_dir = Path(repo_dir)
    candidates = [repo_dir / "test-results" / ".last-run.json"]
    for pattern in ("*/.last-run.json", "*/*/.last-run.json"):
        candidates += [p for p in repo_dir.glob(pattern) if "node_modules" not in p.parts]
    found: list[tuple[float, Path]] = []
    for path in candidates:
        try:
            mtime = path.stat().st_mtime
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if mtime + 1 >= since and isinstance(data, dict) and data.get("failedTests"):
            found.append((mtime, path))
    return max(found)[1] if found else None


def file_digests(repo_dir: Path, paths: list[str]) -> dict[str, str]:
    """Content hash per path ("" for a missing file), to see which files a fix pass changed."""
    out: dict[str, str] = {}
    for path in paths:
        try:
            out[path] = hashlib.sha1((Path(repo_dir) / path).read_bytes()).hexdigest()
        except OSError:
            out[path] = ""
    return out


def changed_by_fix(repo_dir: Path, before: dict[str, str], after_paths: list[str]) -> list[str]:
    after = file_digests(repo_dir, sorted(set(after_paths) | set(before)))
    return sorted(path for path, digest in after.items() if before.get(path, "") != digest)


def touches_steps(paths: list[str]) -> bool:
    """A step definition, a BDD support file under ``features/`` or the Playwright config changed:
    any scenario may depend on it. (``src/features/`` is application code, not BDD.)"""
    for path in paths:
        lowered = path.lower()
        if lowered.endswith(".feature"):
            continue
        name = lowered.rsplit("/", 1)[-1]
        if (
            "/steps/" in f"/{lowered}"
            or "step_definitions" in lowered
            or lowered.startswith("features/")
            or name.startswith("playwright.config")
        ):
            return True
    return False


@dataclass
class RecheckPlan:
    """What the targeted re-check after fix pass ``fix_pass`` runs. ``full`` means as in a full run."""

    fix_pass: int
    fix_changed: list[str] = field(default_factory=list)
    # unit: "full" | "targeted" (failed files + related to fix_changed) | "skip" (passed, nothing related changed)
    unit: str = "full"
    unit_files: list[str] = field(default_factory=list)
    # bdd: "full" | "last_failed" | "files" | "skip" (passed and no BDD input changed)
    bdd: str = "full"
    bdd_files: list[str] = field(default_factory=list)
    bdd_full_command: list[str] | None = None
    # integration: re-run (failed or never ran) or keep the earlier pass
    integration: bool = True
    screenshots: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


def _record(checks: list[dict[str, Any]], label: str) -> dict[str, Any] | None:
    """The last ``label`` check; one a targeted re-check kept (passed before its fix), or one that failed
    only on tests the base branch already fails (``known_failure``), counts as passed."""
    found = [c for c in checks if c.get("check") == label]
    if not found:
        return None
    passed = found[-1].get("kept") or found[-1].get("result") == "known_failure"
    return {**found[-1], "exit_code": 0} if passed else found[-1]


def plan_recheck(repo_dir: Path, previous: Any, fix_changed: list[str], *, fix_pass: int) -> RecheckPlan | None:
    """The re-check after a fix of ``previous`` (a failed VerifyResult), or None for a full run."""
    reasons = list(getattr(previous, "reasons", []) or [])
    if not reasons or any(r not in TARGETABLE_REASONS and not r.startswith(_TARGETABLE_PREFIXES) for r in reasons):
        return None
    checks = list(getattr(previous, "checks", []) or [])
    failures = dict(getattr(previous, "test_failures", {}) or {})
    plan = RecheckPlan(fix_pass=fix_pass, fix_changed=list(fix_changed), screenshots=list(getattr(previous, "screenshots", []) or []))
    from ts_harness.implementation.verification import _CODE_SUFFIXES

    sources = [p for p in fix_changed if p.endswith((*_CODE, *_CODE_SUFFIXES))]

    unit = _record(checks, "unit")
    if unit is None or "exit_code" not in unit:
        plan.unit = "full"
    elif unit["exit_code"] != 0:
        files = list((failures.get("unit") or {}).get("files") or [])
        plan.unit, plan.unit_files = ("targeted", files) if files else ("full", [])
        if not files:
            plan.notes.append("unit: failed tests not identified, the whole suite runs again")
    else:
        plan.unit = "targeted" if sources else "skip"

    bdd = _record(checks, "bdd")
    plan.bdd_full_command = list(getattr(previous, "bdd_command", None) or []) or None
    changed_features = [p for p in fix_changed if p.endswith(".feature")]
    if bdd is None or "exit_code" not in bdd:
        plan.bdd = "full"
    elif touches_steps(fix_changed):
        plan.bdd = "full"
        plan.notes.append("bdd: the fix changed step definitions or support files, the whole suite runs again")
    elif bdd["exit_code"] != 0:
        info = failures.get("bdd") or {}
        files = list(info.get("files") or [])
        if not changed_features and info.get("last_failed"):
            plan.bdd = "last_failed"
        elif files:
            plan.bdd, plan.bdd_files = "files", sorted({*files, *changed_features})
        else:
            plan.bdd = "full"
            plan.notes.append("bdd: failed scenarios not identified, the whole suite runs again")
    elif changed_features:
        plan.bdd, plan.bdd_files = "files", changed_features
    else:
        plan.bdd = "skip"

    integration = _record(checks, "integration") or _record(checks, "integration (advisory)")
    plan.integration = not (integration and (integration.get("exit_code") == 0 or integration.get("skipped")))
    return plan


def bdd_failure_info(repo_dir: Path, output: str, *, started: float) -> dict[str, Any]:
    """What the next targeted re-check needs from a failed BDD run."""
    from ts_harness.implementation.test_parallelism import installed_version

    info: dict[str, Any] = {"files": failed_playwright_files(output), "started": started}
    version = installed_version(repo_dir, "@playwright/test") or installed_version(repo_dir, "playwright")
    info["last_failed"] = bool(version and version >= LAST_FAILED_MIN and last_run_file(repo_dir, since=started))
    return info


def now() -> float:
    return time.time()
