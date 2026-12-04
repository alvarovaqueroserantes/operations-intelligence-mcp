# Connect Operations Intelligence to Claude

The repository now contains a project-scoped local MCP configuration in
`.mcp.json`. It is intentionally a **local, read-only development connection**:
it runs on the user's computer and does not expose files or data to the
Internet.

## A. Use it now in Claude Code

1. Open a terminal in the repository root.
2. Install the project and its MCP dependency from the reviewed lockfile
   (install `uv` first if it is not already available):

   ```powershell
   uv sync --locked --no-dev --extra mcp --extra workspace
   ```

   The project `.mcp.json` starts `python` from the launching environment.
   Activate the locked environment before `claude` so that it uses the same
   packages: `.venv\Scripts\Activate.ps1` on Windows, or
   `source .venv/bin/activate` on macOS/Linux.

   To let the local MCP inspect files, explicitly choose the only folder it may
   read before launching Claude Code. For example:

   ```powershell
   $env:OPERATIONS_BRAIN_ALLOWED_ROOTS = "C:\\Operations\\Approved-Data"
   ```

   The connector rejects paths outside this folder. Leave the variable unset if
   you only want to use public evidence and caller-provided scenarios.

3. Start Claude Code from the same folder:

   ```powershell
   claude
   ```

4. If Claude Code asks you to sign in, choose your Claude subscription or
   Anthropic Console account and finish the browser sign-in yourself.
5. When Claude Code presents `operations-intelligence` as a project MCP,
   approve it. This approval is local to your user and can be inspected with
   `/mcp`.
6. Confirm that its status is **Connected**. The server currently exposes
   public-evidence and deterministic operational tools only; it does not read
   arbitrary folders, systems, or company databases.
7. Try one of these prompts in a new Claude Code conversation:

   - "Use Operations Intelligence to plan the evidence needed to compare China,
     Country B and a hybrid sourcing model for a product category. Separate facts
     from assumptions."
   - "Calculate a landed-cost scenario with purchase 8, freight 1, duty 0.5 and
     quantity 100. Tell me which inputs are still assumptions."
   - "Create a PO follow-up queue from these records and explain the priority of
     each one: ..."

## B. Check or repair the local connection

```powershell
claude mcp list
claude mcp get operations-intelligence
```

If it remains marked as `Pending approval`, start an interactive `claude`
session in this repository and approve the project server. If it fails to
connect, run the protocol smoke test:

```powershell
python scripts/test_mcp_connection.py
```

The expected result is a successful MCP handshake and a list of available
tools. Do not paste credentials into `.mcp.json`; it is committed with the
project.

## C. What the local connector can do

It can query the reviewed public-evidence graph, plan sourcing research, run
landed-cost and sensitivity scenarios, prioritize caller-provided POs, assess
inventory scenarios, calculate basic 3PL scorecards, and stage allowlisted
public-source results for human review.

For a local file, `ingest_workspace_file` reads only an explicitly approved
folder. The local development connection is separate from the live web
connector and must not receive production secrets.

## D. Private remote connector in Claude web

The private OAuth gateway is already connected to Claude web at
`https://operations-intelligence-mcp-gateway.vaqueroserantes5.workers.dev/mcp`.
It authenticates Google accounts on an exact-email allowlist. The Python core
stays behind a private Cloudflare VPC connection and runs on the owner's
computer. It is available only while that computer, Docker and the tunnel are
running.

1. In Claude, open **Customize → Connectors → Yours** to see the installed
   connector. Enable it for a conversation.
2. Use the approved Google account. The current owner role permits all MCP
   scopes, but any older token issued with only `evidence.read` and
   `scenario.run` must be reauthorized before workspace tools appear.
   The connector's **More options → Update tool list** refreshes tool metadata,
   but it cannot enlarge the permissions of an existing OAuth token. Once the
   server is updated, `get_connection_status` reports the scopes actually
   present on this connection and its visible tool count, without returning
   email or tenant identifiers. If the owner policy grants more than the token
   contains, disconnect and reconnect the connector, approve the new scopes,
   then update the tool list. A client refresh alone is insufficient.
3. For a full CSV/XLSX, follow the [private browser upload
   guide](private-upload.md). Claude cannot silently read an attached workbook
   or a local folder through the remote MCP connection.
4. An additional user requires an explicit approved email and role in the
   Google test-user list and the gateway policy. Never grant a full-access
   role solely because an address was supplied in a conversation.

The public [Cloudflare setup guide](cloudflare-remote-setup.md) documents an
alternative custom-domain/Access deployment; it is not a description of the
current no-cost Google OAuth/VPC pilot. Neither route should expose the core
container directly to the public Internet.

For the distinction between Claude's own Web Search and the MCP's citation
storage/review flow, see [Claude Web Search citation capture](claude-web-search-capture.md).
