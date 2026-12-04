import asyncio
import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from src.operations_brain.contracts import TenantContext
from src.operations_brain.http_gateway import GatewayTenantContextMiddleware, wrap_streamable_http_app
from src.operations_brain.settings import ConnectorSettings
from src.operations_brain.tenancy import current_tenant_context, sign_gateway_context
from src.operations_brain.workspace import WorkspaceStore


class HttpGatewayTests(unittest.TestCase):
    def _settings(self, directory: str) -> ConnectorSettings:
        return ConnectorSettings(
            environment="production",
            auth_mode="cloudflare_oauth_gateway",
            allowed_tenants=("tenant-a",),
            audit_log=Path(directory) / "audit.jsonl",
            data_path=Path("data/blank_operational_graph.json"),
            local_tenant_id=None,
            gateway_shared_secret="a-very-long-development-gateway-secret",
        )

    def _call(self, app, headers: dict[str, str], *, path: str = "/mcp", method: str = "GET", body: bytes = b""):
        messages = []

        async def receive():
            return {"type": "http.request", "body": body, "more_body": False}

        async def send(message):
            messages.append(message)

        scope = {
            "type": "http",
            "path": path,
            "method": method,
            "headers": [(key.encode("latin-1"), value.encode("latin-1")) for key, value in headers.items()],
        }
        asyncio.run(app(scope, receive, send))
        return messages

    def test_rejects_missing_gateway_identity(self):
        with tempfile.TemporaryDirectory() as directory:
            settings = self._settings(directory)

            async def app(scope, receive, send):
                raise AssertionError("The core app must not run without a gateway context")

            messages = self._call(GatewayTenantContextMiddleware(app, settings), {})
            self.assertEqual(messages[0]["status"], 401)

    def test_binds_verified_tenant_for_only_one_request(self):
        with tempfile.TemporaryDirectory() as directory:
            settings = self._settings(directory)
            context = TenantContext(
                tenant_id="tenant-a",
                subject_id="user-a",
                scopes=("evidence.read",),
                origin="gateway",
            )
            headers = sign_gateway_context(context, settings.gateway_shared_secret)

            async def app(scope, receive, send):
                bound = current_tenant_context(settings)
                await send({"type": "http.response.start", "status": 204, "headers": []})
                await send({"type": "http.response.body", "body": bound.tenant_id.encode("utf-8")})

            messages = self._call(GatewayTenantContextMiddleware(app, settings), headers)
            self.assertEqual(messages[0]["status"], 204)
            self.assertEqual(messages[1]["body"], b"tenant-a")

    def test_private_upload_requires_signed_scope_and_keeps_file_in_memory(self):
        with tempfile.TemporaryDirectory() as directory:
            settings = self._settings(directory)
            workspace = WorkspaceStore(Path(directory) / "workspaces")

            async def fallback(scope, receive, send):
                raise AssertionError("The MCP app must not see the upload route")

            app = wrap_streamable_http_app(fallback, settings, workspace)
            content = b"PO Number,SKU,Promised Date,Status\nPO-1,A,2026-09-20,open\n"
            context = TenantContext(tenant_id="tenant-a", subject_id="user-a", scopes=("workspace.ingest", "workspace.read"), origin="gateway")
            headers = {
                **sign_gateway_context(context, settings.gateway_shared_secret),
                "content-type": "application/octet-stream",
                "x-upload-filename": "orders.csv",
                "x-upload-sha256": hashlib.sha256(content).hexdigest(),
            }
            denied = self._call(app, {}, path="/internal/upload", method="POST", body=content)
            self.assertEqual(denied[0]["status"], 401)
            allowed = self._call(app, headers, path="/internal/upload", method="POST", body=content)
            self.assertEqual(allowed[0]["status"], 201)
            manifest = json.loads(allowed[1]["body"])
            self.assertEqual(manifest["storage_medium"], "memory")
            self.assertEqual(workspace.load_records(context, manifest["dataset_id"])[0]["purchase_order_id"], "PO-1")
            self.assertEqual(list((Path(directory) / "workspaces").rglob("source.csv")), [])
            outsider = context.model_copy(update={"subject_id": "user-b"})
            with self.assertRaises(KeyError):
                workspace.load_records(outsider, manifest["dataset_id"])
            no_scope = context.model_copy(update={"scopes": ("workspace.read",)})
            scope_headers = {**headers, **sign_gateway_context(no_scope, settings.gateway_shared_secret)}
            rejected = self._call(app, scope_headers, path="/internal/upload", method="POST", body=content)
            self.assertEqual(rejected[0]["status"], 403)
            oversized = self._call(app, {**headers, "content-length": str(8 * 1024 * 1024 + 1)}, path="/internal/upload", method="POST", body=content)
            self.assertEqual(oversized[0]["status"], 413)
            wrong_hash = self._call(app, {**headers, "x-upload-sha256": "0" * 64}, path="/internal/upload", method="POST", body=content)
            self.assertEqual(wrong_hash[0]["status"], 400)


if __name__ == "__main__":
    unittest.main()
