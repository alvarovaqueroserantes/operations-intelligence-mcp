"""Descriptive, provenance-aware comparison of frozen plans with actuals.

The caller must supply one already-frozen forecast and one observed actual for
each item/site/period. This does not train a model or infer inventory service.
"""

from __future__ import annotations

import math
import re
from collections import Counter, defaultdict
from datetime import date, datetime, time, timezone
from decimal import Decimal, InvalidOperation
from typing import Any


_NUMBER = re.compile(r"^(?:0|[1-9][0-9]*)(?:\.[0-9]{1,3})?$")
_BASIS = {"demand", "orders", "sales", "shipments"}
_BASIS_ALIASES = {"demanda": "demand", "pedidos": "orders", "ventas": "sales", "envíos": "shipments", "envios": "shipments"}
_MAX_ITEM_ROWS = 100
_MAX_EXCLUDED_ROWS = 50


def diagnose_demand_plan(records: list[dict[str, Any]], as_of: str | None = None) -> tuple[dict[str, Any], list[str]]:
    """Return transparent WAPE/bias diagnostics and every exclusion reason.

    All percentages are descriptive ratios over eligible *completed* periods.
    Positive bias means over-forecasting. No forecast is selected post-hoc.
    """

    if not isinstance(records, list) or len(records) > 10_000 or any(not isinstance(row, dict) for row in records):
        raise ValueError("demand_plan requires at most 10,000 flat rows")
    try:
        reference_date = date.fromisoformat(as_of) if as_of else datetime.now(timezone.utc).date()
    except (TypeError, ValueError) as exc:
        raise ValueError("as_of must be an ISO date") from exc

    candidates: list[dict[str, Any]] = []
    period_entries: list[dict[str, Any]] = []
    rejected: dict[int, set[str]] = defaultdict(set)
    for index, row in enumerate(records):
        item = _label(row.get("item_id"))
        site = _label(row.get("site_id"))
        unit = _label(row.get("unit_of_measure"))
        raw_basis = str(row.get("actual_basis") or "").strip().lower()
        basis = _BASIS_ALIASES.get(raw_basis, raw_basis)
        forecast = _quantity(row.get("forecast_quantity"))
        actual = _quantity(row.get("actual_quantity"))
        start = _iso_date(row.get("period_start"))
        end = _iso_date(row.get("period_end"))
        frozen = _iso_date(row.get("forecast_as_of"))
        if not item or not site or not unit or basis not in _BASIS:
            rejected[index].add("missing_or_invalid_item_site_unit_or_actual_basis")
        if forecast is None or actual is None:
            rejected[index].add("missing_or_invalid_nonnegative_quantity")
        if start is None or end is None or frozen is None:
            rejected[index].add("missing_or_invalid_iso_date")
        if start and end and end < start:
            rejected[index].add("period_end_precedes_start")
        if start and end and (end - start).days >= 366:
            rejected[index].add("period_longer_than_one_year")
        if start and frozen and frozen >= start:
            rejected[index].add("forecast_not_frozen_before_period")
        if end and end > reference_date:
            rejected[index].add("period_not_completed_as_of_date")
        if item and site and start and end and start <= end <= reference_date:
            period_entries.append({"index": index, "item_id": item, "site_id": site,
                                   "period_start": start, "period_end": end})
        if index in rejected:
            continue
        candidates.append({
            "index": index, "item_id": item, "site_id": site, "unit_of_measure": unit.upper(),
            "actual_basis": basis, "period_start": start, "period_end": end,
            "forecast_as_of": frozen, "forecast_quantity": forecast, "actual_quantity": actual,
            "period_days": (end - start).days + 1, "lead_days": (start - frozen).days,
            "source_row": row.get("_provenance"),
        })

    # An item/site/period must have exactly one selected snapshot. Never pick a
    # retrospectively convenient version of a forecast or sum overlapping weeks.
    by_period: dict[tuple[str, str, date, date], list[dict[str, Any]]] = defaultdict(list)
    by_series: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for row in period_entries:
        by_period[(row["item_id"], row["site_id"], row["period_start"], row["period_end"])].append(row)
        by_series[(row["item_id"], row["site_id"])].append(row)
    for group in by_period.values():
        if len(group) > 1:
            for row in group:
                rejected[row["index"]].add("duplicate_item_site_period")
    for group in by_series.values():
        previous: dict[str, Any] | None = None
        for row in sorted(group, key=lambda item: (item["period_start"], item["period_end"])):
            if previous and row["period_start"] <= previous["period_end"]:
                rejected[previous["index"]].add("overlapping_item_site_periods")
                rejected[row["index"]].add("overlapping_item_site_periods")
            if previous is None or row["period_end"] > previous["period_end"]:
                previous = row
    eligible = [row for row in candidates if row["index"] not in rejected]

    groups: dict[tuple[str, str, str, str, int, int], list[dict[str, Any]]] = defaultdict(list)
    for row in eligible:
        groups[(row["item_id"], row["site_id"], row["unit_of_measure"], row["actual_basis"],
                row["period_days"], row["lead_days"])].append(row)
    series = []
    for key, rows in sorted(groups.items()):
        series.append({
            "item_id": key[0], "site_id": key[1], "unit_of_measure": key[2],
            "actual_basis": key[3], "period_days": key[4], "forecast_lead_days": key[5],
            **_metrics(rows),
            "source_rows": [row["source_row"] for row in rows[:5]],
            "source_rows_truncated": max(0, len(rows) - 5),
        })

    comparable_scopes = {(row["unit_of_measure"], row["actual_basis"], row["period_days"], row["lead_days"])
                         for row in eligible}
    portfolio_scope = next(iter(comparable_scopes)) if len(comparable_scopes) == 1 else None
    portfolio = _metrics(eligible) if portfolio_scope is not None else None
    reasons = Counter(reason for values in rejected.values() for reason in values)
    gaps = [f"{count} row(s) require review: {reason}" for reason, count in sorted(reasons.items())]
    if not eligible:
        gaps.append("no completed, unambiguous frozen forecast/actual pairs are available")
    if eligible and portfolio is None:
        gaps.append("portfolio roll-up withheld: units, actual basis, period length or forecast lead differ")
    if portfolio is not None and portfolio["wape"] is None:
        gaps.append("WAPE and percentage bias are undefined when total actual quantity is zero")

    excluded = [
        {"source_row": records[index].get("_provenance"), "reasons": sorted(values)}
        for index, values in sorted(rejected.items())[:_MAX_EXCLUDED_ROWS]
    ]
    result = {
        "method": "frozen_forecast_vs_actual_descriptive_diagnostics",
        "as_of": reference_date.isoformat(),
        "rows_received": len(records), "eligible_pairs": len(eligible),
        "rows_excluded": len(rejected), "exclusion_counts": dict(sorted(reasons.items())),
        "excluded_row_examples": excluded, "excluded_row_examples_truncated": max(0, len(rejected) - len(excluded)),
        "series_count": len(series), "series": series[:_MAX_ITEM_ROWS],
        "series_truncated": max(0, len(series) - _MAX_ITEM_ROWS),
        "portfolio": portfolio, "portfolio_scope": (
            {"unit_of_measure": portfolio_scope[0], "actual_basis": portfolio_scope[1],
             "period_days": portfolio_scope[2], "forecast_lead_days": portfolio_scope[3]}
            if portfolio_scope is not None else None
        ),
        "metric_definitions": {
            "wape": "sum(abs(forecast - actual)) / sum(actual); undefined when summed actual is zero",
            "signed_bias_units": "sum(forecast - actual); positive means over-forecasting",
            "signed_bias_ratio": "sum(forecast - actual) / sum(actual); undefined when summed actual is zero",
            "mae_units_per_pair": "sum(abs(forecast - actual)) / eligible completed pairs",
        },
        "warning": (
            "Descriptive plan-versus-actual diagnostics only. WAPE is not a service-level measure or 'accuracy percentage'. "
            "A small number of pairs does not establish persistent bias. "
            "Sales and shipments can be censored proxies for true demand; stockouts, lost sales, expiry, cost and order fill "
            "cannot be inferred here. The supplied actual_basis and forecast freeze dates have not been independently verified."
        ),
    }
    return result, gaps


def _metrics(rows: list[dict[str, Any]]) -> dict[str, Any]:
    actual = math.fsum(row["actual_quantity"] for row in rows)
    forecast = math.fsum(row["forecast_quantity"] for row in rows)
    absolute_error = math.fsum(abs(row["forecast_quantity"] - row["actual_quantity"]) for row in rows)
    bias = math.fsum(row["forecast_quantity"] - row["actual_quantity"] for row in rows)
    return {
        "pairs": len(rows), "actual_quantity": round(actual, 3), "forecast_quantity": round(forecast, 3),
        "absolute_error_units": round(absolute_error, 3), "signed_bias_units": round(bias, 3),
        "mae_units_per_pair": round(absolute_error / len(rows), 3),
        "wape": round(absolute_error / actual, 4) if actual > 0 else None,
        "signed_bias_ratio": round(bias / actual, 4) if actual > 0 else None,
        "zero_actual_periods": sum(row["actual_quantity"] == 0 for row in rows),
    }


def _quantity(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    raw = str(value).strip()
    if not _NUMBER.fullmatch(raw):
        return None
    try:
        number = Decimal(raw)
        return float(number) if number <= 1_000_000_000 and number.is_finite() else None
    except (InvalidOperation, ValueError, OverflowError):
        return None


def _label(value: Any) -> str | None:
    if value is None or isinstance(value, bool):
        return None
    text = str(value).strip()
    return text if 1 <= len(text) <= 80 and all(character.isprintable() for character in text) else None


def _iso_date(value: Any) -> date | None:
    try:
        if isinstance(value, datetime):
            return value.date() if value.time() == time.min else None
        if isinstance(value, date):
            return value
        if isinstance(value, str):
            try:
                return date.fromisoformat(value)
            except ValueError:
                parsed = datetime.fromisoformat(value)
                return parsed.date() if parsed.time() == time.min else None
        return None
    except (TypeError, ValueError):
        return None
