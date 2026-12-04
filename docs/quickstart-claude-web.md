# Getting started with Operations Intelligence in Claude

This guide describes the private Claude web connector. The public landing page explains the product, but it does not run tools or display graph data.

## 1. Check the connection

1. Open **Claude → Customize → Connectors → Your connectors → Operations Intelligence MCP**. The URL must end in `/mcp` and begin with `https://operations-intelligence-mcp-gateway.vaqueroserantes5.workers.dev`.
2. If Claude shows **“Access was revoked”**, click **Reconnect** and review the permissions it requests before authorizing them. The server policy and the Claude token together determine which tools appear. Refreshing the tool list does not renew an expired or revoked token.
3. In a **new conversation**, open **Add files, connectors, and more → Connectors** and enable Operations Intelligence MCP for that conversation. An older conversation may retain a previous catalog.
4. Ask: “Use only *Get connection status* from Operations Intelligence MCP. Return `catalog_mode`, `granted_scopes`, `missing_scopes`, `visible_tool_count`, and `maximum_remote_tool_count`; do not change any data.” It should report `remote`. The number of visible tools depends on the effective permissions of that connection.

If the result shows 23 tools and only `evidence.read` and `scenario.run`, the connector allows querying and calculation. Capturing public sources requires `evidence.stage`; approving or rejecting candidates requires `evidence.promote`. An `owner` profile can see up to 37 remote tools, including workspace and administration actions. Import by local path exists only in Claude Code, not in Claude web.

In Claude, leave **Needs approval** set for external source search, and for evidence capture, promotion, and rejection. Block deletion and administration tools while they are not needed. Claude permissions do not replace server-side controls.

## 2. Three tests without company data

Run them in order and check that Claude shows the tool invocation, not just a written answer.

1. **Status:** “Use *Evidence store health* and *Public evidence graph health*. Tell me the revision, nodes, relationships, and pending candidates, keeping pending items separate from approved ones.”
2. **Calculation:** “Use *Calculate landed cost* with `quantity=2` and `unit_price=10` EUR. I am not providing freight or duty. Tell me the known purchase cost and which costs are missing; do not present it as a final price.” The known purchase cost should be EUR 20 and the result scope should be `provided_components_only`.
3. **Sources:** “Use *Public source catalog*. Indicate which adapters are configured, which require configuration, and which are still planned. Do not interpret ‘adapter_configured’ as a guarantee that the external source is responding right now.”

If Claude says a tool that is visible on the connector page does not exist, try a new conversation with the connector enabled. If the problem persists, check `Get connection status`; reconnect if permissions are missing. Do not enter an employer's real data during these tests.

## 3. Making the public graph useful

The graph incorporates only approved public evidence. A Claude search does not update it on its own.

1. Check *List staged public evidence* to see whether a pending candidate already exists. Do not repeat a source query without checking first.
2. Choose a narrowly scoped question: a legal entity, or a trade flow for a specific country, period, and product code. Use *Public source catalog* to learn which sources are available. GLEIF serves to establish legal identity; it does not attest to capacity, quality, or suitability as a supplier. Aggregate trade statistics are neither a quotation nor a transport lead time.
3. With the `evidence.stage` permission, use *Research and stage public evidence* for a permitted official source, or ask Claude to **explicitly** pass its public Web Search citations via `source_id="claude_web_search"`. These captures are classified as `weak_signal`; the server does not download or verify those pages.
4. Open the original source and check identity, date, unit, period, citation, and possible conflicts. Then an authorized person decides whether to promote or reject each candidate and leaves a review note. Only promotion updates the reviewed nodes and relationships.
5. Run *Public evidence graph health*, *Search public evidence graph*, and an operational question again. The answer should link each conclusion to its source or point out the missing information.

See [the Claude Web Search capture flow](claude-web-search-capture.md) and [the sources and limits of the public refresh](public-refresh.md). Private spreadsheets, orders, stock, and quotations belong to the separate workspace and never to the global graph.

## 4. If the service stops responding

The core runs on the owner's computer. To use Claude web, the computer and Docker must be running, and the **Operations Intelligence MCP Tunnel** task must be enabled. The gateway may respond on `/healthz` even when the core is unreachable: also check an authenticated MCP call. In this portfolio phase, permanent availability is not guaranteed.

The local report `python scripts/local_health_report.py` checks the core, tunnel, gateway, and a synthetic calculation. The correct GitHub account must have access to the private repository; a “Repository not found” with a different account active does not prove that the repository has disappeared.

## 5. What to validate before a pilot

- A real call from Claude to `Get connection status` and to the calculator after reconnecting.
- A complete **public source → candidate → human review → graph** cycle, with provenance and conflicts visible.
- A **synthetic** CSV/XLSX sample of orders, stock, or 3PL data; verify mapping, row references, expiry, and isolation before using a company's authorized data.
- Cases reviewed by a specialist to measure correctness, traceability, working time, and the decisions that should remain as `Needs Evidence`.

The [product status](product-status-2026-09-23.md) and the [connection guide](claude-connection.md) contain the technical details and the limitations of the pilot.
