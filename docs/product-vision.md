# Product vision: Operations Intelligence MCP

## The idea in one sentence

A private MCP connector that makes a generalist model reason like a supply chain analyst: it separates facts from hypotheses, consults public evidence, calculates costs and scenarios, explores the dependency network and ends with an explainable decision.

## The problem it solves

Claude and ChatGPT are good at writing and reasoning, but a normal conversation usually has four limitations:

1. it does not maintain a stable operations ontology;
2. it mixes facts, claims and estimates;
3. it does not always apply the right algorithm to the question;
4. it does not leave a reproducible trail of sources, assumptions and calculations.

The connector adds these capabilities without asking the customer to upload their ERP or build a data platform.

## The new element: the Decision Compiler

The differentiating piece should be a compiler for operational decisions. It receives a free-form question and turns it into a structured plan:

```text
Pregunta del usuario
  → intención operativa
  → entidades y relaciones
  → fuentes públicas relevantes
  → algoritmos aplicables
  → datos faltantes
  → escenarios y restricciones
  → resultado con evidencia y nivel de confianza
```

Example: “Is Country B better than China for this category?” is not answered with an opinion. It is broken down into:

- capacity and supplier comparison;
- route and landed cost;
- tariffs and preferential origin;
- concentration and alternatives;
- exposure to ports and routes;
- sensitivity to volume, lead time and exchange rate;
- evidence quality;
- provisional decision and kill criteria.

## Intelligence modules

### 1. Evidence layer

Every statement keeps `source_url`, `retrieved_at`, `source_type`, `evidence_text`, `confidence`, `valid_until` and `review_status`. A news story, a commercial website and an official data point never carry the same weight.

### 2. Operational graph

It represents suppliers, legal entities, facilities, capabilities, products, HS codes, ports, routes, countries, customers and risks. Edges also carry evidence and a date.

### 3. Decision kernels

- landed cost and total cost of ownership;
- HHI and single-source exposure;
- alternative paths and centrality;
- disruption propagation;
- volume, tariff, lead time and risk scenarios;
- mathematical optimization when there are constraints;
- forecasting or GNNs only when sufficient historical data exists.

### 4. Research planner

It selects which source and which method to use. It does not assume the LLM “knows” the data: it forces it to show what it has found, what is missing and what it has assumed.

### 5. Human decision brief

It returns a straightforward answer for an operations professional:

- what appears to be true;
- what is an estimate;
- what changes the decision;
- what needs to be verified;
- what action it would recommend testing;
- when to stop the analysis.

## Why it is a private tool

“Private” means controlled access, not necessarily private customer data. The first version can work with:

- public data;
- a scientific corpus and selected repositories;
- a proprietary ontology and rules;
- temporary context received in the conversation;
- results cached and versioned by the connector operator.

Access is restricted through OAuth/OIDC, an allowlist of users or groups, and scopes. The connector must not offer an anonymous research endpoint.

## What should not be promised

There should be no claim that the connector predicts the future, automatically verifies a supplier or replaces an audit. Its defensible promise is more specific:

> It reduces the time required for operational decisions based on public evidence and improves their quality, traceability and comparability.
