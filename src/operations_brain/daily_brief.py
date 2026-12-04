"""A human-owned daily operations brief from three authorized private datasets.

This composes existing deterministic PO/stock and 3PL methods. It does not
infer ETA, approve a supplier, write to a customer system or turn private rows
into global public evidence.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from typing import Any

from .contracts import DatasetManifest, OperationalAction
from .decision_brief import build_decision_brief
from .workbench import _boolean, _dataset_lineage, _number, _require_shared_private_boundary, run_po_inventory_exposure, run_workspace_flow


def compile_daily_operations_brief(
    po_manifest: DatasetManifest,
    po_records: list[dict[str, Any]],
    inventory_manifest: DatasetManifest,
    inventory_records: list[dict[str, Any]],
    service_manifest: DatasetManifest,
    service_records: list[dict[str, Any]],
    *,
    as_of: str | None = None,
) -> dict[str, Any]:
    """Combine three scoped datasets into a bounded, traceable exception queue."""
    manifests = (po_manifest, inventory_manifest, service_manifest)
    expected = ("purchase_orders", "inventory_snapshot", "three_pl_service")
    if tuple(item.dataset_type for item in manifests) != expected:
        raise ValueError("Daily brief requires purchase_orders, inventory_snapshot and three_pl_service in that order")
    if len({item.dataset_id for item in manifests}) != 3:
        raise ValueError("Daily brief requires three distinct datasets")
    _require_shared_private_boundary(*manifests)
    reference_date = date.fromisoformat(as_of) if as_of else datetime.now(timezone.utc).date()
    if not isinstance(po_records, list) or not isinstance(inventory_records, list) or not isinstance(service_records, list):
        raise ValueError("Daily brief records must be lists")
    if any(len(rows) > 10_000 for rows in (po_records, inventory_records, service_records)):
        raise ValueError("Daily brief is limited to 10,000 rows per dataset")

    exposure = run_po_inventory_exposure(
        po_manifest, po_records, inventory_manifest, inventory_records, as_of=reference_date.isoformat()
    )
    service = run_workspace_flow(
        "three_pl_scorecard", service_manifest, service_records, as_of=reference_date.isoformat()
    )
    gaps = set(exposure["decision_brief"]["data_gaps"] + service["decision_brief"]["data_gaps"])
    if len({item.session_id for item in manifests}) != 1:
        gaps.add("the three datasets were loaded in different sessions; confirm their effective periods align")
    for manifest in manifests:
        if not manifest.confirmed_mapping:
            gaps.add(f"confirm the column mapping for {manifest.dataset_type}")
        if manifest.file_type == "rows":
            gaps.add(f"verify conversation-supplied {manifest.dataset_type} rows against their original file")
    _check_inventory_dates(inventory_records, reference_date, gaps)
    _check_service_dates(service_records, reference_date, gaps)

    scorecard = service["result"]
    if scorecard["denominators"]["eligible_orders"] < 10:
        gaps.add("3PL OTIF denominator has fewer than ten eligible orders; validate the reporting period")
    if scorecard["missing_data"]["orders_without_complete_otif_flags"]:
        gaps.add("some 3PL order rows lack complete on-time and in-full flags")
    if scorecard["missing_data"]["inventory_records_without_reconcilable_counts"]:
        gaps.add("some 3PL inventory rows lack reconcilable expected and counted quantities")
    if exposure["result"]["items_truncated"]:
        gaps.add("the PO/stock exception list was truncated; inspect the full authorized source")

    full_queue = _action_queue(exposure["result"], scorecard, service_records)
    queue = full_queue[:100]
    queue_truncated = max(0, len(full_queue) - 100)
    if queue_truncated:
        gaps.add("the daily action queue was truncated; inspect the complete authorized source")
    lineage = [
        _dataset_lineage(po_manifest, po_records),
        _dataset_lineage(inventory_manifest, inventory_records),
        _dataset_lineage(service_manifest, service_records),
    ]
    metrics = {
        "open_po_lines_assessed": exposure["result"]["open_po_lines_assessed"],
        "matched_stock_skus": exposure["result"]["matched_skus_assessed"],
        "critical_or_high_stock_skus": exposure["result"]["skus_with_critical_or_high_priority"],
        "three_pl_otif": scorecard["metrics"]["otif"],
        "three_pl_eligible_orders": scorecard["denominators"]["eligible_orders"],
        "three_pl_inventory_accuracy": scorecard["metrics"]["inventory_accuracy"],
        "three_pl_high_or_critical_incidents": scorecard["high_or_critical_incidents"],
    }
    brief = build_decision_brief(
        "¿Qué excepciones de pedidos, stock y 3PL necesitan atención hoy?",
        plan={"missing_inputs": sorted(gaps), "blocking_missing_inputs": bool(gaps)},
        calculations=[
            {"method": "daily_operations_control_tower_v1", "as_of": reference_date.isoformat(), "metrics": metrics},
            exposure["result"],
            {"method": "three_pl_scorecard", **scorecard},
        ],
        dataset_lineage=lineage,
        additional_assumptions=[
            "La exposición PO/stock es un escenario de demanda media; una fecha prometida no es una ETA física confirmada.",
            "Los umbrales 3PL son objetivos piloto, no un SLA contractual aprobado.",
            "Stock disponible, reservas, caducidad y liberación de calidad requieren confirmación operativa.",
            "Los tres datasets son privados y no se incorporan al grafo público.",
        ],
        data_boundary="tenant_private_only",
    )
    brief.executive_summary = (
        f"{metrics['critical_or_high_stock_skus']} SKU con prioridad crítica/alta en el cruce PO-stock; "
        f"OTIF 3PL {metrics['three_pl_otif'] if metrics['three_pl_otif'] is not None else 'sin datos'} "
        f"sobre {metrics['three_pl_eligible_orders']} pedidos elegibles. "
        + ("Faltan verificaciones antes de actuar." if gaps else "Revisión operativa humana requerida antes de actuar.")
    )
    brief.actions.extend([
        OperationalAction(action=item["action"], owner=item["owner"], urgency=item["urgency"])
        for item in queue[:10]
    ])
    brief.what_would_have_to_be_true.extend([
        "El stock y la demanda deben referirse al mismo SKU, unidad y ámbito de almacén.",
        "Las fechas de recepción y el periodo de servicio 3PL deben estar confirmados por sus responsables.",
    ])
    brief.kill_criteria.extend([
        "No lanzar reposición ni ajustar inventario desde este brief sin aprobación del responsable operativo.",
        "Cualquier posible incidencia de calidad o temperatura debe seguir el procedimiento de QA; esta herramienta no libera producto.",
    ])
    return {
        "flow": "daily_operations_brief",
        "as_of": reference_date.isoformat(),
        "dataset_ids": {
            "purchase_orders": po_manifest.dataset_id,
            "inventory": inventory_manifest.dataset_id,
            "three_pl": service_manifest.dataset_id,
        },
        "data_boundary": "tenant_private_only",
        "metrics": metrics,
        "action_queue": queue,
        "action_queue_truncated": queue_truncated,
        "po_stock_source_items_uninspected": exposure["result"]["items_truncated"],
        "decision_brief": brief.model_dump(mode="json"),
    }


def _check_inventory_dates(rows: list[dict[str, Any]], as_of: date, gaps: set[str]) -> None:
    dates = {_date_or_none(row.get("snapshot_date")) for row in rows}
    if not rows or None in dates:
        gaps.add("inventory snapshot_date missing or invalid for at least one row")
    valid = {item for item in dates if item is not None}
    if len(valid) > 1:
        gaps.add("inventory rows have different snapshot dates")
    if any(item > as_of or item < as_of - timedelta(days=1) for item in valid):
        gaps.add("inventory snapshot is future-dated or more than one day old")


def _check_service_dates(rows: list[dict[str, Any]], as_of: date, gaps: set[str]) -> None:
    dates = [_date_or_none(row.get("event_date")) for row in rows]
    if not rows or any(item is None for item in dates):
        gaps.add("3PL event_date missing or invalid for at least one row")
    if any(item is not None and (item > as_of or item < as_of - timedelta(days=30)) for item in dates):
        gaps.add("3PL events fall outside the trailing 30-day reporting window")


def _date_or_none(value: Any) -> date | None:
    if not isinstance(value, str):
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def _action_queue(exposure: dict[str, Any], scorecard: dict[str, Any], service_rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    queue: list[dict[str, Any]] = []
    for item in exposure["items"]:
        if item["priority"] not in {"critical", "high"}:
            continue
        queue.append({
            "priority": item["priority"],
            "owner": "operations_specialist",
            "urgency": "now",
            "action": f"Confirmar recepción y cobertura del SKU {item['item_id']} para PO {', '.join(item['first_purchase_order_ids'])}.",
            "reason": item["reason"],
            "days_to_first_promise": item["days_to_first_promise"],
            "estimated_days_of_cover": item["estimated_days_of_cover"],
            "estimated_shortfall_units": item["estimated_shortfall_units"],
            "source_rows": item["source_rows"],
            "requires_human_confirmation": True,
        })
    guardrails = scorecard["guardrails"]
    if guardrails["otif"] == "attention":
        queue.append({
            "priority": "high", "owner": "3pl_manager", "urgency": "now",
            "action": "Investigar los pedidos fuera de OTIF con el 3PL; validar causa y periodo antes de atribuir responsabilidad.",
            "reason": "otif_below_pilot_target",
            "source_rows": [row.get("_provenance") for row in service_rows if _boolean(row.get("on_time")) is False or _boolean(row.get("in_full")) is False][:10],
            "requires_human_confirmation": True,
        })
    if guardrails["inventory_accuracy"] == "attention":
        queue.append({
            "priority": "high", "owner": "inventory_control", "urgency": "now",
            "action": "Conciliar diferencias de conteo con el 3PL antes de aprobar ajustes de stock.",
            "reason": "inventory_accuracy_below_pilot_target",
            "source_rows": [row.get("_provenance") for row in service_rows
                            if _number(row.get("expected_quantity")) is not None
                            and _number(row.get("counted_quantity")) is not None
                            and _number(row.get("expected_quantity")) != _number(row.get("counted_quantity"))][:10],
            "requires_human_confirmation": True,
        })
    if scorecard["high_or_critical_incidents"]:
        queue.append({
            "priority": "critical", "owner": "operations_or_quality", "urgency": "now",
            "action": "Revisar incidencias graves y escalar a QA si afectan calidad, temperatura o liberación de producto.",
            "reason": "high_or_critical_3pl_incident",
            "source_rows": [row.get("_provenance") for row in service_rows if str(row.get("severity", "")).lower() in {"high", "critical"}][:10],
            "requires_human_confirmation": True,
        })
    order = {"critical": 0, "high": 1}
    domain = {"high_or_critical_3pl_incident": 0, "first_po_promise_overdue": 1,
              "stock_depleted_now": 1, "possible_stockout_before_first_promised_receipt": 1}
    return sorted(queue, key=lambda item: (order[item["priority"]], domain.get(item["reason"], 2), item["reason"]))
