"""Fail-closed tenant binding for local MCP and future gateway deployments."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone
from typing import Any, Iterator, Mapping

from .audit import record_call
from .contracts import TenantContext
from .settings import ConnectorSettings


_tenant_context: ContextVar[TenantContext | None] = ContextVar("operations_tenant_context", default=None)


@contextmanager
def bind_tenant_context(context: TenantContext) -> Iterator[TenantContext]:
    """Bind trusted request identity for the lifetime of one tool invocation."""
    token = _tenant_context.set(context)
    try:
        yield context
    finally:
        _tenant_context.reset(token)


def current_tenant_context(settings: ConnectorSettings) -> TenantContext:
    """Return a trusted context or refuse the request.

    Development has one clearly labelled local context so the stdio server can
    be used without a gateway. Production has no fallback identity.
    """
    context = _tenant_context.get()
    if context is None:
        if settings.environment == "production" or not settings.local_tenant_id:
            raise PermissionError("No trusted tenant context is bound to this request")
        context = TenantContext(
            tenant_id=settings.local_tenant_id,
            subject_id="local-development-user",
            scopes=("*",),
            origin="local",
        )
    settings.require_tenant(context.tenant_id)
    return context


def authorize_tool(settings: ConnectorSettings, *, tool: str, required_scopes: tuple[str, ...]) -> TenantContext:
    """Enforce every required scope and write one compact audit event."""
    if not required_scopes:
        raise ValueError("A tool must declare at least one required scope")
    scope_label = ",".join(required_scopes)
    context: TenantContext | None = None
    try:
        context = current_tenant_context(settings)
        for scope in required_scopes:
            context.require_scope(scope)
        record_call(
            settings.audit_log,
            tool=tool,
            tenant_id=context.tenant_id,
            request_id=context.request_id,
            subject_id=context.subject_id,
            required_scope=scope_label,
            data_boundary="tenant_private_only" if any(scope.startswith("workspace.") for scope in required_scopes) else "public_evidence_only",
            outcome="allowed",
        )
        return context
    except Exception:
        record_call(
            settings.audit_log,
            tool=tool,
            tenant_id=context.tenant_id if context else "unknown",
            request_id=context.request_id if context else "unknown",
            subject_id=context.subject_id if context else "unknown",
            required_scope=scope_label,
            outcome="denied",
        )
        raise


def sign_gateway_context(context: TenantContext, secret: str) -> dict[str, str]:
    """Create headers for a private gateway-to-core hop.

    This is not OAuth. OAuth/OIDC belongs at the public gateway; this HMAC
    prevents a caller from forging tenant headers between that gateway and the
    private Python core.
    """
    _require_secret(secret)
    payload = json.dumps(context.model_dump(mode="json"), sort_keys=True, separators=(",", ":")).encode("utf-8")
    encoded = base64.urlsafe_b64encode(payload).decode("ascii")
    signature = hmac.new(secret.encode("utf-8"), encoded.encode("ascii"), hashlib.sha256).hexdigest()
    return {"X-Operations-Context": encoded, "X-Operations-Signature": signature}


def tenant_context_from_gateway_headers(
    headers: Mapping[str, str],
    secret: str,
    *,
    max_age_seconds: int = 120,
) -> TenantContext:
    """Verify a gateway context. Untrusted headers never become identity."""
    _require_secret(secret)
    normalized = {str(key).lower(): str(value) for key, value in headers.items()}
    encoded = normalized.get("x-operations-context", "")
    signature = normalized.get("x-operations-signature", "")
    expected = hmac.new(secret.encode("utf-8"), encoded.encode("ascii"), hashlib.sha256).hexdigest()
    if not encoded or not signature or not hmac.compare_digest(signature, expected):
        raise PermissionError("Gateway context signature is invalid")
    try:
        payload: dict[str, Any] = json.loads(base64.urlsafe_b64decode(encoded.encode("ascii")))
        payload["origin"] = "gateway"
        context = TenantContext.model_validate(payload)
        issued_at = context.issued_at
        if issued_at.tzinfo is None:
            raise ValueError("Gateway context timestamp must include a timezone")
        age_seconds = (datetime.now(timezone.utc) - issued_at.astimezone(timezone.utc)).total_seconds()
        if age_seconds > max_age_seconds or age_seconds < -60:
            raise ValueError("Gateway context is expired or has an invalid timestamp")
        return context
    except Exception as exc:
        raise PermissionError("Gateway context payload is invalid") from exc


def _require_secret(secret: str) -> None:
    if len(secret) < 24:
        raise ValueError("Gateway shared secret must be at least 24 characters")
