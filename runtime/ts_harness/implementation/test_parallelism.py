"""How many test workers the host verification runs, and how a test command is told.

Playwright defaults to half the CPUs Node sees and Vitest to all but one, and Node sees the
host's CPUs, not the container's quota: on a 2-CPU worker of a large host both oversubscribe,
and on a 2-CPU host Playwright runs a single browser. The worker count here comes from the
container's real CPU allowance (``cgroup.usable_cpus``), one CPU left for the app server the
browser tests talk to. ``TS_HARNESS_TEST_WORKERS`` overrides it: a number, or ``off`` to pass
nothing and leave the repository's own settings alone.

A flag reaches the test runner only when the command runs it directly (``node_modules/.bin``)
or the package.json script it runs ends with that runner (``bddgen && playwright test``): the
extra arguments of ``npm run <script> -- ...`` go to the end of the script. Any other shape is
left as it is.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Mapping

_OFF = {"off", "none", "false", "no", "0"}
_SEGMENTS = re.compile(r"&&|\|\||;|\|")
_PLAYWRIGHT_TAIL = re.compile(r"^(?:npx\s+(?:--no-install\s+)?|pnpm\s+(?:exec\s+)?|yarn\s+)?playwright\s+test\b[^<>`$()]*$")
_UNIT_TAIL = {
    "vitest": re.compile(r"^(?:npx\s+|pnpm\s+(?:exec\s+)?|yarn\s+)?vitest(?:\s+(?:run|--run))?\b[^<>`$()]*$"),
    "jest": re.compile(r"^(?:npx\s+|pnpm\s+(?:exec\s+)?|yarn\s+)?jest\b[^<>`$()]*$"),
    # Feature files appended select scenarios (the base-branch check, implementation/baseline.py).
    "cucumber-js": re.compile(r"^(?:npx\s+|pnpm\s+(?:exec\s+)?|yarn\s+)?cucumber-js\b[^<>`$()]*$"),
}
_MANAGERS = {"npm", "pnpm", "yarn"}


def test_workers(environ: Mapping[str, str] | None = None, *, cpus: float | None = None) -> int | None:
    """Workers each test run gets; None when ``TS_HARNESS_TEST_WORKERS=off``."""
    env = environ if environ is not None else os.environ
    raw = str(env.get("TS_HARNESS_TEST_WORKERS") or "").strip().lower()
    if raw in _OFF:
        return None
    if raw.isdigit():
        return max(1, int(raw))
    if cpus is None:
        from ts_harness.implementation.cgroup import usable_cpus

        cpus = usable_cpus()
    return max(1, int(cpus) - 1)


def _read_json(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def installed_version(repo_dir: Path, package: str) -> tuple[int, ...] | None:
    """The installed version of ``package`` (root, else a workspace package's node_modules)."""
    from ts_harness.implementation.workspaces import workspace_packages

    for directory in (Path(repo_dir), *workspace_packages(repo_dir)):
        version = str(_read_json(directory / "node_modules" / package / "package.json").get("version") or "")
        numbers = re.findall(r"\d+", version.split("-", 1)[0])
        if numbers:
            return tuple(int(n) for n in numbers[:3])
    return None


def script_tail(script: str) -> str:
    """The last command of a package.json script (what ``npm run <script> -- args`` appends to)."""
    parts = [part.strip() for part in _SEGMENTS.split(script or "")]
    return parts[-1] if parts else ""


def _script_of(repo_dir: Path, command: list[str]) -> str | None:
    """The package.json script a ``<manager> run <script>`` / ``<manager> test`` command runs."""
    from ts_harness.implementation.test_env import package_scripts

    if not command or Path(command[0]).name not in _MANAGERS:
        return None
    # Arguments already passed through (``npm run test:bdd -- --last-failed``) may follow.
    if len(command) >= 2 and command[1] == "test":
        name = "test"
    elif len(command) >= 3 and command[1] == "run":
        name = command[2]
    else:
        return None
    script = package_scripts(repo_dir).get(name)
    return script if isinstance(script, str) else None


def _with_args(command: list[str], args: list[str]) -> list[str]:
    """``command`` with ``args`` passed through to its package script (npm needs ``--``)."""
    if Path(command[0]).name == "npm" and "--" not in command:
        return [*command, "--", *args]
    return [*command, *args]


def runs_tool(repo_dir: Path, command: list[str] | None, tool: str) -> bool:
    """The command ends in ``tool`` (playwright, vitest or jest), so arguments appended reach it."""
    if not command:
        return False
    if Path(command[0]).name == tool:
        return tool != "playwright" or "test" in command
    script = _script_of(repo_dir, command)
    if script is None:
        return False
    tail = script_tail(script)
    pattern = _PLAYWRIGHT_TAIL if tool == "playwright" else _UNIT_TAIL.get(tool)
    return bool(pattern and pattern.match(tail))


def append_tool_args(repo_dir: Path, command: list[str] | None, tool: str, args: list[str]) -> list[str] | None:
    """``command`` with ``args`` for ``tool``, or None when they would not reach it."""
    if not command or not runs_tool(repo_dir, command, tool):
        return None
    return _with_args(command, args)


def _has_flag(command: list[str], script: str | None, names: tuple[str, ...]) -> bool:
    text = " ".join([*command, script or ""])
    return any(re.search(rf"(?:^|\s){re.escape(name)}(?:=|\s|$)", text) for name in names)


def with_test_workers(repo_dir: Path, command: list[str] | None, kind: str, workers: int | None) -> list[str] | None:
    """``command`` told to use ``workers`` workers when the runner can be told; else unchanged.

    ``kind`` is ``bdd`` (Playwright ``--workers``) or ``unit`` (Vitest 1.1+ / Jest ``--maxWorkers``).
    A command or script that already sets the count keeps its own.
    """
    if not command or not workers:
        return command
    script = _script_of(repo_dir, command)
    if kind == "bdd":
        if _has_flag(command, script, ("--workers", "-j")):
            return command
        return append_tool_args(repo_dir, command, "playwright", [f"--workers={workers}"]) or command
    if _has_flag(command, script, ("--maxWorkers", "--max-workers", "--threads", "--maxThreads", "--poolOptions.threads.maxThreads", "-w")):
        return command
    if runs_tool(repo_dir, command, "vitest"):
        version = installed_version(repo_dir, "vitest")
        if version is None or version < (1, 1):
            return command  # older Vitest names it differently; unknown: leave it
        return _with_args(command, [f"--maxWorkers={workers}"])
    if runs_tool(repo_dir, command, "jest"):
        return _with_args(command, [f"--maxWorkers={workers}"])
    return command
