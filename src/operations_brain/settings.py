"""Fail-closed configuration for the connector boundary.

The demo can run without infrastructure. A remote deployment must be placed
behind an OAuth/OIDC gateway before it is considered production-ready.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class ConnectorSettings:
    environment: str = "development"
    auth_mode: str = "none"
    allowed_tenants: tuple[str, ...] = ()
    audit_log: Path = Path("work/audit.jsonl")
    transport: str = "stdio"
    data_path: Path = Path("data/demo_graph.json")
    evidence_db: Path = Path("work/global_evidence.sqlite3")
    public_graph_path: Path = Path("work/public_evidence_graph.json")
    workspace_root: Path = Path("work/workspaces")
    allowed_roots: tuple[Path, ...] = ()
    local_tenant_id: str | None = "demo"
    session_ttl_hours: int = 24
    gateway_shared_secret: str = ""
    gateway_context_max_age_seconds: int = 120
    evidence_mutation_enabled: bool = True
    host: str = "127.0.0.1"
    port: int = 8000

    @classmethod
    def from_env(cls) -> "ConnectorSettings":
        tenants = tuple(
            value.strip()
            for value in os.getenv("OPERATIONS_BRAIN_ALLOWED_TENANTS", "").split(",")
            if value.strip()
        )
        roots = tuple(
            Path(value.strip()).expanduser()
            for value in os.getenv("OPERATIONS_BRAIN_ALLOWED_ROOTS", "").split(os.pathsep)
            if value.strip()
        )
        environment = os.getenv("OPERATIONS_BRAIN_ENV", "development").lower()
        local_tenant = os.getenv("OPERATIONS_BRAIN_LOCAL_TENANT", "demo" if environment != "production" else "").strip() or None
        return cls(
            environment=environment,
            auth_mode=os.getenv("MCP_AUTH_MODE", "none").lower(),
            allowed_tenants=tenants,
            audit_log=Path(os.getenv("OPERATIONS_BRAIN_AUDIT_LOG", "work/audit.jsonl")),
            transport=os.getenv("MCP_TRANSPORT", "stdio").lower(),
            data_path=Path(os.getenv("OPERATIONS_BRAIN_DATA_PATH", "data/demo_graph.json")),
            evidence_db=Path(os.getenv("OPERATIONS_BRAIN_EVIDENCE_DB", "work/global_evidence.sqlite3")),
            public_graph_path=Path(os.getenv("OPERATIONS_BRAIN_PUBLIC_GRAPH_PATH", "work/public_evidence_graph.json")),
            workspace_root=Path(os.getenv("OPERATIONS_BRAIN_WORKSPACE_ROOT", "work/workspaces")),
            allowed_roots=roots,
            local_tenant_id=local_tenant,
            session_ttl_hours=int(os.getenv("OPERATIONS_BRAIN_SESSION_TTL_HOURS", "24")),
            gateway_shared_secret=os.getenv("MCP_GATEWAY_SHARED_SECRET", ""),
            gateway_context_max_age_seconds=int(os.getenv("MCP_GATEWAY_CONTEXT_MAX_AGE_SECONDS", "120")),
            evidence_mutation_enabled=os.getenv(
                "OPERATIONS_BRAIN_EVIDENCE_MUTATION_ENABLED",
                "false" if os.getenv("OPERATIONS_BRAIN_ENV", "development").lower() == "production" else "true",
            ).lower() in {"1", "true", "yes"},
            host=os.getenv("MCP_HOST", "127.0.0.1"),
            port=int(os.getenv("MCP_PORT", "8000")),
        )

    def validate(self) -> None:
        """Reject unsafe production configuration before the server starts."""
        if self.environment not in {"development", "test", "production"}:
            raise RuntimeError("OPERATIONS_BRAIN_ENV must be development, test or production")
        if self.transport not in {"stdio", "streamable-http"}:
            raise RuntimeError("MCP_TRANSPORT must be stdio or streamable-http")
        if not 1 <= self.session_ttl_hours <= 168:
            raise RuntimeError("OPERATIONS_BRAIN_SESSION_TTL_HOURS must be between 1 and 168")
        if not 10 <= self.gateway_context_max_age_seconds <= 600:
            raise RuntimeError("MCP_GATEWAY_CONTEXT_MAX_AGE_SECONDS must be between 10 and 600")
        if self.environment == "production":
            if self.auth_mode in {"none", "demo"}:
                raise RuntimeError(
                    "Production requires an OAuth/OIDC gateway; refusing unauthenticated MCP"
                )
            if not self.allowed_tenants:
                raise RuntimeError("Production requires OPERATIONS_BRAIN_ALLOWED_TENANTS")
            if self.audit_log.name == "audit.jsonl" and self.audit_log.parent == Path("work"):
                raise RuntimeError("Production requires an explicit audit log path")
            if self.data_path.name == "demo_graph.json":
                raise RuntimeError("Production cannot start with the synthetic demo graph")
            if self.local_tenant_id:
                raise RuntimeError("Production rejects a local fallback tenant")
            if len(self.gateway_shared_secret) < 24:
                raise RuntimeError("Production requires MCP_GATEWAY_SHARED_SECRET from the trusted gateway")

    def require_evidence_mutation(self) -> None:
        """Keep global-graph writes off unless the deployment enables them."""
        if not self.evidence_mutation_enabled:
            raise PermissionError("Public-evidence mutation is disabled by connector policy")

    def require_tenant(self, tenant_id: str) -> None:
        """Apply a deny-by-default tenant allowlist.

        In a remote deployment the authenticated gateway must bind the caller's
        tenant to this value; it must not be trusted as an arbitrary chat input.
        """
        if not tenant_id or tenant_id not in self.allowed_tenants and self.environment == "production":
            raise PermissionError("Tenant is not allowed by connector policy")
