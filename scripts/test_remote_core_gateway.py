"""Verify the production core accepts only a fresh signed gateway context.

This test never contacts Cloudflare. It starts an isolated local Streamable
HTTP core with production settings, proves a direct request is rejected, then
proves a request signed like the Worker accepts the MCP initialization.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.operations_brain.contracts import TenantContext
from src.operations_brain.tenancy import sign_gateway_context


SECRET = "remote-gateway-smoke-test-secret-which-is-long-enough"


def _tool_dict(value: object) -> dict:
    structured = getattr(value, "structured_content", None)
    if isinstance(structured, dict):
        return structured
    for block in getattr(value, "content", []):
        payload = getattr(block, "text", None)
        if isinstance(payload, str):
            parsed = json.loads(payload)
            if isinstance(parsed, dict):
                return parsed
    raise RuntimeError("Tool did not return a structured object")


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _request(url: str, headers: dict[str, str] | None = None) -> tuple[int, bytes]:
    body = json.dumps(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-06-18",
                "capabilities": {},
                "clientInfo": {"name": "remote-core-smoke-test", "version": "1.0"},
            },
        }
    ).encode("utf-8")
    request = urllib.request.Request(
        url,
        data=body,
        headers={
            "Accept": "application/json, text/event-stream",
            "Content-Type": "application/json",
            **(headers or {}),
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            return int(response.status), response.read()
    except urllib.error.HTTPError as error:
        return int(error.code), error.read()


def _upload_request(url: str, content: bytes, headers: dict[str, str] | None = None) -> tuple[int, bytes]:
    request = urllib.request.Request(
        url,
        data=content,
        headers={
            "Content-Type": "application/octet-stream",
            "X-Upload-Filename": "synthetic-orders.csv",
            "X-Upload-SHA256": hashlib.sha256(content).hexdigest(),
            **(headers or {}),
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return int(response.status), response.read()
    except urllib.error.HTTPError as error:
        return int(error.code), error.read()


def _wait_until_listening(port: int, process: subprocess.Popen[bytes]) -> None:
    deadline = time.monotonic() + 12
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError("Production core exited before it became available")
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.settimeout(0.2)
            if sock.connect_ex(("127.0.0.1", port)) == 0:
                return
        time.sleep(0.15)
    raise RuntimeError("Timed out waiting for production core")


async def _check_tool_scopes(url: str, headers: dict[str, str]) -> None:
    """Exercise real MCP tool calls, not just the initialization handshake."""
    import httpx2
    from mcp import ClientSession
    from mcp.client.streamable_http import streamable_http_client

    async with httpx2.AsyncClient(headers=headers, timeout=10) as http_client:
        async with streamable_http_client(url, http_client=http_client) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                names = {tool.name for tool in (await session.list_tools()).tools}
                if len(names) != 23:
                    raise RuntimeError(f"Limited catalog changed unexpectedly: {len(names)} tools")
                for name in ("public_evidence_graph_health", "get_public_entity_relations", "calculate_landed_cost", "get_connection_status"):
                    if name not in names:
                        raise RuntimeError(f"Approved tool {name} is missing from the pilot catalog")
                for name in (
                    "research_and_stage_public_evidence",
                    "public_source_query",
                    "promote_staged_public_evidence",
                    "ingest_workspace_file",
                    "run_workspace_operational_flow",
                    "analyze_po_inventory_exposure",
                    "compile_daily_operations_brief",
                    "save_workspace_dataset",
                ):
                    if name in names:
                        raise RuntimeError(f"Unapproved tool {name} was advertised to the pilot")
                allowed = await session.call_tool("public_evidence_graph_health")
                if allowed.is_error:
                    raise RuntimeError("An evidence.read tool was denied despite its approved scope")
                status = await session.call_tool("get_connection_status")
                status_data = _tool_dict(status)
                if (status.is_error or status_data["visible_tool_count"] != len(names)
                        or "workspace.read" not in status_data["missing_scopes"]
                        or "tenant_id" in status_data or "subject_id" in status_data):
                    raise RuntimeError("Limited connection status is incomplete or exposes identity")
                relations = await session.call_tool("get_public_entity_relations", {"entity_keys": ["lei:SYNTHETIC"]})
                if relations.is_error:
                    raise RuntimeError("A reviewed graph relation read was denied to evidence.read")
                scenario = await session.call_tool("calculate_landed_cost", {"scenario": {"purchase": 10, "quantity": 2}})
                if scenario.is_error:
                    raise RuntimeError("A scenario.run tool was denied despite its approved scope")
                exposure = await session.call_tool("assess_stockout_exposure", {
                    "daily_demand": [2] * 28,
                    "observed_lead_times_days": [2, 2, 3, 3, 3],
                    "usable_stock_units": 5,
                    "target_cycle_service_level": 0.8,
                })
                if exposure.is_error or _tool_dict(exposure)["observed_scenario_stockout_share"] != 0.6:
                    raise RuntimeError("The empirical stockout scenario is missing or incorrect")
                denied = await session.call_tool("save_workspace_dataset", {"dataset_id": "none", "retention_days": 1})
                if not denied.is_error:
                    raise RuntimeError("An admin tool unexpectedly succeeded under read-only scopes")
                workspace_denied = await session.call_tool(
                    "run_workspace_operational_flow", {"dataset_id": "none", "flow": "inventory"}
                )
                if not workspace_denied.is_error:
                    raise RuntimeError("A workspace tool unexpectedly succeeded without workspace.read")
                joined_denied = await session.call_tool(
                    "analyze_po_inventory_exposure", {"purchase_order_dataset_id": "none", "inventory_dataset_id": "none"}
                )
                if not joined_denied.is_error:
                    raise RuntimeError("A cross-dataset tool unexpectedly succeeded without workspace.read")
                daily_denied = await session.call_tool(
                    "compile_daily_operations_brief",
                    {"purchase_order_dataset_id": "none", "inventory_dataset_id": "none", "three_pl_dataset_id": "none"},
                )
                if not daily_denied.is_error:
                    raise RuntimeError("A daily private brief unexpectedly succeeded without workspace.read")
                research_denied = await session.call_tool(
                    "compile_operation_question",
                    {"question": "Find an alternative supplier", "context": {"supplier_name": "Synthetic Public Example", "public_query_consent": True}, "auto_public_research": True},
                )
                if not research_denied.is_error:
                    raise RuntimeError("A read-only user unexpectedly executed compiler public research")
                direct_research_denied = await session.call_tool(
                    "public_source_query", {"source_id": "gleif", "parameters": {"name": "Synthetic Public Example"}},
                )
                if not direct_research_denied.is_error:
                    raise RuntimeError("A read-only user unexpectedly queried a public API directly")


async def _check_owner_scopes(url: str, headers: dict[str, str]) -> tuple[str, str, str]:
    """A centrally approved owner sees and can invoke the full catalog."""
    import httpx2
    from mcp import ClientSession
    from mcp.client.streamable_http import streamable_http_client

    async with httpx2.AsyncClient(headers=headers, timeout=10) as http_client:
        async with streamable_http_client(url, http_client=http_client) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                names = {tool.name for tool in (await session.list_tools()).tools}
                if len(names) != 37:
                    raise RuntimeError(f"Remote owner catalog changed unexpectedly: {len(names)} tools")
                status = await session.call_tool("get_connection_status")
                status_data = _tool_dict(status)
                if status.is_error or status_data["visible_tool_count"] != len(names) or status_data["missing_scopes"]:
                    raise RuntimeError("Owner connection status does not match the tool catalog")
                for name in (
                    "research_and_stage_public_evidence",
                    "promote_staged_public_evidence",
                    "ingest_workspace_rows",
                    "run_workspace_operational_flow",
                    "analyze_po_inventory_exposure",
                    "compile_daily_operations_brief",
                    "cleanup_expired_workspace_data",
                    "get_public_entity_relations",
                ):
                    if name not in names:
                        raise RuntimeError(f"Owner tool {name} is missing from the catalog")
                if "ingest_workspace_file" in names:
                    raise RuntimeError("A remote owner was offered a local-path-only tool")
                public_before = await session.call_tool("public_evidence_graph_health")
                compiled = await session.call_tool("compile_operation_question", {"question": "Which POs need follow-up today?"})
                if compiled.is_error or _tool_dict(compiled)["source_coverage"]["source_status"]:
                    raise RuntimeError("The owner compiler did not separate internal operations from public research")
                inline = await session.call_tool("ingest_workspace_rows", {"rows": [{"PO Number": "PO-1", "SKU": "A", "Promised Date": "2026-09-30", "Status": "open"}], "dataset_name": "synthetic-orders"})
                stock = await session.call_tool("ingest_workspace_rows", {"rows": [{"SKU": "A", "Current Stock": 10, "Daily Demand": "3,3,3"}], "dataset_name": "synthetic-stock", "schema_hint": "inventory_snapshot"})
                if inline.is_error or stock.is_error:
                    raise RuntimeError("An owner could not ingest bounded synthetic rows into memory")
                order_id = _tool_dict(inline)["dataset_id"]
                stock_id = _tool_dict(stock)["dataset_id"]
                exposure = await session.call_tool("analyze_po_inventory_exposure", {
                    "purchase_order_dataset_id": order_id,
                    "inventory_dataset_id": stock_id,
                    "as_of": "2026-09-23",
                })
                if exposure.is_error:
                    raise RuntimeError("An owner could not compare authorized PO and stock rows")
                payload = _tool_dict(exposure)
                if payload["result"]["items"][0]["estimated_shortfall_units"] != 11 or payload["decision_brief"]["status"] != "needs_evidence":
                    raise RuntimeError("PO-stock exposure did not preserve its calculation and evidence guardrail")
                service = await session.call_tool("ingest_workspace_rows", {
                    "rows": [{"On Time": "No", "In Full": "Yes", "Expected Quantity": 10, "Counted Quantity": 9, "Event Date": "2026-09-22"}],
                    "dataset_name": "synthetic-3pl", "schema_hint": "three_pl_service",
                })
                if service.is_error:
                    raise RuntimeError("An owner could not ingest synthetic 3PL rows")
                daily = await session.call_tool("compile_daily_operations_brief", {
                    "purchase_order_dataset_id": order_id, "inventory_dataset_id": stock_id,
                    "three_pl_dataset_id": _tool_dict(service)["dataset_id"], "as_of": "2026-09-23",
                })
                if daily.is_error:
                    raise RuntimeError("An owner could not compile the private daily operations brief")
                daily_payload = _tool_dict(daily)
                if (daily_payload["decision_brief"]["status"] != "needs_evidence"
                        or daily_payload["decision_brief"]["data_boundary"] != "tenant_private_only"
                        or daily_payload["metrics"]["critical_or_high_stock_skus"] != 1):
                    raise RuntimeError("Daily operations brief lost its private-data and uncertainty guardrails")
                shipment = await session.call_tool("ingest_workspace_rows", {
                    "rows": [{"Shipment ID": "SYN-1", "Promised Delivery Date": "2026-09-20",
                              "Shipment Status": "in_transit", "Carrier ETA": "2026-09-25"}],
                    "dataset_name": "synthetic-shipment", "schema_hint": "shipments",
                })
                if shipment.is_error:
                    raise RuntimeError("An owner could not ingest synthetic shipment rows")
                shipment_flow = await session.call_tool("run_workspace_operational_flow", {
                    "dataset_id": _tool_dict(shipment)["dataset_id"], "flow": "shipment_exceptions",
                    "as_of": "2026-09-23",
                })
                if shipment_flow.is_error:
                    raise RuntimeError("An owner could not analyze a private shipment exception")
                shipment_payload = _tool_dict(shipment_flow)
                if (shipment_payload["result"]["overdue_vs_promise"] != 1
                        or shipment_payload["decision_brief"]["status"] != "needs_evidence"
                        or shipment_payload["decision_brief"]["data_boundary"] != "tenant_private_only"):
                    raise RuntimeError("Shipment triage lost its calculation or uncertainty boundary")
                demand_plan = await session.call_tool("ingest_workspace_rows", {
                    "rows": [{"SKU": "A", "Warehouse": "MAD", "UOM": "EA", "Actual Basis": "demand",
                              "Period Start": "2026-09-01", "Period End": "2026-09-07",
                              "Forecast Freeze Date": "2026-08-31", "Forecast Qty": 12, "Actual Qty": 10}],
                    "dataset_name": "synthetic-frozen-plan", "schema_hint": "demand_plan",
                })
                if demand_plan.is_error:
                    raise RuntimeError("An owner could not ingest a bounded private demand plan")
                demand_flow = await session.call_tool("run_workspace_operational_flow", {
                    "dataset_id": _tool_dict(demand_plan)["dataset_id"], "flow": "demand_plan_diagnostics",
                    "as_of": "2026-09-23",
                })
                if demand_flow.is_error:
                    raise RuntimeError("An owner could not run private demand-plan diagnostics")
                demand_payload = _tool_dict(demand_flow)
                if (demand_payload["result"]["portfolio"]["wape"] != 0.2
                        or demand_payload["decision_brief"]["status"] != "needs_evidence"
                        or demand_payload["decision_brief"]["data_boundary"] != "tenant_private_only"):
                    raise RuntimeError("Demand-plan diagnostics lost its calculation or unverified-row boundary")
                public_after = await session.call_tool("public_evidence_graph_health")
                if public_before.is_error or public_after.is_error or public_before.content != public_after.content:
                    raise RuntimeError("Private inline rows changed the public graph")
                cleanup = await session.call_tool("cleanup_expired_workspace_data")
                if cleanup.is_error:
                    raise RuntimeError("An owner was denied tenant-local cleanup")
                return order_id, stock_id, _tool_dict(service)["dataset_id"]


async def _check_cross_subject(url: str, headers: dict[str, str], dataset_ids: tuple[str, str, str]) -> None:
    """Even a second full-scope user in the same company cannot read RAM sessions."""
    import httpx2
    from mcp import ClientSession
    from mcp.client.streamable_http import streamable_http_client

    async with httpx2.AsyncClient(headers=headers, timeout=10) as http_client:
        async with streamable_http_client(url, http_client=http_client) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                lineage = await session.call_tool("get_workspace_lineage", {"dataset_id": dataset_ids[0]})
                if not lineage.is_error:
                    raise RuntimeError("Another subject could read a private session dataset")
                daily = await session.call_tool("compile_daily_operations_brief", {
                    "purchase_order_dataset_id": dataset_ids[0],
                    "inventory_dataset_id": dataset_ids[1],
                    "three_pl_dataset_id": dataset_ids[2],
                    "as_of": "2026-09-23",
                })
                if not daily.is_error:
                    raise RuntimeError("Another subject could compile a private daily brief")


def main() -> None:
    port = _free_port()
    with tempfile.TemporaryDirectory() as temporary:
        runtime = Path(temporary)
        environment = dict(os.environ)
        environment.update(
            {
                "PYTHONPATH": str(ROOT / "src"),
                "OPERATIONS_BRAIN_ENV": "production",
                "MCP_TRANSPORT": "streamable-http",
                "MCP_HOST": "127.0.0.1",
                "MCP_PORT": str(port),
                "MCP_AUTH_MODE": "cloudflare_oauth_gateway",
                "OPERATIONS_BRAIN_ALLOWED_TENANTS": "portfolio",
                "MCP_GATEWAY_SHARED_SECRET": SECRET,
                "OPERATIONS_BRAIN_AUDIT_LOG": str(runtime / "audit.jsonl"),
                "OPERATIONS_BRAIN_DATA_PATH": str(ROOT / "data" / "blank_operational_graph.json"),
                "OPERATIONS_BRAIN_EVIDENCE_DB": str(runtime / "evidence.sqlite3"),
                "OPERATIONS_BRAIN_PUBLIC_GRAPH_PATH": str(runtime / "public_graph.json"),
                "OPERATIONS_BRAIN_WORKSPACE_ROOT": str(runtime / "workspaces"),
                "OPERATIONS_BRAIN_EVIDENCE_MUTATION_ENABLED": "true",
            }
        )
        process = subprocess.Popen(
            [sys.executable, "-m", "operations_brain.mcp_server"],
            cwd=ROOT,
            env=environment,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        try:
            _wait_until_listening(port, process)
            url = f"http://127.0.0.1:{port}/mcp"
            rejected_status, _ = _request(url)
            if rejected_status != 401:
                raise RuntimeError(f"Expected direct core access to fail with 401, got {rejected_status}")
            context = TenantContext(
                tenant_id="portfolio",
                subject_id="remote-smoke-test",
                scopes=("evidence.read", "scenario.run"),
                origin="gateway",
            )
            allowed_status, _ = _request(url, sign_gateway_context(context, SECRET))
            if allowed_status != 200:
                raise RuntimeError(f"Expected signed gateway access to initialize MCP, got {allowed_status}")
            asyncio.run(_check_tool_scopes(url, sign_gateway_context(context, SECRET)))
            owner = TenantContext(
                tenant_id="portfolio",
                subject_id="owner-smoke-test",
                scopes=(
                    "evidence.read", "scenario.run", "evidence.stage", "evidence.promote",
                    "workspace.ingest", "workspace.read", "admin",
                ),
                origin="gateway",
            )
            owner_dataset_ids = asyncio.run(_check_owner_scopes(url, sign_gateway_context(owner, SECRET)))
            colleague = owner.model_copy(update={"subject_id": "different-owner-in-same-tenant"})
            asyncio.run(_check_cross_subject(url, sign_gateway_context(colleague, SECRET), owner_dataset_ids))
            upload_url = f"http://127.0.0.1:{port}/internal/upload"
            synthetic = b"PO Number,SKU,Promised Date,Status\nPO-1,A,2026-09-30,open\n"
            unsigned_upload, _ = _upload_request(upload_url, synthetic)
            if unsigned_upload != 401:
                raise RuntimeError("Direct access to the private upload route was not denied")
            signed_upload, upload_body = _upload_request(upload_url, synthetic, sign_gateway_context(owner, SECRET))
            if signed_upload != 201 or json.loads(upload_body).get("storage_medium") != "memory":
                raise RuntimeError("The signed private upload did not create a volatile dataset")
            audit_events = [json.loads(line) for line in (runtime / "audit.jsonl").read_text(encoding="utf-8").splitlines()]
            if not any(
                event.get("tool") == "save_workspace_dataset"
                and event.get("required_scope") == "admin"
                and event.get("outcome") == "denied"
                for event in audit_events
            ):
                raise RuntimeError("Admin denial was not recorded in the core audit log")
            if not any(
                event.get("tool") == "run_workspace_operational_flow"
                and event.get("required_scope") == "workspace.read,scenario.run"
                and event.get("outcome") == "denied"
                for event in audit_events
            ):
                raise RuntimeError("Workspace denial was not recorded in the core audit log")
            if not any(
                event.get("tool") == "cleanup_expired_workspace_data"
                and event.get("required_scope") == "admin"
                and event.get("outcome") == "allowed"
                for event in audit_events
            ):
                raise RuntimeError("Owner access was not recorded in the core audit log")
            if not any(
                event.get("tool") == "analyze_po_inventory_exposure"
                and event.get("required_scope") == "workspace.read,scenario.run"
                and event.get("outcome") == "allowed"
                for event in audit_events
            ):
                raise RuntimeError("The joined PO-stock analysis was not recorded in the core audit log")
            if not any(
                event.get("tool") == "compile_daily_operations_brief"
                and event.get("required_scope") == "workspace.read,scenario.run"
                and event.get("outcome") == "allowed"
                for event in audit_events
            ):
                raise RuntimeError("The daily operations brief was not recorded in the core audit log")
            if not any(
                event.get("tool") == "ingest_workspace_upload"
                and event.get("required_scope") == "workspace.ingest"
                and event.get("outcome") == "allowed"
                for event in audit_events
            ):
                raise RuntimeError("Signed upload was not recorded in the core audit log")
            if not any(
                event.get("tool") == "compile_operation_question_public_research"
                and event.get("required_scope") == "evidence.stage"
                and event.get("outcome") == "denied"
                for event in audit_events
            ):
                raise RuntimeError("Compiler research privilege escalation was not audited and denied")
            if not any(
                event.get("tool") == "public_source_query"
                and event.get("required_scope") == "evidence.stage"
                and event.get("outcome") == "denied"
                for event in audit_events
            ):
                raise RuntimeError("Direct public-query privilege escalation was not audited and denied")
        finally:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
    print("Remote core gateway smoke test passed: per-user catalog, denied pilot writes, full owner access and audit.")


if __name__ == "__main__":
    main()
