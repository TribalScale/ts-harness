"""Named coding worker sizes and the install-wide default (``CODING_WORKER_SIZE``).

A project picks a size in the console (stored as ``worker_cpu`` / ``worker_memory_mb``); an
install picks its default with ``CODING_WORKER_SIZE=standard|large|xlarge`` instead of numbers.
Explicit ``CODING_WORKER_CPUS`` / ``CODING_WORKER_MEMORY`` still win over the preset, and a job
that carries its own sizing (a project's, or an out-of-memory retry's) wins over both.
"""

from __future__ import annotations

import json
from typing import Mapping

# name: (Fargate CPU units, memory MiB). The console offers the same three (ProjectSettingsPage).
WORKER_SIZES: dict[str, tuple[int, int]] = {
    "standard": (2048, 4096),
    "large": (4096, 8192),
    "xlarge": (8192, 16384),
}
_ALIASES = {"x-large": "xlarge", "xl": "xlarge", "extra-large": "xlarge", "std": "standard", "default": "standard"}
# Fargate's allowed memory range (MiB) per CPU size (as scripts/memory_routes/projects.py validates).
FARGATE_MEMORY: dict[int, tuple[int, int]] = {
    1024: (2048, 8192),
    2048: (4096, 16384),
    4096: (8192, 30720),
    8192: (16384, 61440),
    16384: (32768, 122880),
}


def preset_name(value: str | None) -> str | None:
    """The canonical preset name for ``value`` (case and common spellings ignored), else None."""
    text = str(value or "").strip().lower().replace("_", "-")
    if not text:
        return None
    text = _ALIASES.get(text, text)
    return text if text in WORKER_SIZES else None


def install_preset(environ: Mapping[str, str]) -> tuple[int, int] | None:
    """``(cpu units, memory MiB)`` of ``CODING_WORKER_SIZE``; None when unset or unknown (logged)."""
    raw = str(environ.get("CODING_WORKER_SIZE") or "").strip()
    if not raw:
        return None
    name = preset_name(raw)
    if name is None:
        print(json.dumps({"event": "coding_worker_size_unknown", "value": raw, "allowed": sorted(WORKER_SIZES)}), flush=True)
        return None
    return WORKER_SIZES[name]


def fargate_valid(cpu: int, memory_mb: int) -> bool:
    low, high = FARGATE_MEMORY.get(int(cpu), (0, -1))
    return low <= int(memory_mb) <= high


def default_memory_mb(environ: Mapping[str, str], *, fallback_mb: int = 2048) -> int:
    """Memory of a job that carries no sizing: ``CODING_WORKER_MEMORY``, then the preset, then ``fallback_mb``."""
    from ts_harness.coding.launcher import parse_memory

    explicit = str(environ.get("CODING_WORKER_MEMORY") or "").strip()
    if explicit:
        return parse_memory(explicit) // 2**20
    preset = install_preset(environ)
    return preset[1] if preset else fallback_mb
