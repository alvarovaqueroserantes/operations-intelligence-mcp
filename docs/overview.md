# Operations Intelligence MCP

> **Getting started in Claude web:** [first-use and testing guide](docs/quickstart-claude-web.md). For local folders, see [Claude Code](docs/claude-connection.md).

> **Product and actual status:** [public landing page](https://operations-intelligence.vaqueroserantes5.workers.dev) · [HTML source](site/index.html) · [verified snapshot](docs/product-status-2026-09-23.md) · [prompt for independent research](docs/independent-research-prompt-2026-09-23.md). The landing page is static; it does not connect to the MCP or receive data.

A private MCP connector for turning public information and scientific supply chain knowledge into reproducible operational decisions.

## What it is and what it is not

This project **does not need a customer database**. Its purpose is to add a specialized intelligence layer to Claude, ChatGPT, Codex, or Claude Code:

- an operational ontology of suppliers, routes, ports, tariffs, capabilities, and risks;
- public evidence with source, date, confidence, and review status;
- deterministic calculations and reproducible simulations;
- graph analysis to uncover dependencies and alternatives;
- a planner that helps the model choose which data, metrics, and algorithms to apply;
- a public research pipeline: retrieve → stage → review → promote → version;
- traceable capture of quotes and excerpts that Claude provides from its own Web Search (with no crawler or web fetch in the MCP);
- private access restricted to authorized people.

Data provided during a conversation can be processed as session context. The default design does not turn it into a persistent customer database.

The project does not claim to “guess” the supply chain. Its role is to answer, with data and traceability:

- which supplier or route appears suitable for a specific need;
- what an alternative actually costs landed at destination;
- which part of the answer is backed by evidence and which part remains unvalidated;
- what could be affected if a supplier, port, or network node fails.

The AI layer sits behind: it can help extract entities and relationships from authorized documents or pages, but calculations, rules, and sources are kept separate and auditable.

## What this MVP includes

1. Graph of entities and relationships with associated evidence.
2. Scenario-based landed cost calculation.
3. Concentration and single-supplier exposure metrics.
4. Simple propagation of a disruption through the network.
5. Search for alternatives by capability and country.
6. MCP server with analysis tools and a mutation flow strictly limited to reviewed public evidence.
7. `analyze_sourcing_case` orchestrator tool that returns a decision-grade shortlist.
8. Synthetic demo data so the prototype can run without credentials.
9. Fail-closed startup policy, access allowlist, and JSONL auditing.
10. Explainable operational cores: reorder point, ABC-XYZ, PO exception queue, 3PL scorecard, and incident playbooks.
11. In the remote connector, loading of up to 500 tabular rows provided in the conversation into a private **in-memory only** session (256 KiB per request), with expiry, row-level lineage, and a `Needs Evidence` conclusion until the original file has been checked.
12. Private upload of complete CSV/XLSX files (up to 8 MiB) from an authenticated HTTPS page, with a file fingerprint and row-level lineage. Normalized rows remain in memory only and separated by user; they are not added to the public graph.
13. Private diagnostic of frozen forecast versus observed demand/sales by SKU, site, and period: WAPE with an explicit denominator, signed bias, excluded rows, and decisions pending review. It is neither a forecasting model nor a service level measure.

The demo data does not consist of observations from any real company or from real suppliers. It serves only to test the flow.

## Quick start

```powershell
cd S3_Operational_Evidence_Graph_MVP
python -m unittest discover -s tests -v
python -c "from src.operations_brain.engine import OperationalBrain; b=OperationalBrain.from_json('data/demo_graph.json'); print(b.supplier_profile('supplier_cn_001'))"
python eval/run_eval.py
python scripts/seed_demo_store.py
```

To run the MCP with the same pinned versions that are tested and deployed:

```powershell
uv sync --locked --no-dev --extra mcp --extra workspace
uv run --locked --extra mcp --extra workspace mcp dev src/operations_brain/mcp_server.py
```

To test the local HTTP endpoint:

```powershell
uv run --locked --extra mcp --extra workspace mcp run src/operations_brain/mcp_server.py --transport streamable-http
```

By default, the endpoint is served at `http://127.0.0.1:8000/mcp`. In production, change the host, use HTTPS through the gateway, and configure `OPERATIONS_BRAIN_DATA_PATH` with a real data source isolated per tenant.

To test a specific public source from the terminal, use `scripts/run_public_query.py`. The adapters accept only parameters for their own source; there is no generic URL fetcher.

To complete the controlled learning flow, `scripts/research_and_stage.py` runs an allowlisted source and leaves the candidates in the review queue. It promotes nothing by default:

```powershell
python scripts/research_and_stage.py --source gleif --parameters '{"name":"Example Co"}'
```

The [scheduled public refresh](docs/public-refresh.md) adds an exact, free, and reviewable GLEIF query to the private pilot. Its automated run only prepares candidates; it never promotes evidence to the graph or deploys new code.

Claude can use its built-in web search and explicitly pass public citations to the MCP tool to retain the URL, publisher, title, excerpt, date, and SHA-256 hash in the same local SQLite database that holds the graph. The MCP does not automatically read search results or download URLs. Each capture enters as `weak_signal`; the flow and its limits are described in the [Web Search capture guide](docs/claude-web-search-capture.md).

The [daily operations brief](docs/daily-operations-brief.md) cross-references three authorized private datasets (PO, stock, and 3PL) into a follow-up queue with row references, pending checks, and suggested owners. It never approves orders or adds company files to the global graph.

[Shipment tracking](docs/shipment-exception-triage.md) adds triage of transport, communicated ETA, customs, and temperature to the same private `run_workspace_operational_flow` flow. It quantifies observed delays and flagged value by currency, without inventing predictions or making quality decisions.

The [demand and forecast diagnostic](docs/demand-plan-diagnostics.md) uses that same private flow with `flow="demand_plan_diagnostics"`. It flags bias, errors, and non-comparable periods with references to the source rows; it does not attribute service, savings, or causality to the metric.

The local health report (`python scripts/local_health_report.py`) checks the core, the tunnel, the gateway, the signed MCP catalog, and the synthetic calculation; it also reports the aggregate space used by data and backups. It reads only status and sizes, not content, and never deletes data. The optional Windows task is installed with `pwsh -NoProfile -File scripts/install_local_health_task.ps1`.

The [MCP portability and security audit](docs/agent-plugin-and-mcp-standards-audit.md) separates the current private connector from a future Agent Plugins 1.0 package; it does not assume publication or conformance with standards not yet verified.

The server does not write to the ERP, does not send RFQs, and does not execute external actions. Writes to the global graph are **public evidence only**: first a response from an allowed source is prepared, and then a human note is required before promoting it. Authorized local files are copied into a private session with expiry; rows provided to the remote connector remain in memory only and cannot be stored persistently until encrypted storage is available. Neither path feeds the public graph.

For remote mode, use `MCP_TRANSPORT=streamable-http` behind the private OAuth/OIDC Worker. See [the step-by-step Cloudflare guide](docs/cloudflare-remote-setup.md) before publishing. No MCP tool accepts `tenant_id`: in production it is derived exclusively from the identity validated and signed by the gateway.

## MCP tools

- `get_connection_status()` — shows the token's effective permissions and the visible tools without revealing the identity or the company.
- `get_supplier_profile(supplier_id)`
- `calculate_landed_cost(scenario)`
- `simulate_disruption(node_id, horizon_days)`
- `find_alternatives(capability, exclude_country)`
- `get_evidence_coverage(entity_id)`
- `analyze_sourcing_case(capability, scenarios_by_supplier, exclude_country)`
- `plan_operation_query(question)`
- `compile_operation_question(question, context, research_requests, auto_public_research)`
- `public_source_query(source_id, parameters)`
- `public_source_catalog()`
- `evidence_store_health()`
- `run_sensitivity_analysis(base_scenario, variables)`
- `compare_sourcing_options(options)`
- `plan_inventory_policy(daily_demand, lead_time_days, service_level, current_stock)`
- `assess_stockout_exposure(daily_demand, observed_lead_times_days, usable_stock_units, target_cycle_service_level)`
- `classify_inventory(items)`
- `prioritize_purchase_orders(orders, as_of)`
- `score_3pl_service(orders, inventory_records, incidents, targets)`
- `get_incident_playbook(incident_type)`
- `research_and_stage_public_evidence(source_id, parameters)`
- `list_staged_public_evidence(limit)`
- `promote_staged_public_evidence(candidate_ids, reviewer_note)`
- `reject_staged_public_evidence(candidate_ids, reviewer_note, status)`
- `search_public_evidence_graph(query, limit)`
- `get_public_entity_relations(entity_keys, limit)`
- `public_evidence_graph_health()`
- `ingest_workspace_file(file_path, session_id, schema_hint)`
- `ingest_workspace_rows(rows, dataset_name, session_id, schema_hint)`
- `list_workspace_datasets(include_expired)`
- `confirm_workspace_mapping(dataset_id, mapping, dataset_type)`
- `get_workspace_lineage(dataset_id)`
- `run_workspace_operational_flow(dataset_id, flow, question, as_of, stale_after_days)`
- `analyze_po_inventory_exposure(purchase_order_dataset_id, inventory_dataset_id, as_of, question)`
- `save_workspace_dataset(dataset_id, retention_days)`
- `delete_workspace_dataset(dataset_id)`
- `cleanup_expired_workspace_data()`

The compiler separates reviewed evidence, newly queried public records, and missing operational data; see [its contract and limits](docs/decision-compiler.md). Direct public queries and the research option within the compiler require `evidence.stage`; compilation without research requires only `evidence.read`.

The [current security review](docs/security-review-2026-09-23.md) distinguishes verified controls from outstanding risks before automating deployments or using corporate data.

The interface is designed so that the same server can connect to MCP-compatible clients. The specific connection depends on the client, the plan, and the security policies of each environment.

In Claude Code, `ingest_workspace_file` accepts only paths within expressly authorized local folders. In Claude web that tool is hidden: accepting paths on the server's computer would not be safe. For a tabular sample, the user can provide rows in the conversation and ask: “Load these rows as a sample of orders and tell me which ones need follow-up; flag whatever you cannot verify.” Claude can call `ingest_workspace_rows` and then `run_workspace_operational_flow`. The brief distinguishes useful calculations from verified facts and requires checking the rows against their original file before making decisions. A complete attached Excel file is **not** transferred automatically through this path.

For a complete CSV/XLSX file from Claude web, the user must open the [private upload page](docs/private-upload.md), authenticate with the same email address, upload the authorized file, and copy the dataset identifier into the conversation. This does not grant Claude automatic access to the attachment or to the local disk.

If **two private datasets** are provided, one of open orders and one of stock for the same SKU, `analyze_po_inventory_exposure` cross-references their rows and quantifies exposure before the first promised date: overdue orders, items whose stock could run out, and shortfall units under stable average demand. It shows the source rows, duplicates, and gaps; it does not infer a physical ETA or consider reservations, expiry, or stock on quality hold. Results from rows copied from a conversation always remain in `Needs Evidence`.

To study the **observed variability of replenishment lead time**, `assess_stockout_exposure` combines a chronological series of daily demand with historical delivery lead times. It returns the proportion of historical scenarios with a shortfall, average shortfall units, and the minimum scenario stock for the specified service level. It is not a calibrated prediction: it requires 28 days of demand and five lead times to propose an illustrative threshold, does not extrapolate days without history, and warns that overlapping windows are not independent observations. Inputs remain ephemeral; they are not added to the public graph.

## Product vision

The advantage should not be “answering with more text”, but turning an ambiguous question into a repeatable process:

`pregunta → descomposición → búsqueda de evidencia → reconciliación → cálculo → escenarios → crítica → brief ejecutivo`

See [docs/product-vision.md](docs/product-vision.md) and [docs/production-architecture.md](docs/production-architecture.md) for the full proposal.

The offline demo dashboard is at [dashboard/index.html](dashboard/index.html). It shows only synthetic data and serves to demonstrate the decision layer without exposing a public endpoint. The [public landing page](https://operations-intelligence.vaqueroserantes5.workers.dev) explains the scope and limits of the prototype; it is a standalone static page, not a connected dashboard. Its source and deployment configuration are in `site/` and `cloudflare/site/`; it has no connection to the MCP. To update it safely, first validate with `pwsh scripts/deploy_product_landing.ps1 -DryRun` and deploy only if it confirms the authorized account.

The state of the art, limits, and evaluated repositories are collected in [docs/state-of-the-art-2026.md](docs/state-of-the-art-2026.md).

## Publishing as a connector

1. Deploy the MCP endpoint remotely or through a secure tunnel.
2. Configure OAuth/OIDC, audience, scopes, expiration, and per-tenant isolation.
3. Scan the tools in the client and publish a read-only version first.
4. Test with synthetic data and prompt injection cases before connecting customer data.
5. Add write actions only with confirmation, idempotency, and rollback.

For an initial setup with Cloudflare, see [cloudflare/README.md](cloudflare/README.md). The deployment is prepared in this repo, but it requires an account, a domain/Workers, identity, and the allowlist of authorized people before the remote endpoint can be created.

## Recommended evolution

### Phase 1: operational decision

Connect a single real case: one category, 20–50 suppliers, a China/Country B/EU route, and three volume scenarios. Measure screening time, quote comparability, evidence coverage, and the deviation between estimated and actual cost.

### Phase 2: permitted public data

Add versioned connectors for GLEIF, UN Comtrade/WITS, WTO/Eurostat, UNCTAD, and corporate filings where relevant. Store the URL, date, excerpt, source type, and validity of each fact.

### Phase 3: assisted operation

Incorporate real RFQ sheets, inspections, orders, incidents, and BOMs. The graph then explains not only the market, but also each supplier's operational history.

### Phase 4: advanced models

Only once there is enough labeled history: link prediction, forecasting, Bayesian/causal models, and GNNs. Before that point, transparent rules and mathematical optimization are more defensible.

## Design principle

The operations person defines what “comparable supplier”, “critical risk”, “sufficient evidence”, and “acceptable cost” mean. AI helps find, organize, and explain information; it does not replace operational judgment or turn a public signal into a fact.
