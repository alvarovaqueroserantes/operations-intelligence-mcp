import asyncio
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from src.operations_brain.contracts import TenantContext
from src.operations_brain.settings import ConnectorSettings
from src.operations_brain.tenancy import sign_gateway_context, tenant_context_from_gateway_headers


class SecurityAndMcpTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.runtime_tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.runtime_tmp.cleanup)
        runtime = Path(cls.runtime_tmp.name)
        cls.isolated_store_env = {
            "OPERATIONS_BRAIN_EVIDENCE_DB": str(runtime / "evidence.sqlite3"),
            "OPERATIONS_BRAIN_PUBLIC_GRAPH_PATH": str(runtime / "legacy_graph.json"),
            "OPERATIONS_BRAIN_WORKSPACE_ROOT": str(runtime / "workspaces"),
        }

    def test_gateway_context_is_signed_and_cannot_be_tampered_with(self):
        context = TenantContext(tenant_id="tenant-a", subject_id="user-a", scopes=("evidence.read",), origin="gateway")
        headers = sign_gateway_context(context, "a-very-long-development-gateway-secret")
        restored = tenant_context_from_gateway_headers(headers, "a-very-long-development-gateway-secret")
        self.assertEqual(restored.tenant_id, "tenant-a")
        tampered = {**headers, "X-Operations-Context": headers["X-Operations-Context"] + "x"}
        with self.assertRaises(PermissionError):
            tenant_context_from_gateway_headers(tampered, "a-very-long-development-gateway-secret")

    def test_production_rejects_local_identity_and_missing_gateway_secret(self):
        with tempfile.TemporaryDirectory() as directory:
            settings = ConnectorSettings(
                environment="production",
                auth_mode="gateway",
                allowed_tenants=("tenant-a",),
                audit_log=Path(directory) / "audit.jsonl",
                data_path=Path("data/blank_operational_graph.json"),
                local_tenant_id=None,
                gateway_shared_secret="",
            )
            with self.assertRaises(RuntimeError):
                settings.validate()

    def test_mcp_schema_does_not_expose_a_caller_controlled_tenant_id(self):
        async def inspect_schema():
            env = dict(os.environ)
            env.update({
                "PYTHONPATH": "src",
                "OPERATIONS_BRAIN_ENV": "development",
                "MCP_TRANSPORT": "stdio",
                **self.isolated_store_env,
            })
            params = StdioServerParameters(command=sys.executable, args=["-m", "operations_brain.mcp_server"], env=env)
            async with stdio_client(params) as (read, write):
                async with ClientSession(read, write) as session:
                    await session.initialize()
                    return await session.list_tools()

        tools = asyncio.run(inspect_schema()).tools
        self.assertGreaterEqual(len(tools), 34)
        for tool in tools:
            schema = tool.model_dump(by_alias=True).get("inputSchema", {})
            self.assertNotIn("tenant_id", schema.get("properties", {}), tool.name)
        names = {tool.name for tool in tools}
        with patch.dict(os.environ, self.isolated_store_env):
            from src.operations_brain.mcp_server import TOOL_REQUIRED_SCOPES, WRITE_TOOLS

        self.assertEqual(names, set(TOOL_REQUIRED_SCOPES))
        self.assertTrue(all(scopes for scopes in TOOL_REQUIRED_SCOPES.values()))
        for tool in tools:
            annotations = tool.model_dump(by_alias=True).get("annotations") or {}
            self.assertTrue(tool.title, tool.name)
            self.assertEqual(annotations.get("readOnlyHint"), tool.name not in WRITE_TOOLS, tool.name)
            self.assertEqual(annotations.get("destructiveHint"), tool.name in WRITE_TOOLS, tool.name)
        self.assertIn("ingest_workspace_file", names)
        self.assertIn("ingest_workspace_rows", names)
        self.assertIn("run_workspace_operational_flow", names)
        self.assertIn("analyze_po_inventory_exposure", names)
        self.assertIn("compile_daily_operations_brief", names)
        self.assertIn("get_connection_status", names)
        self.assertIn("assess_stockout_exposure", names)

    def test_connection_status_explains_token_scope_without_exposing_identity(self):
        with patch.dict(os.environ, self.isolated_store_env):
            from src.operations_brain.mcp_server import get_connection_status
            from src.operations_brain.tenancy import bind_tenant_context

        limited = TenantContext(
            tenant_id="confidential-company", subject_id="private-user@example.com",
            scopes=("evidence.read", "scenario.run"), origin="gateway",
        )
        with bind_tenant_context(limited):
            result = get_connection_status()
        self.assertEqual(result["catalog_mode"], "remote")
        self.assertEqual(result["visible_tool_count"], 23)
        self.assertEqual(result["maximum_remote_tool_count"], 37)
        self.assertIn("workspace.read", result["missing_scopes"])
        self.assertNotIn("ingest_workspace_rows", result["visible_tools"])
        self.assertNotIn("ingest_workspace_file", result["visible_tools"])
        self.assertNotIn("confidential-company", str(result))
        self.assertNotIn("private-user@example.com", str(result))

        owner = limited.model_copy(update={"scopes": (
            "evidence.read", "scenario.run", "evidence.stage", "evidence.promote",
            "workspace.ingest", "workspace.read", "admin",
        )})
        with bind_tenant_context(owner):
            full = get_connection_status()
        self.assertEqual(full["visible_tool_count"], full["maximum_remote_tool_count"])
        self.assertEqual(full["missing_scopes"], [])
        self.assertIn("ingest_workspace_rows", full["visible_tools"])
        self.assertNotIn("ingest_workspace_file", full["visible_tools"])


if __name__ == "__main__":
    unittest.main()
