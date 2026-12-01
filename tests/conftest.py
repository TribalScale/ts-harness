import os

import pytest


@pytest.fixture(autouse=True)
def _allow_local_internal_tokens(monkeypatch):
    """Local tests talk to the memory API and sandbox worker without provisioned tokens."""
    if not os.environ.get("MEMORY_API_TOKEN", "").strip():
        monkeypatch.setenv("MEMORY_API_ALLOW_UNAUTHENTICATED", "true")
    if not os.environ.get("SANDBOX_WORKER_TOKEN", "").strip():
        monkeypatch.setenv("SANDBOX_WORKER_ALLOW_UNAUTHENTICATED", "true")


@pytest.fixture(autouse=True)
def _last_known_good_config_outside_repo(monkeypatch, tmp_path):
    """The gateway writes a .lkg copy beside its config; keep it out of config/."""
    monkeypatch.setenv("TS_HARNESS_CONFIG_LKG", str(tmp_path / "runtime-config.lkg"))


@pytest.fixture(autouse=True)
def _reset_admin_rate_limiter():
    """Admin routes share one in-process limiter; one test's requests must not throttle the next."""
    try:
        from ts_harness.gateway import rate_limit
    except ImportError:
        yield
        return
    rate_limit._admin_limiter._hits.clear()
    yield


@pytest.fixture(autouse=True)
def _no_background_scheduler(monkeypatch):
    """Runtimes built by tests must not poll GitHub or sweep jobs on a background thread."""
    monkeypatch.setenv("TS_HARNESS_SCHEDULER_DISABLED", "true")


@pytest.fixture(autouse=True)
def _test_commands_as_written(monkeypatch):
    """Verification adds --workers/--maxWorkers from this machine's CPUs; tests that assert exact
    commands expect none. Tests of that behaviour set TS_HARNESS_TEST_WORKERS themselves."""
    monkeypatch.setenv("TS_HARNESS_TEST_WORKERS", "off")
    monkeypatch.delenv("CODING_WORKER_SIZE", raising=False)


@pytest.fixture(autouse=True)
def _no_test_baseline(monkeypatch):
    """Coding-backend tests script the exact commands a run makes; the base-branch test baseline and
    the test-health store would add commands and runtime_kv calls. Their own tests turn them on."""
    monkeypatch.setenv("TS_HARNESS_TEST_BASELINE", "off")
    monkeypatch.setenv("TS_HARNESS_TEST_HEALTH", "off")
