"""Interactive, secret-free end-to-end smoke test for the deployed OAuth MCP.

Run with the Worker origin as the only argument. Open the printed authorization
URL in a browser using the approved account. Tokens and authorization codes
remain in process memory and are never printed or written to disk.
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import hashlib
import json
import secrets
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer


def _json_post(url: str, payload: dict[str, object]) -> dict[str, object]:
    request = urllib.request.Request(
        url,
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json", "Accept": "application/json", "User-Agent": "Operations-Intelligence-MCP-Smoke/1.0"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=15) as response:
        return json.load(response)


def _form_post(url: str, payload: dict[str, str]) -> dict[str, object]:
    request = urllib.request.Request(
        url,
        data=urllib.parse.urlencode(payload).encode(),
        headers={"Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json", "User-Agent": "Operations-Intelligence-MCP-Smoke/1.0"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=15) as response:
        return json.load(response)


ALL_SCOPES = (
    "evidence.read", "scenario.run", "evidence.stage", "evidence.promote",
    "workspace.ingest", "workspace.read", "admin",
)


async def _check_tools(url: str, access_token: str, *, owner: bool) -> None:
    import httpx2
    from mcp import ClientSession
    from mcp.client.streamable_http import streamable_http_client

    async with httpx2.AsyncClient(headers={"Authorization": f"Bearer {access_token}"}, timeout=20) as client:
        async with streamable_http_client(url, http_client=client) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                catalog = await session.list_tools()
                names = {tool.name for tool in catalog.tools}
                evidence = await session.call_tool("public_evidence_graph_health")
                scenario = await session.call_tool("calculate_landed_cost", {"scenario": {"purchase": 10, "quantity": 2}})
                if evidence.is_error or scenario.is_error:
                    raise RuntimeError("The remote MCP rejected a safe evidence or scenario tool")
                if owner:
                    if len(names) != 37 or "list_workspace_datasets" not in names or "promote_staged_public_evidence" not in names or "ingest_workspace_rows" not in names or "analyze_po_inventory_exposure" not in names or "compile_daily_operations_brief" not in names or "assess_stockout_exposure" not in names or "ingest_workspace_file" in names:
                        raise RuntimeError("The owner catalog does not contain the expected 37 tools")
                    workspace = await session.call_tool("list_workspace_datasets")
                    if workspace.is_error:
                        raise RuntimeError("The owner token could not read its isolated workspace")
                else:
                    if len(names) != 23 or "assess_stockout_exposure" not in names or "list_workspace_datasets" in names or "promote_staged_public_evidence" in names:
                        raise RuntimeError("A limited token received owner-only tools")
                    denied = await session.call_tool("save_workspace_dataset", {"dataset_id": "none", "retention_days": 1})
                    if not denied.is_error:
                        raise RuntimeError("A limited token reached an administrative tool")


def main() -> None:
    parser = argparse.ArgumentParser(description="Interactive OAuth/PKCE MCP smoke test without printing credentials")
    parser.add_argument("origin", help="HTTPS Worker origin")
    parser.add_argument("--owner", action="store_true", help="Request all scopes and verify the owner catalog with read-only calls")
    arguments = parser.parse_args()
    if not arguments.origin.startswith("https://"):
        raise SystemExit("The Worker origin must use HTTPS")
    origin = arguments.origin.rstrip("/")
    state = secrets.token_urlsafe(24)
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    result: dict[str, str] = {}

    class Callback(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            parsed = urllib.parse.urlparse(self.path)
            query = urllib.parse.parse_qs(parsed.query)
            if parsed.path != "/callback":
                self.send_error(404)
                return
            result["state"] = query.get("state", [""])[0]
            result["code"] = query.get("code", [""])[0]
            result["error"] = query.get("error", [""])[0]
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.end_headers()
            self.wfile.write(b"Operations Intelligence OAuth smoke test: callback received. You can close this tab.")

        def log_message(self, _format: str, *_args: object) -> None:
            pass

    with HTTPServer(("127.0.0.1", 0), Callback) as server:
        server.timeout = 300
        redirect_uri = f"http://127.0.0.1:{server.server_port}/callback"
        client = _json_post(
            f"{origin}/oauth/register",
            {
                "client_name": "Operations Intelligence Remote Smoke Test",
                "redirect_uris": [redirect_uri],
                "grant_types": ["authorization_code", "refresh_token"],
                "response_types": ["code"],
                "token_endpoint_auth_method": "none",
            },
        )
        client_id = client.get("client_id")
        if not isinstance(client_id, str):
            raise RuntimeError("Dynamic registration did not return a client ID")
        authorization_url = f"{origin}/authorize?" + urllib.parse.urlencode(
            {
                "response_type": "code",
                "client_id": client_id,
                "redirect_uri": redirect_uri,
                "scope": " ".join(ALL_SCOPES if arguments.owner else ALL_SCOPES[:2]),
                "state": state,
                "code_challenge": challenge,
                "code_challenge_method": "S256",
                "resource": f"{origin}/mcp",
            }
        )
        print(f"OPEN_URL={authorization_url}", flush=True)
        server.handle_request()

    if result.get("state") != state or not result.get("code") or result.get("error"):
        raise RuntimeError("OAuth callback failed or did not match the original request")
    token = _form_post(
        f"{origin}/oauth/token",
        {
            "grant_type": "authorization_code",
            "client_id": client_id,
            "code": result["code"],
            "code_verifier": verifier,
            "redirect_uri": redirect_uri,
            "resource": f"{origin}/mcp",
        },
    )
    access_token = token.get("access_token")
    if not isinstance(access_token, str):
        raise RuntimeError("OAuth token exchange did not return an access token")
    asyncio.run(_check_tools(f"{origin}/mcp", access_token, owner=arguments.owner))
    if arguments.owner:
        print("PASS: Google sign-in, PKCE token exchange, private core, 37 owner tools, and safe workspace read.")
    else:
        print("PASS: Google sign-in, PKCE token exchange, private core, 23 limited tools, and admin denial.")


if __name__ == "__main__":
    try:
        main()
    except urllib.error.HTTPError as error:
        raise SystemExit(f"Remote OAuth HTTP error {error.code}; no credentials were printed") from None
