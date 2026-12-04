"""Protocol-level local smoke test for the Claude Code MCP configuration."""

from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


async def main() -> None:
    repository_root = Path(__file__).resolve().parents[1]
    environment = dict(os.environ)
    environment.setdefault("PYTHONPATH", str(repository_root / "src"))
    environment.setdefault("OPERATIONS_BRAIN_ENV", "development")
    environment.setdefault("OPERATIONS_BRAIN_ALLOWED_TENANTS", "demo")
    environment["MCP_TRANSPORT"] = "stdio"
    parameters = StdioServerParameters(
        command=sys.executable,
        args=["-m", "operations_brain.mcp_server"],
        env=environment,
        cwd=str(repository_root),
    )
    async with stdio_client(parameters) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            tools = await session.list_tools()
    print(f"MCP handshake OK; {len(tools.tools)} tools exposed")
    print(", ".join(tool.name for tool in tools.tools))


if __name__ == "__main__":
    asyncio.run(main())
