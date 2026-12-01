"""A checkout of the base commit beside the ticket's repository, to re-run failing tests on the base.

``git worktree add --detach <workspace>/.ts-harness/base-<sha> <sha>``: inside the job's workspace,
outside the repository directory, sharing its object store (no second clone). Dependencies are
reused when the base declares the same ones as the ticket's tree:

- Node: per package directory with a ``node_modules`` (the root and each workspace package), when
  ``package.json`` and the lockfile are byte-identical on the base and in the ticket's tree, the
  base gets a symlink to the ticket's ``node_modules`` (no install). When they differ, the base
  runs the repo's own frozen install (``node_install_command``) once, within the time cap; if
  that fails or times out the check is skipped with a note.
- Python, Go, Rust, JVM: the job's virtualenv and shared caches are on the path already
  (``TestEnvironment``), so nothing is installed.

The checkout lives for the run (later fix passes reuse it) and is removed at the end
(:func:`remove`).
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path
from typing import Any

from ts_harness.implementation.test_env import NODE_LOCKFILES, node_install_command


def base_dir_for(workspace_dir: Path, base_sha: str) -> Path:
    return Path(workspace_dir) / ".ts-harness" / f"base-{base_sha[:12]}"


def _run(runner, command: list[str], *, cwd: Path, env: dict[str, str] | None = None, timeout: int | None = None):
    kwargs: dict[str, Any] = {"cwd": str(cwd), "capture_output": True, "text": True, "errors": "replace", "check": False}
    if env is not None:
        kwargs["env"] = env
    if timeout:
        kwargs["timeout"] = timeout
    try:
        return runner(command, **kwargs)
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(command, 124, stdout="", stderr=f"timed out after {timeout}s")


def _same_file(a: Path, b: Path) -> bool:
    try:
        return a.read_bytes() == b.read_bytes()
    except FileNotFoundError:
        return not a.exists() and not b.exists()
    except OSError:
        return False


def node_package_dirs(repo_dir: Path) -> list[str]:
    """Package directories (relative, "" for the root) that have an installed ``node_modules``."""
    from ts_harness.implementation.workspaces import workspace_packages

    repo_dir = Path(repo_dir)
    dirs = [""] if (repo_dir / "node_modules").is_dir() else []
    for package in workspace_packages(repo_dir):
        if (package / "node_modules").is_dir():
            dirs.append(str(package.relative_to(repo_dir)))
    return dirs


def manifests_match(repo_dir: Path, base_dir: Path, rel: str) -> bool:
    names = ["package.json", *NODE_LOCKFILES.values()]
    return all(_same_file(Path(repo_dir) / rel / name, Path(base_dir) / rel / name) for name in names)


def prepare(
    repo_dir: Path,
    base_dir: Path,
    base_sha: str,
    *,
    runner=subprocess.run,
    env: dict[str, str] | None = None,
    timeout: int = 600,
) -> tuple[bool, str]:
    """Check out ``base_sha`` at ``base_dir`` with its dependencies; (ready, note)."""
    repo_dir, base_dir = Path(repo_dir), Path(base_dir)
    if (base_dir / ".git").exists():
        result = _run(runner, ["git", "checkout", "--detach", "--force", base_sha], cwd=base_dir)
    else:
        base_dir.parent.mkdir(parents=True, exist_ok=True)
        command = ["git", "worktree", "add", "--detach", "--force", str(base_dir), base_sha]
        result = _run(runner, command, cwd=repo_dir)
        if result.returncode != 0:
            _run(runner, ["git", "worktree", "prune"], cwd=repo_dir)
            result = _run(runner, command, cwd=repo_dir)
    if result.returncode != 0:
        return False, f"base checkout failed: {(result.stderr or result.stdout or '').strip()[-300:]}"
    linked: list[str] = []
    to_install = False
    for rel in node_package_dirs(repo_dir):
        target = base_dir / rel / "node_modules"
        if not manifests_match(repo_dir, base_dir, rel):
            to_install = True
            continue
        if not target.exists() and not target.is_symlink():
            target.parent.mkdir(parents=True, exist_ok=True)
            os.symlink(repo_dir / rel / "node_modules", target, target_is_directory=True)
        linked.append(rel or ".")
    notes = [f"node_modules reused for {', '.join(linked)}"] if linked else []
    if to_install:
        _manifests, command = node_install_command(base_dir)
        installed = _run(runner, command, cwd=base_dir, env=env, timeout=timeout)
        if installed.returncode != 0:
            return False, f"the base declares other dependencies and `{' '.join(command)}` failed or timed out"
        notes.append(f"dependencies installed on the base (`{' '.join(command)}`): they differ from the ticket's")
    return True, "; ".join(notes) or "no dependencies to reuse"


def remove(repo_dir: Path, base_dir: Path, *, runner=subprocess.run) -> None:
    """Remove the base checkout (best effort)."""
    _run(runner, ["git", "worktree", "remove", "--force", str(base_dir)], cwd=Path(repo_dir))
