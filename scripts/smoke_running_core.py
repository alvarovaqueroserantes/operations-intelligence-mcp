"""Read-only smoke test for the running, gateway-protected local core.

The release script passes the existing gateway secret through its process
environment. This script never prints it and never sends it to a public URL.
"""

from __future__ import annotations

import asyncio
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

import httpx2
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from operations_brain.contracts import TenantContext
from operations_brain.tenancy import sign_gateway_context


CORE_URL = "http://127.0.0.1:8800/mcp"
ALL_SCOPES = (
    "evidence.read", "scenario.run", "evidence.stage", "evidence.promote",
    "workspace.ingest", "workspace.read", "admin",
)


async def _inspect_context(tenant_id: str, secret: str, scopes: tuple[str, ...]) -> set[str]:
    context = TenantContext(
        tenant_id=tenant_id,
        subject_id="local-release-smoke",
        scopes=scopes,
        origin="gateway",
    )
    headers = sign_gateway_context(context, secret)
    async with httpx2.AsyncClient(headers=headers, timeout=10) as client:
        async with streamable_http_client(CORE_URL, http_client=client) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                names = {tool.name for tool in (await session.list_tools()).tools}
                status = await session.call_tool("get_connection_status")
                if status.is_error:
                    raise RuntimeError("Connection status was denied to an authorized user")
                result = await session.call_tool("calculate_landed_cost", {"scenario": {"quantity": 2, "unit_price": 10}})
                if result.is_error:
                    raise RuntimeError("The landed-cost calculation failed during the release smoke test")
                return names


def main() -> None:
    secret = os.environ.get("MCP_GATEWAY_SHARED_SECRET", "")
    tenants = os.environ.get("OPERATIONS_BRAIN_ALLOWED_TENANTS", "").split(",")
    tenant_id = tenants[0].strip()
    if len(secret) < 24 or not tenant_id:
        raise RuntimeError("The release environment lacks a gateway secret or an allowed tenant")
    try:
        urllib.request.urlopen(CORE_URL, timeout=5)
    except urllib.error.HTTPError as error:
        if error.code != 401:
            raise RuntimeError(f"Unsigned private-core request returned {error.code}, expected 401") from error
    else:
        raise RuntimeError("Unsigned private-core request was accepted")

    limited = asyncio.run(_inspect_context(tenant_id, secret, ("evidence.read", "scenario.run")))
    owner = asyncio.run(_inspect_context(tenant_id, secret, ALL_SCOPES))
    if len(limited) != 23 or len(owner) != 37:
        raise RuntimeError(f"Unexpected scoped catalog sizes: limited={len(limited)}, owner={len(owner)}")
    for name in ("cleanup_expired_workspace_data", "promote_staged_public_evidence", "ingest_workspace_rows", "analyze_po_inventory_exposure", "compile_daily_operations_brief"):
        if name in limited or name not in owner:
            raise RuntimeError(f"Tool catalog does not follow the signed role scopes: {name}")
    if "ingest_workspace_file" in owner:
        raise RuntimeError("Remote catalog exposes a local-path-only ingestion tool")
    if "public_source_query" in limited or "public_source_query" not in owner:
        raise RuntimeError("Public network querying was not restricted to evidence.stage")
    if "get_public_entity_relations" not in limited or "get_public_entity_relations" not in owner:
        raise RuntimeError("Reviewed graph relations are missing from evidence.read catalogs")
    if "assess_stockout_exposure" not in limited or "assess_stockout_exposure" not in owner:
        raise RuntimeError("Stockout scenario is missing from scenario.run catalogs")
    print(f"PASS: private core accepted signed roles; limited={len(limited)} tools, owner={len(owner)} tools")


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        print(f"FAIL: {error}", file=sys.stderr)
        raise SystemExit(1) from error
