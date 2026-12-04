# Prompt for an independent product and state-of-the-art investigation

Copy the block below into a new conversation. Attach, at a minimum, the status snapshot, the README, the architecture, the roadmap, the state of the art, the security boundaries, and the operational workflow guides listed at the end.

---

## Reusable prompt

I want you to work as a product research team made up of: a senior supply chain/logistics Operations Specialist, an operations research specialist, an MCP/LLM architect, a person responsible for security and privacy, and a product evaluation expert. The intended recipient is neither a consultant nor an AI specialist: they are an operations professional who must be able to present and use the solution with sound practical judgment.

### Mission

Investigate how to turn **Operations Intelligence MCP** into a genuinely useful, safe, and measurable tool for Operations Specialists at companies that depend on supply chain, logistics, transport, distribution, or inventory. The product is used primarily from Claude through a private MCP connector. We want it to remove repetitive consolidation work, increase the quality and traceability of follow-up, and free up time for coordination and human decisions.

Do not look for “the most futuristic feature” or an endless list of ideas. Find a small set of improvements that solve real problems, can be tested in an MVP with no new budget, and fit within the existing repository and its boundaries. The improvement must offer more than an ordinary conversation, but must not promise results that have not yet been measured.

### Context and authority of internal sources

Read the attached files first. Use `docs/product-status-2026-09-23.md` as the priority operational snapshot for the status verified as of that date. Older documents describe design work or earlier points in time and may be out of date. If there are contradictions, list them and resolve them against the most recent code, tests, and health checks; do not combine statuses from different dates as if they were simultaneous.

Critical status you must keep in mind when reasoning:

- It is a private prototype, it is not connected to any company, and it has not been tested with a real enterprise dataset.
- The core instance that was checked is live and responds to signed MCP requests; it has not been verified that the current Claude conversation can see all the owner-role tools.
- In the production instance examined, the public graph has no approved nodes or relationships; there are pending candidates. Do not describe the product as an already populated “global brain”.
- The core runs on the owner’s computer behind Cloudflare Tunnel. It is not high-availability corporate hosting.
- CSV/XLSX files on the remote channel are an ephemeral in-memory pilot transfer (up to 24 h; lost on restart), not persistent enterprise storage. There is no direct access to ERP/WMS/TMS and no writing to them.
- Private data does not feed the public graph. Citations that Claude finds with its own Web Search must be passed in explicitly; the MCP does not automatically see the search, does not crawl arbitrary URLs, and requires human review before promoting evidence.
- Current evaluations are mainly synthetic and do not constitute an operations-reviewed benchmark. There is no demonstrated ROI.
- There is an offline dashboard with synthetic data, but no connected web dashboard. The static landing page is informational and is not the operational product.
- QA/GDP decisions, batch release, product safety, and regulatory decisions are outside the system.
- The priority is to keep the first MVP free of new costs. Justify any proposed service, license, paid plan, or infrastructure; do not assume there is a budget.

### Research work

#### 1. Audit of the current solution

Build a compact map of capabilities that are **implemented, synthetically tested, remotely tested, only documented, pending, and unavailable**. Check the README and docs against code/tests when these are attached. Identify duplicated functions, inconsistencies, MCP tools that are hard to discover, steps that require too many calls, and failures that would prevent a specialist from completing the task in one conversation.

Do not make claims of absence or exhaustiveness if the necessary files are not attached. In that case, list which code, logs, or tests are missing in order to verify it.

#### 2. Current state of the art

Carry out in-depth web research, with an explicit cutoff date (use the actual date of the conversation, and do not present later knowledge as having been available on September 23, 2026). Look for primary sources on:

- LLM assistants and tool-calling agents in supply chain; reliability in multi-tool sequences, progressive selection/discovery, and execution errors;
- control tower, order management, PO follow-up, inventory, shortage/stockout, transport, customs, 3PL, sourcing, and multi-tier visibility;
- operations research, robust/stochastic optimization, simulation, and inventory policies;
- forecasting and decision/service-oriented evaluation, not just accuracy metrics;
- knowledge graphs, temporal provenance, entity resolution, GraphRAG, hybrid search, and source verification;
- public data capture and dataset regulations/licenses where they affect the product;
- MCP/OAuth security, per-tool permissions, human approval, prompt injection in files, and sensitive data;
- human factors and design of decision systems that keep the operations person in command.

Prioritize peer-reviewed articles, proceedings, and official documentation. Clearly separate peer-reviewed papers, preprints, benchmarks, technical blogs, and opinion. For each finding, state the question, data/method, experiment size/context where known, results reported by the authors, limitations, and what can and cannot be inferred for this product. Do not directly transfer metrics from papers into expected savings or accuracy for the MCP.

#### 3. GitHub repository review

Find relevant repositories by category, not by popularity alone: MCP/SDK, planning and optimization, forecasting/inventory, process mining, sourcing/logistics, graphs/evidence, evaluation, and security. Inspect the repository’s primary source: license, latest activity and releases, compatibility, dependencies, architecture, tests, issue status, and operating costs. Check the current license in the repository; do not infer permission for commercial use from the fact that it is public.

Deliver a shortlist of no more than 8–12 repositories with: which specific part you would reuse or take as a pattern, what you would not copy, fit with the current Python/FastMCP/SQLite/Cloudflare stack, effort/risk, license, and URL. Do not recommend incorporating an entire project if adopting a pattern or algorithm is enough. Do not download or execute untrusted code.

#### 4. Differential value versus alternatives

Honestly compare the prototype with four alternatives: a conversation with an LLM without MCP; spreadsheets/manual process; ERP/BI/TMS/WMS; and existing control tower/decision intelligence suites or vertical agents. Use examples of real products only where there are verifiable sources. Distinguish between:

- capability that an alternative already solves;
- friction that remains unsolved for an Operations Specialist;
- what the MCP interface plus the repo’s tools specifically add;
- what would be a defensible product advantage and what would be an easily copied feature.

Do not write “nobody else has this”, “unique in the market”, or any leadership claim without direct evidence. If global novelty cannot be verified, describe it as a positioning hypothesis and explain how to verify it.

#### 5. Find concrete, quantifiable opportunities

Start from an Operations Specialist’s actual day: preparing daily follow-up, reconciling data, handling late POs, stockout risk, shipments, customs, 3PL, Incoterms/cost, forecast discrepancies, data quality, preparing escalations, and reporting. Include logistics from different sectors; use pharma as a case with strict guardrails, not as the only market.

Propose no more than five opportunities and score them on:

- frequency and cost of the repetitive work;
- criticality and ease of measuring an outcome;
- minimum data required and whether it can be tested with synthetic/public data;
- fit with conversation and MCP tools, not only with a dashboard;
- zero or demonstrably free total cost for the first pilot;
- effort and integration with the current repo;
- confidence in the evidence and risk of false recommendations;
- dependency on corporate permissions/data;
- real differentiation versus a normal prompt and versus tools on the market.

For each idea, define persona/task, input, transformation, visible result, human decision, exact metric with formula/unit/baseline, risk, kill criteria, and a reproducible synthetic demo. Separate leading metrics (preparation time, coverage, data error) from lagging outcomes (service, cost, delays). Do not call an unvalidated estimate a “saving”.

#### 6. Design an architecture that fits this MCP

Propose how to make use in Claude more agile and more valuable without trying to recreate Claude’s own capabilities or compete with its Web Search. Evaluate:

- a few task-oriented tools and good output contracts;
- a possible composite tool such as `compile_daily_operations_brief` versus many tool calls;
- flow selection, data quality prechecks, and explicit resolution of gaps;
- a `DecisionBrief` with evidence, denominators, assumptions, source rows, suggested owner, next question, stop conditions, and a `Go / No-Go / Needs Evidence` status where appropriate;
- progressive tool discovery, taxonomy, and OAuth permissions/scopes;
- use of Claude’s own Web Search and explicit capture of citations, without faking search from the MCP;
- session/tenant isolation, ephemeral files, retention/deletion, and separation of public evidence;
- security against prompt injection, tampered files, SSRF, mapping errors, and unverified citations;
- the local Claude Code option versus remote Claude web;
- whether Neo4j/Postgres/queues/models are really needed now versus SQLite and deterministic processes.

For any proposed architecture, include the data that would flow, who can see it, storage/retention, permissions, fallback, and estimated cost. Explain the cost of not making the migration. Prefer reversible, inexpensive, small-scope changes; do not add tools, conversation memory, or a customer database by default.

#### 7. Turn the research into the next product slice

Select **no more than the next three improvements** and prioritize a single one for the next milestone. For that first improvement, deliver an implementation-ready spec sheet:

- operational problem and user;
- evidence justifying its prioritization;
- baseline state of the repo and files/layers it would probably touch;
- MCP contract/inputs/outputs and scopes;
- exact transformation/calculation, assumptions, and abstention;
- how to preserve lineage and produce a clear brief;
- unit test, contract test, evaluation case, security test, and synthetic demo;
- quantitative acceptance criteria;
- kill criteria and rollback decision;
- shadow pilot plan with an Operations Specialist;
- estimated cost and maintenance.

If you cannot verify a repository file, do not invent a function name or claim that it needs editing: request or list exactly what needs to be inspected.

### Rules of rigor

1. Distinguish between **observed fact, vendor claim, paper result, inference, estimate, hypothesis, and recommendation**.
2. Browse the web. Cite in the text and link primary sources next to each current claim. Include publication date/version and access date where relevant.
3. For papers, link the DOI/publisher/proceedings and the preprint if they are separate sources. For GitHub, link the exact files/releases/license, not just the home page.
4. Do not invent benchmarks, costs, ROI, novelties, repo features, Claude availability, or regulatory validity.
5. Do not recommend autonomy to purchase, change stock, approve suppliers, change routes, or close quality events.
6. If a search does not find sufficient evidence, write “not verified”; do not fill the gap with plausibility.
7. When you finish, audit your own conclusions: which findings would change the recommendation and which kill criteria would lead to discarding the idea.

### Delivery format

Deliver in Spanish and in this order:

1. One-page executive verdict: which problem is worth solving first and why.
2. Repo status table: done/implemented, partial, synthetic, untested, future.
3. State of the art with papers/benchmarks and limitations.
4. Table of verified GitHub repos.
5. Comparison of alternatives without absolute claims.
6. Matrix of up to five opportunities and the prioritized top three.
7. Specification of the first implementable slice and evaluation cases.
8. Metrics and shadow pilot design, with formulas and kill criteria.
9. Risks/open decisions.
10. Source register with direct links and verification status.

Do not write code or modify the repo during the research phase. First present evidence, a decision, and an implementation spec sheet for approval; implementation will take place in a separate development conversation.

### Context files to attach

Attach, at a minimum:

- `docs/product-status-2026-09-23.md` — priority current snapshot.
- `README.md`, `docs/product-vision.md`, `docs/production-architecture.md`.
- `docs/decision-compiler.md`, `docs/what-is-missing.md`, `docs/research-and-roadmap.md`.
- `docs/state-of-the-art-2026.md` — prior material that must be verified again, not assumed to be current.
- `docs/security-review-2026-09-23.md`, `docs/connector-security.md`, `docs/claude-connection.md`, `docs/private-upload.md`, `docs/claude-web-search-capture.md`.
- `docs/daily-operations-brief.md`, `docs/shipment-exception-triage.md`, `docs/demand-plan-diagnostics.md`.
- If the platform allows attaching code: `src/operations_brain/mcp_server.py`, `src/operations_brain/operations_kernels.py`, `src/operations_brain/daily_brief.py`, `src/operations_brain/shipment_triage.py`, `src/operations_brain/workbench.py`, the relevant contracts/evidence-store, and the corresponding tests/evals.
- `site/index.html` only to understand the public positioning; it is not the MCP interface.

If there are too many documents to attach, start with the snapshot, README, `docs/state-of-the-art-2026.md`, architecture, security, daily brief, shipment triage, and forecast diagnostics. Explicitly state which material you did not receive.

---
