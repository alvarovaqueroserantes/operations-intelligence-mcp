"""ASGI boundary for the private gateway-to-core MCP hop.

The public Cloudflare Worker is responsible for OAuth/OIDC.  This wrapper is
the second half of that boundary: it verifies a short-lived HMAC-signed
``TenantContext`` on *every* Streamable HTTP request before the MCP server can
run a tool.  It deliberately does not trust client-provided tenant fields.
"""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable
from typing import Any
from urllib.parse import unquote

from .audit import record_call
from .settings import ConnectorSettings
from .tenancy import bind_tenant_context, current_tenant_context, tenant_context_from_gateway_headers
from .workspace import WorkspaceStore


ASGIApp = Callable[[dict[str, Any], Callable[[], Awaitable[dict[str, Any]]], Callable[[dict[str, Any]], Awaitable[None]]], Awaitable[None]]


class GatewayTenantContextMiddleware:
    """Reject direct production access to the private MCP core.

    Context is held in a ``ContextVar`` rather than a mutable global so two
    concurrent Streamable HTTP sessions cannot accidentally share a tenant.
    The gateway signs a fresh context per request; old/replayed headers are
    rejected by the bounded timestamp check in ``tenant_context_from_gateway_headers``.
    """

    def __init__(self, app: ASGIApp, settings: ConnectorSettings, *, protected_paths: tuple[str, ...] = ("/mcp", "/internal/upload")) -> None:
        self.app = app
        self.settings = settings
        self.protected_paths = protected_paths

    async def __call__(
        self,
        scope: dict[str, Any],
        receive: Callable[[], Awaitable[dict[str, Any]]],
        send: Callable[[dict[str, Any]], Awaitable[None]],
    ) -> None:
        if scope.get("type") != "http" or scope.get("path") not in self.protected_paths:
            await self.app(scope, receive, send)
            return

        headers = {
            bytes(key).decode("latin-1"): bytes(value).decode("latin-1")
            for key, value in scope.get("headers", [])
        }
        try:
            context = tenant_context_from_gateway_headers(
                headers,
                self.settings.gateway_shared_secret,
                max_age_seconds=self.settings.gateway_context_max_age_seconds,
            )
            self.settings.require_tenant(context.tenant_id)
        except Exception:
            record_call(
                self.settings.audit_log,
                tool="gateway_context",
                tenant_id="unknown",
                request_id="unknown",
                outcome="denied",
            )
            await _send_text(send, 401, "Private gateway identity is required")
            return

        with bind_tenant_context(context):
            await self.app(scope, receive, send)


class PrivateUploadRoute:
    """Raw-body upload route reachable only behind the signed gateway wrapper."""

    def __init__(self, app: ASGIApp, settings: ConnectorSettings, workspace: WorkspaceStore, *, max_bytes: int = 8 * 1024 * 1024) -> None:
        self.app, self.settings, self.workspace, self.max_bytes = app, settings, workspace, max_bytes

    async def __call__(
        self,
        scope: dict[str, Any],
        receive: Callable[[], Awaitable[dict[str, Any]]],
        send: Callable[[dict[str, Any]], Awaitable[None]],
    ) -> None:
        if scope.get("type") != "http" or scope.get("path") != "/internal/upload":
            await self.app(scope, receive, send)
            return
        if scope.get("method") != "POST":
            await _send_json(send, 405, {"error": "POST required"})
            return
        context = current_tenant_context(self.settings)
        try:
            context.require_scope("workspace.ingest")
            headers = {bytes(key).decode("latin-1").lower(): bytes(value).decode("latin-1") for key, value in scope.get("headers", [])}
            if headers.get("content-type", "").split(";", 1)[0].lower() != "application/octet-stream":
                raise ValueError("Upload content type must be application/octet-stream")
            expected_sha256 = headers.get("x-upload-sha256")
            if not expected_sha256 or len(expected_sha256) != 64 or any(character not in "0123456789abcdefABCDEF" for character in expected_sha256):
                raise ValueError("A full SHA-256 digest is required")
            file_name = unquote(headers.get("x-upload-filename", ""))
            declared_length = headers.get("content-length")
            if declared_length and int(declared_length) > self.max_bytes:
                raise OverflowError("Upload exceeds the 8 MiB limit")
            chunks: list[bytes] = []
            total = 0
            while True:
                event = await receive()
                if event["type"] == "http.disconnect":
                    raise ConnectionError("Upload disconnected")
                if event["type"] != "http.request":
                    raise ValueError("Unexpected upload stream event")
                chunk = event.get("body", b"")
                total += len(chunk)
                if total > self.max_bytes:
                    raise OverflowError("Upload exceeds the 8 MiB limit")
                chunks.append(chunk)
                if not event.get("more_body", False):
                    break
            manifest = self.workspace.ingest_uploaded_file(
                context, file_name, b"".join(chunks), expected_sha256=expected_sha256
            )
        except PermissionError:
            record_call(self.settings.audit_log, tool="ingest_workspace_upload", tenant_id=context.tenant_id, subject_id=context.subject_id, request_id=context.request_id, required_scope="workspace.ingest", outcome="denied")
            await _send_json(send, 403, {"error": "Workspace ingestion permission is required"})
            return
        except OverflowError:
            record_call(self.settings.audit_log, tool="ingest_workspace_upload", tenant_id=context.tenant_id, subject_id=context.subject_id, request_id=context.request_id, required_scope="workspace.ingest", outcome="rejected_oversized")
            await _send_json(send, 413, {"error": "Upload exceeds the 8 MiB limit"})
            return
        except (ValueError, MemoryError, ConnectionError) as error:
            record_call(self.settings.audit_log, tool="ingest_workspace_upload", tenant_id=context.tenant_id, subject_id=context.subject_id, request_id=context.request_id, required_scope="workspace.ingest", outcome="rejected_invalid")
            await _send_json(send, 400, {"error": str(error)})
            return
        record_call(self.settings.audit_log, tool="ingest_workspace_upload", tenant_id=context.tenant_id, subject_id=context.subject_id, request_id=context.request_id, required_scope="workspace.ingest", data_boundary="tenant_private_only", outcome="allowed")
        await _send_json(send, 201, manifest.model_dump(mode="json"))


def wrap_streamable_http_app(app: ASGIApp, settings: ConnectorSettings, workspace: WorkspaceStore | None = None) -> ASGIApp:
    """Add the trusted gateway requirement only to a production core."""
    if settings.environment != "production":
        return app
    if workspace is not None:
        app = PrivateUploadRoute(app, settings, workspace)
    return GatewayTenantContextMiddleware(app, settings)


async def _send_json(send: Callable[[dict[str, Any]], Awaitable[None]], status: int, value: dict[str, Any]) -> None:
    body = json.dumps(value, ensure_ascii=False, allow_nan=False).encode("utf-8")
    await send({"type": "http.response.start", "status": status, "headers": [
        (b"content-type", b"application/json; charset=utf-8"),
        (b"content-length", str(len(body)).encode("ascii")),
        (b"cache-control", b"no-store"),
        (b"x-content-type-options", b"nosniff"),
    ]})
    await send({"type": "http.response.body", "body": body})


async def _send_text(
    send: Callable[[dict[str, Any]], Awaitable[None]], status: int, body: str
) -> None:
    encoded = body.encode("utf-8")
    await send(
        {
            "type": "http.response.start",
            "status": status,
            "headers": [
                (b"content-type", b"text/plain; charset=utf-8"),
                (b"content-length", str(len(encoded)).encode("ascii")),
                (b"cache-control", b"no-store"),
            ],
        }
    )
    await send({"type": "http.response.body", "body": encoded})
