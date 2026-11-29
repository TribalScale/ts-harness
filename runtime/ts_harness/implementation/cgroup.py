"""The coding worker's memory cgroup: how often the kernel killed something for memory, and the limit."""

from __future__ import annotations

from pathlib import Path

ROOT = Path("/sys/fs/cgroup")


def oom_kills(root: Path = ROOT) -> tuple[int, str]:
    """(OOM kills in this container's cgroup so far, its memory limit) on cgroup v2; (0, "") elsewhere."""
    try:
        events = (root / "memory.events").read_text()
        kills = int(next((line.split()[1] for line in events.splitlines() if line.startswith("oom_kill ")), "0"))
    except (OSError, ValueError):
        return 0, ""
    try:
        raw = (root / "memory.max").read_text().strip()
        limit = f"{int(raw) // (1024 * 1024)} MB" if raw.isdigit() else raw
    except OSError:
        limit = ""
    return kills, limit


def _read(path: Path) -> str:
    try:
        return path.read_text().strip()
    except OSError:
        return ""


def cgroup_cpu_quota(root: Path = ROOT) -> float | None:
    """CPUs this container may use by its cgroup quota (v2 ``cpu.max``, v1 CFS quota/period); None when unlimited."""
    v2 = _read(root / "cpu.max").split()
    if len(v2) >= 2:
        try:
            return int(v2[0]) / int(v2[1]) if v2[0] != "max" and int(v2[1]) > 0 else None
        except ValueError:
            return None
    for directory in (root / "cpu", root / "cpu,cpuacct", root / "cpuacct,cpu", root):
        quota, period = _read(directory / "cpu.cfs_quota_us"), _read(directory / "cpu.cfs_period_us")
        if quota and period:
            try:
                q, p = int(quota), int(period)
            except ValueError:
                return None
            return q / p if q > 0 and p > 0 else None
    return None


def visible_cpus() -> int:
    import os

    try:
        return len(os.sched_getaffinity(0)) or 1
    except (AttributeError, OSError):
        return os.cpu_count() or 1


def usable_cpus(root: Path = ROOT, *, visible: int | None = None) -> float:
    """CPUs the coding worker really has: its cgroup quota when set (docker ``--cpus``), never more than
    the CPUs it can be scheduled on. Node's ``availableParallelism()`` sees the host's CPUs instead,
    so Playwright and Vitest start a worker per host CPU inside a 2-CPU container."""
    seen = visible if visible is not None else visible_cpus()
    quota = cgroup_cpu_quota(root)
    return round(min(quota, seen), 2) if quota else float(seen)


def memory_limit_mb(root: Path = ROOT) -> int | None:
    """The container's memory limit in MiB (cgroup v2 or v1), else the host's memory; None when unreadable."""
    for path in (root / "memory.max", root / "memory" / "memory.limit_in_bytes"):
        raw = _read(path)
        if raw.isdigit() and int(raw) < 2**60:
            return int(raw) // 2**20
    try:
        for line in Path("/proc/meminfo").read_text().splitlines():
            if line.startswith("MemTotal:"):
                return int(line.split()[1]) // 1024
    except (OSError, ValueError, IndexError):
        return None
    return None
