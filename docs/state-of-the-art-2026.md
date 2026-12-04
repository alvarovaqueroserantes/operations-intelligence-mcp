# State of the Art 2026: Evidence-Based Operational Intelligence

**Research cutoff: 22 September 2026.** This document separates scientific results, usable software, and product design decisions. A preprint or a repository is not treated as proof of effectiveness in any specific company.

## Executive conclusion

The opportunity is not to build yet another chat that “knows about logistics”. It is to build a layer that turns an operational question into a verifiable case file:

`question → evidence gaps → permitted sources → evidence candidates → review → versioned graph → reproducible calculation → human decision`

The most recent literature supports using graphs and LLM-assisted extraction to discover relationships and improve visibility. At the same time, the 2026 work on autonomous agents shows that attractive average performance can hide variability and error amplification between echelons. The product should therefore use the LLM to **plan, retrieve, explain, and draft**, but leave numbers, constraints, and operational actions to deterministic cores and human gates.

## Relevant scientific evidence

### Inventory update as of 23 September 2026

The next implemented capability is a **descriptive empirical scenario**, not a reproduction of these papers or a validated prediction. [Agarwal (2019)](https://arxiv.org/abs/1901.00090) uses demand and lead-time resampling within a simulation-optimization framework; it inspires preserving the observed variability instead of assuming a single lead time. [Amiri, Sinclair and Udenio (August 2026 revision)](https://arxiv.org/abs/2602.05799) study non-stationary demand, lost sales, and lead times, and serve as a reminder that history may cease to represent the future. [Wang et al. (June 2026)](https://arxiv.org/abs/2606.04900) show why measuring forecast accuracy alone is not equivalent to improving inventory decisions. These are preprints or research works: they do not demonstrate the effectiveness of this MVP in a company.

The `assess_stockout_exposure` kernel gives equal weight to each observed lead time and, within each lead time, to each contiguous demand window of that duration. It presents the weighted historical proportion with a shortfall and the stock that covers a target proportion of those scenarios. It requires human review; it does not equate the share of scenarios with a calibrated future probability, does not assume that overlapping windows are independent, and does not ignore missing data. A later phase must measure the improvement over the fixed-lead-time rule through temporal backtesting with real stockout, inventory, expiry, and service costs.

### Forecast diagnostics as of 23 September 2026

[Hyndman and Athanasopoulos, *Forecasting: Principles and Practice*, §5.8](https://otexts.com/fpp3/accuracy.html) distinguish genuine out-of-sample forecast errors from training residuals, and warn that percentage errors fail when actual values are zero. The recent preprint by [Chin, Cheng and Gunawan (2026)](https://arxiv.org/abs/2609.13840) compares 38 methods on intermittent demand and observes that ranking methods by point error does not guarantee the same ranking by order service. Its figures are results on its own datasets, **not** an estimate of the MCP's performance or a universal rule for customers. [StatsForecast](https://github.com/Nixtla/statsforecast) and [HierarchicalForecast](https://github.com/Nixtla/hierarchicalforecast) provide baselines, temporal validation, and reconciliation for a later phase, but are not integrated into the pilot.

For this reason, `demand_plan_diagnostics` starts from a history of forecasts declared as frozen **before** the period, rejects non-comparable rows, and shows WAPE, signed bias, denominators, and zero demand without calling WAPE a “service level”. Nor does it estimate lost sales if the observed field is sales or shipments. The calculation is reproducible and private; only a subsequent evaluation with real data, service, and costs would make it possible to quantify economic value.

| Work | What it establishes | Product decision | Maturity |
|---|---|---|---|
| [AlMahri, Xu and Brintrup (2024)](https://arxiv.org/abs/2408.07705), *Enhancing Supply Chain Visibility with Knowledge Graphs and Large Language Models* | Extracts entities and relationships from public sources to build a KG without direct data exchange between partners; the case study focuses on batteries/EVs. | Justifies the public graph and extraction as generators of **candidates**, not as automatic truths. | Applied research; does not replace supplier validation. |
| [Liu et al. (2023)](https://arxiv.org/abs/2305.08506), *A Knowledge Graph Perspective on Supply Chain Resilience* | Connects sources, reaches tier 3 in its scenario, and uses completion/centrality to identify critical entities. | Maintain paths, concentration, and evidence coverage before introducing complex models. | Research; the real graph will remain incomplete. |
| [Chang et al. (AAAI 2025)](https://arxiv.org/abs/2407.18772), *Learning production functions for supply chains with graph neural networks* | Uses a temporal GNN and inventory to infer production functions and predict transactions; evaluated on real data and SupplySim. | GNNs only once labeled history and an in-house evaluation are available. Not a component of the first pilot. | Advanced; requires data and governance. |
| [Simchi-Levi et al. (2025)](https://arxiv.org/abs/2507.21502), *Large Language Models for Supply Chain Decisions* | Proposes LLMs as an interface to explain results, run what-ifs, and modify decision tools. | The LLM should be an interface and copilot for models, not their replacement. | Design direction / forthcoming chapter. |
| [Yoshizato et al. (AAMAS 2026)](https://arxiv.org/abs/2602.05524), *AI Agent Systems for Supply Chains* | In inventory scenarios, structured prompts and experience memory help; more “reasoning” does not always improve results and can increase the bullwhip effect. | Version rules, retrieve approved precedents, and measure stability, rather than assuming a larger model is better. | Experimental research; constrained environment. |
| [Long et al. (2026)](https://arxiv.org/abs/2605.17036), *Reliability and Effectiveness of Autonomous AI Agents in Supply Chain Management* | Studies agents in the Beer Game; highlights the “agent bullwhip”, tail risk, and the need for guardrails/data sharing. | Prohibit automatic purchases, stock changes, messages to suppliers, and quality releases. Add limits, validation, and traceability. | Preprint; strong evidence for caution, not a license for autonomy. |
| [Jannelli et al.](https://arxiv.org/abs/2411.10184), *Agentic LLMs in the Supply Chain* | Explores coordination and consensus between agents for inventory. The version consulted is presented as a preprint. | Use multi-agent setups only for structured scenario debate, never to execute business actions. | Exploratory. |
| [Edge et al. (2024)](https://arxiv.org/abs/2404.16130), *From Local to Global: GraphRAG* | Shows that graph structure can improve global synthesis of a corpus. | Useful for explaining a large case file of sources; it does not by itself turn references into reliable data. | General method, not specific to supply chain. |

## What can and cannot be claimed

**Can be claimed:** a graph with provenance makes it easier to relate entities, sources, observations, and routes; optimization models and cost calculations can be reproducible; an LLM can reduce time spent on navigation, translation, and explanation.

**Cannot yet be claimed:** that a relationship extracted from a website proves a commercial relationship; that a simulation forecasts a disruption; that a link suggested by a GNN is a supplier; that an agent can run inventory without controls; or that a scenario saving will be a realized saving.

## Repositories and building blocks worth selective reuse

| Resource | Real value | How to use it | Limit / decision |
|---|---|---|---|
| [Model Context Protocol Python SDK](https://github.com/modelcontextprotocol/python-sdk) | MCP transport and typed tools for the existing Python core. | Keep Streamable HTTP and stdio. | The SDK does not solve identity, authorization, or the data model. |
| [Cloudflare Workers OAuth Provider](https://github.com/cloudflare/workers-oauth-provider) | Implements OAuth 2.1 for HTTP APIs and remote MCP; publishes protected resource discovery. | Use as the remote OAuth front end when the endpoint is exposed to ChatGPT/Claude.ai. | Requires identity, group, and consent design, plus security testing. |
| [Klaviyo Graphiti](https://github.com/klaviyo/graphiti_mcp) | Temporal, incremental graph with MCP, hybrid search, and maintenance. | Reference for the temporal/episodic pattern for a second generation. | Do not integrate customer conversations by default; the product starts from public evidence. |
| [Microsoft GraphRAG](https://github.com/microsoft/graphrag) and [Neo4j GraphRAG](https://github.com/neo4j/neo4j-graphrag-python) | Community/graph-based retrieval over large corpora. | Evaluate only for the evidence pack of approved sources. | Indexing does not demonstrate factuality and can be resource-intensive. |
| [Google OR-Tools](https://github.com/google/or-tools) | Optimization of assignment, network, batches, and constraints. | Next quantitative model after scenarios: supplier/route/volume under explicit constraints. | Needs real costs, constraints, and criteria defined by operations. |
| [NetworkX](https://github.com/networkx/networkx) | Paths, centrality, communities, and explainable graph analysis. | Extend the current BFS with centrality, cut sets, and exposure. | A partial graph biases conclusions; always show coverage. |
| [StatsForecast](https://github.com/Nixtla/statsforecast) | Fast, reproducible statistical forecasting. | Demand/lead-time pilot only with clean series and a baseline. | Do not start with forecasting if history is sparse or the process has changed. |
| [DoWhy](https://github.com/py-why/dowhy) | Framework for causal hypotheses and analysis. | Use later to evaluate changes of supplier, 3PL, or policy. | Requires causal design and comparable interventions, not just correlations. |
| [Supply Chains / SupplySim](https://github.com/snap-stanford/supply-chains) | Code/simulator associated with the supply chain GNN work. | Synthetic test bench for experimenting without customer data. | Does not replace validation in a real chain. |
| [Databricks + Neo4j Supply Chain](https://github.com/neo4j-partners/databricks-neo4j-supply-chain) | Example of an assembled graph, PO aging, stock, impact, and GDS. | Reference for tool/UX organization for an enterprise phase. | Its architecture presupposes internal data; it is not the initial design. |

Third-party repositories may inspire the architecture, but should not be added as production dependencies without a review of license, maintenance, threats, code quality, and source terms.

## Recommended architecture as of September 2026

```text
ChatGPT / Claude / Codex / Claude Code
                │ MCP (tools pequeños, tipados)
                ▼
      Gateway OAuth 2.1 + scopes + rate limits
                │
                ▼
       Decision Compiler / policy router
       ├── cálculo determinista y optimización
       ├── investigación en fuentes allowlisted
       ├── evidencia candidata y reconciliación
       └── brief legible para operaciones
                │
        ┌───────┴────────┐
        ▼                ▼
Global public graph   Contexto efímero de sesión
fuentes/versiones     escenarios aportados por usuario
```

Critical rule: **context provided by a person is processed in order to answer, but does not feed the global graph by default.** The only write in the MVP is public, traced, and reviewed evidence.

## Research pattern implemented by the MVP

1. The model identifies the gap, but does not browse to an arbitrary URL.
2. It selects a source included in a catalog and passes bounded parameters.
3. The adapter validates host, query shape, timeout, limit, and rate limit.
4. The full result is stored as structured public evidence and the system creates compact candidates.
5. A person reviews the candidate with URL, date, source type, and explanation.
6. Only then is it promoted to the graph with an explicit review/versioning step.
7. Subsequent answers can find the fact and link it to its evidence.

This does allow the graph to improve with each iteration, but without “self-training” the product on noise, malicious instructions, or conversational assumptions.

## Feature priority: what to build first

### Now: defensible for an Operations Specialist

- versioned public evidence and entity search;
- landed cost, sensitivity, and scenario comparability;
- inventory policy, ABC-XYZ, PO exception queue, and 3PL scorecard;
- incident playbooks with a human owner;
- graph paths, coverage, and concentration;
- a decision brief that states **yes / no / not yet**, assumptions, kill criteria, and next step.

### Once there is a repeated pilot

- HS/Incoterms normalization with human validation;
- port/UNCTAD indicator connectors and table-based tariffs;
- improved entity resolution (aliases, addresses, LEI, subsidiary);
- OR-Tools optimization of allocation and dual sourcing;
- snapshots, freshness, and stale-evidence alerts;
- evaluation harness of 30–50 realistic questions and blind review by operations.

### Only after sufficient data and measurement

- demand, lead-time, and delay forecasting with backtesting;
- link prediction and GNNs to prioritize research;
- causality for policy / supplier / 3PL changes;
- calibrated digital twin;
- coordination agents with action limits and tail-risk evaluation.

## Metrics that would demonstrate real value

“Number of answers” will not be measured. The following will be measured before and after the pilot:

- minutes to an actionable shortlist or exception queue;
- evidence coverage of critical fields;
- percentage of scenarios with comparable Incoterm, currency, volume, and unit;
- deviation between scenario landed cost and realized cost;
- OTIF, fill rate, inventory accuracy, PO ageing, and incidents;
- number of decisions with source, date, hypothesis, and owner;
- false positives/negatives in prioritization;
- percentage of suggestions that an Operations Specialist accepts, corrects, or rejects;
- query cost, latency, and failed sources.

## Design outcome

The defensible innovation is not that the chat “thinks” more. It is that an operations professional has a system that:

- remembers only controlled public evidence;
- separates observation, claim, estimate, and hypothesis;
- searches when there is a gap and shows what it found;
- calculates in a verifiable way;
- learns through review/versioning, not through opaque accumulation;
- leaves the professional in charge of the decision and of the conversation with the business.

## Update verified on 23-09-2026: what changes in the next milestone

This review adds papers and primary code that do not justify turning the product into an autonomous agent, but do improve how it is measured and prioritized:

| New evidence | Relevant finding | Concrete consequence | Limit |
|---|---|---|---|
| [SupChain-Bench (Guan et al., ACL Findings 2026)](https://arxiv.org/abs/2602.07342), [code](https://github.com/Damon-GSY/SC-bench) | Evaluates knowledge and long tool sequences in orders/fulfillment/warehouse; documents reliability failures in current agents. | Extend the harness from planner intent to multi-stage flows with expected results and errors. | Its environment does not demonstrate the reliability of our MCP or of any specific business process. |
| [InventoryBench (Baek et al., 2026)](https://arxiv.org/abs/2602.12631), [code](https://github.com/TianyiPeng/InventoryBench) | In its benchmark, combining operations research, LLMs, and human review outperforms isolated methods in several inventory scenarios. | Evaluate the deterministic calculation, the explanation, and the Operations Specialist's review separately; compare against a baseline rule before adding forecasting. | Preprint and classroom human experiment; do not carry over its uplift as expected ROI for this product. |
| [Real-Time RAG for Supply Chain Vulnerabilities (Ponnock et al., 2025)](https://arxiv.org/abs/2509.10469) | In their experiments, improving retrieval and adapting search depth matters more than fine-tuning the generative model. | Prioritize freshness, coverage, snapshots, and a per-question search budget, stopping once evidence is sufficient. | A better retriever does not guarantee that a source is true or fit for decision-making. |
| [IBM CHUK MCP Solver](https://github.com/IBM/chuk-mcp-solver) | Open reference for a high-level API over OR-Tools for planning, assignment, and constraints. | Study its schema/validation when designing a dual-sourcing optimizer with operational constraints; do not integrate the whole server by default. | Its repository describes general capabilities, not a solution validated for our case. |
| [MCP Tool Annotations, protocol maintainers (2026)](https://blog.modelcontextprotocol.io/posts/2026-03-16-tool-annotations/) | Annotations are UX hints, not authorization or a guarantee against prompt injection. | Keep signed scopes, isolation, and human review in the core; require negative tests even if Claude shows an approval prompt. | Each client may apply these hints differently. |
| [Lee et al., *Hybrid Agentic AI Framework* (preprint, 11 Sep 2026)](https://arxiv.org/abs/2609.13561) | The authors report a coordinator with specialized modules and deterministic and exploratory flows; in their multi-echelon inventory environment they report 90% accuracy and roughly four times fewer input tokens than their single-agent baseline. | **Design inference:** keep a lightweight router, auditable kernels, and separate evaluation of routing, calculation, and evidence in the MCP. | The result belongs to their experimental environment, and is not an accuracy or savings figure for this product; no code from that work has been integrated. |
| [MCP roadmap, maintainers (22 Aug 2026)](https://blog.modelcontextprotocol.io/posts/mcp-roadmap/) | Warns that very large catalogs increase context cost and worsen tool selection; proposes progressive discovery. | Measure correct selection and cost per decision before adding tools; group functions by permissions/intent without weakening access controls. | This is protocol direction, not a capability already demonstrated in Claude with our server. |

**Resulting implementation priority:** (1) end-to-end evaluation of authorizations and operational flows; (2) incremental refresh of permitted public sources *only*, with staging and a budget; (3) bounded, isolated remote import after defining encryption/retention; (4) simple optimization with a baseline and sufficient data. Improvement should not be measured by the number of tools published, but by decisions that are correct, traceable, useful, and safe per euro and per minute.

An immediate application of this discipline is to check coverage **per entity and per source**. If two suppliers are being compared, verifying only the first one's LEI is not enough. The rule is implemented as a deterministic matrix of exact IDs and compatible sources; it does not use semantic similarity to invent an identity. This control does not come from the papers as an experimental result: it is our own safeguard, which must be evaluated with cases reviewed by Operations.
### Operational application: purchase orders versus stock coverage

The PO-to-stock cross-check by SKU is a proprietary, deterministic implementation, **not** an experimental result from InventoryBench. It uses the first promised date and historical average demand to identify a possible stockout *if no other receipt arrives earlier*. It does not predict ETAs, does not replace quality release, and does not add up units of different SKUs as if they were comparable. If the date has already passed, it does not retrospectively calculate a fictitious shortfall: it flags the order so that actual arrival can be confirmed. Each exception retains the rows from both datasets and a `Decision Brief` with gaps and human review.

To measure value in a pilot, compare against the manual process on the same cases: time to identify the ten priority POs; precision of the alerts as reviewed by Operations; significant exceptions missed; proportion of rows without a reliable SKU, date, or stock figure; percentage of `Needs Evidence` briefs; and zero cross-company reads. No improvement figure is assumed based on the papers: it will have to be measured with authorized data and real results.
