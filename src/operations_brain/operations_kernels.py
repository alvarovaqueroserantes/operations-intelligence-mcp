"""Transparent operational calculations for an Operations Specialist.

All functions operate on caller-provided, ephemeral values.  They deliberately
do not persist orders, stock or 3PL records in the global evidence graph.
"""

from __future__ import annotations

from datetime import date
from math import isfinite, sqrt
from statistics import NormalDist, fmean, stdev
from typing import Any


def inventory_policy(
    daily_demand: list[float],
    lead_time_days: float,
    service_level: float = 0.95,
    current_stock: float | None = None,
) -> dict[str, Any]:
    """Return a transparent reorder-point scenario from daily demand history."""
    observations = _nonnegative_numbers(daily_demand, "daily_demand")
    if not observations:
        raise ValueError("daily_demand needs at least one observation")
    if lead_time_days <= 0:
        raise ValueError("lead_time_days must be greater than zero")
    if not 0.5 < service_level < 0.9999:
        raise ValueError("service_level must be between 0.5 and 0.9999")
    if current_stock is not None and current_stock < 0:
        raise ValueError("current_stock must not be negative")

    average = fmean(observations)
    demand_std_dev = stdev(observations) if len(observations) > 1 else 0.0
    z_score = NormalDist().inv_cdf(service_level)
    lead_time_demand = average * lead_time_days
    safety_stock = z_score * demand_std_dev * sqrt(lead_time_days)
    reorder_point = lead_time_demand + safety_stock
    action = "review_replenishment"
    if current_stock is not None:
        action = "replenishment_review_now" if current_stock <= reorder_point else "monitor_stock_position"
    return {
        "method": "reorder_point_with_demand_variability",
        "observations": len(observations),
        "average_daily_demand": round(average, 3),
        "daily_demand_std_dev": round(demand_std_dev, 3),
        "lead_time_days": round(float(lead_time_days), 3),
        "service_level": service_level,
        "z_score": round(z_score, 4),
        "lead_time_demand": round(lead_time_demand, 3),
        "safety_stock": round(safety_stock, 3),
        "reorder_point": round(reorder_point, 3),
        "current_stock": current_stock,
        "recommended_action": action,
        "assumptions": [
            "Daily demand observations are comparable and represent the planning horizon.",
            "Demand variation is treated as independent across lead-time days.",
            "Lead-time variability, MOQ, shelf life and supplier capacity are not modeled unless added separately.",
        ],
        "decision_status": "scenario_human_review_required",
    }


def assess_stockout_exposure(
    daily_demand: list[float],
    observed_lead_times_days: list[int],
    usable_stock_units: float,
    target_cycle_service_level: float = 0.95,
) -> dict[str, Any]:
    """Describe historical demand-during-lead-time scenarios, not a forecast.

    Each observed lead-time record receives equal weight. For that record,
    every contiguous demand window of the same length receives equal weight.
    This preserves within-window demand variation without asserting that the
    historical demand/lead-time pairing or the future distribution is known.
    """
    demand = _nonnegative_numbers(daily_demand, "daily_demand")
    if not demand or len(demand) > 730:
        raise ValueError("daily_demand needs 1 to 730 chronological daily observations")
    if any(value > 1_000_000_000_000 for value in demand):
        raise ValueError("daily_demand exceeds the per-day numeric safety limit")
    if not isinstance(observed_lead_times_days, list) or not 1 <= len(observed_lead_times_days) <= 200:
        raise ValueError("observed_lead_times_days needs 1 to 200 observations")
    lead_times = []
    for value in observed_lead_times_days:
        if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= 365:
            raise ValueError("observed_lead_times_days must contain whole days from 1 to 365")
        lead_times.append(value)
    if isinstance(usable_stock_units, bool):
        raise ValueError("usable_stock_units must be a finite non-negative number")
    try:
        stock = float(usable_stock_units)
        target = float(target_cycle_service_level)
    except (TypeError, ValueError, OverflowError) as error:
        raise ValueError("stock and service target must be finite numbers") from error
    if not isfinite(stock) or not 0 <= stock <= 1_000_000_000_000_000:
        raise ValueError("usable_stock_units must be a finite non-negative number")
    if not isfinite(target) or not 0.5 < target < 0.9999:
        raise ValueError("target_cycle_service_level must be between 0.5 and 0.9999")

    gaps = []
    if len(demand) < 28:
        gaps.append("At least 28 consecutive daily demand observations are needed for the pilot review gate.")
    if len(lead_times) < 5:
        gaps.append("At least 5 observed lead times are needed for the pilot review gate.")
    if max(lead_times) > len(demand):
        gaps.append("Demand history must cover the longest observed lead time; no days are invented.")
    common = {
        "method": "weighted_empirical_contiguous_lead_time_demand_windows",
        "demand_days": len(demand),
        "lead_time_observations": len(lead_times),
        "lead_time_range_days": [min(lead_times), max(lead_times)],
        "usable_stock_units": stock,
        "target_cycle_service_level": target,
        "data_gaps": gaps,
        "assumptions": [
            "Daily demand is chronological, consecutive, uncensored and comparable to the next replenishment period.",
            "Each historical lead-time observation is weighted equally; lead time and demand windows are treated as independent because matched historical pairs were not supplied.",
            "Usable stock excludes reserved, expired, blocked or QA-unreleased units; no earlier receipts, MOQ, shelf life or supplier capacity are modeled.",
            "Overlapping demand windows are not independent observations. Scenario share is descriptive, not a calibrated future stockout probability.",
        ],
        "decision_status": "needs_evidence" if gaps else "scenario_human_review_required",
    }
    if max(lead_times) > len(demand):
        return {
            **common,
            "scenario_count": 0,
            "observed_scenario_stockout_share": None,
            "observed_expected_shortfall_units": None,
            "minimum_usable_stock_for_target_units": None,
            "additional_stock_to_target_units": None,
            "observed_share_meeting_target_at_current_stock": None,
        }

    prefix = [0.0]
    for value in demand:
        prefix.append(prefix[-1] + value)
    weighted_demands: list[tuple[float, float]] = []
    weighted_shortfall = 0.0
    stockout_share = 0.0
    weight_per_lead = 1.0 / len(lead_times)
    for lead in lead_times:
        window_count = len(demand) - lead + 1
        weight = weight_per_lead / window_count
        for start in range(window_count):
            required = prefix[start + lead] - prefix[start]
            weighted_demands.append((required, weight))
            stockout_share += weight if required > stock else 0.0
            weighted_shortfall += max(0.0, required - stock) * weight

    cumulative = 0.0
    threshold = None
    for required, weight in sorted(weighted_demands, key=lambda row: row[0]):
        cumulative += weight
        if cumulative + 1e-12 >= target:
            threshold = required
            break
    if threshold is None:  # protects against floating-point accumulation
        threshold = max(required for required, _ in weighted_demands)
    threshold = round(threshold, 6)
    return {
        **common,
        "scenario_count": len(weighted_demands),
        "observed_scenario_stockout_share": round(stockout_share, 6),
        "observed_expected_shortfall_units": round(weighted_shortfall, 6),
        "minimum_usable_stock_for_target_units": threshold if not gaps else None,
        "additional_stock_to_target_units": round(max(0.0, threshold - stock), 6) if not gaps else None,
        "observed_share_meeting_target_at_current_stock": round(1.0 - stockout_share, 6),
    }


def classify_abc_xyz(items: list[dict[str, Any]]) -> dict[str, Any]:
    """Classify item value concentration and demand variability transparently."""
    if not items:
        raise ValueError("items must not be empty")
    if len(items) > 1_000:
        raise ValueError("items is limited to 1,000 records")
    normalized = []
    for row in items:
        item_id = str(row.get("item_id", "")).strip()
        if not item_id:
            raise ValueError("every item needs item_id")
        annual_value = float(row.get("annual_value", 0))
        if annual_value < 0:
            raise ValueError("annual_value must not be negative")
        history = _nonnegative_numbers(row.get("daily_demand", []), f"daily_demand for {item_id}")
        normalized.append({"item_id": item_id, "annual_value": annual_value, "daily_demand": history})

    total_value = sum(row["annual_value"] for row in normalized)
    cumulative = 0.0
    output = []
    for row in sorted(normalized, key=lambda item: item["annual_value"], reverse=True):
        share = row["annual_value"] / total_value if total_value else 0.0
        cumulative += share
        abc = "A" if cumulative <= 0.8 else "B" if cumulative <= 0.95 else "C"
        variability = _variability_class(row["daily_demand"])
        output.append(
            {
                "item_id": row["item_id"],
                "annual_value": round(row["annual_value"], 2),
                "value_share": round(share, 4),
                "cumulative_value_share": round(cumulative, 4),
                "abc_class": abc,
                **variability,
                "classification": f"{abc}{variability['xyz_class']}",
            }
        )
    return {
        "method": "abc_by_cumulative_annual_value_and_xyz_by_daily_demand_cv",
        "items": output,
        "thresholds": {"A_to_B": 0.8, "B_to_C": 0.95, "X_max_cv": 0.5, "Y_max_cv": 1.0},
        "warning": "ABC-XYZ prioritizes review; it does not determine a purchase order or safety stock on its own.",
    }


def prioritize_purchase_orders(orders: list[dict[str, Any]], as_of: str | None = None) -> dict[str, Any]:
    """Make a dated PO exception queue; this is not an ETA forecast."""
    if len(orders) > 1_000:
        raise ValueError("orders is limited to 1,000 records")
    reference_date = date.fromisoformat(as_of) if as_of else date.today()
    exceptions = []
    closed_statuses = {"closed", "delivered", "received", "cancelled", "canceled"}
    for row in orders:
        po_id = str(row.get("purchase_order_id", "")).strip()
        if not po_id:
            raise ValueError("every order needs purchase_order_id")
        status = str(row.get("status", "open")).strip().lower()
        if status in closed_statuses:
            continue
        promise = row.get("promised_date")
        if not promise:
            priority, reason, days_to_promise = "critical", "missing_promised_date", None
        else:
            promise_date = date.fromisoformat(str(promise))
            days_to_promise = (promise_date - reference_date).days
            if days_to_promise < 0:
                priority, reason = "critical", "overdue"
            elif days_to_promise <= 3:
                priority, reason = "high", "due_within_3_days"
            elif days_to_promise <= 7:
                priority, reason = "medium", "due_within_7_days"
            else:
                priority, reason = "monitor", "no_date_exception"
        exceptions.append(
            {
                "purchase_order_id": po_id,
                "supplier": row.get("supplier"),
                "status": status,
                "promised_date": promise,
                "days_to_promised_date": days_to_promise,
                "priority": priority,
                "reason": reason,
                "suggested_next_step": _po_next_step(reason),
            }
        )
    priority_order = {"critical": 0, "high": 1, "medium": 2, "monitor": 3}
    exceptions.sort(key=lambda row: (priority_order[row["priority"]], row["days_to_promised_date"] is None, row["days_to_promised_date"] or 99999))
    return {
        "as_of": reference_date.isoformat(),
        "open_orders_assessed": len(exceptions),
        "exceptions": exceptions,
        "counts_by_priority": {level: sum(row["priority"] == level for row in exceptions) for level in priority_order},
        "warning": "This triage uses provided promise dates; it does not infer carrier ETA or supplier capacity.",
    }


def calculate_3pl_scorecard(
    orders: list[dict[str, Any]],
    inventory_records: list[dict[str, Any]],
    incidents: list[dict[str, Any]],
    targets: dict[str, float] | None = None,
) -> dict[str, Any]:
    """Compute basic 3PL service measures and retain missing-data signals."""
    if any(not isinstance(rows, list) or len(rows) > 10_000 for rows in (orders, inventory_records, incidents)):
        raise ValueError("3PL inputs must be lists of at most 10,000 records")
    if targets is not None and (not isinstance(targets, dict) or set(targets) - {"otif", "inventory_accuracy"}):
        raise ValueError("3PL targets may contain only otif and inventory_accuracy")
    targets = {"otif": 0.95, "inventory_accuracy": 0.99, **(targets or {})}
    for label, value in targets.items():
        if isinstance(value, bool):
            raise ValueError(f"{label} target must be a finite rate between 0 and 1")
        try:
            number = float(value)
        except (TypeError, ValueError, OverflowError) as error:
            raise ValueError(f"{label} target must be a finite rate between 0 and 1") from error
        if not isfinite(number) or not 0 <= number <= 1:
            raise ValueError(f"{label} target must be a finite rate between 0 and 1")
        targets[label] = number
    for row in inventory_records:
        if not isinstance(row, dict):
            raise ValueError("3PL inventory records must be objects")
        for field in ("expected_quantity", "counted_quantity"):
            value = row.get(field)
            if value is None:
                continue
            if isinstance(value, bool):
                raise ValueError(f"3PL {field} must be a finite non-negative quantity")
            try:
                number = float(value)
            except (TypeError, ValueError, OverflowError) as error:
                raise ValueError(f"3PL {field} must be a finite non-negative quantity") from error
            if not isfinite(number) or number < 0:
                raise ValueError(f"3PL {field} must be a finite non-negative quantity")
    if any(not isinstance(row, dict) for row in orders + incidents):
        raise ValueError("3PL order and incident records must be objects")
    eligible_orders = [row for row in orders if isinstance(row.get("on_time"), bool) and isinstance(row.get("in_full"), bool)]
    on_time = sum(bool(row["on_time"]) for row in eligible_orders)
    in_full = sum(bool(row["in_full"]) for row in eligible_orders)
    otif = sum(bool(row["on_time"]) and bool(row["in_full"]) for row in eligible_orders)
    eligible_inventory = [
        row for row in inventory_records
        if row.get("expected_quantity") is not None and row.get("counted_quantity") is not None
    ]
    accurate_inventory = sum(
        float(row["expected_quantity"]) == float(row["counted_quantity"]) for row in eligible_inventory
    )
    high_incidents = sum(str(row.get("severity", "")).lower() in {"high", "critical"} for row in incidents)
    metrics = {
        "otif": _rate(otif, len(eligible_orders)),
        "on_time_delivery": _rate(on_time, len(eligible_orders)),
        "in_full_delivery": _rate(in_full, len(eligible_orders)),
        "inventory_accuracy": _rate(accurate_inventory, len(eligible_inventory)),
    }
    guardrails = {
        "otif": _target_status(metrics["otif"], float(targets["otif"])),
        "inventory_accuracy": _target_status(metrics["inventory_accuracy"], float(targets["inventory_accuracy"])),
        "high_or_critical_incidents": "attention" if high_incidents else "clear",
    }
    return {
        "metrics": metrics,
        "denominators": {"eligible_orders": len(eligible_orders), "inventory_records": len(eligible_inventory), "incidents": len(incidents)},
        "targets": targets,
        "guardrails": guardrails,
        "high_or_critical_incidents": high_incidents,
        "missing_data": {
            "orders_without_complete_otif_flags": len(orders) - len(eligible_orders),
            "inventory_records_without_reconcilable_counts": len(inventory_records) - len(eligible_inventory),
        },
        "warning": "Targets are configurable pilot guardrails, not a contractual SLA. Investigate exceptions before attributing fault to the 3PL.",
    }


def incident_playbook(incident_type: str) -> dict[str, Any]:
    """Return a structured human playbook; it never sends messages or changes orders."""
    normalized = incident_type.strip().lower().replace(" ", "_")
    playbooks = {
        "delay": ["Confirm latest milestone and time zone.", "Check customer/service impact and available stock.", "Request a written recovery plan and owner.", "Record cause category after closure."],
        "customs": ["Confirm HS code, origin, Incoterm and missing documents.", "Identify broker owner and customs deadline.", "Escalate product/regulatory questions to the responsible compliance or quality team.", "Record cleared-versus-held status and cost impact."],
        "picking_error": ["Quarantine affected order lines where appropriate.", "Reconcile pick, pack, shipment and receipt records.", "Agree corrective action and customer communication owner.", "Trend recurring SKU/location/process causes."],
        "stock_discrepancy": ["Freeze the affected location/SKU according to local procedure.", "Run a controlled recount and reconcile movement history.", "Separate system timing errors from physical variance.", "Approve adjustment through the responsible inventory-control process."],
        "temperature_excursion": ["Protect the product and follow the approved quality/GDP procedure.", "Capture time, temperature range, device evidence and chain of custody.", "Escalate disposition to the authorised quality function; do not release product from this tool.", "Record root cause and preventive action after disposition."],
    }
    if normalized not in playbooks:
        raise ValueError(f"Unsupported incident_type: {incident_type}")
    return {
        "incident_type": normalized,
        "playbook": playbooks[normalized],
        "decision_status": "human_owner_required",
        "warning": "This is an operational checklist, not legal, customs, medical or quality-release advice.",
    }


def _nonnegative_numbers(values: Any, label: str) -> list[float]:
    if not isinstance(values, list):
        raise ValueError(f"{label} must be a list")
    output = []
    for value in values:
        if isinstance(value, bool):
            raise ValueError(f"{label} must contain finite non-negative numbers")
        try:
            number = float(value)
        except (TypeError, ValueError, OverflowError) as error:
            raise ValueError(f"{label} must contain finite non-negative numbers") from error
        if not isfinite(number) or number < 0:
            raise ValueError(f"{label} must contain finite non-negative numbers")
        output.append(number)
    return output


def _variability_class(history: list[float]) -> dict[str, Any]:
    if not history:
        return {"daily_demand_cv": None, "xyz_class": "Z", "demand_history_status": "missing"}
    average = fmean(history)
    if average == 0:
        return {"daily_demand_cv": None, "xyz_class": "Z", "demand_history_status": "zero_average_demand"}
    cv = (stdev(history) if len(history) > 1 else 0.0) / average
    return {
        "daily_demand_cv": round(cv, 4),
        "xyz_class": "X" if cv <= 0.5 else "Y" if cv <= 1.0 else "Z",
        "demand_history_status": "usable" if len(history) >= 2 else "single_observation",
    }


def _rate(numerator: int, denominator: int) -> float | None:
    return round(numerator / denominator, 4) if denominator else None


def _target_status(value: float | None, target: float) -> str:
    if value is None:
        return "missing_data"
    return "on_track" if value >= target else "attention"


def _po_next_step(reason: str) -> str:
    return {
        "missing_promised_date": "Obtain a committed promised date and accountable owner.",
        "overdue": "Confirm physical status, impact and recovery plan today.",
        "due_within_3_days": "Verify milestone, quantity and receiving readiness.",
        "due_within_7_days": "Monitor the next transport or production milestone.",
        "no_date_exception": "Keep under normal review cadence.",
    }[reason]
