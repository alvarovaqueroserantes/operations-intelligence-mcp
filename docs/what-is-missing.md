# What is missing for the intelligent private connector

This tracks the gap between the connected private pilot and a dependable operations product.

## Already done

- MCP server shape and tool contract.
- Deterministic operations tools for inventory, PO triage, 3PL scorecards and incident checklists.
- A bounded empirical stockout-exposure scenario using contiguous demand windows and observed lead-time records, with explicit non-independence and data-sufficiency gates. It is not a validated forecast or order recommendation.
- Deterministic landed-cost, evidence, graph and disruption logic.
- Sourcing-case orchestration.
- Research-backed architecture and source taxonomy.
- Local tests, including staged-to-promoted graph revision.
- Private GitHub repository and local `origin` remote.
- Private Cloudflare OAuth gateway and local Docker core connected to Claude; centralized roles now support a full-access owner and narrower invited users.
- Per-user MCP tool discovery and server-side checks for every required permission.
- Automatic Python, gateway and remote-core checks on GitHub pushes and pull requests; weekly dependency update proposals. A twice-daily local task checks exact-commit green CI and may deploy only an allowlisted core-code diff with the existing backup/smoke/rollback release script. One eligible compiler change was deployed end to end by this task after its exact CI run passed. Security, auth, persistence, dependencies, scripts, CI and Cloudflare changes remain manual.
- Bounded conversation-supplied row samples in a tenant-and-subject-isolated RAM session, with no persistence or graph promotion; remote clients no longer see the local-path-only import tool.
- A read-only PO/inventory join by SKU with source-row lineage, estimated pre-receipt stock shortfall, explicit no-earlier-receipts assumptions and `Needs Evidence` on ambiguous or unverified inputs. It does not invent a carrier ETA, supplier reliability or QA release.
- A private daily PO/stock/3PL brief that combines a dated exception queue, service denominators, incomplete-data gates, row provenance and human owners. Filesystem sessions are creator-bound; legacy sessions without a recorded subject are denied and require re-import. Explicitly retained tenant datasets remain tenant-shared.
- A read-only shipment exception flow for authorized CSV/XLSX/row datasets: observed overdue commitments, carrier-reported ETA slips, customs holds, temperature/QA follow-up, optional user-set tracking freshness and flagged goods value by currency. Unconfirmed mappings and incomplete data produce `Needs Evidence`; no ETA prediction or regulatory decision is claimed.
- A read-only demand-plan diagnostic flow for authorized CSV/XLSX/row datasets: compares a forecast frozen before each completed SKU/site period with the observed quantity, reports WAPE, signed bias and MAE by comparable scope, and excludes duplicate, overlapping, future, invalid or hindsight-dated rows with lineage. Zero actual makes ratios undefined. This diagnoses supplied data; it is **not** a validated forecast, service metric or replenishment recommendation.
- An authenticated browser-to-private-core CSV/XLSX upload boundary (8 MiB, signed tenant context, exact-email access, CSRF, digest, parsing limits and tenant/subject-isolated RAM records). Claude uses the returned dataset ID; Claude attachments are not automatically transmitted.
- A read-only local pilot health report checks container status, loopback binding, runtime volume, HTTPS health, anonymous denial, signed MCP access, tunnel/updater tasks and aggregate storage/backup retention. It writes a local JSON report and never reads customer file contents or deletes data; external notifications and independently hosted monitoring remain future work.
- A no-network backup verifier checks a closed public-file allowlist, manifest hashes, SQLite integrity and opens a disposable copy with the product's evidence-store and graph adapters. It has passed against the latest deployed-core pre-release backup without touching the live database or private workspace. It is a database-level restore rehearsal, not a full host/container disaster-recovery test.

## Still required

### 1. Public-source ingestion

The MVP includes fixed, bounded adapters for GLEIF, UN Comtrade preview, WITS, WTO Timeseries, Eurostat and SEC EDGAR, plus caching, bounded retries and a human-reviewed `research → stage → review → promote` flow. A narrow daily GLEIF exact-query refresh stages results; it is not a crawler. Claude can also submit citations and excerpts returned by its own Web Search through `research_and_stage_public_evidence` (`source_id="claude_web_search"`). The MCP does **not** search the web, fetch the URLs, or receive Claude's search results automatically. It snapshots exactly what the client submits, hashes it, labels it `weak_signal`/client-supplied and leaves it pending review. Citations and excerpts are not independently verified by the server. UNCTAD still needs a table-specific adapter if an official-source adapter is needed; source-by-source licensing and broader freshness coverage remain open.

### 2. Global evidence store

The MVP uses one local SQLite database for public claims, sources, research runs, staged candidates, snapshots, and the public graph's nodes, edges, evidence and revision. The old JSON graph is imported conservatively; if a rollback release later advances its revision, the next version reconciles those append-only records without treating incomplete legacy provenance as a current fact. SQLite is the working source of truth. Reviewed GLEIF and Comtrade records can create tightly typed, source-linked one-hop relationships. Fuzzy name mismatches, source estimation flags and client-supplied web citations retain their provenance and classification. Identical records are deduplicated within each source freshness window; after expiry, a new snapshot needs human review before renewing graph coverage. Graph promotion and queue status now commit in one SQLite transaction. Still needed: a human-reviewed seeded corpus, entity resolution, conflict adjudication and evidence-cadence coverage beyond the narrow GLEIF refresh. This is not a customer database.

### 3. Decision Compiler

The MVP includes `plan_operation_query` and `compile_operation_question`. The compiler resolves exact entity IDs, checks source-specific freshness, separates unreviewed signals from reviewed evidence and proposes queries only to named adapters. Source plans distinguish required from supporting evidence and each applicable exact entity is checked. The roles are fixed defaults; reviewed per-question overrides are not available. The compiler may execute up to three named public API queries when the caller explicitly opts in and has `evidence.stage`; it never stores or promotes those transient results. Open-web research remains the host model's responsibility: after Claude uses Web Search, it must explicitly submit public citations/excerpts to the MCP capture route. This transfer is not automatic and does not independently verify the cited pages. The compiler does not crawl the open web or silently invent missing values.

### 4. Evidence reconciliation

The MVP now compares reviewed records by overlapping reported attributes, so complementary source fields do not create a false conflict. It retains earlier same-source snapshots as labelled history; equal/unknown timestamps remain unresolved. Current contradictions trigger `Needs Evidence`, identify the disputed attributes and remove affected claims from the `facts` section pending human review. This is **not** full entity resolution, calibrated confidence, legal name matching, or a human conflict-adjudication workflow. Those remain to be built; LLM extraction must never overwrite a higher-quality official source without a review rule.

### 5. Model layer

Start with rules, graph paths, scenario analysis and OR-Tools optimisation. The new forecast-versus-actual workflow is deterministic measurement, not model training. Add genuine forecasting, Bayesian/causal analysis and GNN link prediction only after collecting sufficiently complete frozen plans, outcomes, benchmark cases and labelled decisions.

### 6. Secure remote MCP

The private pilot now has an OAuth 2.1 Worker, Google identity binding, exact-email allowlist, tenant context signed for the private core, scoped tool discovery, rate limits, a 512 KiB MCP request-body ceiling and audit events. A separate browser upload accepts bounded CSV/XLSX files into isolated RAM, but it is **not** an encrypted persistent corporate file store. It runs on a personal computer behind a Cloudflare tunnel. Remaining gaps include enterprise upload controls (malware scanning, DLP, retention and data residency), reliable hosting, external incident notifications, a scalable invitation/revocation workflow and a fuller release gate. The free pilot does not promise continuous availability.

### 7. Evaluation harness

The MVP now includes 13 planner cases, 26 synthetic operational golden cases (cost, inventory, variable-lead-time exposure, POs, PO/stock joins, 3PL, shipment exceptions, demand-plan diagnostics and refusal paths) and 3 offline public-evidence cases (partial two-supplier coverage, complete identity coverage and contradictory reviewed records), plus unit tests and a remote-core authorization smoke test. The public-evidence fixtures never call an external source and cannot populate the live graph. These cases are developer-authored, **not yet reviewed by an operations specialist** and not a benchmark of long-horizon tool orchestration. Expand to 30–50 representative, human-reviewed workflows with expected sources, calculations and outcomes; measure factuality, source coverage, calculation reproducibility, latency, cost and usefulness to an operations specialist. SupChain-Bench and InventoryBench are methodological references, not performance evidence for this product.

### 8. Evidence dashboard

The MVP includes an offline dashboard showing the graph, source layer, scenario calculator, alternatives and decision brief. It should later be connected to the read-only MCP endpoint and keep the synthetic-data disclosure visible.

### 9. Product access

The current pilot can invite or revoke one exact email at a time through Google test users and the Worker authorization secret. An authorized email receives the centrally approved role; the current owner role has all supported MCP permissions. Add an audited admin workflow before wider access; do not expose a public anonymous endpoint.

### 10. Connector publication

Claude already uses the private custom connector. ChatGPT support needs its own client compatibility and security checks. A Claude Directory listing requires a Team or Enterprise organization and is outside the no-cost private-pilot release.

## Recommended order

1. Complete and verify the local SQLite graph/citation-capture path with migration, backup and same-transaction promotion tests; keep web search in Claude and evidence promotion human-reviewed. Deploy only through the controlled release gate after CI and smoke tests pass.
2. Validate the four practical operations flows with an operations specialist and grow the evaluation set to 30–50 reviewed cases.
3. The current dashboard remains a clearly synthetic, offline portfolio demo. Connecting it to live decision/evidence APIs is a separate gated item: first define browser authentication, read-only API contracts, tenant boundary and end-to-end authorization tests. Do not expose a database or add an unauthenticated browser bypass to make the demo appear live.
4. Keep enterprise hosting, new source adapters, private-system connectors, advanced models and write actions out of this MVP completion scope unless a real pilot requires them.

Explicitly out of scope for this completion pass: a custom web crawler/search engine, Neo4j migration, GNN/RL/forecasting additions, new customer-system integrations, or automatic evidence promotion.

## The first meaningful milestone

Given one question such as “China, Country B or hybrid for this category?” or “Which POs need follow-up today?”, the connector should be able to produce a source-backed, uncertainty-labelled, reproducible brief in under five minutes, without accessing a customer's internal database.
