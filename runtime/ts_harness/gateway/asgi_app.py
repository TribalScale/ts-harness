"""Starlette ASGI application for the TS Harness gateway."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import os
import time
from collections.abc import Callable
from typing import Any

from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse, PlainTextResponse, Response
from starlette.routing import Mount, Route

from ts_harness.config.deployment_profile import current_profile
from ts_harness.gateway.program_access import ProgramAccessDenied
from ts_harness.gateway.auth import AuthContext, AuthError, authenticate_request, check_allowed_origin
from ts_harness.gateway.channels.router import get_channel_router
from ts_harness.gateway.contracts import DispatchResult
from ts_harness.gateway.google_oauth import oauth_google_callback, oauth_google_start
from ts_harness.gateway.request_timeout import resolve_request_timeout
from ts_harness.gateway.server import get_runtime
from ts_harness.memory.client import get_memory_client
from ts_harness.observability.logging import log_event
from ts_harness.tools.approvals import (
    ApprovalAlreadyDecided,
    decide_and_resume,
    get_approval_queue,
    scan_command,
)
from ts_harness.workflows.definition_store import ConflictError
from ts_harness.workflows.delivery_program import get_delivery_program_service
from ts_harness.workflows.engine import get_workflow_engine


def get_program_definition_registry() -> Any:
    """Return the process-wide program definition registry when available."""
    try:
        from ts_harness.workflows.program_registry import (  # type: ignore[import-not-found]
            get_program_definition_registry as _get,
        )
    except ImportError as exc:
        raise RuntimeError("program definition registry unavailable") from exc
    return _get()


# ── Middleware ────────────────────────────────────────────────────────────────


class _TimeoutMiddleware(BaseHTTPMiddleware):
    """Abort requests that exceed the configured wall-clock timeout."""

    def __init__(
        self,
        app: Any,
        timeout: float | None = None,
        dispatch_timeout: float | None = None,
    ) -> None:
        super().__init__(app)
        self.timeout = float(
            os.environ.get("TS_HARNESS_REQUEST_TIMEOUT", "300")
            if timeout is None
            else timeout
        )
        self.dispatch_timeout = float(
            os.environ.get("TS_HARNESS_DISPATCH_REQUEST_TIMEOUT", "7200")
            if dispatch_timeout is None
            else dispatch_timeout
        )

    async def dispatch(self, request: Request, call_next: Any) -> Response:
        timeout = resolve_request_timeout(
            request.method,
            request.url.path,
            default_timeout=self.timeout,
            dispatch_timeout=self.dispatch_timeout,
        )
        try:
            return await asyncio.wait_for(call_next(request), timeout=timeout)
        except asyncio.TimeoutError:
            return JSONResponse({"error": "request timeout"}, status_code=504)


# ── Auth helpers ──────────────────────────────────────────────────────────────


def _hdrs(request: Request) -> dict[str, str]:
    return dict(request.headers)


def _check_origin(request: Request, *, require_origin: bool | None = None) -> None:
    runtime = get_runtime()
    mutating = request.method.upper() in {"POST", "PUT", "PATCH", "DELETE"}
    # Opt-in: browsers send Origin on console mutations; curl/scripts often omit it.
    enforce = os.environ.get("TS_HARNESS_REQUIRE_ADMIN_ORIGIN", "").lower() in {
        "1",
        "true",
        "yes",
    }
    check_allowed_origin(
        _hdrs(request),
        runtime.config.gateway.allowed_origins,
        require_origin=(enforce and mutating) if require_origin is None else require_origin,
    )


class _BodyLimitMiddleware(BaseHTTPMiddleware):
    """Refuse declared request bodies past the JSON ceiling; only ``/intake/uploads`` carries files."""

    async def dispatch(self, request: Request, call_next: Any) -> Response:
        from ts_harness.gateway.intake_uploads import json_body_too_large, max_json_body_bytes

        if json_body_too_large(request.url.path, request.headers.get("content-length")):
            limit_mb = max_json_body_bytes() // (1024 * 1024)
            return _json({"error": f"request body is larger than {limit_mb} MB"}, 413)
        return await call_next(request)


class _TraceMiddleware(BaseHTTPMiddleware):
    """Bind one trace id for the request and return it as X-Trace-Id."""

    async def dispatch(self, request: Request, call_next: Any) -> Response:
        from ts_harness.observability.logging import (
            new_trace_id,
            parse_traceparent,
            server_span,
            trace_id_var,
        )

        trace_id = parse_traceparent(request.headers.get("traceparent", "")) or new_trace_id()
        token = trace_id_var.set(trace_id)
        try:
            with server_span(f"{request.method} {request.url.path}"):
                response = await call_next(request)
            response.headers["X-Trace-Id"] = trace_id
            return response
        finally:
            trace_id_var.reset(token)


_SHARED_DEFINITION_PREFIXES = (
    "/admin/workflow-definitions",
    "/admin/program-definitions",
    "/admin/workflow-fragments",
    "/admin/routing-definitions",
    "/admin/runtime-settings",
    "/admin/mcp-settings",
    "/admin/agents",
    "/admin/program-builder",
)


class _AdminGuardMiddleware(BaseHTTPMiddleware):
    """Rate-limit /admin/* after routing; origin still checked in handlers.

    Definition reads pull the shared tree first, so a save on another replica
    shows up on the next request here.
    """

    async def dispatch(self, request: Request, call_next: Any) -> Response:
        if request.url.path.startswith("/admin"):
            from ts_harness.gateway.rate_limit import check_admin_rate_limit

            client = request.client.host if request.client else "unknown"
            try:
                check_admin_rate_limit(client)
            except AuthError as exc:
                return _json({"error": str(exc)}, exc.status)
            if request.method == "GET" and request.url.path.startswith(_SHARED_DEFINITION_PREFIXES):
                from ts_harness.storage.shared_tree import sync_definitions

                await asyncio.to_thread(sync_definitions, force=True)
        return await call_next(request)


def _auth(request: Request, body: dict[str, Any]) -> AuthContext:
    from ts_harness.gateway.browser_session import enforce_cookie_origin, read_session_cookie

    runtime = get_runtime()
    headers = _hdrs(request)
    used_cookie = False
    if not any(str(key).lower() == "authorization" for key in headers):
        cookie = read_session_cookie(headers)
        if cookie:
            headers = {**headers, "authorization": f"Bearer {cookie}"}
            used_cookie = True
    identity_provider = None
    if getattr(runtime.config.identity, "provider", "static") == "oidc":
        from ts_harness.gateway.identity import build_identity_provider

        identity_provider = build_identity_provider(runtime.config.identity)
    auth = authenticate_request(
        headers,
        expected_token=runtime.config.gateway.token,
        body=body,
        single_tenant_mode=runtime.config.gateway.single_tenant_mode,
        default_tenant_id=runtime.config.gateway.default_tenant_id,
        identity_provider=identity_provider,
    )
    if used_cookie and request.method.upper() in {"POST", "PUT", "PATCH", "DELETE"}:
        enforce_cookie_origin(
            headers,
            allowed_origins=list(runtime.config.gateway.allowed_origins or []),
            scheme=request.url.scheme,
            host=request.url.netloc,
        )
    if isinstance(body, dict):
        body["tenant_id"] = auth.tenant_id
    return auth


async def _auth_channel(
    request: Request, channel: str, body: dict[str, Any], raw: bytes
) -> AuthContext:
    runtime = get_runtime()
    tenant_id = str(body.get("tenant_id") or runtime.config.gateway.default_tenant_id)

    if channel == "slack" and os.environ.get("SLACK_SIGNING_SECRET"):
        timestamp = request.headers.get("x-slack-request-timestamp", "")
        signature = request.headers.get("x-slack-signature", "")
        if not timestamp or abs(time.time() - float(timestamp)) > 300:
            raise AuthError("invalid slack timestamp", status=401)
        base = b"v0:" + timestamp.encode() + b":" + raw
        expected = (
            "v0="
            + hmac.new(
                os.environ["SLACK_SIGNING_SECRET"].encode(), base, hashlib.sha256
            ).hexdigest()
        )
        if not hmac.compare_digest(expected, signature):
            raise AuthError("invalid slack signature", status=401)
        return AuthContext(actor_id="slack:webhook", tenant_id=tenant_id, auth_provider="slack")

    if channel == "telegram" and os.environ.get("TELEGRAM_WEBHOOK_SECRET"):
        if (
            request.headers.get("x-telegram-bot-api-secret-token")
            != os.environ["TELEGRAM_WEBHOOK_SECRET"]
        ):
            raise AuthError("invalid telegram webhook secret", status=401)
        return AuthContext(
            actor_id="telegram:webhook", tenant_id=tenant_id, auth_provider="telegram"
        )

    if channel == "discord" and os.environ.get("DISCORD_WEBHOOK_SECRET"):
        if (
            request.headers.get("x-discord-webhook-secret")
            != os.environ["DISCORD_WEBHOOK_SECRET"]
        ):
            raise AuthError("invalid discord webhook secret", status=401)
        return AuthContext(
            actor_id="discord:webhook", tenant_id=tenant_id, auth_provider="discord"
        )

    return _auth(request, body)


def _json(
    data: dict[str, Any],
    status: int = 200,
    headers: dict[str, str] | None = None,
) -> JSONResponse:
    return JSONResponse(data, status_code=status, headers=headers)


class _BadJsonBody(ValueError):
    pass


async def _json_object_body(
    request: Request,
    *,
    allow_empty: bool = False,
) -> dict[str, Any]:
    raw = await request.body()
    if not raw.strip():
        if allow_empty:
            return {}
        raise ValueError("invalid json")
    try:
        body = json.loads(raw)
    except Exception as exc:
        raise ValueError("invalid json") from exc
    if not isinstance(body, dict):
        raise _BadJsonBody("request body must be a JSON object")
    return body


# ── GET /healthz ──────────────────────────────────────────────────────────────


async def healthz(request: Request) -> Response:
    runtime = get_runtime()
    report = runtime._build_health_report()
    payload = report.to_dict()
    payload["metrics"] = runtime.metrics.snapshot()
    try:
        payload["deployment_profile"] = current_profile(getattr(runtime, "config", None))
    except ValueError:
        payload["deployment_profile"] = "unknown"
    return _json(payload)


# ── GET /metrics ──────────────────────────────────────────────────────────────


async def metrics(request: Request) -> Response:
    try:
        from ts_harness.observability.prometheus import (  # type: ignore[import]
            PROMETHEUS_AVAILABLE,
            content_type,
            generate_latest,
        )

        if PROMETHEUS_AVAILABLE:
            from ts_harness.observability.scale_metrics import refresh_prometheus

            await asyncio.to_thread(refresh_prometheus)
            return PlainTextResponse(generate_latest(), media_type=content_type())
    except ImportError:
        pass

    runtime = get_runtime()
    snap = runtime.metrics.snapshot()
    lines = ["# TS Harness runtime metrics"]
    for name, value in snap.items():
        lines.append(f"ts_harness_{name} {value}")
    return PlainTextResponse("\n".join(lines) + "\n", media_type="text/plain")


# ── GET /skills/doctor ────────────────────────────────────────────────────────


async def skills_doctor(request: Request) -> Response:
    try:
        _check_origin(request)
        auth = _auth(request, {})
    except AuthError as exc:
        return _json({"error": str(exc)}, exc.status)

    from urllib.parse import parse_qs

    runtime = get_runtime()
    query = parse_qs(request.url.query)
    agent_id = (query.get("agent_id") or ["orchestrator"])[0]
    # The caller's own tenant only; a query parameter must not read another tenant's skills.
    tenant_id = auth.tenant_id
    lines = runtime.skill_catalog.doctor(
        runtime.config.get_agent(str(agent_id)),
        runtime.config,
        tenant_id=str(tenant_id),
    )
    return _json({"agent_id": agent_id, "tenant_id": tenant_id, "diagnostics": lines})


# ── GET /mcp/tools ────────────────────────────────────────────────────────────


async def mcp_tools(request: Request) -> Response:
    try:
        _check_origin(request)
        _auth(request, {})
    except AuthError as exc:
        return _json({"error": str(exc)}, exc.status)

    runtime = get_runtime()
    tools: list[Any] = []
    for server_name in runtime.config.mcp_servers:
        tools.extend(runtime.mcp.list_tools(server_name))
    return _json({"tools": tools})


async def connector_google_workspace_tools(request: Request) -> Response:
    try:
        _check_origin(request)
        _auth(request, {})
    except AuthError as exc:
        return _json({"error": str(exc)}, exc.status)

    runtime = get_runtime()
    registry = getattr(runtime, "connector_registry", None)
    if registry is None:
        return _json({"tools": []})
    return _json({"tools": registry.list_tools("google-workspace")})


# ── GET /memory/smoke ─────────────────────────────────────────────────────────


async def memory_smoke(request: Request) -> Response:
    try:
        _check_origin(request)
        _auth(request, {})
    except AuthError as exc:
        return _json({"error": str(exc)}, exc.status)

    return _json({"ok": get_memory_client().health()})


# ── POST /workflow/dispatch ───────────────────────────────────────────────────


async def workflow_dispatch(request: Request) -> Response:
    try:
        _check_origin(request)
        body = await request.json()
        auth = _auth(request, body)
    except AuthError as exc:
        return _json({"error": str(exc)}, exc.status)
    except Exception:
        return _json({"error": "invalid json"}, 400)

    runtime = get_runtime()
    try:
        # Agent turns (and coding-backend runs) last minutes; keep the event loop free.
        result = await asyncio.to_thread(runtime.dispatch_workflow, body, auth)
        runtime.metrics.inc("workflow_dispatch")
        return _json(result.to_dict())
    except AuthError as exc:
        return _json({"error": str(exc)}, exc.status)
    except Exception as exc:
        log_event("workflow_dispatch_error", error=str(exc))
        payload = DispatchResult(status="blocked", error=str(exc)).to_dict()
        return JSONResponse(payload, status_code=422, headers={"X-Legacy-Status": "200"})


async def workflow_present_artifact(request: Request) -> Response:
    try:
        _check_origin(request)
        body = await request.json()
        auth = _auth(request, body)
        _require_admin(get_runtime(), auth, "start_program")
    except AuthError as exc:
        return _json({"error": str(exc)}, exc.status)
    except Exception:
        return _json({"error": "invalid json"}, 400)

    runtime = get_runtime()
    try:
        result = runtime.handle_workflow_present_artifact(body, auth)
        runtime.metrics.inc("workflow_present_artifact")
        return _json(result)
    except Exception as exc:
        log_event("workflow_present_artifact_error", error=str(exc))
        return _json({"status": "error", "error": str(exc)}, 422)


# ── POST /workflow/cancel ─────────────────────────────────────────────────────


async def workflow_cancel(request: Request) -> Response:
    try:
        _check_origin(request)
        body = await request.json()
        auth = _auth(request, body)
    except AuthError as exc:
        return _json({"error": str(exc)}, exc.status)
    except Exception:
        return _json({"error": "invalid json"}, 400)

    runtime = get_runtime()
    task_id = str(body.get("task_id") or "")
    runtime.audit.append(
        tenant_id=str(body.get("tenant_id") or runtime.config.gateway.default_tenant_id),
        action_type="workflow_cancel",
        actor_id=auth.actor_id,
        payload={"task_id": task_id or None},
    )
    return _json({"status": "ok", "cancelled": True, "task_id": task_id or None})


# ── POST /session/message ─────────────────────────────────────────────────────


async def session_message(request: Request) -> Response:
    try:
        _check_origin(request)
        body = await request.json()
        auth = _auth(request, body)
    except AuthError as exc:
        return _json({"error": str(exc)}, exc.status)
    except Exception:
        return _json({"error": "invalid json"}, 400)

    runtime = get_runtime()
    try:
        result = await asyncio.to_thread(runtime.handle_session_message, body, auth)
        runtime.metrics.inc("session_message")
        return _json(result)
    except AuthError as exc:
        return _json({"error": str(exc)}, exc.status)
    except Exception as exc:
        log_event("session_message_error", error=str(exc))
        return _json({"error": str(exc)}, 500)


# ── POST /intake/uploads ──────────────────────────────────────────────────────


async def intake_upload(request: Request) -> Response:
    """Stream one file into the intake object store; return the pointer for ``attachments``."""
    from ts_harness.gateway.intake_uploads import UploadRejected, store_spool, upload_request
    from ts_harness.gateway.rate_limit import check_admin_rate_limit
    from ts_harness.intake.blobs import IntakeSpool, UploadTooLarge

    try:
        _check_origin(request)
        auth = _auth(request, {})
        check_admin_rate_limit(request.client.host if request.client else "unknown")
    except AuthError as exc:
        return _json({"error": str(exc)}, exc.status)
    try:
        upload = upload_request(
            request.query_params.get("name"),
            request.headers.get("content-type"),
            request.headers.get("content-length"),
        )
    except UploadRejected as exc:
        return _json({"error": str(exc)}, exc.status)

    runtime = get_runtime()
    with IntakeSpool() as spool:
        try:
            async for chunk in request.stream():
                if chunk:
                    spool.write(chunk)
            pointer = await asyncio.to_thread(store_spool, spool, upload, tenant_id=auth.tenant_id)
        except UploadTooLarge as exc:
            return _json({"error": str(exc)}, 413)
        except UploadRejected as exc:
            return _json({"error": str(exc)}, exc.status)
        except Exception as exc:  # noqa: BLE001 - storage misconfiguration or outage
            log_event("intake_upload_failed", tenant_id=auth.tenant_id, error=str(exc))
            return _json({"error": "the file could not be stored"}, 503)
    log_event("intake_upload", tenant_id=auth.tenant_id, size=pointer["size"], mime=pointer["mime"])
    runtime.metrics.inc("intake_upload")
    return _json({"pointer": pointer})


# ── POST /cron/trigger ────────────────────────────────────────────────────────


async def cron_trigger(request: Request) -> Response:
    try:
        _check_origin(request)
        body = await request.json()
        auth = _auth(request, body)
        _require_admin(get_runtime(), auth, "edit_config")
    except AuthError as exc:
        return _json({"error": str(exc)}, exc.status)
    except Exception:
        return _json({"error": "invalid json"}, 400)

    get_runtime().scheduler.run_due_once(force=True)
    return _json({"status": "ok", "scheduler": "triggered"})


# ── POST /sandbox/deny-check ──────────────────────────────────────────────────


async def sandbox_deny_check(request: Request) -> Response:
    try:
        _check_origin(request)
        body = await request.json()
        _auth(request, body)
    except AuthError as exc:
        return _json({"error": str(exc)}, exc.status)
    except Exception:
        return _json({"error": "invalid json"}, 400)

    allowed, reason = scan_command(str(body.get("command", "")))
    return _json({"denied": not allowed, "reason": reason})


# ── POST /admin/secrets/reload ────────────────────────────────────────────────


async def admin_secrets_reload(request: Request) -> Response:
    try:
        _check_origin(request)
        body = await request.json()
        auth = _auth(request, body)
    except AuthError as exc:
        return _json({"error": str(exc)}, exc.status)
    except Exception:
        return _json({"error": "invalid json"}, 400)

    runtime = get_runtime()
    try:
        _require_admin(runtime, auth, "edit_config")
        secret_name = str(body.get("name", ""))
        tenant_id = str(body.get("tenant_id") or runtime.config.gateway.default_tenant_id)
        runtime.secret_resolver.reload(secret_name, tenant_id=tenant_id)
        runtime.audit.append(
            tenant_id=tenant_id,
            action_type="secret_reload",
            actor_id=auth.actor_id,
            payload={"name": secret_name},
        )
        return _json({"status": "reloaded", "name": secret_name})
    except AuthError as exc:
        return _json({"error": str(exc)}, exc.status)
    except Exception as exc:
        log_event("admin_secrets_reload_error", error=str(exc))
        return _json({"error": str(exc)}, 500)


def _require_admin(runtime, auth, permission: str = "edit_config") -> None:
    from ts_harness.gateway.access import require_permission

    require_permission(runtime, auth, permission, resource=permission)


def _skills_root() -> str:
    from ts_harness.skills.roots import managed_root

    return str(managed_root())


# ── GET /admin/skills/drafts ──────────────────────────────────────────────────


async def admin_skills_catalog_list(request: Request) -> Response:
    try:
        _check_origin(request)
        auth = _auth(request, {})
        runtime = get_runtime()
        _require_admin(runtime, auth, "view")
    except AuthError as exc:
        return _json({"error": str(exc)}, exc.status)
    from ts_harness.gateway.skills_catalog_bff import list_skills_catalog_admin

    return _json(list_skills_catalog_admin(runtime))


async def admin_skills_catalog_get(request: Request) -> Response:
    try:
        _check_origin(request)
        auth = _auth(request, {})
        runtime = get_runtime()
        _require_admin(runtime, auth, "view")
    except AuthError as exc:
        return _json({"error": str(exc)}, exc.status)
    from ts_harness.gateway.skills_catalog_bff import get_skills_catalog_item_admin

    try:
        return _json(get_skills_catalog_item_admin(runtime, request.path_params["skill_id"]))
    except KeyError as exc:
        return _json({"error": str(exc)}, 404)


async def admin_skills_drafts_list(request: Request) -> Response:
    try:
        _check_origin(request)
        auth = _auth(request, {})
        runtime = get_runtime()
        _require_admin(runtime, auth, "view")
    except AuthError as exc:
        return _json({"error": str(exc)}, exc.status)

    from ts_harness.skills.repository import skill_repository

    try:
        drafts = skill_repository().list_drafts()
        return _json({"drafts": drafts, "total": len(drafts)})
    except ValueError as exc:
        return _json({"error": str(exc)}, 400)


# ── GET /admin/skills/drafts/{skill_id} ───────────────────────────────────────


async def admin_skills_drafts_get(request: Request) -> Response:
    try:
        _check_origin(request)
        auth = _auth(request, {})
        runtime = get_runtime()
        _require_admin(runtime, auth, "view")
    except AuthError as exc:
        return _json({"error": str(exc)}, exc.status)

    from ts_harness.skills.authoring import SkillAuthoringError
    from ts_harness.skills.repository import skill_repository

    skill_id = request.path_params["skill_id"]
    try:
        return _json(skill_repository().get_draft(skill_id))
    except SkillAuthoringError as exc:
        return _json({"error": str(exc)}, 404)
    except ValueError as exc:
        return _json({"error": str(exc)}, 400)


MAX_SKILL_DRAFT_BODY_BYTES = 3 * 1024 * 1024


class _BodyTooLarge(Exception):
    pass


async def _read_json_capped(request: Request, max_bytes: int) -> Any:
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > max_bytes:
        raise _BodyTooLarge()
    chunks: list[bytes] = []
    total = 0
    async for chunk in request.stream():
        total += len(chunk)
        if total > max_bytes:
            raise _BodyTooLarge()
        chunks.append(chunk)
    return json.loads(b"".join(chunks) or b"{}")


def _skill_error_payload(exc: Exception) -> dict[str, Any]:
    payload: dict[str, Any] = {"error": str(exc)}
    code = getattr(exc, "code", None)
    path = getattr(exc, "path", None)
    if code:
        payload["error_code"] = code
    if path:
        payload["path"] = path
    return payload


# ── POST /admin/skills/drafts ─────────────────────────────────────────────────


async def admin_skills_drafts_create(request: Request) -> Response:
    try:
        _check_origin(request)
        body = await _read_json_capped(request, MAX_SKILL_DRAFT_BODY_BYTES)
        auth = _auth(request, body if isinstance(body, dict) else {})
        runtime = get_runtime()
        _require_admin(runtime, auth)
    except AuthError as exc:
        return _json({"error": str(exc)}, exc.status)
    except _BodyTooLarge:
        return _json(
            {
                "error": f"request body is larger than {MAX_SKILL_DRAFT_BODY_BYTES // (1024 * 1024)} MB",
                "error_code": "skill_upload_total_size",
            },
            413,
        )
    except Exception:
        return _json({"error": "invalid json"}, 400)
    if not isinstance(body, dict):
        return _json({"error": "body must be an object"}, 400)

    from ts_harness.skills.authoring import SkillAuthoringError, build_skill_markdown
    from ts_harness.skills.repository import skill_repository

    mode = str(body.get("mode") or "").strip()
    actor = str(auth.actor_id or "admin")
    tenant_id = str(getattr(auth, "tenant_id", "") or runtime.config.gateway.default_tenant_id)
    revision_of = str(body.get("revision_of") or "").strip() or None
    try:
        if mode == "text":
            markdown = build_skill_markdown(
                str(body.get("markdown") or ""),
                skill_id=str(body.get("id") or ""),
                category=str(body.get("category") or ""),
                description=str(body.get("description") or ""),
                version=str(body.get("version") or ""),
            )
            result = skill_repository().propose_markdown(
                agent_id=actor,
                tenant_id=tenant_id,
                markdown=markdown,
                revision_of=revision_of,
                source="admin_paste",
                created_by=actor,
            )
        elif mode == "folder":
            result = skill_repository().propose_folder(
                actor_id=actor,
                tenant_id=tenant_id,
                files=body.get("files"),
                revision_of=revision_of,
                source="admin_upload",
            )
        else:
            return _json({"error": "mode must be text or folder"}, 400)
    except (SkillAuthoringError, ValueError) as exc:
        return _json(_skill_error_payload(exc), 400)

    from urllib.parse import quote

    skill_id = str(result.get("skill_id") or "")
    runtime.audit.append(
        tenant_id=tenant_id,
        action_type="skill_proposed",
        actor_id=auth.actor_id,
        payload={
            "skill_id": skill_id,
            "revision_of": revision_of,
            "source": "admin_paste" if mode == "text" else "admin_upload",
            "layout": result.get("layout"),
        },
    )
    return _json({**result, "inbox_href": f"#/inbox/skill_draft/{quote(skill_id, safe='')}"})


# ── GET /admin/skills/drafts/{skill_id}/files/{path} ──────────────────────────


async def admin_skills_drafts_file(request: Request) -> Response:
    try:
        _check_origin(request)
        auth = _auth(request, {})
        runtime = get_runtime()
        _require_admin(runtime, auth, "view")
    except AuthError as exc:
        return _json({"error": str(exc)}, exc.status)

    from ts_harness.skills.authoring import SkillAuthoringError
    from ts_harness.skills.repository import skill_repository

    try:
        return _json(
            skill_repository().read_draft_file(
                request.path_params["skill_id"],
                request.path_params["file_path"],
            )
        )
    except SkillAuthoringError as exc:
        return _json(_skill_error_payload(exc), 404)
    except ValueError as exc:
        return _json(_skill_error_payload(exc), 400)


# ── POST /admin/skills/drafts/{skill_id}/approve ──────────────────────────────


async def admin_skills_drafts_approve(request: Request) -> Response:
    try:
        _check_origin(request)
        body = await request.json()
        auth = _auth(request, body if isinstance(body, dict) else {})
        runtime = get_runtime()
        _require_admin(runtime, auth)
    except AuthError as exc:
        return _json({"error": str(exc)}, exc.status)
    except Exception:
        return _json({"error": "invalid json"}, 400)

    from ts_harness.skills.authoring import SkillAuthoringError
    from ts_harness.skills.repository import skill_repository

    skill_id = request.path_params["skill_id"]
    try:
        result = skill_repository().approve(skill_id=skill_id, reviewer=str(auth.actor_id or "admin"))
        runtime.skill_catalog.reload()
        tenant_id = runtime.config.gateway.default_tenant_id
        runtime.audit.append(
            tenant_id=tenant_id,
            action_type="skill_approved",
            actor_id=auth.actor_id,
            payload=result,
        )
        if result.get("revision_of"):
            runtime.audit.append(
                tenant_id=tenant_id,
                action_type="skill_revised",
                actor_id=auth.actor_id,
                payload=result,
            )
        runtime.audit.append(
            tenant_id=tenant_id,
            action_type="skill_catalog_reloaded",
            actor_id=auth.actor_id,
            payload={"skill_id": skill_id},
        )
        return _json(result)
    except SkillAuthoringError as exc:
        return _json({"error": str(exc)}, 400)
    except ValueError as exc:
        return _json({"error": str(exc)}, 400)


# ── POST /admin/skills/drafts/{skill_id}/reject ───────────────────────────────


async def admin_skills_drafts_reject(request: Request) -> Response:
    try:
        _check_origin(request)
        body = await request.json()
        auth = _auth(request, body if isinstance(body, dict) else {})
        runtime = get_runtime()
        _require_admin(runtime, auth)
    except AuthError as exc:
        return _json({"error": str(exc)}, exc.status)
    except Exception:
        return _json({"error": "invalid json"}, 400)

    from ts_harness.skills.authoring import SkillAuthoringError
    from ts_harness.skills.repository import skill_repository

    skill_id = request.path_params["skill_id"]
    reason = str((body or {}).get("reason") or "")
    try:
        result = skill_repository().reject(skill_id=skill_id, reviewer=str(auth.actor_id or "admin"), reason=reason)
        runtime.skill_catalog.reload()
        runtime.audit.append(
            tenant_id=runtime.config.gateway.default_tenant_id,
            action_type="skill_rejected",
            actor_id=auth.actor_id,
            payload=result,
        )
        return _json(result)
    except SkillAuthoringError as exc:
        return _json({"error": str(exc)}, 400)


# ── GET /admin/approvals ──────────────────────────────────────────────────────


async def admin_approvals_list(request: Request) -> Response:
    try:
        _check_origin(request)
        auth = _auth(request, {})
        _require_admin(get_runtime(), auth, "view")
    except AuthError as exc:
        return _json({"error": str(exc)}, exc.status)

    queue = get_approval_queue()
    tenant = str(auth.tenant_id or "default")
    items = [v.__dict__ for v in queue.all() if _approval_in_tenant(v, tenant)]
    return _json({"approvals": items, "total": len(items)})


def _approval_in_tenant(approval: Any, tenant_id: str) -> bool:
    """Tool approvals of another tenant look the same as missing ones."""
    return str(getattr(approval, "tenant_id", None) or "default") == str(tenant_id or "default")


# ── GET /admin/approvals/{id} ─────────────────────────────────────────────────


async def admin_approvals_get(request: Request) -> Response:
    try:
        _check_origin(request)
        auth = _auth(request, {})
        _require_admin(get_runtime(), auth, "view")
    except AuthError as exc:
        return _json({"error": str(exc)}, exc.status)

    approval_id = request.path_params["id"]
    try:
        approval = get_approval_queue().get(approval_id)
    except KeyError:
        return _json({"error": "not found"}, 404)
    if not _approval_in_tenant(approval, str(auth.tenant_id or "default")):
        return _json({"error": "not found"}, 404)
    return _json(approval.__dict__)


# ── GET /admin/auth/config ────────────────────────────────────────────────────


async def admin_auth_session(request: Request) -> Response:
    from ts_harness.gateway.browser_session import open_browser_session

    try:
        _check_origin(request)
        body = await _json_object_body(request)
    except AuthError as exc:
        return _json({"error": str(exc)}, exc.status)
    except (ValueError, _BadJsonBody) as exc:
        return _json({"error": str(exc)}, 400)
    status, payload, cookie = open_browser_session(_hdrs(request), body, runtime=get_runtime())
    headers = {"set-cookie": cookie} if cookie else None
    return _json(payload, status, headers)


async def admin_auth_logout(request: Request) -> Response:
    from ts_harness.gateway.browser_session import close_browser_session

    try:
        _check_origin(request)
    except AuthError as exc:
        return _json({"error": str(exc)}, exc.status)
    status, payload, cookie = close_browser_session(_hdrs(request))
    return _json(payload, status, {"set-cookie": cookie})


async def admin_auth_config(request: Request) -> Response:
    try:
        _check_origin(request)
    except AuthError as exc:
        return _json({"error": str(exc)}, exc.status)
    from ts_harness.gateway.admin_bff import auth_config_for_request

    runtime = get_runtime()
    auth = None
    try:
        auth = _auth(request, {})
    except AuthError:
        auth = None
    return _json(auth_config_for_request(runtime, auth))


# ── GET /admin/inbox ──────────────────────────────────────────────────────────


async def admin_inbox(request: Request) -> Response:
    try:
        _check_origin(request)
        auth = _auth(request, {})
        runtime = get_runtime()
        _require_admin(runtime, auth, "view")
    except AuthError as exc:
        return _json({"error": str(exc)}, exc.status)
    from ts_harness.gateway.admin_bff import build_inbox

    return _json(
        build_inbox(
            runtime,
            auth,
            memory=get_memory_client(),
            skills_root=_skills_root(),
        )
    )


async def admin_proposals_cancel(request: Request) -> Response:
    """Cancel the chat proposals waiting on a session (Inbox "Cancel")."""
    try:
        _check_origin(request)
        body = await request.json()
        auth = _auth(request, body if isinstance(body, dict) else {})
        _require_admin(get_runtime(), auth, "approve_gate")
    except AuthError as exc:
        return _json({"error": str(exc)}, exc.status)
    except Exception:
        return _json({"error": "invalid json"}, 400)
    session_id = str((body or {}).get("session_id") or "").strip()
    if not session_id:
        return _json({"error": "session_id is required"}, 400)
    from ts_harness.agent.sessions import get_session_store
    from ts_harness.gateway.proposals import cancel_proposals

    store = get_session_store()
    session = store.get(session_id)
    if session is None or str(session.tenant_id or "default") != str(auth.tenant_id or "default"):
        return _json({"error": "conversation not found"}, 404)
    cancelled = cancel_proposals(session, store=store)
    get_runtime().audit.append(
        tenant_id=str(auth.tenant_id or "default"),
        action_type="chat_proposal_cancelled",
        actor_id=str(getattr(auth, "email", None) or auth.actor_id or "admin"),
        correlation_id=session_id,
        payload={"session_id": session_id, "cancelled": [item["description"] for item in cancelled], "via": "inbox"},
    )
    return _json({"status": "cancelled" if cancelled else "none", "cancelled": cancelled})


# ── Programs BFF ──────────────────────────────────────────────────────────────


class _NotInTenant(LookupError):
    pass


def _program_for_tenant(memory: Any, program_id: str, auth: Any) -> dict[str, Any]:
    """Load a program, hiding programs of other tenants behind the same 404 as missing ones."""
    try:
        payload = memory.get_program(program_id) or {}
    except Exception as exc:  # noqa: BLE001
        raise _NotInTenant("program not found") from exc
    program = payload.get("program") if isinstance(payload.get("program"), dict) else payload
    if str(program.get("tenant_id") or "default") != str(auth.tenant_id or "default"):
        raise _NotInTenant("program not found")
    return payload


def _require_program_level(
    program_id: str, auth: Any, need: str, *, route: str, memory: Any = None
) -> Any:
    """Raise ``ProgramAccessDenied`` unless the caller has *need* on the program."""
    from ts_harness.gateway.program_access import actor_context, check_program_access

    return check_program_access(
        memory or get_memory_client(),
        program_id,
        actor_context(auth),
        need,
        tenant_id=str(auth.tenant_id or "default"),
        route=route,
    )


def _effective_level(access: Any) -> str:
    """What the console may offer: everything unless access is enforced."""
    return access.level if access.enforced else "admin"


def _with_access(payload: dict[str, Any], access: Any) -> dict[str, Any]:
    return {
        **payload,
        "access_level": _effective_level(access),
        "visibility": access.visibility or payload.get("visibility"),
    }


def _program_mutation_gate(
    program_id: str,
    auth: Any,
    *,
    node_id: str | None = None,
) -> tuple[dict[str, Any] | None, str]:
    """Load a program and the permission required to mutate it.

    A missing program still requires ``start_program``, so a caller who cannot
    mutate programs gets 403 rather than a 404 that reveals the id.
    """
    from ts_harness.gateway.program_definitions_bff import program_action_permission

    try:
        payload = _program_for_tenant(get_memory_client(), program_id, auth)
    except _NotInTenant:
        return None, "start_program"
    program = payload.get("program") if isinstance(payload.get("program"), dict) else {}
    return payload, program_action_permission(str(program.get("program_type") or ""), node_id)


def _advance_node_permission(program: dict[str, Any], body: dict[str, Any]) -> str:
    """Permission for the node an advance will enter when the body omits a target."""
    del body
    from ts_harness.gateway.program_definitions_bff import program_action_permission
    from ts_harness.workflows.program_materialize import parse_program_snapshot, resolve_target_node

    program_type = str(program.get("program_type") or "")
    current = str(program.get("current_phase") or "")
    snapshot = parse_program_snapshot(program.get("program_definition_snapshot")) or {}
    try:
        target = resolve_target_node(snapshot, current, None) or None
    except Exception:
        target = None
    return program_action_permission(program_type, target)


async def admin_programs_list(request: Request) -> Response:
    try:
        _check_origin(request)
        auth = _auth(request, {})
        _require_admin(get_runtime(), auth, "view")
    except AuthError as exc:
        return _json({"error": str(exc)}, exc.status)
    status = request.query_params.get("status")
    try:
        limit = int(request.query_params.get("limit") or "50")
        offset = int(request.query_params.get("offset") or "0")
    except ValueError:
        return _json({"error": "invalid limit/offset"}, 400)
    if (request.query_params.get("portfolio") or "").lower() in {"1", "true", "yes"}:
        try:
            raw_hours = request.query_params.get("waiting_hours")
            waiting_hours = float(raw_hours) if raw_hours else None
        except ValueError:
            return _json({"error": "invalid waiting_hours"}, 400)
        try:
            from ts_harness.gateway.admin_bff import build_portfolio

            return _json(
                await asyncio.to_thread(
                    build_portfolio,
                    get_memory_client(),
                    auth,
                    status=status,
                    phase=request.query_params.get("phase") or None,
                    owner=request.query_params.get("owner") or None,
                    waiting_hours=waiting_hours,
                    limit=limit,
                    offset=offset,
                )
            )
        except Exception as exc:
            return _json({"error": str(exc)}, 502)
    from ts_harness.gateway.program_access import list_actor_params

    try:
        return _json(
            get_memory_client().list_programs(
                tenant_id=auth.tenant_id,
                status=status,
                limit=limit,
                offset=offset,
                actor_params=list_actor_params(auth),
            )
        )
    except Exception as exc:
        return _json({"error": str(exc)}, 502)


async def admin_programs_get(request: Request) -> Response:
    try:
        _check_origin(request)
        auth = _auth(request, {})
        _require_admin(get_runtime(), auth, "view")
    except AuthError as exc:
        return _json({"error": str(exc)}, exc.status)
    program_id = request.path_params["id"]
    memory = get_memory_client()
    try:
        payload = _program_for_tenant(memory, program_id, auth)
        access = _require_program_level(program_id, auth, "read", route="get", memory=memory)
        return _json(_with_access(payload, access))
    except _NotInTenant as exc:
        return _json({"error": str(exc)}, 404)
    except ProgramAccessDenied as exc:
        return _json({"error": str(exc)}, exc.status)


async def admin_programs_evidence(request: Request) -> Response:
    try:
        _check_origin(request)
        auth = _auth(request, {})
        _require_admin(get_runtime(), auth, "edit_config")
    except AuthError as exc:
        return _json({"error": str(exc)}, exc.status)
    program_id = request.path_params["id"]
    memory = get_memory_client()
    try:
        _program_for_tenant(memory, program_id, auth)
        _require_program_level(program_id, auth, "read", route="evidence", memory=memory)
    except _NotInTenant as exc:
        return _json({"error": str(exc)}, 404)
    except ProgramAccessDenied as exc:
        return _json({"error": str(exc)}, exc.status)
    from ts_harness.gateway.program_evidence import build_evidence_document, canonical_json

    actor = str(auth.email or auth.actor_id or "admin")
    try:
        raw = await asyncio.to_thread(memory.get_program_evidence, program_id)
        document = build_evidence_document(raw, generated_by=actor)
        await asyncio.to_thread(
            memory.record_program_evidence_export,
            program_id,
            sha256=document["sha256"],
            actor=actor,
            tenant_id=str(auth.tenant_id or "default"),
            generated_at=document["generated_at"],
        )
    except Exception as exc:  # noqa: BLE001
        log_event("admin_program_evidence_error", program_id=program_id, error=str(exc))
        return _json({"error": f"evidence export failed: {exc}"}, 502)
    filename = f"program-{program_id}-evidence.json"
    return Response(
        canonical_json(document),
        media_type="application/json",
        headers={
            "X-Evidence-SHA256": document["sha256"],
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Access-Control-Expose-Headers": "X-Evidence-SHA256, Content-Disposition",
        },
    )


async def admin_programs_status(request: Request) -> Response:
    try:
        _check_origin(request)
        auth = _auth(request, {})
        _require_admin(get_runtime(), auth, "view")
    except AuthError as exc:
        return _json({"error": str(exc)}, exc.status)
    program_id = request.path_params["id"]
    memory = get_memory_client()
    try:
        _program_for_tenant(memory, program_id, auth)
        access = _require_program_level(program_id, auth, "read", route="status", memory=memory)
        return _json(_with_access(memory.get_program_status(program_id), access))
    except ProgramAccessDenied as exc:
        return _json({"error": str(exc)}, exc.status)
    except Exception as exc:
        return _json({"error": str(exc)}, 404)


async def admin_programs_phase_activity(request: Request) -> Response:
    try:
        _check_origin(request)
        auth = _auth(request, {})
        _require_admin(get_runtime(), auth, "view")
    except AuthError as exc:
        return _json({"error": str(exc)}, exc.status)
    program_id = request.path_params["id"]
    phase = request.path_params["phase"]
    memory = get_memory_client()
    try:
        _program_for_tenant(memory, program_id, auth)
        _require_program_level(program_id, auth, "read", route="phase_activity", memory=memory)
    except ProgramAccessDenied as exc:
        return _json({"error": str(exc)}, exc.status)
    except Exception as exc:
        return _json({"error": str(exc)}, 404)
    from ts_harness.workflows import phase_activity

    try:
        return _json(phase_activity.phase_activity(memory, program_id, phase))
    except Exception as exc:  # noqa: BLE001
        log_event("admin_program_phase_activity_error", program_id=program_id, phase=phase, error=str(exc))
        return _json({"error": str(exc)}, 500)


async def admin_live(request: Request) -> Response:
    """Every running ticket or work order across the programs the caller can read."""
    try:
        _check_origin(request)
        auth = _auth(request, {})
        _require_admin(get_runtime(), auth, "view")
    except AuthError as exc:
        return _json({"error": str(exc)}, exc.status)
    memory = get_memory_client()

    def allowed(program_id: str) -> bool:
        try:
            _require_program_level(program_id, auth, "read", route="live", memory=memory)
            return True
        except Exception:  # noqa: BLE001 - not readable: left out
            return False

    from ts_harness.workflows import live_view

    try:
        return _json(live_view.live(memory, tenant_id=str(auth.tenant_id or "default"), allowed=allowed))
    except Exception as exc:  # noqa: BLE001
        log_event("admin_live_error", error=str(exc))
        return _json({"error": str(exc)}, 500)


async def admin_history(request: Request) -> Response:
    """Finished tickets and work orders across the programs the caller can read."""
    try:
        _check_origin(request)
        auth = _auth(request, {})
        _require_admin(get_runtime(), auth, "view")
    except AuthError as exc:
        return _json({"error": str(exc)}, exc.status)
    memory = get_memory_client()
    params = request.query_params

    def allowed(program_id: str) -> bool:
        try:
            _require_program_level(program_id, auth, "read", route="history", memory=memory)
            return True
        except Exception:  # noqa: BLE001 - not readable: left out
            return False

    from ts_harness.workflows import live_view

    try:
        days = int(params.get("days") or 14)
    except ValueError:
        days = 14
    try:
        return _json(live_view.history(
            memory, tenant_id=str(auth.tenant_id or "default"), allowed=allowed, days=days,
            project=str(params.get("project") or ""), repo=str(params.get("repo") or ""),
            outcome_filter=str(params.get("outcome") or ""), q=str(params.get("q") or ""),
        ))
    except Exception as exc:  # noqa: BLE001
        log_event("admin_history_error", error=str(exc))
        return _json({"error": str(exc)}, 500)


async def admin_metrics(request: Request) -> Response:
    """Delivery quality metrics over the programs the caller can read (same access as history)."""
    try:
        _check_origin(request)
        auth = _auth(request, {})
        _require_admin(get_runtime(), auth, "view")
    except AuthError as exc:
        return _json({"error": str(exc)}, exc.status)
    memory = get_memory_client()
    params = request.query_params

    def allowed(program_id: str) -> bool:
        try:
            _require_program_level(program_id, auth, "read", route="history", memory=memory)
            return True
        except Exception:  # noqa: BLE001 - not readable: left out
            return False

    from ts_harness.workflows import delivery_metrics

    try:
        # Every ticket in the period is re-read on each request, so the period is capped.
        days = max(1, min(90, int(params.get("days") or 14)))
    except ValueError:
        days = 14
    try:
        guard_days = max(1, min(90, int(params.get("guard_days") or 14)))
    except ValueError:
        guard_days = 14
    tenant_id = str(auth.tenant_id or "default")
    try:
        # The guard reads GitHub and Jira (bounded and cached): off the event loop.
        result = await asyncio.to_thread(
            delivery_metrics.delivery_metrics,
            memory, tenant_id=tenant_id, allowed=allowed, days=days,
            project=str(params.get("project") or ""), repo=str(params.get("repo") or ""),
            include_running=str(params.get("running") or "").lower() in {"1", "true", "yes"},
            group_by=str(params.get("group_by") or "")[:200],
            guard=str(params.get("guard") or "1").lower() not in {"0", "false", "no", "off"},
            guard_days=guard_days,
        )
    except Exception as exc:  # noqa: BLE001
        log_event("admin_metrics_error", error=str(exc))
        return _json({"error": "could not compute the delivery metrics"}, 500)
    from ts_harness.improvement.budget import ImprovementBudget

    # Never breaks the page: an unreadable ledger is reported as unavailable.
    result["improvement_budget"] = await asyncio.to_thread(ImprovementBudget(tenant_id=tenant_id, memory=memory).status)
    from ts_harness.improvement.harness_loop import loop_status

    try:
        # Issues the harness filed against itself and its self-fix PRs (sanitised; no client data).
        result["harness_loop"] = await asyncio.to_thread(loop_status, memory, tenant_id=tenant_id)
    except Exception as exc:  # noqa: BLE001 - never breaks the page
        log_event("admin_metrics_harness_loop_error", error=str(exc))
    return _json(result)


def _improvements_view(memory: Any, tenant_id: str) -> dict[str, Any]:
    """Proposals, evaluations, canaries and the month's improvement spend (Metrics -> Improvements)."""
    from ts_harness.improvement import canary as improvement_canary
    from ts_harness.improvement import replay as improvement_replay
    from ts_harness.improvement.budget import ImprovementBudget

    try:
        rows = memory.list_improvement_proposals(tenant_id=tenant_id, limit=100)
        available = True
    except Exception as exc:  # noqa: BLE001 - the page shows the budget anyway
        log_event("admin_improvements_error", error=str(exc))
        rows, available = [], False
    return {
        "available": available,
        "proposals": rows,
        "budget": ImprovementBudget(tenant_id=tenant_id, memory=memory).status(),
        "rules": {
            "replay": {"cases": improvement_replay.DEFAULT_CASES, "min_each": improvement_replay.MIN_EACH,
                       "catch_margin": improvement_replay.CATCH_MARGIN},
            "canary": {"share": improvement_canary.share(), "min_tickets": improvement_canary.MIN_TICKETS,
                       "autonomy_margin": improvement_canary.AUTONOMY_MARGIN, "max_days": improvement_canary.MAX_DAYS,
                       "enabled": improvement_canary.enabled()},
        },
    }


async def admin_improvements(request: Request) -> Response:
    """GET /admin/improvements: the self-improvement loop's proposals and spend (same access as metrics)."""
    try:
        _check_origin(request)
        auth = _auth(request, {})
        _require_admin(get_runtime(), auth, "view")
    except AuthError as exc:
        return _json({"error": str(exc)}, exc.status)
    tenant_id = str(auth.tenant_id or "default")
    return _json(await asyncio.to_thread(_improvements_view, get_memory_client(), tenant_id))


async def admin_improvement_decision(request: Request) -> Response:
    """POST /admin/improvements/{id}/decision {action: approve|reject|rollback, reason}: a person decides."""
    try:
        _check_origin(request)
        body = await request.json()
        auth = _auth(request, body if isinstance(body, dict) else {})
        _require_admin(get_runtime(), auth, "edit_config")
    except AuthError as exc:
        return _json({"error": str(exc)}, exc.status)
    except Exception:
        return _json({"error": "invalid json"}, 400)
    from ts_harness.improvement import canary as improvement_canary
    from ts_harness.memory.client import MemoryApiConflict

    action = str((body or {}).get("action") or "").strip()
    if action not in {"approve", "reject", "rollback"}:
        return _json({"error": "action must be approve, reject or rollback"}, 400)
    reason = str((body or {}).get("reason") or "").strip()[:500]
    tenant_id = str(auth.tenant_id or "default")
    actor = str(getattr(auth, "email", None) or auth.actor_id or "admin")
    memory = get_memory_client()
    proposal_id = request.path_params["proposal_id"]

    def decide() -> dict[str, Any]:
        proposal = memory.get_improvement_proposal(proposal_id, tenant_id=tenant_id)
        if action == "approve":
            return improvement_canary.promote(memory, proposal, actor=actor, tenant_id=tenant_id)
        if action == "rollback":
            if proposal.get("status") not in {"canary", "awaiting_approval"}:
                raise ValueError("only a running canary can be rolled back")
            return improvement_canary.rollback(memory, proposal, reason or f"rolled back by {actor}", actor=actor,
                                               tenant_id=tenant_id)
        return improvement_canary.reject(memory, proposal, actor=actor, reason=reason, tenant_id=tenant_id)

    try:
        result = await asyncio.to_thread(decide)
    except MemoryApiConflict as exc:
        return _json({"error": f"changed meanwhile: {exc}"}, 409)
    except ValueError as exc:
        return _json({"error": str(exc)}, 400)
    except Exception as exc:  # noqa: BLE001
        log_event("admin_improvement_decision_error", error=str(exc))
        return _json({"error": "could not record the decision"}, 500)
    get_runtime().audit.append(
        tenant_id=tenant_id,
        action_type=f"improvement_{action}",
        actor_id=actor,
        correlation_id=f"proposal-{proposal_id}",
        payload={"proposal_id": proposal_id, "status": result.get("status"), "reason": reason,
                 "promotion": result.get("promotion")},
    )
    return _json(result)


async def admin_ticket_story(request: Request) -> Response:
    """One ticket or work order's story: events in order, coding runs with phases, findings, time totals."""
    try:
        _check_origin(request)
        auth = _auth(request, {})
        _require_admin(get_runtime(), auth, "view")
    except AuthError as exc:
        return _json({"error": str(exc)}, exc.status)
    program_id = request.path_params["id"]
    workflow_id = request.path_params["workflow_id"]
    memory = get_memory_client()
    try:
        _program_for_tenant(memory, program_id, auth)
        _require_program_level(program_id, auth, "read", route="board", memory=memory)
    except ProgramAccessDenied as exc:
        return _json({"error": str(exc)}, exc.status)
    except Exception as exc:
        return _json({"error": str(exc)}, 404)
    from ts_harness.workflows import live_view, ticket_story

    try:
        # Only a ticket of this program: its own workflows and those its phases started.
        if workflow_id not in {str(r.get("id") or "") for r in live_view._program_items(memory, program_id, running_only=False)}:
            return _json({"error": "ticket not found in this program"}, 404)
        return _json(ticket_story.ticket_story(memory, live_view._workflow(memory, workflow_id)))
    except Exception as exc:  # noqa: BLE001
        log_event("admin_ticket_story_error", error=str(exc))
        return _json({"error": "could not build the ticket story"}, 500)


async def admin_take_over(request: Request) -> Response:
    """What a person needs to continue a ticket by hand: repo, PR branch, commands, findings, work order.

    Read-only (ts_harness.workflows.take_over). ``task_id`` names the stuck step; without it the
    step waiting for a decision is used. Same access as reading the ticket's program.
    """
    try:
        _check_origin(request)
        auth = _auth(request, {})
        _require_admin(get_runtime(), auth, "view")
    except AuthError as exc:
        return _json({"error": str(exc)}, exc.status)
    workflow_id = request.path_params["workflow_id"]
    task_id = str(request.query_params.get("task_id") or "").strip()
    memory = get_memory_client()
    from ts_harness.workflows import live_view, take_over

    try:
        workflow = live_view._workflow(memory, workflow_id)
    except Exception:  # noqa: BLE001
        return _json({"error": "workflow not found"}, 404)
    tasks = [t for t in workflow.get("tasks") or [] if isinstance(t, dict)]
    if not tasks or str(workflow.get("tenant_id") or "default") != str(auth.tenant_id or "default"):
        return _json({"error": "workflow not found"}, 404)
    if task_id and task_id not in {str(t.get("id") or "") for t in tasks}:
        return _json({"error": "step not found in this workflow"}, 404)
    try:
        _require_task_program_level(task_id or str(tasks[0].get("id") or ""), auth, "read", route="take_over")
    except ProgramAccessDenied as exc:
        return _json({"error": str(exc)}, exc.status)
    try:
        return _json(take_over.take_over(memory, workflow, task_id=task_id))
    except Exception as exc:  # noqa: BLE001
        log_event("admin_take_over_error", error=str(exc))
        return _json({"error": "could not build the take-over details"}, 500)


def _file_event_access(auth: Any, memory: Any) -> Callable[[str | None], bool]:
    """Who may see a run's file events: anyone who can read its program (admins for a run with none)."""
    cache: dict[str, bool] = {}

    def allowed(program_id: str | None) -> bool:
        key = str(program_id or "")
        if key not in cache:
            try:
                if key:
                    _require_program_level(key, auth, "read", route="live_files", memory=memory)
                else:
                    _require_admin(get_runtime(), auth, "manage")
                cache[key] = True
            except Exception:  # noqa: BLE001 - not readable: left out
                cache[key] = False
        return cache[key]

    return allowed


async def admin_live_files(request: Request) -> Response:
    """The newest file changes across running tickets the caller can read (the Live work feed)."""
    try:
        _check_origin(request)
        auth = _auth(request, {})
        _require_admin(get_runtime(), auth, "view")
    except AuthError as exc:
        return _json({"error": str(exc)}, exc.status)
    memory = get_memory_client()
    allowed = _file_event_access(auth, memory)
    query = request.query_params
    try:
        after = int(query.get("after") or 0)
    except ValueError:
        after = 0
    try:
        found = memory.list_recent_coding_job_events(
            after=after,
            limit=200,
            active=str(query.get("active") or "") in {"1", "true"},
            tenant_id=str(auth.tenant_id or "default"),
        )
    except Exception as exc:  # noqa: BLE001
        log_event("admin_live_files_error", error=str(exc))
        return _json({"error": "could not read the file feed"}, 500)
    events = [event for event in found.get("events") or [] if allowed(event.get("program_id"))][:100]
    from ts_harness.workflows import live_view

    return _json({"events": live_view.with_ticket_titles(memory, events), "next_after": found.get("next_after", after)})


async def admin_coding_job_files(request: Request) -> Response:
    """One run's file changes after an event id, oldest first (the feed on the run's card)."""
    try:
        _check_origin(request)
        auth = _auth(request, {})
        _require_admin(get_runtime(), auth, "view")
    except AuthError as exc:
        return _json({"error": str(exc)}, exc.status)
    memory = get_memory_client()
    job_id = request.path_params["job_id"]
    try:
        job = memory.get_coding_job(job_id)
    except Exception:  # noqa: BLE001
        job = None
    if not job or str(job.get("tenant_id") or "default") != str(auth.tenant_id or "default"):
        return _json({"error": "coding job not found"}, 404)
    if not _file_event_access(auth, memory)(job.get("program_id")):
        return _json({"error": "you cannot read this program"}, 403)
    try:
        after = int(request.query_params.get("after") or 0)
    except ValueError:
        after = 0
    try:
        return _json(memory.list_coding_job_events(job_id, after=after, limit=200))
    except Exception as exc:  # noqa: BLE001
        log_event("admin_coding_job_files_error", job_id=job_id, error=str(exc))
        return _json({"error": "could not read the file feed"}, 500)


async def admin_file_event(request: Request) -> Response:
    """One file change: its diff excerpt, the file's history in the run, checks that failed on it."""
    try:
        _check_origin(request)
        auth = _auth(request, {})
        _require_admin(get_runtime(), auth, "view")
    except AuthError as exc:
        return _json({"error": str(exc)}, exc.status)
    memory = get_memory_client()
    try:
        detail = memory.get_coding_job_event(request.path_params["event_id"])
    except Exception:  # noqa: BLE001
        return _json({"error": "file event not found"}, 404)
    event = detail.get("event") or {}
    if str(event.get("tenant_id") or "default") != str(auth.tenant_id or "default"):
        return _json({"error": "file event not found"}, 404)
    if not _file_event_access(auth, memory)(event.get("program_id")):
        return _json({"error": "you cannot read this program"}, 403)
    return _json(detail)


async def admin_programs_board(request: Request) -> Response:
    """One program's ticket queue as a board, with each ticket's timeline and time totals."""
    try:
        _check_origin(request)
        auth = _auth(request, {})
        _require_admin(get_runtime(), auth, "view")
    except AuthError as exc:
        return _json({"error": str(exc)}, exc.status)
    program_id = request.path_params["id"]
    memory = get_memory_client()
    try:
        _program_for_tenant(memory, program_id, auth)
        _require_program_level(program_id, auth, "read", route="board", memory=memory)
    except ProgramAccessDenied as exc:
        return _json({"error": str(exc)}, exc.status)
    except Exception as exc:
        return _json({"error": str(exc)}, 404)
    from ts_harness.workflows import live_view

    try:
        return _json(live_view.program_board(memory, program_id))
    except Exception as exc:  # noqa: BLE001
        log_event("admin_program_board_error", program_id=program_id, error=str(exc))
        return _json({"error": str(exc)}, 500)


async def admin_programs_advance(request: Request) -> Response:
    try:
        _check_origin(request)
        body = await request.json()
        auth = _auth(request, body if isinstance(body, dict) else {})
    except AuthError as exc:
        return _json({"error": str(exc)}, exc.status)
    except Exception:
        return _json({"error": "invalid json"}, 400)
    if not isinstance(body, dict):
        body = {}
    program_id = request.path_params["id"]
    target = str(body.get("target_phase") or body.get("target_node") or "").strip() or None
    try:
        payload, permission = _program_mutation_gate(program_id, auth, node_id=target)
        if payload is not None and not target:
            program = payload.get("program") if isinstance(payload.get("program"), dict) else {}
            permission = _advance_node_permission(program, body)
        _require_admin(get_runtime(), auth, permission)
        if payload is None:
            raise _NotInTenant("program not found")
        _require_program_level(program_id, auth, "write", route="advance")
    except AuthError as exc:
        return _json({"error": str(exc)}, exc.status)
    except _NotInTenant as exc:
        return _json({"error": str(exc)}, 404)
    except ProgramAccessDenied as exc:
        return _json({"error": str(exc)}, exc.status)
    try:
        service = get_delivery_program_service()
        result = service.advance_program(
            program_id=program_id,
            target_phase=str(body.get("target_phase") or body.get("target_node") or "").strip()
            or None,
            summary=str(body.get("summary") or ""),
            artifacts=body.get("artifacts") if isinstance(body.get("artifacts"), dict) else None,
            tenant_id=str(auth.tenant_id or "default"),
            actor=str(auth.actor_id or "admin"),
            requester_actor_id=str(auth.actor_id or "admin"),
            source_workflow_id=str(body.get("source_workflow_id") or "") or None,
        )
        return _json(result)
    except ValueError as exc:
        return _json({"error": str(exc)}, 400)
    except Exception as exc:
        return _json({"error": str(exc)}, 400)


async def admin_programs_patch(request: Request) -> Response:
    try:
        _check_origin(request)
        body = await request.json()
        auth = _auth(request, body if isinstance(body, dict) else {})
    except AuthError as exc:
        return _json({"error": str(exc)}, exc.status)
    except Exception:
        return _json({"error": "invalid json"}, 400)
    if not isinstance(body, dict):
        body = {}
    program_id = request.path_params["id"]
    try:
        payload, permission = _program_mutation_gate(program_id, auth)
        _require_admin(get_runtime(), auth, permission)
        if payload is None:
            raise _NotInTenant("program not found")
        _require_program_level(program_id, auth, "admin", route="patch")
    except AuthError as exc:
        return _json({"error": str(exc)}, exc.status)
    except _NotInTenant as exc:
        return _json({"error": str(exc)}, 404)
    except ProgramAccessDenied as exc:
        return _json({"error": str(exc)}, exc.status)
    try:
        result = get_memory_client().patch_program(
            program_id,
            tenant_id=str(auth.tenant_id or "default"),
            project_id=body.get("project_id"),
            project_id_source=body.get("project_id_source") or ("user" if "project_id" in body else None),
            excluded_from_autoshare=body.get("excluded_from_autoshare"),
            actor=str(auth.actor_id or "admin"),
        )
        from ts_harness.workflows.program_brief import attach_related_program_context

        program = (result or {}).get("program") or {}
        attach_related_program_context(
            get_memory_client(),
            program_id=program_id,
            tenant_id=str(auth.tenant_id or "default"),
            project_id=program.get("project_id") if "project_id" not in body else body.get("project_id"),
            actor=str(auth.actor_id or "admin"),
        )
        return _json(result)
    except ValueError as exc:
        return _json({"error": str(exc)}, 400)
    except Exception as exc:
        return _json({"error": str(exc)}, 400)


async def admin_programs_department_memory(request: Request) -> Response:
    try:
        _check_origin(request)
        body = await _json_object_body(request)
        auth = _auth(request, body)
        runtime = get_runtime()
        _require_admin(runtime, auth, "promote_department")
    except AuthError as exc:
        return _json({"error": str(exc)}, exc.status)
    except _BadJsonBody as exc:
        return _json({"error": str(exc)}, 400)
    except Exception:
        return _json({"error": "invalid json"}, 400)
    brief_id = str(body.get("brief_id") or "").strip()
    if not brief_id:
        return _json({"error": "brief_id is required"}, 400)
    program_id = request.path_params["id"]
    try:
        payload = _program_for_tenant(get_memory_client(), program_id, auth)
        _require_program_level(program_id, auth, "write", route="department_memory")
    except _NotInTenant as exc:
        return _json({"error": str(exc)}, 404)
    except ProgramAccessDenied as exc:
        return _json({"error": str(exc)}, exc.status)
    program = payload.get("program") if isinstance(payload.get("program"), dict) else payload
    from ts_harness.policy.permissions import department_for_email

    caller_department = department_for_email(
        getattr(runtime, "config", None), getattr(auth, "email", None)
    )
    program_department = str((program or {}).get("department") or "").strip().lower()
    if not caller_department or caller_department != program_department:
        return _json({"error": "department mismatch"}, 403)
    try:
        result = get_memory_client().promote_department_memory(
            program_id,
            brief_id=brief_id,
            tenant_id=str(auth.tenant_id or "default"),
            actor=str(auth.actor_id or "admin"),
        )
        return _json(result)
    except Exception as exc:
        text = str(exc)
        if "brief not found" in text:
            return _json({"error": "brief not found"}, 404)
        return _json({"error": text}, 400)


async def admin_programs_link(request: Request) -> Response:
    try:
        _check_origin(request)
        body = await request.json()
        auth = _auth(request, body if isinstance(body, dict) else {})
    except AuthError as exc:
        return _json({"error": str(exc)}, exc.status)
    except Exception:
        return _json({"error": "invalid json"}, 400)
    if not isinstance(body, dict):
        body = {}
    program_id = request.path_params["id"]
    to_program_id = str(body.get("to_program_id") or "").strip()
    if not to_program_id:
        return _json({"error": "to_program_id is required"}, 400)
    try:
        payload, permission = _program_mutation_gate(program_id, auth)
        _require_admin(get_runtime(), auth, permission)
        if payload is None:
            raise _NotInTenant("program not found")
        _require_program_level(program_id, auth, "admin", route="link")
        _program_for_tenant(get_memory_client(), to_program_id, auth)
        _require_program_level(to_program_id, auth, "read", route="link")
    except AuthError as exc:
        return _json({"error": str(exc)}, exc.status)
    except _NotInTenant as exc:
        return _json({"error": str(exc)}, 404)
    except ProgramAccessDenied as exc:
        return _json({"error": str(exc)}, exc.status)
    try:
        result = get_memory_client().create_program_link(
            program_id,
            to_program_id=to_program_id,
            tenant_id=str(auth.tenant_id or "default"),
            actor=str(auth.actor_id or "admin"),
        )
        from ts_harness.workflows.program_brief import rebuild_related_program_context

        rebuild_related_program_context(
            get_memory_client(),
            program_id=program_id,
            tenant_id=str(auth.tenant_id or "default"),
            actor=str(auth.actor_id or "admin"),
        )
        return _json(result)
    except ValueError as exc:
        return _json({"error": str(exc)}, 400)
    except Exception as exc:
        return _json({"error": str(exc)}, 400)


async def admin_programs_unlink(request: Request) -> Response:
    try:
        _check_origin(request)
        auth = _auth(request, {})
    except AuthError as exc:
        return _json({"error": str(exc)}, exc.status)
    program_id = request.path_params["id"]
    to_program_id = request.path_params["to_id"]
    try:
        payload, permission = _program_mutation_gate(program_id, auth)
        _require_admin(get_runtime(), auth, permission)
        if payload is None:
            raise _NotInTenant("program not found")
        _require_program_level(program_id, auth, "admin", route="unlink")
    except AuthError as exc:
        return _json({"error": str(exc)}, exc.status)
    except _NotInTenant as exc:
        return _json({"error": str(exc)}, 404)
    except ProgramAccessDenied as exc:
        return _json({"error": str(exc)}, exc.status)
    try:
        result = get_memory_client().delete_program_link(
            program_id,
            to_program_id,
            tenant_id=str(auth.tenant_id or "default"),
            actor=str(auth.actor_id or "admin"),
        )
        from ts_harness.workflows.program_brief import rebuild_related_program_context

        rebuild_related_program_context(
            get_memory_client(),
            program_id=program_id,
            tenant_id=str(auth.tenant_id or "default"),
            actor=str(auth.actor_id or "admin"),
        )
        return _json(result)
    except ValueError as exc:
        return _json({"error": str(exc)}, 400)
    except Exception as exc:
        return _json({"error": str(exc)}, 400)


async def admin_programs_cancel(request: Request) -> Response:
    try:
        _check_origin(request)
        body = await request.json()
        auth = _auth(request, body if isinstance(body, dict) else {})
    except AuthError as exc:
        return _json({"error": str(exc)}, exc.status)
    except Exception:
        return _json({"error": "invalid json"}, 400)
    program_id = request.path_params["id"]
    actor = str(auth.actor_id or "admin")
    reason = str((body or {}).get("reason") or "")
    memory = get_memory_client()
    try:
        payload, permission = _program_mutation_gate(program_id, auth)
        _require_admin(get_runtime(), auth, permission)
        if payload is None:
            raise _NotInTenant("program not found")
        _require_program_level(program_id, auth, "admin", route="cancel", memory=memory)
    except AuthError as exc:
        return _json({"error": str(exc)}, exc.status)
    except _NotInTenant as exc:
        return _json({"error": str(exc)}, 404)
    except ProgramAccessDenied as exc:
        return _json({"error": str(exc)}, exc.status)
    try:
        result = memory.cancel_program(program_id, actor=actor, reason=reason)
    except Exception as exc:
        return _json({"error": str(exc)}, 400)
    try:
        from ts_harness.workflows.program_compensation import compensate_cancelled_program

        compensation = await asyncio.to_thread(
            compensate_cancelled_program,
            memory,
            program_id,
            reason=reason,
            actor=actor,
            defaults=dict(getattr(get_runtime().config, "program_defaults", None) or {}),
        )
        result = {**result, "compensation": {"status": compensation["status"], "actions": compensation["actions"]}}
    except Exception as exc:  # noqa: BLE001
        result = {**result, "compensation": {"status": "failed", "error": str(exc)}}
    return _json(result)


async def admin_programs_access_get(request: Request) -> Response:
    try:
        _check_origin(request)
        auth = _auth(request, {})
        _require_admin(get_runtime(), auth, "view")
    except AuthError as exc:
        return _json({"error": str(exc)}, exc.status)
    program_id = request.path_params["id"]
    memory = get_memory_client()
    try:
        _program_for_tenant(memory, program_id, auth)
        access = _require_program_level(program_id, auth, "read", route="access_get", memory=memory)
        return _json({**memory.list_program_access(program_id), "access_level": _effective_level(access)})
    except _NotInTenant as exc:
        return _json({"error": str(exc)}, 404)
    except ProgramAccessDenied as exc:
        return _json({"error": str(exc)}, exc.status)
    except Exception as exc:  # noqa: BLE001
        return _json({"error": str(exc)}, 502)


def _shared_access_json(result: dict[str, Any]) -> Response:
    return _json({**result, "access_level": "admin"})


async def _share_gate(request: Request, body: dict[str, Any], route: str) -> tuple[Any, str] | Response:
    try:
        _check_origin(request)
        auth = _auth(request, body)
        _require_admin(get_runtime(), auth, "view")
    except AuthError as exc:
        return _json({"error": str(exc)}, exc.status)
    program_id = request.path_params["id"]
    try:
        _program_for_tenant(get_memory_client(), program_id, auth)
        _require_program_level(program_id, auth, "admin", route=route)
    except _NotInTenant as exc:
        return _json({"error": str(exc)}, 404)
    except ProgramAccessDenied as exc:
        return _json({"error": str(exc)}, exc.status)
    return auth, program_id


async def admin_programs_access_grant(request: Request) -> Response:
    try:
        body = await _json_object_body(request)
    except _BadJsonBody as exc:
        return _json({"error": str(exc)}, 400)
    except Exception:
        return _json({"error": "invalid json"}, 400)
    gate = await _share_gate(request, body, "access_grant")
    if isinstance(gate, Response):
        return gate
    auth, program_id = gate
    try:
        return _shared_access_json(
            get_memory_client().grant_program_access(
                program_id,
                principal_type=str(body.get("principal_type") or ""),
                principal_id=str(body.get("principal_id") or ""),
                level=str(body.get("level") or ""),
                actor=str(auth.actor_id or "admin"),
            )
        )
    except Exception as exc:  # noqa: BLE001
        return _json({"error": str(exc)}, 400)


async def admin_programs_access_revoke(request: Request) -> Response:
    gate = await _share_gate(request, {}, "access_revoke")
    if isinstance(gate, Response):
        return gate
    auth, program_id = gate
    try:
        return _shared_access_json(
            get_memory_client().revoke_program_access(
                program_id,
                principal_type=request.path_params["principal_type"],
                principal_id=request.path_params["principal_id"],
                actor=str(auth.actor_id or "admin"),
            )
        )
    except Exception as exc:  # noqa: BLE001
        return _json({"error": str(exc)}, 400)


async def admin_programs_visibility(request: Request) -> Response:
    try:
        body = await _json_object_body(request)
    except _BadJsonBody as exc:
        return _json({"error": str(exc)}, 400)
    except Exception:
        return _json({"error": "invalid json"}, 400)
    gate = await _share_gate(request, body, "visibility")
    if isinstance(gate, Response):
        return gate
    auth, program_id = gate
    try:
        return _shared_access_json(
            get_memory_client().set_program_visibility(
                program_id,
                visibility=str(body.get("visibility") or ""),
                actor=str(auth.actor_id or "admin"),
            )
        )
    except Exception as exc:  # noqa: BLE001
        return _json({"error": str(exc)}, 400)


async def admin_directory_search(request: Request) -> Response:
    try:
        _check_origin(request)
        auth = _auth(request, {})
        _require_admin(get_runtime(), auth, "view")
    except AuthError as exc:
        return _json({"error": str(exc)}, exc.status)
    try:
        limit = int(request.query_params.get("limit") or "20")
    except ValueError:
        return _json({"error": "invalid limit"}, 400)
    try:
        return _json(
            await asyncio.to_thread(
                get_memory_client().directory_search,
                tenant_id=str(auth.tenant_id or "default"),
                q=request.query_params.get("q") or "",
                limit=limit,
            )
        )
    except Exception as exc:  # noqa: BLE001
        return _json({"error": str(exc)}, 502)


async def admin_workflows_get(request: Request) -> Response:
    try:
        _check_origin(request)
        auth = _auth(request, {})
        _require_admin(get_runtime(), auth, "view")
    except AuthError as exc:
        return _json({"error": str(exc)}, exc.status)
    workflow_id = request.path_params["id"]
    try:
        payload = get_memory_client().get_workflow_tasks(workflow_id)
    except Exception as exc:
        return _json({"error": str(exc)}, 404)
    tenant = str(auth.tenant_id or "default")
    tasks = [task for task in (payload or {}).get("tasks") or [] if isinstance(task, dict)]
    if any(str(task.get("tenant_id") or "default") != tenant for task in tasks):
        return _json({"error": "workflow not found"}, 404)
    if tasks and tasks[0].get("id"):
        # A workflow of a program needs read access to that program, like the program routes.
        try:
            _require_task_program_level(str(tasks[0]["id"]), auth, "read", route="workflow_get")
        except ProgramAccessDenied as exc:
            return _json({"error": str(exc)}, exc.status)
    return _json(payload)


def _require_task_in_tenant(task_id: str, auth: Any) -> None:
    """Raise ``_NotInTenant`` unless the task's workflow belongs to the caller's tenant.

    The program check below skips service callers, ``TS_HARNESS_PROGRAM_ACCESS=off`` and
    tasks outside a program, and the engine approval path does not pass a tenant to the
    memory API, so this check is what keeps a gate decision inside the caller's tenant.
    """
    memory = get_memory_client()
    try:
        workflow_id = str((memory.task_program(task_id) or {}).get("workflow_id") or "")
        workflow = (memory.get_workflow(workflow_id) or {}).get("workflow") or {} if workflow_id else {}
    except Exception as exc:  # noqa: BLE001
        raise _NotInTenant("task not found") from exc
    if not workflow or str(workflow.get("tenant_id") or "default") != str(auth.tenant_id or "default"):
        raise _NotInTenant("task not found")


def _require_task_program_level(task_id: str, auth: Any, need: str, *, route: str) -> None:
    """Gate actions need *need* on the task's program; tasks outside programs only need the permission."""
    from ts_harness.gateway.program_access import access_mode, actor_context

    actor = actor_context(auth)
    if actor is None or access_mode() == "off":
        return
    memory = get_memory_client()
    try:
        program_id = (memory.task_program(task_id) or {}).get("program_id")
    except Exception as exc:  # noqa: BLE001
        if access_mode() == "enforce":
            raise ProgramAccessDenied("task not found", 404) from exc
        return
    if program_id:
        _require_program_level(str(program_id), auth, need, route=route, memory=memory)


def _auth_decision_fields(auth: Any, body: Any) -> dict[str, Any]:
    from ts_harness.workflows.decisions import roles_for_email

    email = str(getattr(auth, "email", None) or "").strip().lower() or None
    roles = {str(role).strip().lower() for role in (getattr(auth, "roles", None) or []) if str(role).strip()}
    roles.update(roles_for_email(email))
    fields: dict[str, Any] = {}
    if email:
        fields["actor_email"] = email
    if roles:
        fields["actor_roles"] = sorted(roles)
    from ts_harness.policy.permissions import actor_permissions

    try:
        from ts_harness.gateway.server import get_runtime

        granted = actor_permissions(auth, get_runtime().config)
    except Exception:
        granted = set()
    if granted:
        fields["actor_permissions"] = sorted(granted)
    reason = str((body or {}).get("reason") or "").strip() if isinstance(body, dict) else ""
    if reason:
        fields["reason"] = reason
    return fields


def _gate_decided(task_id: str) -> str:
    """``approved`` when ``task_id`` is an approval gate already approved, else ""."""
    try:
        memory = get_memory_client()
        workflow_id = str((memory.task_program(task_id) or {}).get("workflow_id") or "")
        tasks = (memory.get_workflow_tasks(workflow_id) or {}).get("tasks") or [] if workflow_id else []
    except Exception:  # noqa: BLE001 - the approval below reports any real problem
        return ""
    task = next((item for item in tasks if isinstance(item, dict) and str(item.get("id")) == str(task_id)), None)
    status = str((task or {}).get("approval_status") or "")
    # Only an approved gate: a rejected one can still be approved through memory, as before.
    return status if task and task.get("approval_required") and status == "approved" else ""


def _engine_gate(task_id: str) -> tuple[str, dict[str, Any]] | None:
    """``(workflow_id, task)`` when the workflow engine should decide this approval gate.

    The console used to approve in the memory API only, which skipped the gate's hooks and,
    for a workflow's last step (``approve_prd``), the program phase completion: the program kept
    neither the approved PRD nor its design references and could not continue.
    """
    from ts_harness.workflows.engine import hook_engine_enabled

    if not hook_engine_enabled():
        return None
    memory = get_memory_client()
    workflow_id = str((memory.task_program(task_id) or {}).get("workflow_id") or "")
    if not workflow_id:
        return None
    tasks = (memory.get_workflow_tasks(workflow_id) or {}).get("tasks") or []
    task = next((item for item in tasks if str(item.get("id")) == str(task_id)), None)
    if not task or not task.get("approval_required") or str(task.get("approval_status") or "") != "pending":
        return None
    return workflow_id, task


async def admin_workflows_gate_review(request: Request) -> Response:
    """What gate ``task_id`` asks to approve: the documents before it, or the release it promotes."""
    try:
        _check_origin(request)
        auth = _auth(request, {})
        _require_admin(get_runtime(), auth, "view")
    except AuthError as exc:
        return _json({"error": str(exc)}, exc.status)
    task_id = str(request.query_params.get("task_id") or "").strip()
    if not task_id:
        return _json({"error": "task_id is required"}, 400)
    from ts_harness.workflows.gate_review import gate_review

    memory = get_memory_client()
    try:
        program_id = str((memory.task_program(task_id) or {}).get("program_id") or "")
        if not program_id:
            return _json({"error": "gate not found"}, 404)
        _program_for_tenant(memory, program_id, auth)
        _require_program_level(program_id, auth, "read", route="status", memory=memory)
        review = gate_review(memory, task_id)
    except ProgramAccessDenied as exc:
        return _json({"error": str(exc)}, exc.status)
    except Exception:
        return _json({"error": "gate not found"}, 404)
    if review is None:
        return _json({"error": "gate not found"}, 404)
    return _json({**review, "program_id": program_id})


async def admin_workflows_approve(request: Request) -> Response:
    try:
        _check_origin(request)
        body = await request.json()
        auth = _auth(request, body if isinstance(body, dict) else {})
        _require_admin(get_runtime(), auth, "approve_gate")
    except AuthError as exc:
        return _json({"error": str(exc)}, exc.status)
    except Exception:
        return _json({"error": "invalid json"}, 400)
    task_id = str((body or {}).get("id") or (body or {}).get("task_id") or "")
    if not task_id:
        return _json({"error": "id is required"}, 400)
    try:
        _require_task_in_tenant(task_id, auth)
        _require_task_program_level(task_id, auth, "approve", route="approve")
    except _NotInTenant as exc:
        return _json({"error": str(exc)}, 404)
    except ProgramAccessDenied as exc:
        return _json({"error": str(exc)}, exc.status)
    try:
        decision = _auth_decision_fields(auth, body)
        actor = str(auth.actor_id or "admin")
        tenant_id = str(auth.tenant_id or "default")
        decided = _gate_decided(task_id)
        if decided:
            # A second click on a gate someone (or this click's first try) already decided.
            return _json({"status": "already_decided", "task_id": task_id, "approval_status": decided})
        gate = _engine_gate(task_id)
        if gate is not None:
            # Same path as a chat approval: the gate's hooks run (for example mark_prd_approved)
            # and, when it is the workflow's last step, the program phase completes.
            workflow_id, task = gate
            return _json(
                get_workflow_engine().handle_approve(
                    workflow_id=workflow_id, gate_task=task, actor=actor, tenant_id=tenant_id, decision=decision,
                    reply_text=str((body or {}).get("comments") or ""),
                )
            )
        return _json(get_memory_client().approve_task(task_id, actor=actor, tenant_id=tenant_id, **decision))
    except Exception as exc:
        return _json({"error": str(exc)}, 400)


async def admin_workflows_reject(request: Request) -> Response:
    try:
        _check_origin(request)
        body = await request.json()
        auth = _auth(request, body if isinstance(body, dict) else {})
        _require_admin(get_runtime(), auth, "approve_gate")
    except AuthError as exc:
        return _json({"error": str(exc)}, exc.status)
    except Exception:
        return _json({"error": "invalid json"}, 400)
    task_id = str((body or {}).get("id") or (body or {}).get("task_id") or "")
    if not task_id:
        return _json({"error": "id is required"}, 400)
    try:
        _require_task_in_tenant(task_id, auth)
        _require_task_program_level(task_id, auth, "approve", route="reject")
    except _NotInTenant as exc:
        return _json({"error": str(exc)}, 404)
    except ProgramAccessDenied as exc:
        return _json({"error": str(exc)}, exc.status)
    try:
        decision = _auth_decision_fields(auth, body)
        actor = str(auth.actor_id or "admin")
        tenant_id = str(auth.tenant_id or "default")
        gate = _engine_gate(task_id)
        if gate is not None:
            # Same path as a chat rejection: on_reject hooks run (for example a PRD revision).
            workflow_id, task = gate
            comments = str((body or {}).get("comments") or decision.get("reason") or "rejected in the console")
            return _json(
                get_workflow_engine().handle_reject(
                    workflow_id=workflow_id, gate_task=task, comments=comments, actor=actor,
                    tenant_id=tenant_id, decision=decision,
                )
            )
        return _json(get_memory_client().reject_task(task_id, actor=actor, tenant_id=tenant_id, **decision))
    except Exception as exc:
        return _json({"error": str(exc)}, 400)


def _decision_actor(auth: Any) -> str:
    """Who decided, by email when the sign-in has one (it names them in chat, on the PR and in
    the ticket story), else their actor id."""
    email = getattr(auth, "email", None)
    if isinstance(email, str) and email.strip():
        return email.strip().lower()
    return str(auth.actor_id or "admin")


async def admin_workflows_decide(request: Request) -> Response:
    """Revise again, accept, or stop a step parked for a human decision."""
    try:
        _check_origin(request)
        body = await request.json()
        auth = _auth(request, body if isinstance(body, dict) else {})
        _require_admin(get_runtime(), auth, "approve_gate")
    except AuthError as exc:
        return _json({"error": str(exc)}, exc.status)
    except Exception:
        return _json({"error": "invalid json"}, 400)
    body = body if isinstance(body, dict) else {}
    workflow_id = str(body.get("workflow_id") or "").strip()
    task_id = str(body.get("task_id") or "").strip()
    action = str(body.get("action") or "").strip()
    if not workflow_id or not task_id or not action:
        return _json({"error": "workflow_id, task_id and action are required"}, 400)
    tenant_id = str(auth.tenant_id or "default")
    try:
        workflow = get_memory_client().get_workflow(workflow_id).get("workflow") or {}
    except Exception:
        workflow = {}
    if not workflow or str(workflow.get("tenant_id") or "default") != tenant_id:
        return _json({"error": "workflow not found"}, 404)
    try:
        _require_task_program_level(task_id, auth, "approve", route="decide")
    except ProgramAccessDenied as exc:
        return _json({"error": str(exc)}, exc.status)
    try:
        result = get_workflow_engine().decide_blocked_step(
            workflow_id,
            task_id,
            action,
            # The person's email names them in chat, on the PR and in the ticket story.
            actor=_decision_actor(auth),
            guidance=str(body.get("guidance") or ""),
            tenant_id=tenant_id,
        )
    except ValueError as exc:
        return _json({"error": str(exc)}, 409)
    except Exception as exc:  # noqa: BLE001
        log_event("admin_workflow_decide_error", workflow_id=workflow_id, task_id=task_id, error=str(exc))
        return _json({"error": str(exc)}, 500)
    return _json(result)


def _amendable_workflow(workflow_id: str, auth: Any, *, route: str) -> tuple[dict[str, Any] | None, Response | None]:
    """The workflow record when the caller may amend its work order, else the error response."""
    tenant_id = str(auth.tenant_id or "default")
    try:
        payload = get_memory_client().get_workflow(workflow_id) or {}
    except Exception:
        payload = {}
    workflow = payload.get("workflow") or {}
    if not workflow or str(workflow.get("tenant_id") or "default") != tenant_id:
        return None, _json({"error": "workflow not found"}, 404)
    tasks = list(payload.get("tasks") or [])
    if tasks:
        try:
            # The same program check as a decision on the ticket's steps.
            _require_task_program_level(str(tasks[0].get("id") or ""), auth, "approve", route=route)
        except ProgramAccessDenied as exc:
            return None, _json({"error": str(exc)}, exc.status)
    return payload, None


async def admin_workflows_amend(request: Request) -> Response:
    """Append a ``## Scope amendment`` to a running ticket's work order (see workflows/work_order_amendments.py)."""
    try:
        _check_origin(request)
        body = await request.json()
        auth = _auth(request, body if isinstance(body, dict) else {})
        _require_admin(get_runtime(), auth, "approve_gate")
    except AuthError as exc:
        return _json({"error": str(exc)}, exc.status)
    except Exception:
        return _json({"error": "invalid json"}, 400)
    body = body if isinstance(body, dict) else {}
    workflow_id = str(body.get("workflow_id") or "").strip()
    text = str(body.get("text") or "").strip()
    if not workflow_id or not text:
        return _json({"error": "workflow_id and text are required"}, 400)
    _payload, denied = _amendable_workflow(workflow_id, auth, route="amend")
    if denied is not None:
        return denied
    from ts_harness.workflows import work_order_amendments as amendments

    actor = _decision_actor(auth)
    tenant_id = str(auth.tenant_id or "default")
    try:
        result = amendments.amend_work_order(
            get_memory_client(), workflow_id, text, person=actor, actor=actor, source="console",
        )
    except amendments.AmendmentError as exc:
        return _json({"error": str(exc)}, 409)
    except Exception as exc:  # noqa: BLE001
        log_event("admin_workflow_amend_error", workflow_id=workflow_id, error=str(exc))
        return _json({"error": str(exc)}, 500)
    pr_url = ""
    try:
        pr_url = amendments.workflow_pr_url(list((_payload or {}).get("tasks") or []))
    except Exception:  # noqa: BLE001
        pr_url = ""
    result["acknowledged"] = amendments.acknowledge(
        workflow_id, amendments.acknowledgement(result), pr_url=pr_url, tenant_id=tenant_id, actor=actor,
    )
    log_event("admin_workflow_amended", workflow_id=workflow_id, actor=actor)
    return _json(result)


def _pause_scope_target(body: dict[str, Any], auth: Any, *, route: str) -> tuple[str, dict[str, Any] | None, Response | None]:
    """``(scope, target, error response)`` for a pause or resume, after the permission checks.

    Ticket and queue (a workflow) and program pauses need ``approve_gate`` and approve access to
    the program, like any other decision on its tickets; the global pause needs an admin.
    """
    from ts_harness.gateway import pause_bff
    from ts_harness.workflows import pause

    try:
        scope = pause.scope_name(str(body.get("scope") or ""))
    except pause.PauseError as exc:
        return "", None, _json({"error": str(exc)}, 400)
    runtime = get_runtime()
    tenant_id = str(auth.tenant_id or "default")
    try:
        if scope == "global":
            _require_admin(runtime, auth, "edit_config")
            return scope, {"target_id": "", "label": "", "kind": "global"}, None
        _require_admin(runtime, auth, "approve_gate")
    except AuthError as exc:
        return scope, None, _json({"error": str(exc)}, exc.status)
    memory = get_memory_client()
    try:
        if scope == "program":
            program_id = str(body.get("program_id") or body.get("target_id") or "").strip()
            if not program_id:
                return scope, None, _json({"error": "program_id is required"}, 400)
            target = pause_bff.program_target(memory, program_id, tenant_id=tenant_id)
            _require_program_level(target["program_id"], auth, "approve", route=route, memory=memory)
            return scope, target, None
        workflow_id = str(body.get("workflow_id") or body.get("target_id") or "").strip()
        if not workflow_id:
            return scope, None, _json({"error": "workflow_id is required"}, 400)
        target = pause_bff.ticket_target(memory, workflow_id, tenant_id=tenant_id)
        if target.get("task_id"):
            _require_task_program_level(str(target["task_id"]), auth, "approve", route=route)
        return scope, target, None
    except pause_bff.TargetNotFound as exc:
        return scope, None, _json({"error": str(exc)}, 404)
    except ProgramAccessDenied as exc:
        return scope, None, _json({"error": str(exc)}, exc.status)


async def _admin_pause_action(body: Any, auth: Any, action: str) -> Response:
    """Pause or resume after sign-in; ``_pause_scope_target`` checks the scope's own permission."""
    body = body if isinstance(body, dict) else {}
    scope, target, denied = _pause_scope_target(body, auth, route=action)
    if denied is not None:
        return denied
    from ts_harness.gateway import pause_bff
    from ts_harness.workflows import pause

    if action == "pause" and scope == "ticket" and (target or {}).get("status") not in {"", "running", "blocked"}:
        return _json({"error": f"{(target or {}).get('label') or 'the ticket'} is not running"}, 409)
    actor = _decision_actor(auth)
    tenant_id = str(auth.tenant_id or "default")
    try:
        result = pause_bff.apply(get_memory_client(), action, scope, target, actor=actor, tenant_id=tenant_id,
                                 reason=str(body.get("reason") or ""))
    except pause.PauseError as exc:
        return _json({"error": str(exc)}, 400)
    except Exception as exc:  # noqa: BLE001
        log_event("admin_pause_error", action=action, scope=scope, error=str(exc))
        return _json({"error": str(exc)}, 500)
    get_runtime().audit.append(
        tenant_id=tenant_id,
        action_type=f"coding_{'paused' if action == 'pause' else 'resumed'}",
        actor_id=auth.actor_id,
        payload=pause_bff.audit_payload(result, actor=actor, source="console"),
    )
    log_event(f"admin_coding_{action}", scope=scope, target_id=result.get("target_id"), status=result.get("status"), actor=actor)
    return _json({**result, "message": pause_bff.message(result)})


async def admin_pause(request: Request) -> Response:
    """Pause coding for a ticket or ticket queue (``workflow_id``), a program, or everything."""
    try:
        _check_origin(request)
        body = await request.json()
        auth = _auth(request, body if isinstance(body, dict) else {})
        _require_admin(get_runtime(), auth, "view")
    except AuthError as exc:
        return _json({"error": str(exc)}, exc.status)
    except Exception:
        return _json({"error": "invalid json"}, 400)
    return await _admin_pause_action(body, auth, "pause")


async def admin_resume(request: Request) -> Response:
    """Resume what a pause held; a no-op with a clear message when nothing was paused."""
    try:
        _check_origin(request)
        body = await request.json()
        auth = _auth(request, body if isinstance(body, dict) else {})
        _require_admin(get_runtime(), auth, "view")
    except AuthError as exc:
        return _json({"error": str(exc)}, exc.status)
    except Exception:
        return _json({"error": "invalid json"}, 400)
    return await _admin_pause_action(body, auth, "resume")


async def admin_self_checks(request: Request) -> Response:
    """The latest harness self-check results (status, summary, last violation per check) for System → Health."""
    try:
        _check_origin(request)
        auth = _auth(request, {})
        _require_admin(get_runtime(), auth, "view")
    except AuthError as exc:
        return _json({"error": str(exc)}, exc.status)
    from ts_harness.self_checks import CHECKS, latest_results

    latest = await asyncio.to_thread(latest_results)
    stored = {str(item.get("id")): item for item in latest.get("checks") or [] if isinstance(item, dict)}
    checks = []
    for check_id, title in CHECKS:
        item = stored.get(check_id) or {}
        # Summaries are counts only; evidence (ticket keys, workflow ids) stays out of the console,
        # which shows tickets only to people who can read their program.
        checks.append(
            {
                "id": check_id,
                "title": title,
                "status": str(item.get("status") or "pending"),
                "summary": str(item.get("summary") or "Not run yet."),
                "last_violation": item.get("last_violation") if isinstance(item.get("last_violation"), dict) else None,
            }
        )
    return _json({"checked_at": latest.get("checked_at"), "checks": checks})


async def admin_pause_state(request: Request) -> Response:
    """Every pause (global, programs, tickets) and the steps they hold, for the programs the caller can read."""
    try:
        _check_origin(request)
        auth = _auth(request, {})
        runtime = get_runtime()
        _require_admin(runtime, auth, "view")
    except AuthError as exc:
        return _json({"error": str(exc)}, exc.status)
    from ts_harness.gateway.admin_bff import is_admin
    from ts_harness.workflows import pause

    memory = get_memory_client()
    readable: dict[str, bool] = {}

    def allowed(program_id: str) -> bool:
        if not program_id:
            return True
        if program_id not in readable:
            try:
                _require_program_level(program_id, auth, "read", route="pause_state", memory=memory)
                readable[program_id] = True
            except Exception:  # noqa: BLE001 - not readable: left out
                readable[program_id] = False
        return readable[program_id]

    try:
        state = pause.forget_finished(memory, pause.read_state(memory, strict=True))
    except Exception as exc:  # noqa: BLE001
        return _json({"error": f"pause state unavailable: {exc}"}, 503)
    tenant_id = str(auth.tenant_id or "default")
    held = [t for t in pause.held_tasks(memory, tenant_id=tenant_id) if allowed(str(t.get("program_id") or ""))]
    payload = pause.view(state, held)
    payload["programs"] = [p for p in payload["programs"] if allowed(str(p.get("program_id") or ""))]
    payload["workflows"] = [w for w in payload["workflows"] if allowed(str(w.get("program_id") or ""))]
    payload["can_pause_global"] = is_admin(auth, runtime)
    return _json(payload)


async def admin_workflow_amendments(request: Request) -> Response:
    """The work order's original text and every amendment, oldest first."""
    try:
        _check_origin(request)
        auth = _auth(request, {})
        _require_admin(get_runtime(), auth, "view")
    except AuthError as exc:
        return _json({"error": str(exc)}, exc.status)
    workflow_id = str(request.path_params.get("workflow_id") or "")
    tenant_id = str(auth.tenant_id or "default")
    try:
        payload = get_memory_client().get_workflow(workflow_id) or {}
    except Exception:
        payload = {}
    workflow = payload.get("workflow") or {}
    if not workflow or str(workflow.get("tenant_id") or "default") != tenant_id:
        return _json({"error": "workflow not found"}, 404)
    tasks = list(payload.get("tasks") or [])
    if tasks:
        try:
            _require_task_program_level(str(tasks[0].get("id") or ""), auth, "read", route="amendments")
        except ProgramAccessDenied as exc:
            return _json({"error": str(exc)}, exc.status)
    from ts_harness.workflows.work_order_amendments import amendment_history

    try:
        return _json(amendment_history(get_memory_client(), workflow_id))
    except Exception as exc:  # noqa: BLE001
        return _json({"error": str(exc)}, 500)


# ── Workflow definition admin BFF ─────────────────────────────────────────────


async def admin_workflow_definitions_list(request: Request) -> Response:
    try:
        _check_origin(request)
        auth = _auth(request, {})
        runtime = get_runtime()
        _require_admin(runtime, auth, "view")
    except AuthError as exc:
        return _json({"error": str(exc)}, exc.status)
    from ts_harness.gateway.workflow_definitions_bff import (
        list_workflow_definitions_admin,
    )

    try:
        return _json(list_workflow_definitions_admin(runtime))
    except Exception as exc:
        log_event("admin_workflow_definitions_list_error", error=str(exc))
        return _json({"error": str(exc)}, 500)


async def admin_workflow_definitions_catalog(request: Request) -> Response:
    try:
        _check_origin(request)
        auth = _auth(request, {})
        runtime = get_runtime()
        _require_admin(runtime, auth, "view")
    except AuthError as exc:
        return _json({"error": str(exc)}, exc.status)
    from ts_harness.gateway.workflow_definitions_bff import (
        workflow_definition_catalog_admin,
    )

    try:
        return _json(workflow_definition_catalog_admin(runtime))
    except Exception as exc:
        log_event("admin_workflow_definitions_catalog_error", error=str(exc))
        return _json({"error": str(exc)}, 500)


async def admin_workflow_definitions_get(request: Request) -> Response:
    try:
        _check_origin(request)
        auth = _auth(request, {})
        runtime = get_runtime()
        _require_admin(runtime, auth, "view")
    except AuthError as exc:
        return _json({"error": str(exc)}, exc.status)
    from ts_harness.gateway.workflow_definitions_bff import (
        get_workflow_definition_admin,
    )

    try:
        return _json(get_workflow_definition_admin(request.path_params["workflow_type"]))
    except FileNotFoundError as exc:
        return _json({"error": str(exc)}, 404)
    except ValueError as exc:
        return _json({"error": str(exc)}, 400)


async def admin_workflow_definition_drafts_create(request: Request) -> Response:
    try:
        _check_origin(request)
        body = await _json_object_body(request)
        auth = _auth(request, body)
        runtime = get_runtime()
        _require_admin(runtime, auth)
    except AuthError as exc:
        return _json({"error": str(exc)}, exc.status)
    except _BadJsonBody as exc:
        return _json({"error": str(exc)}, 400)
    except Exception:
        return _json({"error": "invalid json"}, 400)
    from ts_harness.gateway.workflow_definitions_bff import (
        create_workflow_definition_draft_admin,
    )

    try:
        result = create_workflow_definition_draft_admin(runtime, auth, body)
        runtime.audit.append(
            tenant_id=auth.tenant_id,
            action_type="workflow_definition_draft_created",
            actor_id=auth.actor_id,
            payload=result["draft"],
        )
        return _json(result, status=201)
    except ValueError as exc:
        return _json({"error": str(exc)}, 400)


async def admin_workflow_definition_drafts_get(request: Request) -> Response:
    try:
        _check_origin(request)
        auth = _auth(request, {})
        runtime = get_runtime()
        _require_admin(runtime, auth, "view")
    except AuthError as exc:
        return _json({"error": str(exc)}, exc.status)
    from ts_harness.gateway.workflow_definitions_bff import (
        get_workflow_definition_draft_admin,
    )

    try:
        return _json(get_workflow_definition_draft_admin(request.path_params["draft_id"]))
    except FileNotFoundError as exc:
        return _json({"error": str(exc)}, 404)
    except ValueError as exc:
        return _json({"error": str(exc)}, 400)


async def admin_workflow_definition_drafts_update(request: Request) -> Response:
    try:
        _check_origin(request)
        body = await _json_object_body(request)
        auth = _auth(request, body)
        runtime = get_runtime()
        _require_admin(runtime, auth)
    except AuthError as exc:
        return _json({"error": str(exc)}, exc.status)
    except _BadJsonBody as exc:
        return _json({"error": str(exc)}, 400)
    except Exception:
        return _json({"error": "invalid json"}, 400)
    from ts_harness.gateway.workflow_definitions_bff import (
        update_workflow_definition_draft_admin,
    )

    try:
        result = update_workflow_definition_draft_admin(
            runtime,
            auth,
            request.path_params["draft_id"],
            body,
        )
        runtime.audit.append(
            tenant_id=auth.tenant_id,
            action_type="workflow_definition_draft_updated",
            actor_id=auth.actor_id,
            payload=result["draft"],
        )
        return _json(result)
    except ConflictError as exc:
        return _json({"error": str(exc)}, 409)
    except FileNotFoundError as exc:
        return _json({"error": str(exc)}, 404)
    except ValueError as exc:
        return _json({"error": str(exc)}, 400)


async def admin_workflow_definition_drafts_delete(request: Request) -> Response:
    try:
        _check_origin(request)
        auth = _auth(request, {})
        runtime = get_runtime()
        _require_admin(runtime, auth)
    except AuthError as exc:
        return _json({"error": str(exc)}, exc.status)
    from ts_harness.gateway.workflow_definitions_bff import (
        delete_workflow_definition_draft_admin,
    )

    try:
        result = delete_workflow_definition_draft_admin(request.path_params["draft_id"])
        runtime.audit.append(
            tenant_id=auth.tenant_id,
            action_type="workflow_definition_draft_deleted",
            actor_id=auth.actor_id,
            payload=result,
        )
        return _json(result)
    except FileNotFoundError as exc:
        return _json({"error": str(exc)}, 404)
    except ValueError as exc:
        return _json({"error": str(exc)}, 400)


async def admin_workflow_definition_drafts_validate(request: Request) -> Response:
    try:
        _check_origin(request)
        body = await _json_object_body(request, allow_empty=True)
        auth = _auth(request, body)
        runtime = get_runtime()
        _require_admin(runtime, auth)
    except AuthError as exc:
        return _json({"error": str(exc)}, exc.status)
    except _BadJsonBody as exc:
        return _json({"error": str(exc)}, 400)
    except Exception:
        return _json({"error": "invalid json"}, 400)
    from ts_harness.gateway.workflow_definitions_bff import (
        validate_workflow_definition_draft_admin,
    )

    try:
        result = validate_workflow_definition_draft_admin(
            runtime,
            request.path_params["draft_id"],
            body,
        )
        runtime.audit.append(
            tenant_id=auth.tenant_id,
            action_type="workflow_definition_validated",
            actor_id=auth.actor_id,
            payload={
                "draft_id": request.path_params["draft_id"],
                "valid": result["valid"],
                "issue_count": len(result["issues"]),
            },
        )
        return _json(result)
    except FileNotFoundError as exc:
        return _json({"error": str(exc)}, 404)
    except ValueError as exc:
        return _json({"error": str(exc)}, 400)


async def admin_workflow_definition_drafts_activate(request: Request) -> Response:
    try:
        _check_origin(request)
        body = await _json_object_body(request)
        auth = _auth(request, body)
        runtime = get_runtime()
        _require_admin(runtime, auth)
    except AuthError as exc:
        return _json({"error": str(exc)}, exc.status)
    except _BadJsonBody as exc:
        return _json({"error": str(exc)}, 400)
    except Exception:
        return _json({"error": "invalid json"}, 400)
    from ts_harness.gateway.workflow_definitions_bff import (
        activate_workflow_definition_draft_admin,
    )

    try:
        result = activate_workflow_definition_draft_admin(
            runtime,
            auth,
            request.path_params["draft_id"],
            body,
        )
        reload_ok = None
        try:
            engine = get_workflow_engine()
            reload_definitions = getattr(engine, "reload_definitions", None)
            if callable(reload_definitions):
                reload_ok = bool(reload_definitions())
        except Exception as exc:
            reload_ok = False
            reload_error = str(exc)
        else:
            reload_error = ""
        if reload_ok is False:
            payload = {
                "draft_id": request.path_params["draft_id"],
                "workflow_type": result.get("active", {}).get("workflow_type"),
                "definition_version": result.get("active", {}).get(
                    "definition_version"
                ),
                "reload": {"ok": False},
            }
            if reload_error:
                payload["error"] = reload_error
            log_event("workflow_definition_reload_failed", **payload)
            runtime.audit.append(
                tenant_id=auth.tenant_id,
                action_type="workflow_definition_reload_failed",
                actor_id=auth.actor_id,
                payload=payload,
            )
        runtime.audit.append(
            tenant_id=auth.tenant_id,
            action_type="workflow_definition_activated",
            actor_id=auth.actor_id,
            payload=result["active"],
        )
        if reload_ok is False:
            result = {
                **result,
                "reload_ok": False,
                "reload": {"ok": False},
                "warning": "workflow definition activated but reload failed",
            }
        elif reload_ok is True:
            result = {**result, "reload_ok": True, "reload": {"ok": True}}
        return _json(result)
    except ConflictError as exc:
        return _json({"error": str(exc)}, 409)
    except FileNotFoundError as exc:
        return _json({"error": str(exc)}, 404)
    except ValueError as exc:
        return _json({"error": str(exc)}, 400)


async def admin_workflow_definition_start(request: Request) -> Response:
    try:
        _check_origin(request)
        body = await _json_object_body(request)
        auth = _auth(request, body)
        runtime = get_runtime()
        _require_admin(runtime, auth, "start_program")
    except AuthError as exc:
        return _json({"error": str(exc)}, exc.status)
    except _BadJsonBody as exc:
        return _json({"error": str(exc)}, 400)
    except Exception:
        return _json({"error": "invalid json"}, 400)
    from ts_harness.gateway.workflow_definitions_bff import (
        start_workflow_definition_admin,
    )

    workflow_type = request.path_params["workflow_type"]
    try:
        try:
            engine = get_workflow_engine()
        except Exception as exc:
            return _json(
                {
                    "error": f"workflow engine unavailable: {exc}",
                },
                503,
            )
        reload_if_changed = getattr(engine, "reload_if_changed", None)
        if callable(reload_if_changed):
            if not reload_if_changed():
                return _json(
                    {
                        "error": (
                            "workflow definition reload failed; engine may be stale"
                        )
                    },
                    503,
                )
        result = start_workflow_definition_admin(
            runtime,
            auth,
            workflow_type,
            body,
            engine,
        )
        runtime.audit.append(
            tenant_id=auth.tenant_id,
            action_type="workflow_definition_started",
            actor_id=auth.actor_id,
            payload={
                "workflow_type": workflow_type,
                "workflow_id": result.get("workflow_id"),
                "session_id": result.get("session_id"),
            },
        )
        return _json(result)
    except FileNotFoundError as exc:
        return _json({"error": str(exc)}, 404)
    except ValueError as exc:
        return _json({"error": str(exc)}, 400)


# ── Workflow fragment admin BFF ───────────────────────────────────────────────


async def _admin_fragment_call(
    request: Request,
    call: Any,
    *,
    body_mode: str = "none",
    audit_action: str = "",
    audit_payload: Any = None,
    status: int = 200,
) -> Response:
    """Run a fragment BFF call behind origin, auth and admin checks, auditing mutations.

    ``body_mode`` is ``none`` (no body), ``required`` or ``optional``.
    """
    try:
        _check_origin(request)
        body: dict[str, Any] = {}
        if body_mode != "none":
            body = await _json_object_body(request, allow_empty=body_mode == "optional")
        auth = _auth(request, body)
        runtime = get_runtime()
        # Reads need view; every write (including a body-less DELETE) needs edit_config.
        read_only = body_mode == "none" and request.method.upper() == "GET"
        _require_admin(runtime, auth, "view" if read_only else "edit_config")
    except AuthError as exc:
        return _json({"error": str(exc)}, exc.status)
    except _BadJsonBody as exc:
        return _json({"error": str(exc)}, 400)
    except Exception:
        return _json({"error": "invalid json"}, 400)
    try:
        result = call(runtime, auth, body)
        if audit_action:
            runtime.audit.append(
                tenant_id=auth.tenant_id,
                action_type=audit_action,
                actor_id=auth.actor_id,
                payload=audit_payload(result) if audit_payload else result,
            )
        return _json(result, status=status)
    except ConflictError as exc:
        return _json({"error": str(exc)}, 409)
    except FileNotFoundError as exc:
        return _json({"error": str(exc)}, 404)
    except ValueError as exc:
        return _json({"error": str(exc)}, 400)


async def admin_workflow_fragments_list(request: Request) -> Response:
    from ts_harness.gateway import workflow_fragments_bff as bff

    return await _admin_fragment_call(request, lambda _r, _a, _b: bff.list_workflow_fragments_admin())


async def admin_workflow_fragments_get(request: Request) -> Response:
    from ts_harness.gateway import workflow_fragments_bff as bff

    fragment_id = request.path_params["fragment_id"]
    version = str(request.query_params.get("version") or "")
    return await _admin_fragment_call(
        request, lambda _r, _a, _b: bff.get_workflow_fragment_admin(fragment_id, version)
    )


async def admin_workflow_fragment_drafts_create(request: Request) -> Response:
    from ts_harness.gateway import workflow_fragments_bff as bff

    return await _admin_fragment_call(
        request,
        lambda _r, auth, body: bff.create_workflow_fragment_draft_admin(auth, body),
        body_mode="required",
        audit_action="workflow_fragment_draft_created",
        audit_payload=lambda result: result["draft"],
        status=201,
    )


async def admin_workflow_fragment_drafts_get(request: Request) -> Response:
    from ts_harness.gateway import workflow_fragments_bff as bff

    draft_id = request.path_params["draft_id"]
    return await _admin_fragment_call(
        request, lambda _r, _a, _b: bff.get_workflow_fragment_draft_admin(draft_id)
    )


async def admin_workflow_fragment_drafts_update(request: Request) -> Response:
    from ts_harness.gateway import workflow_fragments_bff as bff

    draft_id = request.path_params["draft_id"]
    return await _admin_fragment_call(
        request,
        lambda _r, auth, body: bff.update_workflow_fragment_draft_admin(auth, draft_id, body),
        body_mode="required",
        audit_action="workflow_fragment_draft_updated",
        audit_payload=lambda result: result["draft"],
    )


async def admin_workflow_fragment_drafts_delete(request: Request) -> Response:
    from ts_harness.gateway import workflow_fragments_bff as bff

    draft_id = request.path_params["draft_id"]
    return await _admin_fragment_call(
        request,
        lambda _r, _a, _b: bff.delete_workflow_fragment_draft_admin(draft_id),
        audit_action="workflow_fragment_draft_deleted",
    )


async def admin_workflow_fragment_drafts_validate(request: Request) -> Response:
    from ts_harness.gateway import workflow_fragments_bff as bff

    draft_id = request.path_params["draft_id"]
    return await _admin_fragment_call(
        request,
        lambda runtime, _a, body: bff.validate_workflow_fragment_draft_admin(runtime, draft_id, body),
        body_mode="optional",
        audit_action="workflow_fragment_validated",
        audit_payload=lambda result: {
            "draft_id": draft_id,
            "valid": result["valid"],
            "issue_count": len(result["issues"]),
        },
    )


async def admin_workflow_fragment_drafts_activate(request: Request) -> Response:
    from ts_harness.gateway import workflow_fragments_bff as bff

    draft_id = request.path_params["draft_id"]
    return await _admin_fragment_call(
        request,
        lambda runtime, auth, body: bff.activate_workflow_fragment_draft_admin(runtime, auth, draft_id, body),
        body_mode="required",
        audit_action="workflow_fragment_activated",
        audit_payload=lambda result: result["active"],
    )


# ── Routing definition admin BFF ──────────────────────────────────────────────


async def admin_routing_definitions_get(request: Request) -> Response:
    try:
        _check_origin(request)
        auth = _auth(request, {})
        runtime = get_runtime()
        _require_admin(runtime, auth, "view")
    except AuthError as exc:
        return _json({"error": str(exc)}, exc.status)
    from ts_harness.gateway.routing_definitions_bff import (
        get_routing_definition_admin,
    )

    return _json(get_routing_definition_admin(runtime))


async def admin_routing_definition_drafts_create(request: Request) -> Response:
    try:
        _check_origin(request)
        body = await _json_object_body(request)
        auth = _auth(request, body)
        runtime = get_runtime()
        _require_admin(runtime, auth)
    except AuthError as exc:
        return _json({"error": str(exc)}, exc.status)
    except _BadJsonBody as exc:
        return _json({"error": str(exc)}, 400)
    except Exception:
        return _json({"error": "invalid json"}, 400)
    from ts_harness.gateway.routing_definitions_bff import (
        create_routing_definition_draft_admin,
    )

    try:
        return _json(create_routing_definition_draft_admin(runtime, auth, body))
    except ValueError as exc:
        return _json({"error": str(exc)}, 400)


async def admin_routing_definition_drafts_get(request: Request) -> Response:
    try:
        _check_origin(request)
        auth = _auth(request, {})
        runtime = get_runtime()
        _require_admin(runtime, auth, "view")
    except AuthError as exc:
        return _json({"error": str(exc)}, exc.status)
    from ts_harness.gateway.routing_definitions_bff import (
        get_routing_definition_draft_admin,
    )

    try:
        return _json(get_routing_definition_draft_admin(request.path_params["draft_id"]))
    except FileNotFoundError as exc:
        return _json({"error": str(exc)}, 404)


async def admin_routing_definition_drafts_update(request: Request) -> Response:
    try:
        _check_origin(request)
        body = await _json_object_body(request)
        auth = _auth(request, body)
        runtime = get_runtime()
        _require_admin(runtime, auth)
    except AuthError as exc:
        return _json({"error": str(exc)}, exc.status)
    except _BadJsonBody as exc:
        return _json({"error": str(exc)}, 400)
    except Exception:
        return _json({"error": "invalid json"}, 400)
    from ts_harness.gateway.routing_definitions_bff import (
        update_routing_definition_draft_admin,
    )
    from ts_harness.workflows.routing_definition_store import ConflictError

    try:
        return _json(
            update_routing_definition_draft_admin(
                runtime,
                auth,
                request.path_params["draft_id"],
                body,
            )
        )
    except ConflictError as exc:
        return _json({"error": str(exc)}, 409)
    except FileNotFoundError as exc:
        return _json({"error": str(exc)}, 404)
    except ValueError as exc:
        return _json({"error": str(exc)}, 400)


async def admin_routing_definition_drafts_validate(request: Request) -> Response:
    try:
        _check_origin(request)
        auth = _auth(request, {})
        runtime = get_runtime()
        _require_admin(runtime, auth)
    except AuthError as exc:
        return _json({"error": str(exc)}, exc.status)
    from ts_harness.gateway.routing_definitions_bff import (
        validate_routing_definition_draft_admin,
    )

    try:
        return _json(
            validate_routing_definition_draft_admin(request.path_params["draft_id"])
        )
    except FileNotFoundError as exc:
        return _json({"error": str(exc)}, 404)
    except ValueError as exc:
        return _json({"error": str(exc)}, 400)


async def admin_routing_definition_drafts_activate(request: Request) -> Response:
    try:
        _check_origin(request)
        body = await _json_object_body(request)
        auth = _auth(request, body)
        runtime = get_runtime()
        _require_admin(runtime, auth)
    except AuthError as exc:
        return _json({"error": str(exc)}, exc.status)
    except _BadJsonBody as exc:
        return _json({"error": str(exc)}, 400)
    except Exception:
        return _json({"error": "invalid json"}, 400)
    from ts_harness.gateway.routing_definitions_bff import (
        activate_routing_definition_draft_admin,
    )
    from ts_harness.workflows.routing_definition_store import ConflictError

    try:
        result = activate_routing_definition_draft_admin(
            runtime,
            auth,
            request.path_params["draft_id"],
            body,
        )
        runtime.audit.append(
            tenant_id=auth.tenant_id,
            action_type="routing_definition_activated",
            actor_id=auth.actor_id,
            payload={
                "draft_id": request.path_params["draft_id"],
                "reload_ok": result.get("reload_ok"),
            },
        )
        return _json(result)
    except ConflictError as exc:
        return _json({"error": str(exc)}, 409)
    except FileNotFoundError as exc:
        return _json({"error": str(exc)}, 404)
    except ValueError as exc:
        return _json({"error": str(exc)}, 400)


# ── Runtime settings admin BFF ────────────────────────────────────────────────


async def admin_runtime_settings_get(request: Request) -> Response:
    try:
        _check_origin(request)
        auth = _auth(request, {})
        runtime = get_runtime()
        _require_admin(runtime, auth, "view")
    except AuthError as exc:
        return _json({"error": str(exc)}, exc.status)
    from ts_harness.gateway.runtime_settings_bff import get_runtime_settings_admin

    return _json(get_runtime_settings_admin(runtime))


async def admin_runtime_settings_drafts_create(request: Request) -> Response:
    try:
        _check_origin(request)
        body = await _json_object_body(request)
        auth = _auth(request, body)
        runtime = get_runtime()
        _require_admin(runtime, auth)
    except AuthError as exc:
        return _json({"error": str(exc)}, exc.status)
    except _BadJsonBody as exc:
        return _json({"error": str(exc)}, 400)
    except Exception:
        return _json({"error": "invalid json"}, 400)
    from ts_harness.gateway.runtime_settings_bff import (
        create_runtime_settings_draft_admin,
    )

    try:
        return _json(create_runtime_settings_draft_admin(runtime, auth, body))
    except ValueError as exc:
        return _json({"error": str(exc)}, 400)


async def admin_runtime_settings_drafts_get(request: Request) -> Response:
    try:
        _check_origin(request)
        auth = _auth(request, {})
        runtime = get_runtime()
        _require_admin(runtime, auth, "view")
    except AuthError as exc:
        return _json({"error": str(exc)}, exc.status)
    from ts_harness.gateway.runtime_settings_bff import (
        get_runtime_settings_draft_admin,
    )

    try:
        return _json(get_runtime_settings_draft_admin(request.path_params["draft_id"]))
    except FileNotFoundError as exc:
        return _json({"error": str(exc)}, 404)


async def admin_runtime_settings_drafts_update(request: Request) -> Response:
    try:
        _check_origin(request)
        body = await _json_object_body(request)
        auth = _auth(request, body)
        runtime = get_runtime()
        _require_admin(runtime, auth)
    except AuthError as exc:
        return _json({"error": str(exc)}, exc.status)
    except _BadJsonBody as exc:
        return _json({"error": str(exc)}, 400)
    except Exception:
        return _json({"error": "invalid json"}, 400)
    from ts_harness.gateway.runtime_settings_bff import (
        update_runtime_settings_draft_admin,
    )
    from ts_harness.workflows.runtime_settings_store import ConflictError

    try:
        return _json(
            update_runtime_settings_draft_admin(
                runtime,
                auth,
                request.path_params["draft_id"],
                body,
            )
        )
    except ConflictError as exc:
        return _json({"error": str(exc)}, 409)
    except FileNotFoundError as exc:
        return _json({"error": str(exc)}, 404)
    except ValueError as exc:
        return _json({"error": str(exc)}, 400)


async def admin_runtime_settings_drafts_validate(request: Request) -> Response:
    try:
        _check_origin(request)
        auth = _auth(request, {})
        runtime = get_runtime()
        _require_admin(runtime, auth)
    except AuthError as exc:
        return _json({"error": str(exc)}, exc.status)
    from ts_harness.gateway.runtime_settings_bff import (
        validate_runtime_settings_draft_admin,
    )

    try:
        return _json(
            validate_runtime_settings_draft_admin(runtime, request.path_params["draft_id"])
        )
    except FileNotFoundError as exc:
        return _json({"error": str(exc)}, 404)
    except ValueError as exc:
        return _json({"error": str(exc)}, 400)


async def admin_runtime_settings_drafts_activate(request: Request) -> Response:
    try:
        _check_origin(request)
        body = await _json_object_body(request)
        auth = _auth(request, body)
        runtime = get_runtime()
        _require_admin(runtime, auth)
    except AuthError as exc:
        return _json({"error": str(exc)}, exc.status)
    except _BadJsonBody as exc:
        return _json({"error": str(exc)}, 400)
    except Exception:
        return _json({"error": "invalid json"}, 400)
    from ts_harness.gateway.runtime_settings_bff import (
        activate_runtime_settings_draft_admin,
    )
    from ts_harness.workflows.runtime_settings_store import ConflictError

    try:
        result = activate_runtime_settings_draft_admin(
            runtime,
            auth,
            request.path_params["draft_id"],
            body,
        )
        runtime.audit.append(
            tenant_id=auth.tenant_id,
            action_type="runtime_settings_activated",
            actor_id=auth.actor_id,
            payload={
                "draft_id": request.path_params["draft_id"],
                "reload_ok": result.get("reload_ok"),
            },
        )
        return _json(result)
    except ConflictError as exc:
        return _json({"error": str(exc)}, 409)
    except PermissionError as exc:
        return _json({"error": str(exc)}, 403)
    except FileNotFoundError as exc:
        return _json({"error": str(exc)}, 404)
    except ValueError as exc:
        return _json({"error": str(exc)}, 400)


async def admin_mcp_settings_get(request: Request) -> Response:
    try:
        _check_origin(request)
        auth = _auth(request, {})
        runtime = get_runtime()
        _require_admin(runtime, auth, "view")
    except AuthError as exc:
        return _json({"error": str(exc)}, exc.status)
    from ts_harness.gateway.mcp_settings_bff import get_mcp_settings_admin

    return _json(get_mcp_settings_admin(runtime))


async def internal_coding_job_github_token(request: Request) -> Response:
    from ts_harness.coding.github_tokens import JobTokenRejected, NoAppForRepository, mint_job_github_token
    from ts_harness.gateway.auth import extract_bearer_token

    job_id = request.path_params["job_id"]
    token = extract_bearer_token(dict(request.headers)) or ""
    try:
        payload = await asyncio.to_thread(mint_job_github_token, job_id, token)
    except JobTokenRejected as exc:
        return _json({"error": str(exc)}, 403)
    except NoAppForRepository as exc:
        return _json({"error": str(exc)}, 404)
    except Exception as exc:  # noqa: BLE001
        log_event("coding_job_github_token_failed", job_id=job_id, error=str(exc)[:200])
        return _json({"error": "token minting failed"}, 502)
    return _json(payload)


async def internal_coding_job_attachment(request: Request) -> Response:
    """A ticket file the worker's own job lists (implementation/attachment_files.py)."""
    from ts_harness.coding.github_tokens import JobTokenRejected
    from ts_harness.coding.job_attachments import AttachmentNotListed, job_attachment
    from ts_harness.gateway.auth import extract_bearer_token

    job_id = request.path_params["job_id"]
    token = extract_bearer_token(dict(request.headers)) or ""
    key = str(request.query_params.get("key") or "")
    try:
        data, mime, _name = await asyncio.to_thread(job_attachment, job_id, token, key)
    except JobTokenRejected as exc:
        return _json({"error": str(exc)}, 403)
    except AttachmentNotListed as exc:
        return _json({"error": str(exc)}, 404)
    except Exception as exc:  # noqa: BLE001
        log_event("coding_job_attachment_failed", job_id=job_id, error=str(exc)[:200])
        return _json({"error": "attachment unavailable"}, 502)
    return Response(data, media_type=mime or "application/octet-stream")


async def _admin_projects_call(request: Request, call) -> Response:
    from ts_harness.memory.client import MemoryApiConflict, ProgramNotFound

    body: dict[str, Any] = {}
    try:
        _check_origin(request)
        if request.method in {"POST", "PUT", "PATCH"}:
            body = await _json_object_body(request)
        auth = _auth(request, body)
        runtime = get_runtime()
        _require_admin(runtime, auth, "view")
    except AuthError as exc:
        return _json({"error": str(exc)}, exc.status)
    except _BadJsonBody as exc:
        return _json({"error": str(exc)}, 400)
    except Exception:
        return _json({"error": "invalid json"}, 400)
    try:
        payload = await asyncio.to_thread(call, get_memory_client(), auth, getattr(runtime, "config", None), body)
    except PermissionError as exc:
        return _json({"error": str(exc)}, 403)
    except (LookupError, ProgramNotFound):
        return _json({"error": "not found"}, 404)
    except MemoryApiConflict as exc:
        payload: dict[str, Any] = {"error": str(exc), "code": "version_conflict"}
        note = exc.detail.get("note") if isinstance(exc.detail, dict) else None
        if note is not None:
            payload["note"] = note
        return _json(payload, 409)
    except ValueError as exc:
        return _json({"error": str(exc)}, 400)
    except RuntimeError as exc:
        try:
            message = str(json.loads(str(exc)).get("error") or exc)
        except (ValueError, AttributeError):
            message = str(exc)
        return _json({"error": message[:300]}, 400)
    return _json(payload)


async def admin_github(request: Request) -> Response:
    from ts_harness.gateway import github_bff as bff

    return await _admin_projects_call(request, bff.github_overview)


async def admin_github_sync(request: Request) -> Response:
    from ts_harness.gateway import github_bff as bff

    return await _admin_projects_call(request, bff.sync_installations)


async def admin_budgets(request: Request) -> Response:
    from ts_harness.gateway import budgets_bff as bff

    return await _admin_projects_call(request, lambda m, a, c, _b: bff.list_budgets_admin(m, a, c))


async def admin_program_budget(request: Request) -> Response:
    from ts_harness.gateway import budgets_bff as bff

    program_id = request.path_params["program_id"]
    if request.method == "PUT":
        return await _admin_projects_call(request, lambda m, a, c, b: bff.set_program_budget_admin(m, a, c, program_id, b))
    return await _admin_projects_call(request, lambda m, a, c, _b: bff.program_budget_admin(m, a, c, program_id))


async def admin_budget_raise(request: Request) -> Response:
    from ts_harness.gateway import budgets_bff as bff

    team_id = request.path_params["team_id"]
    return await _admin_projects_call(request, lambda m, a, c, b: bff.raise_budget_admin(m, a, c, team_id, b))


async def admin_projects(request: Request) -> Response:
    from ts_harness.gateway import projects_bff as bff

    if request.method == "POST":
        return await _admin_projects_call(request, bff.create_project_admin)
    return await _admin_projects_call(request, lambda m, a, c, _b: bff.list_projects_admin(m, a, c))


async def admin_project(request: Request) -> Response:
    from ts_harness.gateway import projects_bff as bff

    pid = request.path_params["project_id"]
    if request.method == "PUT":
        return await _admin_projects_call(request, lambda m, a, c, b: bff.update_project_admin(m, a, c, pid, b))
    return await _admin_projects_call(request, lambda m, a, c, _b: bff.get_project_admin(m, a, c, pid))


async def admin_project_checklist(request: Request) -> Response:
    from ts_harness.gateway import projects_bff as bff

    pid = request.path_params["project_id"]
    return await _admin_projects_call(request, lambda m, a, c, _b: bff.project_checklist_admin(m, a, c, pid))


async def admin_project_registries(request: Request) -> Response:
    from ts_harness.gateway import projects_bff as bff

    pid = request.path_params["project_id"]
    if request.method == "POST":
        return await _admin_projects_call(request, lambda m, a, c, b: bff.create_registry_admin(m, a, c, pid, b))
    return await _admin_projects_call(request, lambda m, a, c, _b: bff.list_registries_admin(m, a, c, pid))


async def admin_project_registry(request: Request) -> Response:
    from ts_harness.gateway import projects_bff as bff

    pid = request.path_params["project_id"]
    rid = request.path_params["registry_id"]
    if request.method == "DELETE":
        return await _admin_projects_call(request, lambda m, a, c, _b: bff.delete_registry_admin(m, a, c, pid, rid))
    return await _admin_projects_call(request, lambda m, a, c, b: bff.update_registry_admin(m, a, c, pid, rid, b))


async def admin_project_repositories(request: Request) -> Response:
    from ts_harness.gateway import projects_bff as bff

    pid = request.path_params["project_id"]
    if request.method == "POST":
        return await _admin_projects_call(request, lambda m, a, c, b: bff.create_repository_admin(m, a, c, pid, b))
    return await _admin_projects_call(request, lambda m, a, c, _b: bff.list_repositories_admin(m, a, c, pid))


async def admin_project_repository(request: Request) -> Response:
    from ts_harness.gateway import projects_bff as bff

    pid = request.path_params["project_id"]
    rid = request.path_params["repository_id"]
    if request.method == "DELETE":
        return await _admin_projects_call(request, lambda m, a, c, _b: bff.delete_repository_admin(m, a, c, pid, rid))
    return await _admin_projects_call(request, lambda m, a, c, b: bff.update_repository_admin(m, a, c, pid, rid, b))


async def admin_org_notes(request: Request) -> Response:
    from ts_harness.gateway import knowledge_bff as bff

    if request.method == "POST":
        return await _admin_projects_call(request, bff.create_org_note_admin)
    return await _admin_projects_call(request, lambda m, a, c, _b: bff.list_org_notes_admin(m, a, c, _b))


async def admin_knowledge_notes(request: Request) -> Response:
    from ts_harness.gateway import knowledge_bff as bff

    query = dict(request.query_params)
    return await _admin_projects_call(request, lambda m, a, c, _b: bff.search_notes_admin(m, a, c, query))


async def admin_knowledge_note(request: Request) -> Response:
    from ts_harness.gateway import knowledge_bff as bff

    note_id = request.path_params["note_id"]
    return await _admin_projects_call(request, lambda m, a, c, _b: bff.note_detail_admin(m, a, c, note_id))


async def admin_note(request: Request) -> Response:
    from ts_harness.gateway import knowledge_bff as bff

    note_id = request.path_params["note_id"]
    return await _admin_projects_call(request, lambda m, a, c, b: bff.update_note_admin(m, a, c, note_id, b))


async def admin_note_status(request: Request) -> Response:
    from ts_harness.gateway import knowledge_bff as bff

    note_id = request.path_params["note_id"]
    return await _admin_projects_call(request, lambda m, a, c, b: bff.set_note_status_admin(m, a, c, note_id, b))


async def admin_note_versions(request: Request) -> Response:
    from ts_harness.gateway import knowledge_bff as bff

    note_id = request.path_params["note_id"]
    return await _admin_projects_call(request, lambda m, a, c, _b: bff.note_versions_admin(m, a, c, note_id))


async def admin_note_restore(request: Request) -> Response:
    from ts_harness.gateway import knowledge_bff as bff

    note_id = request.path_params["note_id"]
    return await _admin_projects_call(request, lambda m, a, c, b: bff.restore_note_admin(m, a, c, note_id, b))


async def admin_project_notes(request: Request) -> Response:
    from ts_harness.gateway import projects_bff as bff

    pid = request.path_params["project_id"]
    if request.method == "POST":
        return await _admin_projects_call(request, lambda m, a, c, b: bff.create_project_note_admin(m, a, c, pid, b))
    return await _admin_projects_call(request, lambda m, a, c, b: bff.list_project_notes_admin(m, a, c, b, pid))


async def admin_project_note_promote(request: Request) -> Response:
    from ts_harness.gateway import projects_bff as bff

    pid = request.path_params["project_id"]
    note_id = request.path_params["note_id"]
    return await _admin_projects_call(request, lambda m, a, c, _b: bff.promote_project_note_admin(m, a, c, pid, note_id))


async def admin_project_registry_test(request: Request) -> Response:
    from ts_harness.gateway import projects_bff as bff

    pid = request.path_params["project_id"]
    rid = request.path_params["registry_id"]
    return await _admin_projects_call(request, lambda m, a, c, _b: bff.test_registry_admin(m, a, c, pid, rid))


async def admin_mcp_settings_drafts_create(request: Request) -> Response:
    try:
        _check_origin(request)
        body = await _json_object_body(request)
        auth = _auth(request, body)
        runtime = get_runtime()
        _require_admin(runtime, auth, "edit_allowlists")
    except AuthError as exc:
        return _json({"error": str(exc)}, exc.status)
    except _BadJsonBody as exc:
        return _json({"error": str(exc)}, 400)
    except Exception:
        return _json({"error": "invalid json"}, 400)
    from ts_harness.gateway.mcp_settings_bff import create_mcp_settings_draft_admin

    try:
        return _json(create_mcp_settings_draft_admin(runtime, auth, body))
    except ValueError as exc:
        return _json({"error": str(exc)}, 400)


async def admin_mcp_settings_drafts_update(request: Request) -> Response:
    try:
        _check_origin(request)
        body = await _json_object_body(request)
        auth = _auth(request, body)
        runtime = get_runtime()
        _require_admin(runtime, auth, "edit_allowlists")
    except AuthError as exc:
        return _json({"error": str(exc)}, exc.status)
    except _BadJsonBody as exc:
        return _json({"error": str(exc)}, 400)
    except Exception:
        return _json({"error": "invalid json"}, 400)
    from ts_harness.gateway.mcp_settings_bff import update_mcp_settings_draft_admin
    from ts_harness.workflows.mcp_settings_store import ConflictError as McpConflictError

    try:
        return _json(
            update_mcp_settings_draft_admin(
                runtime,
                auth,
                request.path_params["draft_id"],
                body,
            )
        )
    except McpConflictError as exc:
        return _json({"error": str(exc)}, 409)
    except FileNotFoundError as exc:
        return _json({"error": str(exc)}, 404)
    except ValueError as exc:
        return _json({"error": str(exc)}, 400)


async def admin_mcp_settings_drafts_validate(request: Request) -> Response:
    try:
        _check_origin(request)
        auth = _auth(request, {})
        runtime = get_runtime()
        _require_admin(runtime, auth, "edit_allowlists")
    except AuthError as exc:
        return _json({"error": str(exc)}, exc.status)
    from ts_harness.gateway.mcp_settings_bff import validate_mcp_settings_draft_admin

    try:
        return _json(validate_mcp_settings_draft_admin(request.path_params["draft_id"]))
    except FileNotFoundError as exc:
        return _json({"error": str(exc)}, 404)
    except ValueError as exc:
        return _json({"error": str(exc)}, 400)


async def admin_mcp_settings_activate(request: Request) -> Response:
    try:
        _check_origin(request)
        body = await _json_object_body(request)
        auth = _auth(request, body)
        runtime = get_runtime()
        _require_admin(runtime, auth, "edit_allowlists")
    except AuthError as exc:
        return _json({"error": str(exc)}, exc.status)
    except _BadJsonBody as exc:
        return _json({"error": str(exc)}, 400)
    except Exception:
        return _json({"error": "invalid json"}, 400)
    from ts_harness.gateway.mcp_settings_bff import activate_mcp_settings_admin
    from ts_harness.workflows.mcp_settings_store import ConflictError as McpConflictError

    try:
        result = activate_mcp_settings_admin(runtime, auth, body)
        runtime.audit.append(
            tenant_id=auth.tenant_id,
            action_type="mcp_settings_activated",
            actor_id=auth.actor_id,
            payload={
                "draft_id": body.get("draft_id"),
                "degraded": result.get("degraded"),
            },
        )
        return _json(result)
    except McpConflictError as exc:
        return _json({"error": str(exc)}, 409)
    except FileNotFoundError as exc:
        return _json({"error": str(exc)}, 404)
    except ValueError as exc:
        return _json({"error": str(exc)}, 400)


async def admin_agents_get(request: Request) -> Response:
    try:
        _check_origin(request)
        auth = _auth(request, {})
        runtime = get_runtime()
        _require_admin(runtime, auth, "view")
    except AuthError as exc:
        return _json({"error": str(exc)}, exc.status)
    from ts_harness.gateway.agents_overlay_bff import get_agents_admin

    return _json(get_agents_admin(runtime))


async def admin_agents_drafts_create(request: Request) -> Response:
    try:
        _check_origin(request)
        body = await _json_object_body(request)
        auth = _auth(request, body)
        runtime = get_runtime()
        _require_admin(runtime, auth)
    except AuthError as exc:
        return _json({"error": str(exc)}, exc.status)
    except _BadJsonBody as exc:
        return _json({"error": str(exc)}, 400)
    except Exception:
        return _json({"error": "invalid json"}, 400)
    from ts_harness.gateway.agents_overlay_bff import create_agents_draft_admin

    try:
        return _json(create_agents_draft_admin(runtime, auth, body))
    except ValueError as exc:
        return _json({"error": str(exc)}, 400)


async def admin_agents_drafts_update(request: Request) -> Response:
    try:
        _check_origin(request)
        body = await _json_object_body(request)
        auth = _auth(request, body)
        runtime = get_runtime()
        _require_admin(runtime, auth)
    except AuthError as exc:
        return _json({"error": str(exc)}, exc.status)
    except _BadJsonBody as exc:
        return _json({"error": str(exc)}, 400)
    except Exception:
        return _json({"error": "invalid json"}, 400)
    from ts_harness.gateway.agents_overlay_bff import update_agents_draft_admin
    from ts_harness.workflows.agents_overlay_store import ConflictError as AgentsConflictError

    try:
        return _json(
            update_agents_draft_admin(
                runtime, auth, request.path_params["draft_id"], body
            )
        )
    except AgentsConflictError as exc:
        return _json({"error": str(exc)}, 409)
    except FileNotFoundError as exc:
        return _json({"error": str(exc)}, 404)
    except ValueError as exc:
        return _json({"error": str(exc)}, 400)


async def admin_agents_drafts_validate(request: Request) -> Response:
    try:
        _check_origin(request)
        auth = _auth(request, {})
        runtime = get_runtime()
        _require_admin(runtime, auth)
    except AuthError as exc:
        return _json({"error": str(exc)}, exc.status)
    from ts_harness.gateway.agents_overlay_bff import validate_agents_draft_admin

    try:
        return _json(
            validate_agents_draft_admin(
                runtime,
                request.path_params["draft_id"],
                tenant_id=auth.tenant_id,
            )
        )
    except FileNotFoundError as exc:
        return _json({"error": str(exc)}, 404)
    except ValueError as exc:
        return _json({"error": str(exc)}, 400)


async def admin_agents_activate(request: Request) -> Response:
    try:
        _check_origin(request)
        body = await _json_object_body(request)
        auth = _auth(request, body)
        runtime = get_runtime()
        _require_admin(runtime, auth)
    except AuthError as exc:
        return _json({"error": str(exc)}, exc.status)
    except _BadJsonBody as exc:
        return _json({"error": str(exc)}, 400)
    except Exception:
        return _json({"error": "invalid json"}, 400)
    from ts_harness.gateway.agents_overlay_bff import activate_agents_admin
    from ts_harness.workflows.agents_overlay_store import ConflictError as AgentsConflictError

    try:
        result = activate_agents_admin(runtime, auth, body)
        runtime.audit.append(
            tenant_id=auth.tenant_id,
            action_type="agents_overlay_activated",
            actor_id=auth.actor_id,
            payload={"draft_id": body.get("draft_id")},
        )
        return _json(result)
    except AgentsConflictError as exc:
        return _json({"error": str(exc)}, 409)
    except FileNotFoundError as exc:
        return _json({"error": str(exc)}, 404)
    except ValueError as exc:
        return _json({"error": str(exc)}, 400)


async def admin_mcp_catalog_get(request: Request) -> Response:
    try:
        _check_origin(request)
        auth = _auth(request, {})
        runtime = get_runtime()
        _require_admin(runtime, auth, "view")
    except AuthError as exc:
        return _json({"error": str(exc)}, exc.status)
    from ts_harness.gateway.mcp_settings_bff import get_mcp_catalog_admin

    return _json(get_mcp_catalog_admin())


async def admin_mcp_server_test(request: Request) -> Response:
    try:
        _check_origin(request)
        auth = _auth(request, {})
        runtime = get_runtime()
        _require_admin(runtime, auth, "edit_allowlists")
    except AuthError as exc:
        return _json({"error": str(exc)}, exc.status)
    from ts_harness.gateway.mcp_settings_bff import probe_mcp_server_admin

    try:
        return _json(probe_mcp_server_admin(runtime, request.path_params["name"]))
    except KeyError as exc:
        return _json({"error": str(exc)}, 404)
    except ValueError as exc:
        return _json({"error": str(exc)}, 400)


async def admin_runtime_settings_activate(request: Request) -> Response:
    try:
        _check_origin(request)
        body = await _json_object_body(request)
        auth = _auth(request, body)
        runtime = get_runtime()
        _require_admin(runtime, auth)
    except AuthError as exc:
        return _json({"error": str(exc)}, exc.status)
    except _BadJsonBody as exc:
        return _json({"error": str(exc)}, 400)
    except Exception:
        return _json({"error": "invalid json"}, 400)
    from ts_harness.gateway.runtime_settings_bff import (
        activate_runtime_settings_page_admin,
    )
    from ts_harness.workflows.runtime_settings_store import ConflictError

    try:
        result = activate_runtime_settings_page_admin(runtime, auth, body)
        runtime.audit.append(
            tenant_id=auth.tenant_id,
            action_type="runtime_settings_page_activated",
            actor_id=auth.actor_id,
            payload={
                "reload_ok": result.get("reload_ok"),
                "governance_change": bool(result.get("governance_change")),
            },
        )
        return _json(result)
    except ConflictError as exc:
        return _json({"error": str(exc)}, 409)
    except PermissionError as exc:
        return _json({"error": str(exc)}, 403)
    except FileNotFoundError as exc:
        return _json({"error": str(exc)}, 404)
    except ValueError as exc:
        return _json({"error": str(exc)}, 400)


# ── Program definition admin BFF ──────────────────────────────────────────────


async def admin_program_definitions_list(request: Request) -> Response:
    try:
        _check_origin(request)
        auth = _auth(request, {})
        runtime = get_runtime()
        _require_admin(runtime, auth, "view")
    except AuthError as exc:
        return _json({"error": str(exc)}, exc.status)
    from ts_harness.gateway.program_definitions_bff import (
        list_program_definitions_admin,
    )

    try:
        return _json(list_program_definitions_admin(runtime))
    except Exception as exc:
        log_event("admin_program_definitions_list_error", error=str(exc))
        return _json({"error": str(exc)}, 500)


async def admin_program_definitions_catalog(request: Request) -> Response:
    try:
        _check_origin(request)
        auth = _auth(request, {})
        runtime = get_runtime()
        _require_admin(runtime, auth, "view")
    except AuthError as exc:
        return _json({"error": str(exc)}, exc.status)
    from ts_harness.gateway.program_definitions_bff import (
        program_definition_catalog_admin,
    )

    try:
        return _json(program_definition_catalog_admin(runtime))
    except Exception as exc:
        log_event("admin_program_definitions_catalog_error", error=str(exc))
        return _json({"error": str(exc)}, 500)


async def admin_program_definitions_get(request: Request) -> Response:
    try:
        _check_origin(request)
        auth = _auth(request, {})
        runtime = get_runtime()
        _require_admin(runtime, auth, "view")
    except AuthError as exc:
        return _json({"error": str(exc)}, exc.status)
    from ts_harness.gateway.program_definitions_bff import (
        get_program_definition_admin,
    )

    try:
        return _json(
            get_program_definition_admin(request.path_params["program_type"])
        )
    except FileNotFoundError as exc:
        return _json({"error": str(exc)}, 404)
    except ValueError as exc:
        return _json({"error": str(exc)}, 400)


async def admin_program_definition_drafts_create(request: Request) -> Response:
    try:
        _check_origin(request)
        body = await _json_object_body(request)
        auth = _auth(request, body)
        runtime = get_runtime()
        _require_admin(runtime, auth)
    except AuthError as exc:
        return _json({"error": str(exc)}, exc.status)
    except _BadJsonBody as exc:
        return _json({"error": str(exc)}, 400)
    except Exception:
        return _json({"error": "invalid json"}, 400)
    from ts_harness.gateway.program_definitions_bff import (
        create_program_definition_draft_admin,
    )

    try:
        result = create_program_definition_draft_admin(runtime, auth, body)
        runtime.audit.append(
            tenant_id=auth.tenant_id,
            action_type="program_definition_draft_created",
            actor_id=auth.actor_id,
            payload=result["draft"],
        )
        return _json(result, status=201)
    except ValueError as exc:
        return _json({"error": str(exc)}, 400)


async def admin_program_definition_drafts_get(request: Request) -> Response:
    try:
        _check_origin(request)
        auth = _auth(request, {})
        runtime = get_runtime()
        _require_admin(runtime, auth, "view")
    except AuthError as exc:
        return _json({"error": str(exc)}, exc.status)
    from ts_harness.gateway.program_definitions_bff import (
        get_program_definition_draft_admin,
    )

    try:
        return _json(
            get_program_definition_draft_admin(request.path_params["draft_id"])
        )
    except FileNotFoundError as exc:
        return _json({"error": str(exc)}, 404)
    except ValueError as exc:
        return _json({"error": str(exc)}, 400)


async def admin_program_definition_drafts_update(request: Request) -> Response:
    try:
        _check_origin(request)
        body = await _json_object_body(request)
        auth = _auth(request, body)
        runtime = get_runtime()
        _require_admin(runtime, auth)
    except AuthError as exc:
        return _json({"error": str(exc)}, exc.status)
    except _BadJsonBody as exc:
        return _json({"error": str(exc)}, 400)
    except Exception:
        return _json({"error": "invalid json"}, 400)
    from ts_harness.gateway.program_definitions_bff import (
        update_program_definition_draft_admin,
    )

    try:
        result = update_program_definition_draft_admin(
            runtime,
            auth,
            request.path_params["draft_id"],
            body,
        )
        runtime.audit.append(
            tenant_id=auth.tenant_id,
            action_type="program_definition_draft_updated",
            actor_id=auth.actor_id,
            payload=result["draft"],
        )
        return _json(result)
    except ConflictError as exc:
        return _json({"error": str(exc)}, 409)
    except FileNotFoundError as exc:
        return _json({"error": str(exc)}, 404)
    except ValueError as exc:
        return _json({"error": str(exc)}, 400)


async def admin_program_definition_drafts_delete(request: Request) -> Response:
    try:
        _check_origin(request)
        auth = _auth(request, {})
        runtime = get_runtime()
        _require_admin(runtime, auth)
    except AuthError as exc:
        return _json({"error": str(exc)}, exc.status)
    from ts_harness.gateway.program_definitions_bff import (
        delete_program_definition_draft_admin,
    )

    try:
        result = delete_program_definition_draft_admin(
            request.path_params["draft_id"]
        )
        runtime.audit.append(
            tenant_id=auth.tenant_id,
            action_type="program_definition_draft_deleted",
            actor_id=auth.actor_id,
            payload=result,
        )
        return _json(result)
    except FileNotFoundError as exc:
        return _json({"error": str(exc)}, 404)
    except ValueError as exc:
        return _json({"error": str(exc)}, 400)


async def admin_program_definition_drafts_validate(request: Request) -> Response:
    try:
        _check_origin(request)
        body = await _json_object_body(request, allow_empty=True)
        auth = _auth(request, body)
        runtime = get_runtime()
        _require_admin(runtime, auth)
    except AuthError as exc:
        return _json({"error": str(exc)}, exc.status)
    except _BadJsonBody as exc:
        return _json({"error": str(exc)}, 400)
    except Exception:
        return _json({"error": "invalid json"}, 400)
    from ts_harness.gateway.program_definitions_bff import (
        validate_program_definition_draft_admin,
    )

    try:
        result = validate_program_definition_draft_admin(
            runtime,
            request.path_params["draft_id"],
            body,
        )
        runtime.audit.append(
            tenant_id=auth.tenant_id,
            action_type="program_definition_validated",
            actor_id=auth.actor_id,
            payload={
                "draft_id": request.path_params["draft_id"],
                "valid": result["valid"],
                "issue_count": len(result["issues"]),
            },
        )
        return _json(result)
    except FileNotFoundError as exc:
        return _json({"error": str(exc)}, 404)
    except ValueError as exc:
        return _json({"error": str(exc)}, 400)


async def admin_program_definition_drafts_activate(request: Request) -> Response:
    try:
        _check_origin(request)
        body = await _json_object_body(request)
        auth = _auth(request, body)
        runtime = get_runtime()
        _require_admin(runtime, auth)
    except AuthError as exc:
        return _json({"error": str(exc)}, exc.status)
    except _BadJsonBody as exc:
        return _json({"error": str(exc)}, 400)
    except Exception:
        return _json({"error": "invalid json"}, 400)
    from ts_harness.gateway.program_definitions_bff import (
        activate_program_definition_draft_admin,
    )

    try:
        result = activate_program_definition_draft_admin(
            runtime,
            auth,
            request.path_params["draft_id"],
            body,
        )
        reload_ok = None
        try:
            registry = get_program_definition_registry()
            reload_definitions = getattr(registry, "reload_definitions", None)
            if callable(reload_definitions):
                reload_ok = bool(reload_definitions())
        except Exception as exc:
            reload_ok = False
            reload_error = str(exc)
        else:
            reload_error = ""
        if reload_ok is False:
            payload = {
                "draft_id": request.path_params["draft_id"],
                "program_type": result.get("active", {}).get("program_type"),
                "definition_version": result.get("active", {}).get(
                    "definition_version"
                ),
                "reload": {"ok": False},
            }
            if reload_error:
                payload["error"] = reload_error
            log_event("program_definition_reload_failed", **payload)
            runtime.audit.append(
                tenant_id=auth.tenant_id,
                action_type="program_definition_reload_failed",
                actor_id=auth.actor_id,
                payload=payload,
            )
        runtime.audit.append(
            tenant_id=auth.tenant_id,
            action_type="program_definition_activated",
            actor_id=auth.actor_id,
            payload=result["active"],
        )
        if reload_ok is False:
            result = {
                **result,
                "reload_ok": False,
                "reload": {"ok": False},
                "warning": "program definition activated but reload failed",
            }
        elif reload_ok is True:
            result = {**result, "reload_ok": True, "reload": {"ok": True}}
        return _json(result)
    except ConflictError as exc:
        return _json({"error": str(exc)}, 409)
    except FileNotFoundError as exc:
        return _json({"error": str(exc)}, 404)
    except ValueError as exc:
        return _json({"error": str(exc)}, 400)


async def admin_program_definition_start(request: Request) -> Response:
    try:
        _check_origin(request)
        body = await _json_object_body(request)
        auth = _auth(request, body)
        runtime = get_runtime()
        from ts_harness.gateway.program_definitions_bff import program_action_permission

        program_type = request.path_params["program_type"]
        entry = str(body.get("entry_phase") or body.get("entry_node") or "").strip()
        if not entry:
            from ts_harness.gateway.program_definitions_bff import _resolve_program_definition

            try:
                definition = _resolve_program_definition(program_type)
                startable = list(definition.get("startable_nodes") or [])
                entry = str(startable[0] if startable else "")
            except Exception:
                entry = ""
        _require_admin(runtime, auth, program_action_permission(program_type, entry or None))
    except AuthError as exc:
        return _json({"error": str(exc)}, exc.status)
    except _BadJsonBody as exc:
        return _json({"error": str(exc)}, 400)
    except Exception:
        return _json({"error": "invalid json"}, 400)
    from ts_harness.gateway.program_definitions_bff import (
        start_program_definition_admin,
    )

    program_type = request.path_params["program_type"]
    try:
        try:
            service = get_delivery_program_service()
        except Exception as exc:
            return _json(
                {
                    "error": f"delivery program service unavailable: {exc}",
                },
                503,
            )
        try:
            registry = get_program_definition_registry()
        except Exception:
            registry = None
        if registry is not None:
            reload_if_changed = getattr(registry, "reload_if_changed", None)
            if callable(reload_if_changed):
                if not reload_if_changed():
                    return _json(
                        {
                            "error": (
                                "program definition reload failed; "
                                "registry may be stale"
                            )
                        },
                        503,
                    )
        result = start_program_definition_admin(
            runtime,
            auth,
            program_type,
            body,
            service,
        )
        runtime.audit.append(
            tenant_id=auth.tenant_id,
            action_type="program_definition_started",
            actor_id=auth.actor_id,
            payload={
                "program_type": program_type,
                "program_id": result.get("program_id"),
                "workflow_id": result.get("workflow_id"),
                "session_id": result.get("session_id"),
            },
        )
        return _json(result)
    except FileNotFoundError as exc:
        return _json({"error": str(exc)}, 404)
    except ValueError as exc:
        return _json({"error": str(exc)}, 400)


# ── Cron admin CRUD ───────────────────────────────────────────────────────────


async def admin_cron_jobs_list(request: Request) -> Response:
    try:
        _check_origin(request)
        auth = _auth(request, {})
        runtime = get_runtime()
        _require_admin(runtime, auth, "view")
    except AuthError as exc:
        return _json({"error": str(exc)}, exc.status)
    from ts_harness.gateway.admin_bff import list_cron_jobs_admin

    return _json(list_cron_jobs_admin(runtime))


async def admin_cron_jobs_create(request: Request) -> Response:
    try:
        _check_origin(request)
        body = await request.json()
        auth = _auth(request, body if isinstance(body, dict) else {})
        runtime = get_runtime()
        _require_admin(runtime, auth)
    except AuthError as exc:
        return _json({"error": str(exc)}, exc.status)
    except Exception:
        return _json({"error": "invalid json"}, 400)
    from ts_harness.gateway.admin_bff import create_cron_job_admin

    try:
        result = create_cron_job_admin(runtime, body if isinstance(body, dict) else {})
        runtime.audit.append(
            tenant_id=auth.tenant_id,
            action_type="cron_job_created",
            actor_id=auth.actor_id,
            payload=result,
        )
        return _json(result, status=201)
    except ValueError as exc:
        return _json({"error": str(exc)}, 400)


async def admin_cron_jobs_update(request: Request) -> Response:
    try:
        _check_origin(request)
        body = await request.json()
        auth = _auth(request, body if isinstance(body, dict) else {})
        runtime = get_runtime()
        _require_admin(runtime, auth)
    except AuthError as exc:
        return _json({"error": str(exc)}, exc.status)
    except Exception:
        return _json({"error": "invalid json"}, 400)
    from ts_harness.gateway.admin_bff import update_cron_job_admin

    name = request.path_params["name"]
    try:
        result = update_cron_job_admin(runtime, name, body if isinstance(body, dict) else {})
        runtime.audit.append(
            tenant_id=auth.tenant_id,
            action_type="cron_job_updated",
            actor_id=auth.actor_id,
            payload=result,
        )
        return _json(result)
    except KeyError as exc:
        return _json({"error": str(exc)}, 404)
    except ValueError as exc:
        return _json({"error": str(exc)}, 400)


async def admin_cron_jobs_delete(request: Request) -> Response:
    try:
        _check_origin(request)
        auth = _auth(request, {})
        runtime = get_runtime()
        _require_admin(runtime, auth)
    except AuthError as exc:
        return _json({"error": str(exc)}, exc.status)
    from ts_harness.gateway.admin_bff import delete_cron_job_admin

    name = request.path_params["name"]
    try:
        result = delete_cron_job_admin(runtime, name)
        runtime.audit.append(
            tenant_id=auth.tenant_id,
            action_type="cron_job_deleted",
            actor_id=auth.actor_id,
            payload=result,
        )
        return _json(result)
    except KeyError as exc:
        return _json({"error": str(exc)}, 404)


async def admin_cron_jobs_trigger(request: Request) -> Response:
    try:
        _check_origin(request)
        try:
            body = await request.json()
        except Exception:
            body = {}
        auth = _auth(request, body if isinstance(body, dict) else {})
        runtime = get_runtime()
        _require_admin(runtime, auth)
    except AuthError as exc:
        return _json({"error": str(exc)}, exc.status)
    name = request.path_params["name"]
    try:
        result = runtime.scheduler.trigger_job(name)
        runtime.audit.append(
            tenant_id=auth.tenant_id,
            action_type="cron_job_triggered",
            actor_id=auth.actor_id,
            payload=result,
        )
        return _json(result)
    except KeyError as exc:
        return _json({"error": str(exc)}, 404)
    except ValueError as exc:
        return _json({"error": str(exc)}, 400)


# ── Program builder ───────────────────────────────────────────────────────────


async def admin_program_builder_message(request: Request) -> Response:
    try:
        _check_origin(request)
        body = await _json_object_body(request)
        auth = _auth(request, body)
        runtime = get_runtime()
        _require_admin(runtime, auth)
    except AuthError as exc:
        return _json({"error": str(exc)}, exc.status)
    except _BadJsonBody as exc:
        return _json({"error": str(exc)}, 400)
    except Exception:
        return _json({"error": "invalid json"}, 400)
    from ts_harness.gateway.program_builder_bff import handle_builder_message

    try:
        return _json(handle_builder_message(runtime, auth, body))
    except AuthError as exc:
        return _json({"error": str(exc)}, exc.status)
    except KeyError as exc:
        return _json({"error": str(exc).strip("'")}, 404)
    except ValueError as exc:
        return _json({"error": str(exc)}, 400)
    except Exception as exc:
        log_event("program_builder_message_error", error=str(exc))
        return _json({"error": str(exc)}, 500)


async def admin_program_builder_sessions_list(request: Request) -> Response:
    try:
        _check_origin(request)
        auth = _auth(request, {})
        runtime = get_runtime()
        _require_admin(runtime, auth)
    except AuthError as exc:
        return _json({"error": str(exc)}, exc.status)
    from ts_harness.gateway.program_builder_bff import list_builder_sessions

    return _json(list_builder_sessions(auth))


async def admin_program_builder_session_get(request: Request) -> Response:
    try:
        _check_origin(request)
        auth = _auth(request, {})
        runtime = get_runtime()
        _require_admin(runtime, auth)
    except AuthError as exc:
        return _json({"error": str(exc)}, exc.status)
    from ts_harness.gateway.program_builder_bff import builder_session_state

    try:
        return _json(builder_session_state(runtime, auth, request.path_params["session_id"]))
    except AuthError as exc:
        return _json({"error": str(exc)}, exc.status)
    except KeyError as exc:
        return _json({"error": str(exc).strip("'")}, 404)


async def admin_program_builder_activate(request: Request) -> Response:
    try:
        _check_origin(request)
        body = await _json_object_body(request)
        auth = _auth(request, body)
        runtime = get_runtime()
        _require_admin(runtime, auth)
    except AuthError as exc:
        return _json({"error": str(exc)}, exc.status)
    except _BadJsonBody as exc:
        return _json({"error": str(exc)}, 400)
    except Exception:
        return _json({"error": "invalid json"}, 400)
    from ts_harness.gateway.program_builder_bff import (
        BuilderNotReadyError,
        activate_builder_bundle,
    )

    try:
        result = activate_builder_bundle(runtime, auth, request.path_params["session_id"], body)
    except AuthError as exc:
        return _json({"error": str(exc)}, exc.status)
    except KeyError as exc:
        return _json({"error": str(exc).strip("'")}, 404)
    except BuilderNotReadyError as exc:
        return _json({"error": str(exc), "state": exc.state}, 409)
    except ValueError as exc:
        return _json({"error": str(exc)}, 400)
    return _json(result)


# ── Sessions ──────────────────────────────────────────────────────────────────


async def admin_sessions_list(request: Request) -> Response:
    try:
        _check_origin(request)
        auth = _auth(request, {})
        runtime = get_runtime()
        _require_admin(runtime, auth, "view")
    except AuthError as exc:
        return _json({"error": str(exc)}, exc.status)
    from ts_harness.gateway.admin_bff import list_sessions_admin

    channel = request.query_params.get("channel", "web")
    return _json(list_sessions_admin(runtime, auth, channel=channel or None))


async def admin_sessions_search(request: Request) -> Response:
    try:
        _check_origin(request)
        auth = _auth(request, {})
        runtime = get_runtime()
        _require_admin(runtime, auth, "view")
    except AuthError as exc:
        return _json({"error": str(exc)}, exc.status)
    from ts_harness.gateway.admin_bff import search_sessions_admin

    q = request.query_params.get("q", "")
    if not str(q or "").strip():
        return _json({"hits": []})
    try:
        limit = int(request.query_params.get("limit", "20") or "20")
    except ValueError:
        return _json({"error": "invalid limit"}, 400)
    result = search_sessions_admin(auth, q=q, limit=limit)
    runtime.audit.append(
        tenant_id=auth.tenant_id,
        action_type="sessions_searched",
        actor_id=auth.actor_id,
        payload={
            "query_length": len(q),
            "hit_count": len(result.get("hits") or []),
        },
    )
    return _json(result)


async def admin_sessions_messages(request: Request) -> Response:
    try:
        _check_origin(request)
        auth = _auth(request, {})
        _require_admin(get_runtime(), auth, "view")
    except AuthError as exc:
        return _json({"error": str(exc)}, exc.status)
    from ts_harness.gateway.admin_bff import session_messages_admin

    session_id = request.path_params["session_id"]
    try:
        return _json(session_messages_admin(session_id, auth))
    except KeyError:
        return _json({"error": "not found"}, 404)


# ── POST /admin/approvals/{id}/decide ────────────────────────────────────────


async def admin_approvals_decide(request: Request) -> Response:
    try:
        _check_origin(request)
        body = await request.json()
        auth = _auth(request, body)
        _require_admin(get_runtime(), auth, "approve_gate")
    except AuthError as exc:
        return _json({"error": str(exc)}, exc.status)
    except Exception:
        return _json({"error": "invalid json"}, 400)

    approval_id = request.path_params["id"]
    approved = bool(body.get("approved", False))
    try:
        existing = get_approval_queue().get(approval_id)
    except KeyError:
        return _json({"error": "not found"}, 404)
    if not _approval_in_tenant(existing, str(auth.tenant_id or "default")):
        return _json({"error": "not found"}, 404)
    try:
        approval, resume = decide_and_resume(
            get_approval_queue(),
            get_memory_client(),
            approval_id,
            approved=approved,
            actor_id=auth.actor_id,
            roles=list(auth.roles or []),
        )
    except KeyError:
        return _json({"error": "not found"}, 404)
    except ApprovalAlreadyDecided as exc:
        return _json({"error": str(exc), "status": exc.approval.status}, 409)
    except Exception as exc:
        log_event("approvals_decide_error", approval_id=approval_id, error=str(exc))
        return _json({"error": str(exc)}, 500)

    payload = dict(approval.__dict__)
    if resume is not None:
        payload["resume"] = resume
    return _json(payload)


# ── POST /webhooks/github ─────────────────────────────────────────────────────


async def github_webhook(request: Request) -> Response:
    raw = await request.body()
    try:
        body: dict[str, Any] = json.loads(raw or b"{}")
    except json.JSONDecodeError:
        return _json({"error": "invalid json"}, 400)

    from ts_harness.gateway.github_webhook import (
        delivery_already_handled,
        delivery_host,
        handle_github_webhook,
        remember_delivery,
        verify_delivery,
        webhook_secrets,
    )

    host = delivery_host(dict(request.headers))
    secrets = await asyncio.to_thread(webhook_secrets, host)
    delivery_id = request.headers.get("x-github-delivery", "").strip()
    event_name = request.headers.get("x-github-event", "")
    if secrets:
        signature = request.headers.get("x-hub-signature-256", "")
        if not verify_delivery(raw, signature, secrets):
            return _json({"error": "invalid github signature"}, 401)
        if not delivery_id:
            return _json({"error": "missing X-GitHub-Delivery"}, 400)
        if await asyncio.to_thread(delivery_already_handled, delivery_id):
            return _json({"status": "duplicate", "delivery_id": delivery_id})
    else:
        # Fall back to gateway token auth when webhook secret is unset (dev/smoke).
        # The host header is the caller's, so anyone can land here: only a service or
        # admin credential may post an unsigned delivery, never any signed-in viewer.
        try:
            _check_origin(request)
            fallback_auth = _auth(request, body)
            _require_admin(get_runtime(), fallback_auth, "edit_config")
        except AuthError as exc:
            return _json({"error": str(exc)}, exc.status)

    runtime = get_runtime()
    try:
        result = await asyncio.to_thread(
            handle_github_webhook,
            body,
            tenant_id=str(body.get("tenant_id") or runtime.config.gateway.default_tenant_id),
            event_name=event_name,
            host=host,
        )
        audit_payload = {
            "event": event_name,
            "kind": result.get("kind"),
            "status": result.get("status"),
            "pr_url": result.get("pr_url"),
        }
        if result.get("merged_by"):
            audit_payload["merged_by"] = result["merged_by"]
            audit_payload["merge_sha"] = result.get("merge_sha")
        runtime.audit.append(
            tenant_id=str(body.get("tenant_id") or runtime.config.gateway.default_tenant_id),
            action_type="github_webhook",
            actor_id="github-webhook",
            payload=audit_payload,
        )
        if delivery_id:
            await asyncio.to_thread(remember_delivery, delivery_id, host=host, event=event_name)
        return _json(result)
    except ValueError as exc:
        if "no tasks awaiting external event" not in str(exc):
            log_event("github_webhook_error", error=str(exc))
            return _json({"error": str(exc)}, 500)
        # An event for a workflow that is not waiting (it moved on, was revised or cancelled) is
        # expected, not a failure: answering 500 marks the delivery failed in GitHub.
        log_event("github_webhook_ignored", github_event=event_name, reason=str(exc))
        if delivery_id:
            await asyncio.to_thread(remember_delivery, delivery_id, host=host, event=event_name)
        return _json({"status": "ignored", "reason": str(exc)})
    except Exception as exc:
        log_event("github_webhook_error", error=str(exc))
        return _json({"error": str(exc)}, 500)


# ── POST /webhooks/smoke ──────────────────────────────────────────────────────

# A smoke report lists at most 50 failures of a few KB each.
_SMOKE_REPORT_MAX_BYTES = 256 * 1024


async def smoke_report_webhook(request: Request) -> Response:
    """A web repository's nightly smoke run failed: propose one bug for what is new.

    Authenticated with the repository's own report token (Bearer), not a console session, so
    GitHub Actions can call it. See ts_harness.workflows.nightly_smoke.
    """
    raw = await request.body()
    if len(raw) > _SMOKE_REPORT_MAX_BYTES:
        return _json({"error": "report too large"}, 413)
    try:
        body: Any = json.loads(raw or b"{}")
    except json.JSONDecodeError:
        return _json({"error": "invalid json"}, 400)

    from ts_harness.workflows.nightly_smoke import SmokeReportError, bearer, handle_smoke_report

    runtime = get_runtime()
    tenant_id = str(runtime.config.gateway.default_tenant_id)
    try:
        result = await asyncio.to_thread(
            handle_smoke_report,
            body,
            bearer(request.headers.get("authorization")),
            tenant_id=tenant_id,
        )
    except SmokeReportError as exc:
        if exc.status == 401:
            log_event("smoke_report_unauthorized")
        return _json({"error": str(exc)}, exc.status)
    except Exception as exc:  # noqa: BLE001
        log_event("smoke_report_error", error=str(exc))
        return _json({"error": "the smoke report could not be handled"}, 500)
    runtime.audit.append(
        tenant_id=tenant_id,
        action_type="smoke_report",
        actor_id="nightly-smoke",
        payload={k: result.get(k) for k in ("status", "repo", "program_id", "new_failures", "known_failures")},
    )
    return _json(result, 202 if result.get("status") == "proposed" else 200)


# ── GET/POST /webhooks/smoke/frames ───────────────────────────────────────────


async def smoke_frames_list(request: Request) -> Response:
    """The design frames a web repository's nightly run should capture (route and size).

    Same per-repository token as the smoke report. See ts_harness.workflows.design_conformance.
    """
    from ts_harness.memory.client import get_memory_client
    from ts_harness.workflows.design_conformance import frames_manifest
    from ts_harness.workflows.nightly_smoke import SECRET_ENV, bearer, report_secret, token_matches

    repo = str(request.query_params.get("repo") or "")[:200]
    if not report_secret():
        return _json({"error": f"smoke reports are off: {SECRET_ENV} is not set"}, 503)
    if not repo or not token_matches(repo, bearer(request.headers.get("authorization"))):
        log_event("smoke_frames_unauthorized")
        return _json({"error": "invalid smoke report token for this repository"}, 401)
    try:
        manifest = await asyncio.to_thread(frames_manifest, repo, memory=get_memory_client())
    except Exception as exc:  # noqa: BLE001
        log_event("smoke_frames_error", error=str(exc))
        return _json({"error": "the frame list could not be read"}, 500)
    return _json(manifest)


async def smoke_frames_report(request: Request) -> Response:
    """A nightly run captured the frames: compare them with the design, propose one bug for what's new."""
    raw = await request.body()
    if len(raw) > _SMOKE_REPORT_MAX_BYTES:
        return _json({"error": "report too large"}, 413)
    try:
        body: Any = json.loads(raw or b"{}")
    except json.JSONDecodeError:
        return _json({"error": "invalid json"}, 400)

    from ts_harness.workflows.design_conformance import handle_frames_report
    from ts_harness.workflows.nightly_smoke import SmokeReportError, bearer

    runtime = get_runtime()
    tenant_id = str(runtime.config.gateway.default_tenant_id)
    try:
        result = await asyncio.to_thread(
            handle_frames_report, body, bearer(request.headers.get("authorization")), tenant_id=tenant_id
        )
    except SmokeReportError as exc:
        if exc.status == 401:
            log_event("smoke_frames_unauthorized")
        return _json({"error": str(exc)}, exc.status)
    except Exception as exc:  # noqa: BLE001
        log_event("smoke_frames_error", error=str(exc))
        return _json({"error": "the frame captures could not be compared"}, 500)
    runtime.audit.append(
        tenant_id=tenant_id,
        action_type="design_conformance_report",
        actor_id="nightly-smoke",
        payload={k: result.get(k) for k in ("status", "repo", "program_id", "findings", "new_findings")},
    )
    return _json(result, 202 if result.get("status") == "proposed" else 200)


# ── POST /channels/{channel} and /channels/{channel}/{path:path} ──────────────


async def channel_webhook(request: Request) -> Response:
    channel = request.path_params["channel"]
    raw = await request.body()
    try:
        body: dict[str, Any] = json.loads(raw or b"{}")
    except json.JSONDecodeError:
        return _json({"error": "invalid json"}, 400)

    runtime = get_runtime()
    url_path: str = request.url.path

    try:
        _check_origin(request)
        if url_path.endswith("/send-test"):
            auth = _auth(request, body)
            # Posts as the bot to any channel: an operator action, not a chat message.
            _require_admin(runtime, auth, "edit_config")
        else:
            auth = await _auth_channel(request, channel, body, raw)
    except AuthError as exc:
        get_runtime().audit.append(
            tenant_id="unknown",
            action_type="auth_failure",
            actor_id="unknown",
            payload={"error": str(exc), "channel": channel},
        )
        return _json({"error": str(exc)}, exc.status)

    if url_path.endswith("/send-test"):
        result = get_channel_router().send(
            channel,
            {
                "channel": body.get("channel") or body.get("to") or "",
                "text": body.get("text", "TS Harness release gate"),
                "thread_id": body.get("thread_id"),
            },
            tenant_id=body.get("tenant_id") or runtime.config.gateway.default_tenant_id,
        )
        return _json(result)

    try:
        result = runtime.handle_channel_webhook(channel, body, auth)
        return _json(result)
    except Exception as exc:
        log_event("channel_webhook_error", channel=channel, error=str(exc))
        return _json({"error": str(exc)}, 500)


# ── SCIM v2 ───────────────────────────────────────────────────────────────────

_SCIM_MEDIA_TYPE = "application/scim+json"
_SCIM_ERROR_SCHEMA = "urn:ietf:params:scim:api:messages:2.0:Error"


def _scim_json(data: Any, status: int = 200) -> Response:
    return Response(json.dumps(data, default=str), status_code=status, media_type=_SCIM_MEDIA_TYPE)


def _scim_error(detail: str, status: int) -> Response:
    return _scim_json({"schemas": [_SCIM_ERROR_SCHEMA], "detail": detail, "status": str(status)}, status)


def _scim_denied(request: Request) -> Response | None:
    """SCIM uses its own bearer token (``TS_HARNESS_SCIM_TOKEN``); unset means SCIM is off."""
    expected = os.environ.get("TS_HARNESS_SCIM_TOKEN", "").strip()
    if not expected:
        return _scim_error("SCIM provisioning is not enabled", 404)
    presented = str(request.headers.get("authorization") or "")
    if not hmac.compare_digest(presented.encode(), f"Bearer {expected}".encode()):
        return _scim_error("invalid SCIM token", 401)
    return None


async def scim_resource(request: Request) -> Response:
    denied = _scim_denied(request)
    if denied is not None:
        return denied
    resource = request.path_params["resource"]
    resource_id = request.path_params.get("id")
    body: dict[str, Any] | None = None
    if request.method in {"POST", "PUT", "PATCH"}:
        try:
            body = await request.json()
        except Exception:
            return _scim_error("invalid JSON", 400)
        if not isinstance(body, dict):
            return _scim_error("request body must be a JSON object", 400)
    query = {key: request.query_params.get(key) or "" for key in ("filter", "startIndex", "count")}
    path = resource if not resource_id else f"{resource}/{resource_id}"
    try:
        status, data = await asyncio.to_thread(
            get_memory_client().scim_request,
            request.method,
            path,
            tenant_id=str(get_runtime().config.gateway.default_tenant_id or "default"),
            query=query,
            body=body,
        )
    except Exception as exc:  # noqa: BLE001
        return _scim_error(f"directory unavailable: {exc}", 502)
    if request.method == "DELETE" and status < 400:
        return Response(status_code=204)
    if status < 400:
        log_event("scim_provisioning", method=request.method, resource=resource, status=status)
    return _scim_json(data, status)


async def scim_service_provider_config(request: Request) -> Response:
    denied = _scim_denied(request)
    if denied is not None:
        return denied
    return _scim_json(
        {
            "schemas": ["urn:ietf:params:scim:schemas:core:2.0:ServiceProviderConfig"],
            "patch": {"supported": True},
            "bulk": {"supported": False, "maxOperations": 0, "maxPayloadSize": 0},
            "filter": {"supported": True, "maxResults": 500},
            "changePassword": {"supported": False},
            "sort": {"supported": False},
            "etag": {"supported": False},
            "authenticationSchemes": [
                {"type": "oauthbearertoken", "name": "Bearer token", "description": "TS_HARNESS_SCIM_TOKEN"}
            ],
        }
    )


# ── Application assembly ──────────────────────────────────────────────────────

routes = [
    # Read-only probes
    Route("/healthz", endpoint=healthz, methods=["GET"]),
    Route("/metrics", endpoint=metrics, methods=["GET"]),
    Route("/skills/doctor", endpoint=skills_doctor, methods=["GET"]),
    Route("/mcp/tools", endpoint=mcp_tools, methods=["GET"]),
    Route("/connectors/google-workspace/tools", endpoint=connector_google_workspace_tools, methods=["GET"]),
    Route("/oauth/google/start", endpoint=oauth_google_start, methods=["GET"]),
    Route("/oauth/google/callback", endpoint=oauth_google_callback, methods=["GET"]),
    Route("/memory/smoke", endpoint=memory_smoke, methods=["GET"]),
    # Workflow
    Route("/workflow/dispatch", endpoint=workflow_dispatch, methods=["POST"]),
    Route("/workflow/present-artifact", endpoint=workflow_present_artifact, methods=["POST"]),
    Route("/workflow/cancel", endpoint=workflow_cancel, methods=["POST"]),
    # Session
    Route("/session/message", endpoint=session_message, methods=["POST"]),
    Route("/intake/uploads", endpoint=intake_upload, methods=["POST"]),
    # Scheduler / cron
    Route("/cron/trigger", endpoint=cron_trigger, methods=["POST"]),
    # Sandbox
    Route("/sandbox/deny-check", endpoint=sandbox_deny_check, methods=["POST"]),
    # Admin
    Route("/admin/secrets/reload", endpoint=admin_secrets_reload, methods=["POST"]),
    Route("/admin/skills/drafts", endpoint=admin_skills_drafts_list, methods=["GET"]),
    Route("/admin/skills/drafts", endpoint=admin_skills_drafts_create, methods=["POST"]),
    Route(
        "/admin/skills/drafts/{skill_id}/files/{file_path:path}",
        endpoint=admin_skills_drafts_file,
        methods=["GET"],
    ),
    Route(
        "/admin/skills/drafts/{skill_id:path}/approve",
        endpoint=admin_skills_drafts_approve,
        methods=["POST"],
    ),
    Route(
        "/admin/skills/drafts/{skill_id:path}/reject",
        endpoint=admin_skills_drafts_reject,
        methods=["POST"],
    ),
    Route("/admin/skills/drafts/{skill_id:path}", endpoint=admin_skills_drafts_get, methods=["GET"]),
    Route("/admin/skills", endpoint=admin_skills_catalog_list, methods=["GET"]),
    Route("/admin/skills/{skill_id:path}", endpoint=admin_skills_catalog_get, methods=["GET"]),
    Route("/admin/approvals", endpoint=admin_approvals_list, methods=["GET"]),
    Route("/admin/approvals/{id}", endpoint=admin_approvals_get, methods=["GET"]),
    Route("/admin/approvals/{id}/decide", endpoint=admin_approvals_decide, methods=["POST"]),
    Route("/admin/auth/session", endpoint=admin_auth_session, methods=["POST"]),
    Route("/admin/auth/logout", endpoint=admin_auth_logout, methods=["POST"]),
    Route("/admin/auth/config", endpoint=admin_auth_config, methods=["GET"]),
    Route("/admin/inbox", endpoint=admin_inbox, methods=["GET"]),
    Route("/admin/programs", endpoint=admin_programs_list, methods=["GET"]),
    Route("/admin/programs/{id}/status", endpoint=admin_programs_status, methods=["GET"]),
    Route("/admin/programs/{id}/evidence", endpoint=admin_programs_evidence, methods=["GET"]),
    Route("/admin/programs/{id}/phases/{phase}/activity", endpoint=admin_programs_phase_activity, methods=["GET"]),
    Route("/admin/programs/{id}/board", endpoint=admin_programs_board, methods=["GET"]),
    Route("/admin/programs/{id}/tickets/{workflow_id}/story", endpoint=admin_ticket_story, methods=["GET"]),
    Route("/admin/live", endpoint=admin_live, methods=["GET"]),
    Route("/admin/live/files", endpoint=admin_live_files, methods=["GET"]),
    Route("/admin/live/files/{event_id}", endpoint=admin_file_event, methods=["GET"]),
    Route("/admin/coding-jobs/{job_id}/files", endpoint=admin_coding_job_files, methods=["GET"]),
    Route("/admin/proposals/cancel", endpoint=admin_proposals_cancel, methods=["POST"]),
    Route("/admin/history", endpoint=admin_history, methods=["GET"]),
    Route("/admin/metrics", endpoint=admin_metrics, methods=["GET"]),
    Route("/admin/improvements", endpoint=admin_improvements, methods=["GET"]),
    Route("/admin/improvements/{proposal_id}/decision", endpoint=admin_improvement_decision, methods=["POST"]),
    Route("/admin/programs/{id}/advance", endpoint=admin_programs_advance, methods=["POST"]),
    Route(
        "/admin/programs/{id}/department-memory",
        endpoint=admin_programs_department_memory,
        methods=["POST"],
    ),
    Route("/admin/programs/{id}/cancel", endpoint=admin_programs_cancel, methods=["POST"]),
    Route("/admin/programs/{id}/access", endpoint=admin_programs_access_get, methods=["GET"]),
    Route("/admin/programs/{id}/access", endpoint=admin_programs_access_grant, methods=["POST"]),
    Route(
        "/admin/programs/{id}/access/{principal_type}/{principal_id:path}",
        endpoint=admin_programs_access_revoke,
        methods=["DELETE"],
    ),
    Route("/admin/programs/{id}/visibility", endpoint=admin_programs_visibility, methods=["PATCH"]),
    Route("/admin/directory/search", endpoint=admin_directory_search, methods=["GET"]),
    Route("/admin/programs/{id}/links/{to_id}", endpoint=admin_programs_unlink, methods=["DELETE"]),
    Route("/admin/programs/{id}/links", endpoint=admin_programs_link, methods=["POST"]),
    Route("/admin/programs/{id}", endpoint=admin_programs_get, methods=["GET"]),
    Route("/admin/programs/{id}", endpoint=admin_programs_patch, methods=["PATCH"]),
    Route("/admin/workflows/gate-review", endpoint=admin_workflows_gate_review, methods=["GET"]),
    Route("/admin/workflows/approve", endpoint=admin_workflows_approve, methods=["POST"]),
    Route("/admin/workflows/decide", endpoint=admin_workflows_decide, methods=["POST"]),
    Route("/admin/workflows/{workflow_id}/take-over", endpoint=admin_take_over, methods=["GET"]),
    Route("/admin/workflows/amend", endpoint=admin_workflows_amend, methods=["POST"]),
    Route("/admin/self-checks", endpoint=admin_self_checks, methods=["GET"]),
    Route("/admin/pause", endpoint=admin_pause_state, methods=["GET"]),
    Route("/admin/pause", endpoint=admin_pause, methods=["POST"]),
    Route("/admin/resume", endpoint=admin_resume, methods=["POST"]),
    Route("/admin/workflows/{workflow_id}/amendments", endpoint=admin_workflow_amendments, methods=["GET"]),
    Route("/admin/workflows/reject", endpoint=admin_workflows_reject, methods=["POST"]),
    Route("/admin/workflow-definitions", endpoint=admin_workflow_definitions_list, methods=["GET"]),
    Route(
        "/admin/workflow-definitions/catalog",
        endpoint=admin_workflow_definitions_catalog,
        methods=["GET"],
    ),
    Route(
        "/admin/workflow-definitions/drafts",
        endpoint=admin_workflow_definition_drafts_create,
        methods=["POST"],
    ),
    Route(
        "/admin/workflow-definitions/drafts/{draft_id}/validate",
        endpoint=admin_workflow_definition_drafts_validate,
        methods=["POST"],
    ),
    Route(
        "/admin/workflow-definitions/drafts/{draft_id}/activate",
        endpoint=admin_workflow_definition_drafts_activate,
        methods=["POST"],
    ),
    Route(
        "/admin/workflow-definitions/drafts/{draft_id}",
        endpoint=admin_workflow_definition_drafts_get,
        methods=["GET"],
    ),
    Route(
        "/admin/workflow-definitions/drafts/{draft_id}",
        endpoint=admin_workflow_definition_drafts_update,
        methods=["PUT"],
    ),
    Route(
        "/admin/workflow-definitions/drafts/{draft_id}",
        endpoint=admin_workflow_definition_drafts_delete,
        methods=["DELETE"],
    ),
    Route(
        "/admin/workflow-definitions/{workflow_type}/start",
        endpoint=admin_workflow_definition_start,
        methods=["POST"],
    ),
    Route(
        "/admin/workflow-definitions/{workflow_type}",
        endpoint=admin_workflow_definitions_get,
        methods=["GET"],
    ),
    Route(
        "/admin/routing-definitions",
        endpoint=admin_routing_definitions_get,
        methods=["GET"],
    ),
    Route(
        "/admin/routing-definitions/drafts",
        endpoint=admin_routing_definition_drafts_create,
        methods=["POST"],
    ),
    Route(
        "/admin/routing-definitions/drafts/{draft_id}/validate",
        endpoint=admin_routing_definition_drafts_validate,
        methods=["POST"],
    ),
    Route(
        "/admin/routing-definitions/drafts/{draft_id}/activate",
        endpoint=admin_routing_definition_drafts_activate,
        methods=["POST"],
    ),
    Route(
        "/admin/routing-definitions/drafts/{draft_id}",
        endpoint=admin_routing_definition_drafts_get,
        methods=["GET"],
    ),
    Route(
        "/admin/routing-definitions/drafts/{draft_id}",
        endpoint=admin_routing_definition_drafts_update,
        methods=["PUT"],
    ),
    Route(
        "/admin/mcp-settings",
        endpoint=admin_mcp_settings_get,
        methods=["GET"],
    ),
    Route(
        "/admin/mcp-settings/activate",
        endpoint=admin_mcp_settings_activate,
        methods=["POST"],
    ),
    Route(
        "/admin/mcp-settings/drafts",
        endpoint=admin_mcp_settings_drafts_create,
        methods=["POST"],
    ),
    Route(
        "/admin/mcp-settings/drafts/{draft_id}/validate",
        endpoint=admin_mcp_settings_drafts_validate,
        methods=["POST"],
    ),
    Route(
        "/admin/mcp-settings/drafts/{draft_id}",
        endpoint=admin_mcp_settings_drafts_update,
        methods=["PUT"],
    ),
    Route(
        "/internal/coding-jobs/{job_id}/github-token",
        endpoint=internal_coding_job_github_token,
        methods=["POST"],
    ),
    Route(
        "/internal/coding-jobs/{job_id}/attachment",
        endpoint=internal_coding_job_attachment,
        methods=["GET"],
    ),
    Route("/admin/github", endpoint=admin_github, methods=["GET"]),
    Route("/admin/github/sync", endpoint=admin_github_sync, methods=["POST"]),
    Route("/admin/budgets", endpoint=admin_budgets, methods=["GET"]),
    Route("/admin/budgets/{team_id}/raise", endpoint=admin_budget_raise, methods=["POST"]),
    Route("/admin/budgets/programs/{program_id}", endpoint=admin_program_budget, methods=["GET", "PUT"]),
    Route("/admin/knowledge/notes", endpoint=admin_knowledge_notes, methods=["GET"]),
    Route("/admin/knowledge/notes/{note_id}", endpoint=admin_knowledge_note, methods=["GET"]),
    Route("/admin/notes", endpoint=admin_org_notes, methods=["GET", "POST"]),
    Route("/admin/notes/{note_id}", endpoint=admin_note, methods=["PATCH"]),
    Route("/admin/notes/{note_id}/status", endpoint=admin_note_status, methods=["POST"]),
    Route("/admin/notes/{note_id}/versions", endpoint=admin_note_versions, methods=["GET"]),
    Route("/admin/notes/{note_id}/restore", endpoint=admin_note_restore, methods=["POST"]),
    Route("/admin/projects", endpoint=admin_projects, methods=["GET", "POST"]),
    Route("/admin/projects/{project_id}/notes", endpoint=admin_project_notes, methods=["GET", "POST"]),
    Route(
        "/admin/projects/{project_id}/notes/{note_id}/promote",
        endpoint=admin_project_note_promote,
        methods=["POST"],
    ),
    Route("/admin/projects/{project_id}", endpoint=admin_project, methods=["GET", "PUT"]),
    Route("/admin/projects/{project_id}/checklist", endpoint=admin_project_checklist, methods=["GET"]),
    Route("/admin/projects/{project_id}/repositories", endpoint=admin_project_repositories, methods=["GET", "POST"]),
    Route(
        "/admin/projects/{project_id}/repositories/{repository_id}",
        endpoint=admin_project_repository,
        methods=["PUT", "DELETE"],
    ),
    Route(
        "/admin/projects/{project_id}/registries",
        endpoint=admin_project_registries,
        methods=["GET", "POST"],
    ),
    Route(
        "/admin/projects/{project_id}/registries/{registry_id}",
        endpoint=admin_project_registry,
        methods=["PUT", "DELETE"],
    ),
    Route(
        "/admin/projects/{project_id}/registries/{registry_id}/test",
        endpoint=admin_project_registry_test,
        methods=["POST"],
    ),
    Route("/admin/agents", endpoint=admin_agents_get, methods=["GET"]),
    Route("/admin/agents/drafts", endpoint=admin_agents_drafts_create, methods=["POST"]),
    Route(
        "/admin/agents/drafts/{draft_id}",
        endpoint=admin_agents_drafts_update,
        methods=["PUT"],
    ),
    Route(
        "/admin/agents/drafts/{draft_id}/validate",
        endpoint=admin_agents_drafts_validate,
        methods=["POST"],
    ),
    Route("/admin/agents/activate", endpoint=admin_agents_activate, methods=["POST"]),
    Route(
        "/admin/mcp/catalog",
        endpoint=admin_mcp_catalog_get,
        methods=["GET"],
    ),
    Route(
        "/admin/mcp/servers/{name}/test",
        endpoint=admin_mcp_server_test,
        methods=["POST"],
    ),
    Route(
        "/admin/runtime-settings",
        endpoint=admin_runtime_settings_get,
        methods=["GET"],
    ),
    Route(
        "/admin/runtime-settings/activate",
        endpoint=admin_runtime_settings_activate,
        methods=["POST"],
    ),
    Route(
        "/admin/runtime-settings/drafts",
        endpoint=admin_runtime_settings_drafts_create,
        methods=["POST"],
    ),
    Route(
        "/admin/runtime-settings/drafts/{draft_id}/validate",
        endpoint=admin_runtime_settings_drafts_validate,
        methods=["POST"],
    ),
    Route(
        "/admin/runtime-settings/drafts/{draft_id}/activate",
        endpoint=admin_runtime_settings_drafts_activate,
        methods=["POST"],
    ),
    Route(
        "/admin/runtime-settings/drafts/{draft_id}",
        endpoint=admin_runtime_settings_drafts_get,
        methods=["GET"],
    ),
    Route(
        "/admin/runtime-settings/drafts/{draft_id}",
        endpoint=admin_runtime_settings_drafts_update,
        methods=["PUT"],
    ),
    Route("/admin/workflow-fragments", endpoint=admin_workflow_fragments_list, methods=["GET"]),
    Route(
        "/admin/workflow-fragments/drafts",
        endpoint=admin_workflow_fragment_drafts_create,
        methods=["POST"],
    ),
    Route(
        "/admin/workflow-fragments/drafts/{draft_id}/validate",
        endpoint=admin_workflow_fragment_drafts_validate,
        methods=["POST"],
    ),
    Route(
        "/admin/workflow-fragments/drafts/{draft_id}/activate",
        endpoint=admin_workflow_fragment_drafts_activate,
        methods=["POST"],
    ),
    Route(
        "/admin/workflow-fragments/drafts/{draft_id}",
        endpoint=admin_workflow_fragment_drafts_get,
        methods=["GET"],
    ),
    Route(
        "/admin/workflow-fragments/drafts/{draft_id}",
        endpoint=admin_workflow_fragment_drafts_update,
        methods=["PUT"],
    ),
    Route(
        "/admin/workflow-fragments/drafts/{draft_id}",
        endpoint=admin_workflow_fragment_drafts_delete,
        methods=["DELETE"],
    ),
    Route(
        "/admin/workflow-fragments/{fragment_id}",
        endpoint=admin_workflow_fragments_get,
        methods=["GET"],
    ),
    Route(
        "/admin/program-definitions",
        endpoint=admin_program_definitions_list,
        methods=["GET"],
    ),
    Route(
        "/admin/program-definitions/catalog",
        endpoint=admin_program_definitions_catalog,
        methods=["GET"],
    ),
    Route(
        "/admin/program-definitions/drafts",
        endpoint=admin_program_definition_drafts_create,
        methods=["POST"],
    ),
    Route(
        "/admin/program-definitions/drafts/{draft_id}/validate",
        endpoint=admin_program_definition_drafts_validate,
        methods=["POST"],
    ),
    Route(
        "/admin/program-definitions/drafts/{draft_id}/activate",
        endpoint=admin_program_definition_drafts_activate,
        methods=["POST"],
    ),
    Route(
        "/admin/program-definitions/drafts/{draft_id}",
        endpoint=admin_program_definition_drafts_get,
        methods=["GET"],
    ),
    Route(
        "/admin/program-definitions/drafts/{draft_id}",
        endpoint=admin_program_definition_drafts_update,
        methods=["PUT"],
    ),
    Route(
        "/admin/program-definitions/drafts/{draft_id}",
        endpoint=admin_program_definition_drafts_delete,
        methods=["DELETE"],
    ),
    Route(
        "/admin/program-builder/message",
        endpoint=admin_program_builder_message,
        methods=["POST"],
    ),
    Route(
        "/admin/program-builder/sessions",
        endpoint=admin_program_builder_sessions_list,
        methods=["GET"],
    ),
    Route(
        "/admin/program-builder/sessions/{session_id}/activate",
        endpoint=admin_program_builder_activate,
        methods=["POST"],
    ),
    Route(
        "/admin/program-builder/sessions/{session_id}",
        endpoint=admin_program_builder_session_get,
        methods=["GET"],
    ),
    Route(
        "/admin/program-definitions/{program_type}/start",
        endpoint=admin_program_definition_start,
        methods=["POST"],
    ),
    Route(
        "/admin/program-definitions/{program_type}",
        endpoint=admin_program_definitions_get,
        methods=["GET"],
    ),
    Route("/admin/workflows/{id}", endpoint=admin_workflows_get, methods=["GET"]),
    Route("/admin/cron/jobs", endpoint=admin_cron_jobs_list, methods=["GET"]),
    Route("/admin/cron/jobs", endpoint=admin_cron_jobs_create, methods=["POST"]),
    Route("/admin/cron/jobs/{name}/trigger", endpoint=admin_cron_jobs_trigger, methods=["POST"]),
    Route("/admin/cron/jobs/{name}", endpoint=admin_cron_jobs_update, methods=["PUT"]),
    Route("/admin/cron/jobs/{name}", endpoint=admin_cron_jobs_delete, methods=["DELETE"]),
    Route("/admin/sessions", endpoint=admin_sessions_list, methods=["GET"]),
    Route("/admin/sessions/search", endpoint=admin_sessions_search, methods=["GET"]),
    Route(
        "/admin/sessions/{session_id}/messages",
        endpoint=admin_sessions_messages,
        methods=["GET"],
    ),
    # SCIM v2
    Route("/scim/v2/ServiceProviderConfig", endpoint=scim_service_provider_config, methods=["GET"]),
    Route("/scim/v2/{resource:str}", endpoint=scim_resource, methods=["GET", "POST"]),
    Route("/scim/v2/{resource:str}/{id:str}", endpoint=scim_resource, methods=["GET", "PUT", "PATCH", "DELETE"]),
    # GitHub merge webhook bridge
    Route("/webhooks/github", endpoint=github_webhook, methods=["POST"]),
    # Nightly smoke failures from web repositories (per-repository token)
    Route("/webhooks/smoke", endpoint=smoke_report_webhook, methods=["POST"]),
    Route("/webhooks/smoke/frames", endpoint=smoke_frames_list, methods=["GET"]),
    Route("/webhooks/smoke/frames", endpoint=smoke_frames_report, methods=["POST"]),
    # Channel webhooks — specific sub-paths before the bare channel route
    Mount(
        "/channels",
        routes=[
            Route("/{channel}/{path:path}", endpoint=channel_webhook, methods=["POST"]),
            Route("/{channel}", endpoint=channel_webhook, methods=["POST"]),
        ],
    ),
]

app = Starlette(
    routes=routes,
    middleware=[
        Middleware(
            _TimeoutMiddleware,
            timeout=float(os.environ.get("TS_HARNESS_REQUEST_TIMEOUT", "300")),
            dispatch_timeout=float(
                os.environ.get("TS_HARNESS_DISPATCH_REQUEST_TIMEOUT", "7200")
            ),
        ),
        Middleware(_AdminGuardMiddleware),
        Middleware(_BodyLimitMiddleware),
        Middleware(_TraceMiddleware),
    ],
)
