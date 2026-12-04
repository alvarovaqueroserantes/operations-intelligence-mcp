# Shipment tracking: dates, customs and quality without inventing an ETA

`run_workspace_operational_flow` with `flow="shipment_exceptions"` turns a private shipment sheet into a daily queue. An Operations Specialist can identify which follow-up requires a call, which data point needs checking and which cases must go through QA. The system **does not predict arrivals**, change orders or release product.

## Minimum data and usage

| Canonical column | What it means |
|---|---|
| `shipment_id` | Shipment identifier; there must be a single current row per ID. |
| `shipment_status` | Declared status: in transit, delivered, cancelled, etc. An unknown status is flagged as a gap. |
| `promised_delivery_date` | Committed date; it is not a physical ETA. |
| `reported_eta_date` | ETA reported by the carrier, if any; it is not a prediction made by the product. |
| `last_event_date`, `last_event_name`, `last_event_location` | Last recorded milestone and its provenance. |
| `customs_status` | Reported hold or other customs situation. |
| `temperature_controlled`, `temperature_alert` | Need for temperature control and declared alert. A delivery without evidence of thermal condition remains visible. |
| `shipment_value`, `currency` | Amount used to quantify the **flagged** value, per currency; it does not equal expected loss. |

Column aliases in English and Spanish are accepted; the user confirms the mapping before relying on the result. The sheet can be imported from an authorized local folder in Claude Code or through the private CSV/XLSX upload of the remote pilot. A regular Claude attachment does **not** reach the MCP automatically.

Example request: “Using the shipment dataset I just imported, run `shipment_exceptions` for `as_of=2026-09-23`; if our pilot agreement requires a tracking update every two days, use `stale_after_days=2`. Tell me which ones I should check today and show me the source row”. Without a threshold provided by the user, the tool reports the age of the last milestone but does **not** by itself classify the tracking as stale. The threshold accepts 1 to 30 days and does not represent an approved contractual SLA.

## What it measures and what it does not

- It counts shipments with a past-due promised date and no recorded delivery, a reported ETA later than the commitment, customs holds, temperature alerts and, if a threshold is provided, stale tracking.
- It ranks `critical`, `high`, `medium` and `monitor`, with a suggested owner, follow-up action and reference to the row/sheet. Critical temperature alerts go to QA review; an unverified thermal condition remains in the queue even if the shipment appears as delivered.
- It sums the value of critical/high shipments **only within each currency** and without duplicating IDs. That total is administrative follow-up exposure, not probability of loss or lost revenue.
- It excludes repeated IDs and rows without an ID from active shipment totals; both remain as gaps. Invalid dates, unknown statuses, non-finite amounts and missing currencies are likewise not silently converted into figures.
- A sheet with gaps or an unconfirmed mapping produces `Needs Evidence`. A complete sheet allows a brief for human review, never an automatic `Go`.

Dates are interpreted as ISO calendar dates from the source; in an international operation, the time zone and daily cut-off must be confirmed before using sub-daily deadlines. The calculation has no knowledge of GPS, actual customs, sensor temperatures or physical receipt beyond the authorized data provided to it.

## Rationale and evolution

The design retains ID, time, milestone and location because [GS1 EPCIS 2.0](https://ref.gs1.org/standards/epcis/2.0.0/) structures supply chain visibility around events and their context. **The current CSV import does not claim EPCIS conformance.** [OpenEPCIS Community Edition](https://github.com/openepcis/epcis-repository-ce) demonstrates a possible future infrastructure for JSON-LD events, but it requires a heavier stack and has not been incorporated into the pilot; its research edition has different licensing terms.

The [WHO, TRS 1025 Annex 7](https://www.who.int/publications/m/item/trs-1025-annex-7), documents risks in the storage, transport and distribution of medical products. For that reason, the brief **escalates** a temperature alert: it does not interpret an excursion or replace the quality decision.

A [2026 paper on delay prediction with uncertainty](https://arxiv.org/abs/2602.20271) studies a model built on millions of historical records. It is a research idea for a phase with data and validation by route/carrier; it does **not** demonstrate that this pilot can predict an ETA. Before adding a model, it would require authorized historical data, a definition of actual arrival, temporal train/test separation, calibration and comparison against the current deterministic queue.

## How the candidate can explain it

“With a shipment list I can prepare the day's follow-up: see past-due committed dates, reported ETAs that no longer fit, holds and temperature cases, with the row that justifies each call. I also single out the value of goods that require attention, without calling it a loss or using it to make QA's decision. If the data is not sufficient, the brief tells me exactly what I need to confirm”.
