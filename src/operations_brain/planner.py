"""Deterministic first-pass planner for operational questions."""

from __future__ import annotations

from typing import Any

from .source_registry import SOURCE_REGISTRY as SOURCE_CATALOG


def plan_operation_query(question: str) -> dict[str, Any]:
    """Turn a free-text question into an inspectable research plan.

    This is intentionally conservative: it plans work and exposes missing
    inputs; it does not pretend that a keyword match is a conclusion.
    """
    normalized = question.strip().lower()
    if not normalized:
        raise ValueError("question must not be empty")

    intents: list[str] = []
    if any(term in normalized for term in ("china", "countryb", "country", "nearshor", "china+1", "china 1", "source")):
        intents.append("sourcing_and_footprint")
    if any(term in normalized for term in ("cost", "landed", "arancel", "tariff", "freight", "duty")):
        intents.append("landed_cost")
    if any(term in normalized for term in ("risk", "disruption", "port", "depend", "resilien")):
        intents.append("network_risk")
    if any(term in normalized for term in ("supplier", "vendor", "proveedor", "alternative", "alternativa")):
        intents.append("supplier_discovery")
    if any(term in normalized for term in ("inventory", "stock", "safety stock", "reorder", "demanda", "demand")):
        intents.append("inventory_management")
    if any(term in normalized for term in ("purchase order", "po ", "pedido", "order", "delivery", "entrega", "shipment")):
        intents.append("order_management")
    if any(term in normalized for term in ("shipment", "envío", "envio", "tracking", "transportista", "carrier", "consignment")):
        intents.append("shipment_visibility")
    if any(term in normalized for term in ("3pl", "warehouse", "almacen", "picking", "otif")):
        intents.append("3pl_management")
    if any(term in normalized for term in ("customs", "aduana", "import", "export", "incoterm", "hs code")):
        intents.append("trade_compliance")
    if any(term in normalized for term in ("incident", "incidencia", "delay", "retras", "temperature", "temperatura")):
        intents.append("incident_management")
    if not intents:
        intents.append("general_operational_research")

    sources: dict[str, str] = {}
    def add_source(source_id: str, role: str) -> None:
        # A source required for one intent cannot become supporting merely
        # because another intent also mentions it.
        if role == "required" or source_id not in sources:
            sources[source_id] = role

    methods = ["evidence_classification", "assumption_register", "human_review_gate"]
    missing_inputs: list[str] = []

    if "sourcing_and_footprint" in intents:
        add_source("un_comtrade", "required")
        add_source("eurostat", "supporting")
        add_source("unctad", "supporting")
        methods.extend(["supplier_alternatives", "country_route_comparison"])
        missing_inputs.extend(["product/category", "origin candidates", "destination", "required capability", "expected volume", "decision deadline"])
    if "landed_cost" in intents:
        add_source("wits_wto", "required")
        add_source("wto_timeseries", "supporting")
        methods.extend(["landed_cost_scenario", "sensitivity_analysis"])
        missing_inputs.extend(["product/category", "origin", "destination", "Incoterm", "freight mode", "duty basis", "quantity"])
    if "network_risk" in intents:
        if any(term in normalized for term in ("port", "lane", "maritime", "shipping", "country", "china", "countryb", "network", "nearshor")):
            add_source("unctad", "required")
        methods.extend(["graph_path_analysis", "disruption_propagation", "single_source_exposure"])
        missing_inputs.extend(["lead time", "acceptable service impact", "substitute capability"])
    if "supplier_discovery" in intents:
        add_source("gleif", "required")
        add_source("sec_edgar", "supporting")
        methods.extend(["entity_resolution", "evidence_coverage", "alternative_shortlist"])
        missing_inputs.extend(["supplier name", "quality requirements", "certifications", "minimum annual capacity"])
    if "inventory_management" in intents:
        methods.extend(["abc_xyz_classification", "reorder_point_scenario", "stockout_guardrail"])
        missing_inputs.extend(["daily demand history", "current stock", "lead time", "service level", "MOQ and shelf-life constraints"])
    if "order_management" in intents:
        methods.extend(["purchase_order_exception_triage", "milestone_follow_up"])
        missing_inputs.extend(["purchase order id", "promised date", "open quantity", "service impact"])
    if "shipment_visibility" in intents:
        methods.extend(["shipment_exception_triage", "tracking_event_review", "quality_escalation_guardrail"])
        missing_inputs.extend(["authorized shipment dataset", "shipment id", "promised delivery date", "current status", "last recorded milestone", "reported carrier ETA where available"])
    if "3pl_management" in intents:
        methods.extend(["otif_scorecard", "inventory_accuracy_reconciliation", "incident_review"])
        missing_inputs.extend(["on-time flag", "in-full flag", "counted versus expected stock", "incident severity"])
    if "trade_compliance" in intents:
        add_source("wits_wto", "required")
        add_source("wto_timeseries", "supporting")
        add_source("eurostat", "supporting")
        methods.extend(["document_checklist", "tariff_scenario", "hs_classification_human_validation"])
        missing_inputs.extend(["HS code", "origin", "destination", "Incoterm", "customs broker constraints"])
    if "incident_management" in intents:
        methods.extend(["incident_playbook", "impact_assessment", "root_cause_record"])
        missing_inputs.extend(["incident type", "event time", "affected SKU/order", "quality or compliance owner"])
    if "general_operational_research" in intents:
        missing_inputs.append("specific operational question")

    deduplicated_missing = list(dict.fromkeys(missing_inputs))
    return {
        "question": question,
        "intents": intents,
        "source_plan": [dict({"source_id": source_id, "evidence_role": sources[source_id]}, **SOURCE_CATALOG[source_id]) for source_id in sorted(sources)],
        "method_plan": list(dict.fromkeys(methods)),
        "workspace_handoff": {
            "tool": "run_workspace_operational_flow",
            "flow": "shipment_exceptions",
            "data_boundary": "tenant_private_only",
            "required_scopes": ["workspace.read", "scenario.run"],
        } if "shipment_visibility" in intents else None,
        "missing_inputs": deduplicated_missing,
        "output_contract": [
            "executive answer: yes/no/not yet",
            "facts versus company claims versus estimates",
            "scenario table with assumptions and units",
            "evidence links and freshness",
            "what would have to be true",
            "kill criteria and next human action",
        ],
        "status": "plan_only_human_review_required",
    }
