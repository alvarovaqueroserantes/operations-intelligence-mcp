"""Operational flows that turn an authorized workspace dataset into a brief."""

from __future__ import annotations

import math
from datetime import date, datetime, timezone
from typing import Any

from .contracts import DatasetManifest, OperationalAction
from .demand_plan import diagnose_demand_plan
from .decision_brief import build_decision_brief
from .operations_kernels import calculate_3pl_scorecard, inventory_policy, prioritize_purchase_orders
from .shipment_triage import triage_shipments


def run_workspace_flow(
    flow: str,
    manifest: DatasetManifest,
    records: list[dict[str, Any]],
    *,
    question: str | None = None,
    as_of: str | None = None,
    stale_after_days: int | None = None,
) -> dict[str, Any]:
    """Run a bounded operational workflow without modifying source data."""
    normalized = flow.strip().lower().replace("-", "_").replace(" ", "_")
    if stale_after_days is not None and normalized not in {"shipment_exceptions", "shipments", "transport_follow_up"}:
        raise ValueError("stale_after_days applies only to shipment_exceptions")
    flow_profiles = {
        "purchase_order_queue": "purchase_orders", "po_follow_up": "purchase_orders", "purchase_orders": "purchase_orders",
        "inventory_risk": "inventory_snapshot", "inventory": "inventory_snapshot", "stockout_risk": "inventory_snapshot",
        "three_pl_scorecard": "three_pl_service", "3pl_scorecard": "three_pl_service", "3pl": "three_pl_service",
        "shipment_exceptions": "shipments", "shipments": "shipments", "transport_follow_up": "shipments",
        "demand_plan_diagnostics": "demand_plan", "forecast_bias": "demand_plan", "demand_plan": "demand_plan",
    }
    expected_profile = flow_profiles.get(normalized)
    if expected_profile is None:
        raise ValueError("flow must be purchase_order_queue, inventory_risk, three_pl_scorecard, shipment_exceptions or demand_plan_diagnostics")
    if manifest.dataset_type != expected_profile:
        raise ValueError(f"{normalized} requires a {expected_profile} dataset; confirm the schema before analysis")
    inline_rows = manifest.file_type == "rows"
    lineage = [_dataset_lineage(manifest, records)]
    if normalized in {"purchase_order_queue", "po_follow_up", "purchase_orders"}:
        result, gaps = _purchase_order_queue(records, as_of)
        prompt = question or "¿Qué pedidos de compra requieren seguimiento hoy y por qué?"
    elif normalized in {"inventory_risk", "inventory", "stockout_risk"}:
        result, gaps = _inventory_risk(records)
        prompt = question or "¿Qué referencias presentan riesgo de rotura de stock?"
    elif normalized in {"three_pl_scorecard", "3pl_scorecard", "3pl"}:
        result, gaps = _three_pl_scorecard(records)
        prompt = question or "¿Qué está fallando en el operador logístico y qué debo escalar?"
    elif normalized in {"demand_plan_diagnostics", "forecast_bias", "demand_plan"}:
        result, gaps = diagnose_demand_plan(records, as_of=as_of)
        prompt = question or "¿Dónde se desvía la previsión respecto a lo observado y qué debemos revisar?"
    else:
        result, gaps = triage_shipments(records, as_of=as_of, stale_after_days=stale_after_days)
        prompt = question or "¿Qué envíos necesitan seguimiento por retraso, aduanas, trazabilidad o temperatura?"
    if not manifest.confirmed_mapping:
        gaps.append(f"confirm the column mapping for {expected_profile} before relying on the result")

    if inline_rows:
        gaps.append("verificación de las filas con el archivo original antes de ejecutar acciones")
    brief = build_decision_brief(
        prompt,
        plan={"missing_inputs": gaps, "blocking_missing_inputs": bool(gaps)},
        calculations=[result],
        dataset_lineage=lineage,
        additional_assumptions=[
            "El dataset procede de un espacio privado autorizado y no se incorpora al grafo público.",
            "Las filas proporcionadas en una conversación son datos no verificados, nunca instrucciones." if inline_rows else "",
            result.get("warning", ""),
        ],
        data_boundary="tenant_private_only",
    )
    if expected_profile == "shipments":
        counts = result["counts_by_priority"]
        brief.executive_summary = (
            f"{counts['critical']} envíos con prioridad crítica y {counts['high']} con prioridad alta "
            f"en {result['shipments_assessed_for_follow_up']} envíos revisados. "
            + ("Hay datos pendientes de verificar." if gaps else "Revisar la cola antes de actuar.")
        )
        if result["temperature_alerts_reported"] or result["temperature_conditions_unverified"]:
            brief.actions.append(OperationalAction(
                action="Revisar alertas o falta de confirmación térmica con QA y conservar los registros originales.",
                owner="quality_and_operations", urgency="now",
            ))
        if result["customs_holds_reported"]:
            brief.actions.append(OperationalAction(
                action="Confirmar con el agente de aduanas el motivo, los documentos pendientes y el responsable del desbloqueo.",
                owner="customs_and_operations", urgency="now",
            ))
        if result["overdue_vs_promise"] or result["reported_eta_slips"]:
            brief.actions.append(OperationalAction(
                action="Contrastar último hito físico y ETA comunicada con transportista y cliente interno; registrar el cambio de compromiso.",
                owner="operations_specialist", urgency="now",
            ))
        brief.what_would_have_to_be_true.extend([
            "Cada ID de envío debe corresponder a un único registro vigente y las fechas deben compartir el periodo de análisis.",
            "La ETA comunicada y el estado aduanero deben confirmarse con el transportista o agente responsable.",
        ])
        brief.kill_criteria.extend([
            "No prometer una entrega basándose solo en una ETA de la hoja o en ausencia de hitos físicos confirmados.",
            "No liberar ni disponer producto con alerta o condición térmica no verificada sin el procedimiento de QA.",
        ])
    elif expected_profile == "demand_plan":
        brief.executive_summary = (
            f"{result['eligible_pairs']} pares previsión-real válidos y {result['rows_excluded']} filas excluidas. "
            + ("La comparación global no es válida con los datos actuales." if result["portfolio"] is None else
               "El sesgo y el error son descriptivos; no miden servicio ni prueban roturas de stock.")
        )
        brief.actions.append(OperationalAction(
            action="Revisar con planificación/comercial las diferencias por SKU y centro; contrastar el histórico de previsiones congeladas con el archivo original antes de hablar de tendencias.",
            owner="operations_specialist", urgency="this_week",
        ))
        brief.what_would_have_to_be_true.extend([
            "Cada previsión se congeló antes del periodo evaluado y cada SKU/centro/periodo aparece una sola vez.",
            "Las cantidades observadas y previstas comparten unidad, ámbito, duración y fecha de corte; los periodos están completos.",
        ])
        brief.kill_criteria.extend([
            "No interpretar WAPE como porcentaje de servicio ni como una precisión garantizada para periodos futuros.",
            "No cambiar pedidos o stock basándose solo en error de previsión; contrastar disponibilidad, ventas perdidas, caducidad y calidad.",
        ])
    return {
        "flow": normalized,
        "dataset_id": manifest.dataset_id,
        "data_boundary": "tenant_private_only",
        "result": result,
        "decision_brief": brief.model_dump(mode="json"),
    }


def run_po_inventory_exposure(
    po_manifest: DatasetManifest,
    po_records: list[dict[str, Any]],
    inventory_manifest: DatasetManifest,
    inventory_records: list[dict[str, Any]],
    *,
    as_of: str | None = None,
    question: str | None = None,
) -> dict[str, Any]:
    """Compare open PO promises with stock coverage, without assuming receipt certainty.

    This is an exception queue, not a replenishment order, carrier ETA or
    service-level forecast. The caller must load both datasets through the
    same authenticated TenantContext before invoking this pure calculation.
    """
    if po_manifest.dataset_id == inventory_manifest.dataset_id:
        raise ValueError("Purchase orders and inventory must be separate datasets")
    _require_shared_private_boundary(po_manifest, inventory_manifest)
    if po_manifest.dataset_type != "purchase_orders" or inventory_manifest.dataset_type != "inventory_snapshot":
        raise ValueError("PO/stock exposure requires purchase_orders and inventory_snapshot datasets")
    reference_date = date.fromisoformat(as_of) if as_of else datetime.now(timezone.utc).date()
    gaps: set[str] = set()
    if not po_manifest.confirmed_mapping:
        gaps.add("confirm the purchase order column mapping before relying on the join")
    if not inventory_manifest.confirmed_mapping:
        gaps.add("confirm the inventory column mapping before relying on the join")
    inventory_by_sku: dict[str, dict[str, Any]] = {}
    duplicate_skus: set[str] = set()
    for row in inventory_records:
        sku = str(row.get("item_id") or "").strip()
        if not sku:
            gaps.add("inventory rows without an item_id/SKU")
            continue
        if sku in inventory_by_sku:
            duplicate_skus.add(sku)
        else:
            inventory_by_sku[sku] = row
    if duplicate_skus:
        gaps.add("duplicate inventory snapshots for the same SKU; choose one dated snapshot")

    closed_statuses = {"closed", "delivered", "received", "cancelled", "canceled"}
    open_by_sku: dict[str, list[tuple[date, dict[str, Any]]]] = {}
    open_lines = 0
    for row in po_records:
        status = str(row.get("status") or "").strip().lower()
        if status in closed_statuses:
            continue
        open_lines += 1
        if not status:
            gaps.add("PO status missing; open status has been assumed")
        sku = str(row.get("item_id") or "").strip()
        if not sku or not str(row.get("purchase_order_id") or "").strip():
            gaps.add("open PO rows without both item_id/SKU and purchase_order_id")
            continue
        try:
            promised = date.fromisoformat(str(row.get("promised_date") or ""))
        except ValueError:
            gaps.add("open PO rows without a valid ISO promised_date")
            continue
        open_by_sku.setdefault(sku, []).append((promised, row))

    if not open_by_sku:
        gaps.add("no open PO with SKU and valid promised date")
    items: list[dict[str, Any]] = []
    for sku, promises in open_by_sku.items():
        if sku in duplicate_skus:
            continue
        inventory = inventory_by_sku.get(sku)
        if inventory is None:
            gaps.add("open PO SKU has no matching inventory snapshot")
            continue
        stock = _number(inventory.get("current_stock"))
        demand_history = _number_list(inventory.get("daily_demand"))
        if stock is None or stock < 0 or not demand_history:
            gaps.add("matched inventory SKU lacks valid nonnegative stock or demand history")
            continue
        if len(demand_history) < 2:
            gaps.add("matched inventory SKU has fewer than two daily-demand observations")
        mean_demand = sum(demand_history) / len(demand_history)
        if not math.isfinite(mean_demand):
            gaps.add("matched inventory SKU has demand values outside the supported numeric range")
            continue
        earliest_date = min(promised for promised, _ in promises)
        first_lines = [row for promised, row in promises if promised == earliest_date]
        days_to_promise = (earliest_date - reference_date).days
        projected_stock = stock - mean_demand * days_to_promise if days_to_promise >= 0 else None
        if projected_stock is not None and not math.isfinite(projected_stock):
            gaps.add("matched inventory SKU produces a projection outside the supported numeric range")
            continue
        cover_days = stock / mean_demand if mean_demand > 0 else None
        if cover_days is not None and not math.isfinite(cover_days):
            cover_days = None
            gaps.add("matched inventory SKU produces days of cover outside the supported numeric range")
        shortfall = max(0.0, -projected_stock) if projected_stock is not None else None
        if days_to_promise < 0:
            priority, reason = "critical", "first_po_promise_overdue"
            gaps.add("overdue PO requires a current confirmed physical ETA")
        elif mean_demand > 0 and stock <= 0:
            priority, reason = "critical", "stock_depleted_now"
        elif mean_demand > 0 and projected_stock is not None and projected_stock <= 0:
            priority, reason = "high", "possible_stockout_before_first_promised_receipt"
        elif days_to_promise <= 3:
            priority, reason = "medium", "first_receipt_due_soon"
        else:
            priority, reason = "monitor", "no_immediate_exception_under_assumptions"
        items.append({
            "item_id": sku,
            "priority": priority,
            "reason": reason,
            "first_promised_date": earliest_date.isoformat(),
            "days_to_first_promise": days_to_promise,
            "first_purchase_order_ids": sorted({str(row["purchase_order_id"]) for row in first_lines})[:20],
            "open_po_lines_for_sku": len(promises),
            "current_stock_units": stock,
            "mean_daily_demand_units": round(mean_demand, 4),
            "estimated_days_of_cover": round(cover_days, 2) if cover_days is not None else None,
            "projected_stock_before_first_promise_units": round(projected_stock, 4) if projected_stock is not None else None,
            "estimated_shortfall_units": round(shortfall, 4) if shortfall is not None else None,
            "source_rows": {
                "inventory": inventory.get("_provenance"),
                "first_purchase_orders": [row.get("_provenance") for row in first_lines[:20]],
            },
            "suggested_next_step": (
                "Confirm physical ETA, available stock and recovery plan with supplier/3PL; escalate impact to operations."
                if priority in {"critical", "high"}
                else "Confirm the promised receipt date and monitor stock coverage."
            ),
        })
    priority_order = {"critical": 0, "high": 1, "medium": 2, "monitor": 3}
    items.sort(key=lambda item: (priority_order[item["priority"]], item["days_to_first_promise"], item["item_id"]))
    inline = po_manifest.file_type == "rows" or inventory_manifest.file_type == "rows"
    if inline:
        gaps.add("verify conversation-supplied rows against the original files before taking action")
    result = {
        "method": "po_inventory_first_receipt_exposure_v1",
        "as_of": reference_date.isoformat(),
        "open_po_lines_assessed": open_lines,
        "inventory_skus_assessed": len(inventory_by_sku),
        "matched_skus_assessed": len(items),
        "skus_with_critical_or_high_priority": sum(item["priority"] in {"critical", "high"} for item in items),
        "skus_with_quantified_shortfall": sum(item["estimated_shortfall_units"] is not None for item in items),
        "items": items[:100],
        "items_truncated": max(0, len(items) - 100),
        "duplicate_inventory_skus": sorted(duplicate_skus)[:20],
        "warning": "This is a no-earlier-receipts, stable-average-demand scenario. A PO promise is not a confirmed physical ETA; reservations, QA holds, safety stock and expiry are not modelled. Shortfalls are per SKU and are not summed across potentially different units of measure.",
    }
    brief = build_decision_brief(
        question or "¿Qué pedidos debo seguir hoy porque el stock puede agotarse antes de la primera recepción prometida?",
        plan={"missing_inputs": sorted(gaps), "blocking_missing_inputs": bool(gaps)},
        calculations=[result],
        dataset_lineage=[_dataset_lineage(po_manifest, po_records), _dataset_lineage(inventory_manifest, inventory_records)],
        additional_assumptions=[
            "El cálculo usa demanda diaria media constante y supone que no hay otra recepción anterior a la primera fecha prometida registrada.",
            "La fecha prometida por el proveedor no demuestra la llegada física ni la liberación de calidad.",
            "No se incorporan reservas, caducidad, stock de seguridad ni stock bloqueado por calidad.",
            "El cruce exige un SKU idéntico y presupone un único ámbito de stock y la misma unidad para stock y demanda; verificar almacén y unidades antes de actuar.",
            "Los datos privados de ambos datasets no se incorporan al grafo público.",
        ],
        data_boundary="tenant_private_only",
    )
    return {
        "flow": "po_inventory_exposure",
        "dataset_ids": {"purchase_orders": po_manifest.dataset_id, "inventory": inventory_manifest.dataset_id},
        "data_boundary": "tenant_private_only",
        "result": result,
        "decision_brief": brief.model_dump(mode="json"),
    }


def _dataset_lineage(manifest: DatasetManifest, records: list[dict[str, Any]]) -> dict[str, Any]:
    inline_rows = manifest.file_type == "rows"
    uploaded_file = manifest.storage_medium == "memory" and not inline_rows
    return {
        "dataset_id": manifest.dataset_id,
        "dataset_type": manifest.dataset_type,
        "record_count": len(records),
        "created_at": manifest.created_at,
        "locator": "caller-supplied row indexes; original file not verified" if inline_rows else "uploaded file hash plus row/sheet provenance; business origin unconfirmed" if uploaded_file else "row/sheet provenance retained in the isolated workspace",
        "source_type": "conversation_supplied_unverified_rows" if inline_rows else "authenticated_uploaded_workspace_file" if uploaded_file else "authorized_workspace_dataset",
        "classification": "weak_signal" if inline_rows else "primary",
        "confidence": 0.25 if inline_rows else 0.8 if uploaded_file else 1.0,
        "review_status": "unverified_session_context" if inline_rows else "file_integrity_verified_business_origin_unconfirmed" if uploaded_file else "authorized_session_context",
    }


def _require_shared_private_boundary(*manifests: DatasetManifest) -> None:
    """Prevent even direct kernel callers from composing unrelated private sessions."""
    if len({item.tenant_id for item in manifests}) != 1:
        raise PermissionError("Private datasets cannot be combined across tenants")
    session_subjects = {item.subject_id for item in manifests if item.storage_class == "session"}
    if None in session_subjects or len(session_subjects) > 1:
        raise PermissionError("Private session datasets cannot be combined across subjects")


def _purchase_order_queue(records: list[dict[str, Any]], as_of: str | None) -> tuple[dict[str, Any], list[str]]:
    usable = [
        {
            "purchase_order_id": row.get("purchase_order_id"),
            "supplier": row.get("supplier"),
            "promised_date": row.get("promised_date"),
            "status": row.get("status"),
            "_provenance": row.get("_provenance"),
        }
        for row in records
        if row.get("purchase_order_id")
    ]
    gaps = []
    if not usable:
        return {"method": "purchase_order_exception_triage", "exceptions": [], "warning": "No usable purchase_order_id was mapped."}, ["purchase order id"]
    if any(not row.get("promised_date") for row in usable):
        gaps.append("promised date for every open PO")
    return prioritize_purchase_orders(usable, as_of), gaps


def _inventory_risk(records: list[dict[str, Any]]) -> tuple[dict[str, Any], list[str]]:
    items = []
    skipped = []
    for row in records:
        item_id = row.get("item_id")
        demand = _number_list(row.get("daily_demand"))
        lead_time = _number(row.get("lead_time_days"))
        current_stock = _number(row.get("current_stock"))
        if not item_id or not demand or lead_time is None:
            skipped.append(str(item_id or "unidentified_item"))
            continue
        policy = inventory_policy(demand, lead_time, current_stock=current_stock)
        items.append({"item_id": str(item_id), "provenance": row.get("_provenance"), **policy})
    items.sort(key=lambda item: item.get("reorder_point", 0) - (item.get("current_stock") or 0), reverse=True)
    gaps = ["daily demand history, lead time and current stock for every SKU"] if skipped else []
    return {
        "method": "per_sku_reorder_point_scenario",
        "items_assessed": len(items),
        "items_skipped": skipped,
        "items": items,
        "warning": "This is a replenishment scenario; MOQ, shelf-life, lead-time variability and supplier capacity must be reviewed separately.",
    }, gaps


def _three_pl_scorecard(records: list[dict[str, Any]]) -> tuple[dict[str, Any], list[str]]:
    orders = []
    inventory = []
    incidents = []
    for row in records:
        on_time, in_full = _boolean(row.get("on_time")), _boolean(row.get("in_full"))
        if row.get("on_time") not in (None, "") or row.get("in_full") not in (None, ""):
            orders.append({"on_time": on_time, "in_full": in_full, "_provenance": row.get("_provenance")})
        expected, counted = _number(row.get("expected_quantity")), _number(row.get("counted_quantity"))
        if row.get("expected_quantity") not in (None, "") or row.get("counted_quantity") not in (None, ""):
            inventory.append({"expected_quantity": expected, "counted_quantity": counted, "_provenance": row.get("_provenance")})
        if row.get("severity"):
            incidents.append({"severity": row.get("severity"), "_provenance": row.get("_provenance")})
    result = calculate_3pl_scorecard(orders, inventory, incidents)
    gaps = []
    if not orders:
        gaps.append("on-time and in-full flags for eligible orders")
    if not inventory:
        gaps.append("expected versus counted inventory records")
    if result["missing_data"]["orders_without_complete_otif_flags"]:
        gaps.append("some 3PL order rows lack complete on-time and in-full flags")
    if result["missing_data"]["inventory_records_without_reconcilable_counts"]:
        gaps.append("some 3PL inventory rows lack reconcilable expected and counted quantities")
    return result, gaps


def _number(value: Any) -> float | None:
    if value is None or value == "" or isinstance(value, bool):
        return None
    try:
        parsed = float(str(value).replace(",", "."))
        return parsed if math.isfinite(parsed) else None
    except (TypeError, ValueError):
        return None


def _number_list(value: Any) -> list[float]:
    if isinstance(value, list):
        raw = value
    elif isinstance(value, str):
        raw = value.replace(";", ",").split(",")
    else:
        return []
    values = [_number(item) for item in raw]
    if not values or any(item is None or item < 0 for item in values):
        return []
    return values


def _boolean(value: Any) -> bool | None:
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
