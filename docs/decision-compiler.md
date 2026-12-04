# Decision Compiler: evidence before answers

The compiler is a bounded, read-only decision assistant. It does not turn a vague mention of “Country B” into proof that a supplier, tariff or cost is valid. It first identifies the operational intent, checks exact public entity IDs supplied in `context.entity_keys`, reports missing business inputs, and separates graph-approved evidence from new source records that have not been reviewed.

## Current behavior

1. An internal PO, stock or 3PL question does not automatically trigger GLEIF, trade or port research. The appropriate workspace tools handle authorized operational rows.
2. A public sourcing or trade question gets source-specific proposals. For example, a supplier name can produce a bounded GLEIF legal-entity lookup; a Comtrade category lookup needs an explicit country code, period and 2/4/6-digit HS code. The compiler does not use all-commodity `TOTAL` as a category substitute.
3. `context.entity_keys` uses exact public graph identifiers such as `lei:...`. Topical words and nearest-neighbor similarity do not count toward verified evidence coverage.
4. `source_coverage` distinguishes `reviewed_fresh`, `partially_reviewed`, `reviewed_stale`, `newer_candidate_awaiting_review`, `reviewed_identity_unresolved`, `reviewed_estimate_only`, `unreviewed_only`, `missing` and `adapter_unavailable`. Each planned source has an `evidence_role`: `required` or `supporting`. A missing required source blocks the conclusion even if a supporting source is fresh; an unavailable supporting source remains visible as a non-blocking gap. For a source with known exact-ID schema, `reviewed_fresh` requires a usable record for **every applicable entity** in the question. A GLEIF record for one of two LEIs produces `partially_reviewed`, with the missing LEI identified in both the gap and the next operational action. Comtrade observations are not required to cover Eurostat observation IDs. `reviewed_source_coverage` is the fraction of **all planned sources** meeting this condition, not a confidence score or proof that the reported attributes answer the question. Required business inputs, identity warnings, pending newer records, estimate-only rows and unresolved current conflicts keep the brief at `needs_evidence`.
5. A requested live public lookup is limited to three named adapters. The result is capped at 20 records and 128 KiB in the compiler output; source HTTP responses are capped at 4 MiB. It stays transient and is shown as an unreviewed signal, not a verified fact. The separate research pipeline stores a snapshot and stages candidates, and a reviewer must explicitly promote them.
6. After promotion, narrow source-defined graph links can connect a GLEIF legal entity to the ISO-2 country in its *legal address*, or a Comtrade observation to its reporter/partner M49 area code. Every link keeps its supporting evidence and snapshot. `get_public_entity_relations` reads one-hop links for exact IDs; the compiler marks them fresh or stale. A legal-address link does **not** prove a factory, operating presence, supplier qualification or regulatory compliance. Comtrade area codes do **not** identify a supplier.
7. Review flags preserve source caveats. A GLEIF name search that returns a different legal name is flagged as a non-exact match; no name-based identity merge occurs and the brief asks for LEI confirmation. A Comtrade row marked `isReported=false` or with estimated quantity/weight is conservatively placed in the `estimates` section of a Decision Brief, with the original flags retained. This classifies the **whole row** conservatively; it does not assert that every numeric field is individually estimated. `isAggregate=true` is disclosed separately and never interpreted as supplier-level evidence.
8. Promoted snapshots from the same exact entity and source remain in the audit trail. An older, timestamped version is labelled `historical_version` and appears as a weak signal rather than a current fact. Equal or unknown timestamps are not silently treated as supersession. For current `reviewed_record` claims, reconciliation compares overlapping attributes; two records supplying different, non-overlapping attributes are complementary, while conflicting values for the same attribute are listed precisely. An unresolved conflict moves the Decision Brief to `needs_evidence` and the involved claims out of `facts`. This is a conservative comparison rule, not automatic truth adjudication or entity resolution.

The `required`/`supporting` roles are deterministic MVP defaults, not a claim that the named registry or trade dataset is universally applicable. A specialist must revise the plan when the source is irrelevant (for example, a private supplier with no SEC filing); the current compiler does not yet provide a reviewed, per-question role override. `evidence_coverage=1.0` means all planned sources have fresh reviewed records, **not** that they agree, cover the necessary fields, or justify a `Go` decision.

The regression harness includes three isolated, synthetic public-evidence cases in `eval/public_evidence_cases.json`: incomplete coverage for two supplier LEIs, full identity coverage that still needs human review, and a current contradiction that must block the brief. The evaluator creates a temporary graph for each case and performs no public API calls. Passing these cases is a software regression signal, not operational validation.

The question below performs **no network request**:

```json
{"question":"Which purchase orders need follow-up today?"}
```

A public query needs both `evidence.stage` permission and an explicit caller assertion that the parameters may be sent to the named public API:

```json
{
  "question":"Find an alternative supplier",
  "context":{"supplier_name":"Public Example Ltd","public_query_consent":true},
  "auto_public_research":true
}
```

`public_query_consent` is a flag supplied by the caller, **not cryptographic proof of human approval**. The user must verify that the supplier name and any other exported parameters are public and approved for external queries. The server restricts network access by scope and fixed adapters; MCP annotations are hints to clients, not access controls. This pilot must not be used to transmit confidential supplier, price or customer data to those public APIs.

The direct `public_source_query` tool also requires `evidence.stage`; a user with only `evidence.read` and `scenario.run` cannot invoke it or force the compiler to make a public query.

Claude Web Search is provided by Claude, not by this MCP. Claude's search results are not passed into an MCP connector automatically. When useful, Claude must explicitly call `research_and_stage_public_evidence` with `source_id="claude_web_search"`, the query, a public-only confirmation, each cited URL/title/publisher/excerpt and one or more claims with supporting quotes. The MCP performs **zero network fetches** on this path. It stores the client-submitted citation/excerpt and SHA-256 snapshot in the local SQLite evidence database, classifies each candidate as `weak_signal`, and requires review before graph promotion. The server does not assert that the page was fetched, that the excerpt is complete, or that the source supports the extracted claim.

## Research basis and honest limits

This design takes inspiration from [Microsoft GraphRAG's local-versus-global retrieval distinction](https://github.com/microsoft/graphrag/blob/main/docs/query/overview.md), [SURE-RAG's sufficiency/conflict-aware selective answering](https://arxiv.org/abs/2605.03534), and the efficiency motivation in [Adaptive Retrieval Without Self-Knowledge](https://arxiv.org/abs/2501.12835). These are **methodological references**, not libraries or trained models claimed as integrated here. The present implementation is deterministic exact-ID retrieval, freshness rules, a local SQLite graph, bounded official-source adapters, client-supplied citation capture and human review. It has not been benchmarked against those research systems.

The narrow relation types follow [GLEIF's published legal-address country definition](https://www.gleif.org/lei-data/access-and-use-lei-data/gleif-data-dictionary/2025-11-18_gleif-data-dictionary_v1.2_final.pdf) and [UN Comtrade's reporter/partner code definitions](https://github.com/uncomtrade/comtradeapicall). Source-linked edges are consistent with the provenance discipline in [W3C PROV-O](https://www.w3.org/TR/prov-o/), though this local SQLite graph is not a complete PROV-O implementation.

[GLEIF describes its name search as including fuzzy matching](https://www.gleif.org/en/lei-data/gleif-api); [UN Comtrade documents quantity and weight estimation](https://uncomtrade.org/docs/quantity-and-weight-data-in-un-comtrade/). A live adapter smoke test on 2026-09-23 confirmed the current response shapes, but it is not a production data-quality benchmark. Pre-existing promoted records are not silently relinked; only newly staged and reviewed candidates receive these typed edges and review flags.

Next: entity resolution for aliases, source-specific schema and licensing checks, a durable bounded job queue, human conflict adjudication with resolution records, and 30–50 operations-specialist-reviewed benchmark cases. Do not infer that the graph has learned from private customer files; it contains only manually promoted public evidence.
# Refresh and pending-review caveat

Source snapshot recency is not the same as reviewed entity coverage. A refreshed official record is first staged; it does not overwrite the graph. When a staged record is newer than a previously promoted exact-entity record from the same source, the compiler reports `newer_candidate_awaiting_review`, exposes only candidate metadata in `pending_public_updates`, and returns `Needs Evidence` for the affected source until a human review is recorded. An unchanged record after its configured freshness window also needs a new review to renew graph coverage. The prior snapshot and decision history remain available for audit.
