"""Compute cost of a coding worker: run time x (vCPU x price per vCPU-hour + GB x price per GB-hour).

An estimate at list prices, recorded when a coding job ends (``coding_jobs.compute_cost_usd``
and ``coding_jobs.compute``, migration 059). Prices come from ``budget_settings``, which the
runtime fills from its ``compute_pricing`` block (and ``TS_HARNESS_PRICE_*`` overrides).

* Size: what the worker reported (``result.worker``: CPUs and memory from its cgroup), else the
  job's own size (the project's worker size, or an out-of-memory retry's memory), else the
  install default (``CODING_WORKER_CPUS`` / ``CODING_WORKER_MEMORY`` / ``CODING_WORKER_SIZE``
  when set here, else the launcher's built-in default).
* Time: ``started_at`` to ``finished_at``; queued time costs nothing. Fargate bills at least
  one minute, so cloud workers are billed at least 60 seconds.
* Price: ECS (and any non-local launcher) uses the cloud prices; a local Docker worker uses the
  local prices, 0 by default because the host is a fixed cost.

Stdlib only: the memory API image carries no runtime package.
"""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any, Mapping

# AWS Fargate, Linux/x86, on-demand, us-east-1 list prices (USD). Estimates, not a bill.
FARGATE_VCPU_HOUR = 0.04048
FARGATE_GB_HOUR = 0.004445
CLOUD_MIN_SECONDS = 60
# Launcher defaults when nothing else says the size: the ECS task definition's Terraform default
# (coding_worker_cpu 2048 / coding_worker_memory 4096) and LocalDockerConfig's 2 CPUs / 2 GB.
LAUNCHER_DEFAULT_SIZE: dict[str, tuple[float, int]] = {"ecs": (2.0, 4096), "local": (2.0, 2048)}
# Same presets as ts_harness.coding.worker_size (CPU units, MiB).
WORKER_SIZES: dict[str, tuple[int, int]] = {"standard": (2048, 4096), "large": (4096, 8192), "xlarge": (8192, 16384)}
ESTIMATE_NOTE = (
    "Estimate at list prices: worker run time x size x price per vCPU-hour and GB-hour. "
    "Queued time is free; image pull and start-up are not counted."
)


def _number(value: Any, default: float) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    return number if number >= 0 else default


def pricing_from_settings(row: Mapping[str, Any] | None) -> dict[str, Any]:
    """Prices from a ``budget_settings`` row; missing columns use the defaults."""
    row = row or {}
    include = row.get("compute_in_budgets")
    return {
        "vcpu_hour": _number(row.get("compute_price_vcpu_hour"), FARGATE_VCPU_HOUR),
        "gb_hour": _number(row.get("compute_price_gb_hour"), FARGATE_GB_HOUR),
        "local_vcpu_hour": _number(row.get("compute_local_price_vcpu_hour"), 0.0),
        "local_gb_hour": _number(row.get("compute_local_price_gb_hour"), 0.0),
        "include_in_budgets": True if include is None else bool(include),
    }


def _memory_mb(value: str) -> int | None:
    match = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*([kmgt]?)i?b?\s*", str(value or "").lower())
    if not match:
        return None
    amount, unit = float(match.group(1)), match.group(2)
    factor = {"": 1 / 2**20, "k": 1 / 1024, "m": 1, "g": 1024, "t": 1024 * 1024}[unit]
    return int(amount * factor) or None


def install_default_size(launcher: str, environ: Mapping[str, str] | None = None) -> tuple[float, int]:
    """(vCPUs, memory MiB) of a job that carries no size of its own."""
    env = environ or {}
    cpus, memory = LAUNCHER_DEFAULT_SIZE.get(launcher, LAUNCHER_DEFAULT_SIZE["ecs"])
    preset = WORKER_SIZES.get(str(env.get("CODING_WORKER_SIZE") or "").strip().lower().replace("_", "-").replace("x-large", "xlarge"))
    if preset:
        cpus, memory = preset[0] / 1024, preset[1]
    if str(env.get("CODING_WORKER_CPUS") or "").strip():
        cpus = _number(env.get("CODING_WORKER_CPUS"), cpus) or cpus
    explicit = _memory_mb(str(env.get("CODING_WORKER_MEMORY") or ""))
    if explicit:
        memory = explicit
    return float(cpus), int(memory)


def worker_size(job: Mapping[str, Any], environ: Mapping[str, str] | None = None) -> dict[str, Any]:
    """The size the job ran with, and where each number came from."""
    launcher = str(job.get("launcher") or "")
    result = job.get("result") if isinstance(job.get("result"), Mapping) else {}
    reported = result.get("worker") if isinstance(result.get("worker"), Mapping) else {}
    default_cpus, default_memory = install_default_size(launcher, environ)
    cpus, cpus_source = None, ""
    if _number(reported.get("cpus"), 0) > 0:
        cpus, cpus_source = float(reported["cpus"]), "worker"
    elif _number(job.get("worker_cpu"), 0) > 0:
        cpus, cpus_source = float(job["worker_cpu"]) / 1024, "job"
    else:
        cpus, cpus_source = default_cpus, "install default"
    if _number(reported.get("memory_mb"), 0) > 0:
        memory, memory_source = int(reported["memory_mb"]), "worker"
    elif _number(job.get("worker_memory_mb"), 0) > 0:
        memory, memory_source = int(job["worker_memory_mb"]), "job"
    else:
        memory, memory_source = default_memory, "install default"
    source = cpus_source if cpus_source == memory_source else f"cpu: {cpus_source}, memory: {memory_source}"
    return {"cpus": round(cpus, 3), "memory_mb": memory, "size_source": source}


def _time(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value
    text = str(value or "").strip()
    if not text:
        return None
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None


def run_seconds(job: Mapping[str, Any]) -> int:
    """Seconds the worker ran: started to finished. A job that never started ran 0 seconds."""
    started, finished = _time(job.get("started_at")), _time(job.get("finished_at"))
    if not started or not finished:
        return 0
    return max(0, int((finished - started).total_seconds()))


def compute_cost(
    job: Mapping[str, Any], pricing: Mapping[str, Any] | None = None, environ: Mapping[str, str] | None = None
) -> dict[str, Any]:
    """The compute cost of one finished job and the numbers behind it."""
    prices = dict(pricing_from_settings(None), **(pricing or {}))
    launcher = str(job.get("launcher") or "")
    local = launcher == "local"
    vcpu_hour = float(prices["local_vcpu_hour"] if local else prices["vcpu_hour"])
    gb_hour = float(prices["local_gb_hour"] if local else prices["gb_hour"])
    size = worker_size(job, environ)
    seconds = run_seconds(job)
    billed = max(seconds, CLOUD_MIN_SECONDS) if seconds and not local else seconds
    gb = size["memory_mb"] / 1024
    cost = billed / 3600 * (size["cpus"] * vcpu_hour + gb * gb_hour)
    return {
        "cost_usd": round(cost, 4),
        "seconds": seconds,
        "billed_seconds": billed,
        "queued_seconds": 0,
        **size,
        "memory_gb": round(gb, 3),
        "launcher": launcher or "unknown",
        "pricing": "local" if local else "cloud",
        "price_vcpu_hour": vcpu_hour,
        "price_gb_hour": gb_hour,
        "note": ESTIMATE_NOTE,
    }
