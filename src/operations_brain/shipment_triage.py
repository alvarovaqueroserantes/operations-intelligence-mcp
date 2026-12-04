"""Read-only shipment exception triage from authorized operational rows.

Reported ETAs and tracking milestones remain source claims, not predictions.
No carrier, customs or quality-system action is performed by this module.
"""

from __future__ import annotations

import re
from collections import Counter
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any


_CLOSED = {"delivered", "received", "entregado", "cancelled", "canceled", "anulado"}
_KNOWN_OPEN = {
    "open", "in_transit", "in transit", "pending", "booked", "at_customs", "held",
    "shipped", "dispatched", "en_transito", "en tránsito", "enviado",
}
_CUSTOMS_HOLD = {"hold", "held", "on_hold", "blocked", "customs_hold", "retenido", "bloqueado"}
_CURRENCY = re.compile(r"^[A-Z]{3}$")
_PRIORITY_ORDER = {"critical": 0, "high": 1, "medium": 2, "monitor": 3}


def triage_shipments(
    records: list[dict[str, Any]],
    *,
    as_of: str | None = None,
    stale_after_days: int | None = None,
) -> tuple[dict[str, Any], list[str]]:
    """Quantify observed exceptions; never infer a physical arrival or QA release."""
    if not isinstance(records, list) or len(records) > 10_000 or any(not isinstance(row, dict) for row in records):
        raise ValueError("Shipment input must be a list of at most 10,000 object rows")
    if stale_after_days is not None and (
        isinstance(stale_after_days, bool) or not isinstance(stale_after_days, int) or not 1 <= stale_after_days <= 30
    ):
        raise ValueError("stale_after_days must be an integer from 1 to 30")
    if as_of is not None and (not isinstance(as_of, str) or len(as_of) != 10):
        raise ValueError("as_of must be an ISO date (YYYY-MM-DD)")
    reference_date = date.fromisoformat(as_of) if as_of else datetime.now(timezone.utc).date()
    ids = [str(row.get("shipment_id") or "").strip() for row in records]
    duplicates = {shipment_id for shipment_id, count in Counter(ids).items() if shipment_id and count > 1}
    gaps: set[str] = set()
    if duplicates:
        gaps.add("duplicate shipment IDs were excluded; reconcile one current row per shipment")
    if any(not shipment_id for shipment_id in ids):
        gaps.add("shipment rows without a shipment ID were excluded")

    items: list[dict[str, Any]] = []
    closed_excluded = 0
    flagged_value: dict[str, Decimal] = {}
    for row, shipment_id in zip(records, ids):
        if not shipment_id or shipment_id in duplicates:
            continue
        status = str(row.get("shipment_status") or "").strip().lower()
        if status not in _CLOSED | _KNOWN_OPEN:
            gaps.add("some shipments have a missing or unrecognised status; confirm which are still open")
        temperature_alert = _flag(row.get("temperature_alert"))
        controlled = _flag(row.get("temperature_controlled"))
        if _has_value(row.get("temperature_alert")) and temperature_alert is None:
            gaps.add("some temperature alert flags cannot be interpreted")
        if _has_value(row.get("temperature_controlled")) and controlled is None:
            gaps.add("some temperature-control flags cannot be interpreted")
        condition_unverified = controlled is True and temperature_alert is None
        if condition_unverified:
            gaps.add("temperature-controlled shipments lack a confirmed temperature-alert flag")
        closed = status in _CLOSED
        if closed and temperature_alert is not True and not condition_unverified:
            closed_excluded += 1
            continue

        promised = _date_field(row.get("promised_delivery_date"), "promised delivery date", gaps)
        eta = _date_field(row.get("reported_eta_date"), "reported carrier ETA", gaps)
        milestone = _date_field(row.get("last_event_date"), "latest tracking event date", gaps)
        if promised is None and not closed:
            gaps.add("open shipments without a valid promised delivery date")
        if milestone is not None and milestone > reference_date:
            gaps.add("latest tracking event is future-dated relative to as_of")
            milestone = None
        if stale_after_days is not None and milestone is None and not closed:
            gaps.add("tracking update threshold requested but some open shipments lack a valid last event date")

        days_overdue = max(0, (reference_date - promised).days) if promised and not closed else None
        eta_slip = max(0, (eta - promised).days) if eta and promised and not closed else None
        tracking_age = (reference_date - milestone).days if milestone else None
        customs_status = str(row.get("customs_status") or "").strip().lower()
        reasons = []
        if temperature_alert is True:
            reasons.append("temperature_alert_requires_qa")
        if condition_unverified:
            reasons.append("temperature_controlled_condition_unverified")
        if days_overdue is not None and days_overdue > 0:
            reasons.append("promised_delivery_date_passed_without_recorded_delivery")
        if customs_status in _CUSTOMS_HOLD and not closed:
            reasons.append("customs_hold_reported")
        if eta_slip is not None and eta_slip > 0:
            reasons.append("reported_eta_after_customer_promise")
        if eta is not None and eta < reference_date and not closed:
            reasons.append("reported_eta_passed_without_recorded_delivery")
        if not closed and stale_after_days is not None and tracking_age is not None and tracking_age > stale_after_days:
            reasons.append("tracking_update_older_than_user_threshold")
        if promised is None and not closed:
            reasons.append("promised_delivery_date_missing")
        if not reasons and promised is not None and not closed and 0 <= (promised - reference_date).days <= 2:
            reasons.append("promised_delivery_due_soon")

        if temperature_alert is True or (days_overdue is not None and days_overdue > 0):
            priority = "critical"
        elif any(reason in reasons for reason in (
            "customs_hold_reported", "reported_eta_after_customer_promise",
            "reported_eta_passed_without_recorded_delivery", "tracking_update_older_than_user_threshold",
            "temperature_controlled_condition_unverified",
        )):
            priority = "high"
        elif reasons:
            priority = "medium"
        else:
            priority = "monitor"
        if temperature_alert is True:
            owner = "quality_and_operations"
            action = "Escalar la alerta a QA y conservar la evidencia de temperatura; no liberar producto desde este análisis."
        elif condition_unverified:
            owner = "quality_and_operations"
            action = "Pedir el registro de temperatura y confirmar el estado con QA antes de cualquier disposición del producto."
        elif customs_status in _CUSTOMS_HOLD and not closed:
            owner = "customs_and_operations"
            action = "Confirmar causa, documentación y plazo de la retención con el agente de aduanas."
        else:
            owner = "operations_specialist"
            action = "Confirmar último hito físico, nueva ETA del transportista e impacto en la fecha comprometida."

        amount = _amount(row.get("shipment_value"), gaps)
        currency = str(row.get("currency") or "").strip().upper()
        if amount is not None:
            if not _CURRENCY.fullmatch(currency):
                gaps.add("shipment value lacks a valid ISO-style three-letter currency; excluded from value totals")
            elif priority in {"critical", "high"}:
                flagged_value[currency] = flagged_value.get(currency, Decimal(0)) + amount
        items.append({
            "shipment_id": shipment_id,
            "priority": priority,
            "reasons": reasons,
            "shipment_status": status or None,
            "transport_mode": row.get("transport_mode"),
            "carrier": row.get("carrier"),
            "origin": row.get("origin"),
            "destination": row.get("destination"),
            "promised_delivery_date": promised.isoformat() if promised else None,
            "reported_eta_date": eta.isoformat() if eta else None,
            "last_event_date": milestone.isoformat() if milestone else None,
            "last_event_name": row.get("last_event_name"),
            "last_event_location": row.get("last_event_location"),
            "days_overdue_vs_promise": days_overdue,
            "reported_eta_slip_days": eta_slip,
            "days_since_tracking_event": tracking_age,
            "owner": owner,
            "suggested_action": action,
            "source_row": row.get("_provenance"),
            "requires_human_confirmation": True,
        })

    items.sort(key=lambda item: (_PRIORITY_ORDER[item["priority"]], item["shipment_id"]))
    assessed = len(items)
    result = {
        "method": "shipment_exception_triage_v1",
        "as_of": reference_date.isoformat(),
        "tracking_update_threshold_days": stale_after_days,
        "input_rows": len(records),
        "shipments_assessed_for_follow_up": assessed,
        "closed_shipments_excluded": closed_excluded,
        "closed_quality_followups": sum(item["shipment_status"] in _CLOSED for item in items),
        "duplicate_shipment_ids_excluded": sorted(duplicates)[:20],
        "counts_by_priority": {name: sum(item["priority"] == name for item in items) for name in _PRIORITY_ORDER},
        "overdue_vs_promise": sum("promised_delivery_date_passed_without_recorded_delivery" in item["reasons"] for item in items),
        "reported_eta_slips": sum("reported_eta_after_customer_promise" in item["reasons"] for item in items),
        "customs_holds_reported": sum("customs_hold_reported" in item["reasons"] for item in items),
        "temperature_alerts_reported": sum("temperature_alert_requires_qa" in item["reasons"] for item in items),
        "temperature_conditions_unverified": sum("temperature_controlled_condition_unverified" in item["reasons"] for item in items),
        "flagged_shipment_value_by_currency": {code: str(value) for code, value in sorted(flagged_value.items())},
        "items": items[:100],
        "items_truncated": max(0, assessed - 100),
        "warning": (
            "Dates, carrier ETAs, customs states and temperature flags are source-reported, not independently verified. "
            "Flagged shipment value is not expected loss. Tracking staleness is assessed only against an explicit user threshold. "
            "No customs clearance, delivery promise, quality disposition or ERP write is made."
        ),
    }
    if result["items_truncated"]:
        gaps.add("shipment exception list was truncated; inspect the complete authorized source")
    if not assessed and (not records or closed_excluded != len(records)):
        gaps.add("no unique open shipment with a usable shipment ID or active temperature alert")
    return result, sorted(gaps)


def _has_value(value: Any) -> bool:
    return value is not None and value != ""


def _flag(value: Any) -> bool | None:
    if isinstance(value, bool):
        return value
    if value is None:
        return None
    normalized = str(value).strip().lower()
    if normalized in {"true", "yes", "y", "1", "si", "sí"}:
        return True
    if normalized in {"false", "no", "n", "0"}:
        return False
    return None


def _date_field(value: Any, label: str, gaps: set[str]) -> date | None:
    if not _has_value(value):
        return None
    try:
        if isinstance(value, datetime):
            return value.date()
        if isinstance(value, date):
            return value
        raw = str(value).strip()
        return date.fromisoformat(raw) if len(raw) == 10 else datetime.fromisoformat(raw).date()
    except (ValueError, TypeError):
        gaps.add(f"invalid {label}; use an ISO date or timestamp")
        return None


def _amount(value: Any, gaps: set[str]) -> Decimal | None:
    if not _has_value(value):
        return None
    try:
        if isinstance(value, bool):
            raise InvalidOperation
        amount = Decimal(str(value))
        if not amount.is_finite() or amount < 0 or amount > Decimal("1000000000000"):
            raise InvalidOperation
        return amount
    except (InvalidOperation, ValueError, TypeError):
        gaps.add("invalid shipment value; excluded from flagged-value totals")
        return None
