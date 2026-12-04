# Research and roadmap

See [state-of-the-art-2026.md](state-of-the-art-2026.md) for the updated review of papers, repositories, the limits of autonomous agents, and the rationale for this order of maturity.

## What the research says

The literature does not point to a single magic algorithm. The most useful lines for a first tool are:

| Line | What it contributes | When to use it |
|---|---|---|
| Knowledge graph + text extraction | Links companies, products, countries, capabilities, certificates, routes and sources | From the first pilot |
| Entity resolution | Avoids treating names, addresses and subsidiaries that belong to the same entity as distinct companies | Before calculating concentration or alternatives |
| Graph analytics | Detects bridge suppliers, single points of failure and propagation paths | With little data and high explainability |
| Link prediction / GNN | Suggests unobserved relationships between companies or products | When there are labels and human validation |
| Forecasting | Projects demand, transit, lead time or delay | When consistent historical series exist |
| Optimization | Compares allocations, batches, routes and constraints | When costs and constraints are defined |
| Causal/Bayesian models | Separates correlated signals from plausibly causal factors | When there are interventions and sufficient history |

The academic evidence closest to this design includes work on extracting multi-tier networks from public sources, resilience graphs, hidden link discovery and learning production functions. The practical conclusion is important: AI can expand visibility, but value emerges when prediction is combined with operations knowledge and human review.

## Data sources that can be versioned

| Data | Initial source | Operational use | Risk |
|---|---|---|---|
| Legal identity and corporate relationships | GLEIF | Resolve supplier and parent company names | Uneven coverage across countries |
| Bilateral trade by HS code | UN Comtrade / WITS / WTO | Market, product dependency, plausible routes | HS is not equivalent to a BOM or a confirmed supplier |
| Detailed European trade | Eurostat Comext | Validate flows with an EU destination/origin | Statistical dimensions and revisions |
| Maritime connectivity and ports | UNCTAD | Compare the resilience of routes and alternatives | Not an individual rate or ETA |
| Corporate filings | SEC EDGAR and equivalents | Extract claims about concentration, suppliers and risks | Only covers issuers subject to registration |
| Infrastructure and location | OpenStreetMap/Overpass | Distances, ports, factories and geocoding | Licensing, quality and freshness |
| News/regulation | Official sources and permitted pages | Detect events and changes | Bias, duplicates and prompt injection |

The design rule is “API or permitted access first”. Each data point must retain its URL, retrieval date, publication date, evidence snippet, source type, confidence and validity period. A public API should not be mistaken for permission to redistribute any content.

## Recommended models by maturity

### Defensible MVP

- deterministic normalization + human review for entities;
- evidence and contradiction rules;
- dependency graphs and centrality measures;
- landed cost calculation with ranges;
- shock scenarios and linear optimization/constraint programming;
- simple statistical forecasting only where history exists.

### Second stage

- hybrid text + graph retrieval;
- event classification with small models;
- link prediction to prioritize which relationship to verify;
- Bayesian models for explicit risk and uncertainty.

### Advanced stage

- temporal GNNs or hypergraphs;
- calibrated digital twin simulation;
- robust or stochastic optimization;
- causal learning from interventions.

I would not start with reinforcement learning or with a GNN: they create an appearance of sophistication before the necessary ground truth, costs and labels are in place.

## How to quantify value

Measure a pilot against a prior baseline, not against a demo:

- hours from the request to a comparable shortlist;
- percentage of critical fields backed by evidence;
- percentage of quotes that are normalized and comparable;
- difference between estimated landed cost and actual cost;
- realized savings versus theoretical savings;
- single-supplier exposure and concentration HHI;
- OTIF, defects, expedites and stockouts;
- time from an alert to a documented decision;
- percentage of answers with a source and date;
- alert false positives and false negatives.

The minimum ROI can be expressed as:

`ROI = (coste evitable + horas ahorradas × coste horario + ahorro de compra realizado - coste de la herramienta) / coste de la herramienta`

The figure is only communicated as a result after the pilot. Prior targets must be called validation objectives, not achieved benefits.

## Pilot design for an Operations Specialist

Choose a single product family and work with 20–50 suppliers or candidates. Create three comparable scenarios: China, Country B and hybrid. The specialist defines:

1. which fields make a quote comparable;
2. what evidence is sufficient to move from “signal” to “pending validation”;
3. which operational constraints a recommendation must not break;
4. which alternative they must be able to present to a client or to the CEO;
5. which outcome is considered a kill criterion.

The system returns a “decision pack” with calculations, assumptions, sources, uncertainties, alternatives and open questions. That output is the product; the AI model is a replaceable component.
