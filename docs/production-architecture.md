# Production architecture

## Target system

```text
Claude / ChatGPT / Codex / Claude Code
                │
                │ MCP over stdio or Streamable HTTP
                ▼
       Private access gateway
       OAuth/OIDC · groups · scopes · rate limits
                ▼
       Operations Intelligence MCP
       planner · tools · audit · policy
          ┌─────┼──────────────┐
          ▼     ▼              ▼
 Evidence graph  Data adapters  Decision kernels
 public sources  fixed APIs      cost · graph · risk
          └─────┼──────────────┘
                ▼
        structured decision brief
```

## Data boundary

The first production deployment should have two distinct stores:

1. **Global intelligence store:** public facts, papers, source metadata, ontologies and model outputs that are not customer confidential.
2. **Ephemeral request context:** user-provided assumptions, quantities, constraints and scenarios. Retain only if the operator explicitly enables it for product improvement.

There is no requirement to connect to a customer's database, ERP, CRM or TMS. A later enterprise edition could add those adapters, but they are out of scope for the differentiating first product.

## Evidence update contract

The global graph can improve with use, but not through silent model memory:

```text
graph gap → host-model research OR allowlisted API request
          → citation/result snapshot → candidate evidence
          → reviewer decision → promote / reject / supersede
          → SQLite graph revision
```

- A source response is not a graph fact on arrival.
- Claude's Web Search results are not visible to the MCP automatically. Claude must explicitly submit citations and excerpts; the MCP never fetches those URLs and labels the capture as an unverified weak signal.
- Every candidate has a URL, retrieval timestamp, source type, compact fields, confidence and review status.
- Identical source records reuse an existing candidate rather than creating a queue of duplicates.
- Rejection or supersession preserves an audit trail; promotion changes the graph revision.
- User-provided quantities, PO records, stock and constraints remain session context unless an operator separately authorises retention.
- The public evidence store, review queue, immutable snapshots and graph tables currently share a local SQLite database. The legacy JSON snapshot remains a rollback bridge: if an older release advances it, the new version reconciles the newer revision on startup. Neo4j is not required for this MVP.

## Source adapters to implement

Use fixed, allowlisted adapters rather than a generic URL-fetching tool:

- GLEIF for legal entities and ownership;
- UN Comtrade/WITS/WTO for trade and tariff signals;
- Eurostat Comext for European goods trade;
- UNCTAD for connectivity and port indicators;
- SEC EDGAR for public company filings;
- official customs, port and government sources where available;
- selected scientific papers and repositories with citation metadata.

Every adapter must return normalized records plus provenance. A failed source must be visible as missing evidence, not silently replaced by an LLM guess.

## Tool layers

### P0: current decision tools

- supplier profile;
- landed cost scenario;
- evidence coverage;
- alternatives;
- disruption propagation;
- sourcing-case orchestration.
- inventory policy and ABC-XYZ classification;
- PO exception triage, 3PL scorecard and human-owned incident playbooks;
- public-evidence stage/review/promote/search tools with a production mutation kill switch.

### P1: intelligence tools

- `plan_operation_query` — identify intent, entities, data gaps and methods;
- `research_public_evidence` — run only allowlisted source adapters;
- `compare_sourcing_options` — compare country, supplier and route scenarios;
- `explain_graph_path` — show why an exposure or alternative appears;
- `source_health` — freshness, failures and coverage of the evidence layer.

### P2: advanced models

- supplier-link prediction with GNNs;
- time-aware forecasting;
- Bayesian uncertainty and causal what-if analysis;
- OR-Tools network and allocation optimisation;
- GraphRAG for multi-document synthesis.

P2 must wait until the system has enough labelled history. The first value should come from provenance, deterministic maths and a good operational ontology.

## Access model

- local experimentation: stdio;
- private pilot: Streamable HTTP behind a zero-trust gateway;
- ChatGPT: custom app in developer mode, reviewed and published by an authorised workspace admin;
- Claude Desktop: local MCP registration for development;
- Claude.ai/Claude Code/API: the same remote MCP endpoint, subject to the product's connector and OAuth configuration.

## Minimum release gate

Do not call the connector production-ready until it passes:

- authentication and expiry tests;
- tenant or group isolation tests;
- prompt-injection tests against retrieved evidence;
- arbitrary URL and oversized-input rejection;
- reproducibility tests for calculations;
- audit log checks;
- backup and deletion policy;
- a clear source freshness policy;
- human sign-off on the first decision brief.
