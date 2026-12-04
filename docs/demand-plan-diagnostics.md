# Demand-plan diagnostics: frozen forecast versus observed actual

This is a private, read-only workflow for an Operations Specialist. It accepts an authorized CSV/XLSX (local Claude Code folder or authenticated browser upload) or a small set of conversation-supplied rows, then returns a `DecisionBrief` with row lineage. It never reads an ERP directly, retrains on company data, writes purchase orders or promotes private rows to the public graph.

## Decision and measures

The question is: **where did a plan differ from the observed result, and what should a human investigate?** A single row must represent one SKU, site and completed target period, with a forecast frozen strictly before that period. The output does not call a forecast "good" or set an accuracy target without a company baseline.

| Measure | Exact definition | Limit |
|---|---|---|
| WAPE | `sum(abs(forecast_quantity - actual_quantity)) / sum(actual_quantity)` | Undefined if summed actual is zero. Not `1 - WAPE`, not a service-level percentage. High-volume items dominate a portfolio roll-up. |
| Signed bias | `sum(forecast_quantity - actual_quantity)` | Positive means over-forecasting; negative means under-forecasting. This is not evidence of excess stock or stockout. |
| Signed bias ratio | Signed bias / summed actual | Undefined if summed actual is zero. |
| MAE per pair | Sum of absolute errors / number of eligible item-period pairs | Only comparable when period length and unit are comparable. |
| Quality guardrails | Eligible pairs, exclusions by reason and source-row references | Invalid, duplicate, overlapping, unfinished or hindsight-dated rows never enter a KPI silently. |

One portfolio roll-up is produced only when all eligible rows share the same unit, actual-data basis, period length and forecast lead. Otherwise the tool shows separate SKU/site/scope summaries and `Needs Evidence` for the roll-up. A complete zero-actual portfolio keeps absolute error and bias in units, but withholds WAPE and percentage bias. Small sample sizes remain descriptive; they are not a validated forecast model.

`actual_basis` must be `demand`, `orders`, `sales` or `shipments`; the equivalent Spanish values `demanda`, `pedidos`, `ventas` and `envíos` are normalized. Sales/shipments can hide unmet demand, and even a row labelled demand is only a user-supplied assertion. No service level, order fill, expiry impact or savings are inferred. To connect this with inventory decisions later, obtain stock availability, backorders/lost sales, order-line fulfilment, shelf life and a frozen forecast history at the appropriate planning horizon.

## Required columns

Use a single table with these canonical columns (common English/Spanish aliases are detected). Confirm the proposed mapping before relying on the result. The row below is **synthetic**, not a company observation:

```text
item_id,site_id,unit_of_measure,actual_basis,period_start,period_end,forecast_as_of,forecast_quantity,actual_quantity
A,MAD,EA,demand,2026-09-01,2026-09-07,2026-08-31,12,10
```

Dates should be ISO `YYYY-MM-DD`. Midnight-valued Excel dates are accepted; intraday timestamps are not silently truncated. Quantities must be finite, non-negative, plain decimal numbers without thousands separators. One item/site/period must have exactly one selected frozen forecast. Duplicates and overlapping target periods are withheld instead of being summed or choosing a convenient version. A row may have more than one exclusion reason, so exclusion-reason counts can sum to more than the number of excluded rows. `as_of` sets the observation cutoff; later target periods are not yet eligible.

Usage through the existing connector:

1. Ingest or upload the file with schema hint `demand_plan` (or supply at most 500 flat rows for a conversation-only demonstration).
2. Inspect and confirm the proposed column mapping.
3. Call `run_workspace_operational_flow` with the returned `dataset_id`, `flow="demand_plan_diagnostics"`, and an ISO `as_of` date.
4. Review exclusions and source rows before discussing bias with planning, sales and operations. Treat conversation-supplied rows as unverified even after mapping confirmation.

## Research basis and what is *not* implemented

[Forecasting: Principles and Practice, §5.8](https://otexts.com/fpp3/accuracy.html) defines genuine out-of-sample errors and explains why percentage errors fail when actuals are zero. This motivates the frozen-before-period gate and withholding undefined ratios. The recent [Accuracy Is Not Service benchmark](https://arxiv.org/abs/2609.13840) reports that point-error ranking and order-service ranking can disagree in intermittent-demand logistics; its findings are **not** a validation of this product or of a client's data. [StatsForecast](https://github.com/Nixtla/statsforecast) provides intermittent-demand baselines and temporal cross-validation for a future modelling phase, and [HierarchicalForecast](https://github.com/Nixtla/hierarchicalforecast) provides reconciliation methods when product/location hierarchies are known. Neither library is installed or invoked by this workflow. The current implementation is deterministic diagnostics only; model training, backtesting, calibrated service outcomes and economic optimization require a separate evaluated phase.
