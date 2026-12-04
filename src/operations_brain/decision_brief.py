"""Build the auditable Decision Brief returned by every decision flow."""

from __future__ import annotations

from typing import Any, Iterable, Literal

from .contracts import (
    ClaimClassification,
    DecisionBrief,
    DecisionStatus,
    EvidenceClaim,
    OperationalAction,
)


_CLASSIFICATION_BY_SOURCE_TYPE = {
    "official_registry": ClaimClassification.OFFICIAL,
    "official_statistic": ClaimClassification.OFFICIAL,
    "official_filing": ClaimClassification.OFFICIAL,
    "official": ClaimClassification.OFFICIAL,
    "primary": ClaimClassification.PRIMARY,
    "company_claim": ClaimClassification.CORPORATE_CLAIM,
    "corporate_claim": ClaimClassification.CORPORATE_CLAIM,
    "secondary": ClaimClassification.SECONDARY,
    "estimate": ClaimClassification.ESTIMATE,
    "hypothesis": ClaimClassification.HYPOTHESIS,
    "weak_signal": ClaimClassification.WEAK_SIGNAL,
}


def build_decision_brief(
    question: str,
    *,
    plan: dict[str, Any] | None = None,
    claims: Iterable[dict[str, Any]] = (),
    reconciliation: dict[str, Any] | None = None,
    calculations: Iterable[dict[str, Any]] = (),
    source_errors: Iterable[dict[str, Any]] = (),
    additional_assumptions: Iterable[str] = (),
    dataset_lineage: Iterable[dict[str, Any]] = (),
    data_boundary: Literal["public_evidence_and_authorized_session_context", "tenant_private_only"] = (
        "public_evidence_and_authorized_session_context"
    ),
) -> DecisionBrief:
    """Create a conservative brief; it never grants an automatic approval."""
    reconciliation = reconciliation or {}
    conflicts = [item for item in reconciliation.get("items", []) if item.get("has_conflict")]
    conflicted_keys = {(item["entity_key"], item["field"]) for item in conflicts}
    normalized_claims = [
        _normalize_claim({
            **claim,
            "review_flags": list(dict.fromkeys([*(claim.get("review_flags") or []), "conflict_needs_review"])),
        } if (claim.get("entity_key"), claim.get("field")) in conflicted_keys else claim)
        for claim in claims
    ]
    lineage_claims = [_lineage_to_claim(item) for item in dataset_lineage]
    all_claims = normalized_claims + lineage_claims
    plan = plan or {}
    missing_inputs = list(dict.fromkeys(str(item) for item in plan.get("missing_inputs", []) if str(item).strip()))
    blocking_gaps = plan.get("blocking_missing_inputs", [])
    if isinstance(blocking_gaps, bool):
        blocking_gaps = missing_inputs if blocking_gaps else []
    elif not isinstance(blocking_gaps, (list, tuple)):
        blocking_gaps = []
    supporting_gaps = plan.get("nonblocking_data_gaps", [])
    if not isinstance(supporting_gaps, (list, tuple)):
        supporting_gaps = []
    source_errors = list(source_errors)
    calculation_list = [_compact_calculation(item) for item in calculations]
    conflict_gaps = [
        f"Resolve conflicting evidence for {item['entity_key']} / {item['field']}: {', '.join(item.get('conflicting_attributes') or [])}"
        for item in conflicts
    ]

    if not all_claims and not calculation_list:
        status = DecisionStatus.NEEDS_EVIDENCE
        summary = "No hay evidencia ni cálculo suficiente para responder de forma fiable; primero hay que cerrar los huecos identificados."
    elif source_errors:
        status = DecisionStatus.NEEDS_EVIDENCE
        summary = "La investigación ha producido resultados parciales, pero existen errores de fuente que impiden cerrar la decisión."
    elif conflicts:
        status = DecisionStatus.NEEDS_EVIDENCE
        summary = "Hay fuentes o registros contradictorios sin resolver; no se puede cerrar la decisión hasta revisarlos."
    elif blocking_gaps:
        status = DecisionStatus.NEEDS_EVIDENCE
        summary = "Los cálculos sirven para explorar el escenario, pero falta verificar los datos de origen antes de utilizarlos para decidir."
    else:
        status = DecisionStatus.HUMAN_REVIEW_REQUIRED
        summary = "La evidencia y los cálculos disponibles estructuran la decisión, pero requieren validación humana antes de aprobar una acción operativa o comercial."

    grouped = _group_claims(all_claims)
    coverage_denominator = max(1, len(plan.get("source_plan", [])) or len(all_claims))
    coverage = min(1.0, round(len(all_claims) / coverage_denominator, 3)) if all_claims else 0.0
    if isinstance(plan.get("evidence_coverage_override"), (int, float)):
        coverage = max(0.0, min(1.0, float(plan["evidence_coverage_override"])))
    actions = _actions(status, missing_inputs, source_errors, conflicts)
    assumptions = list(dict.fromkeys(str(item) for item in additional_assumptions if str(item).strip()))
    if calculation_list:
        assumptions.append("Los cálculos son escenarios reproducibles; sus inputs deben validarse antes de utilizarlos como compromiso operativo.")

    return DecisionBrief(
        question=question,
        status=status,
        executive_summary=summary,
        facts=grouped[ClaimClassification.OFFICIAL] + grouped[ClaimClassification.PRIMARY],
        corporate_claims=grouped[ClaimClassification.CORPORATE_CLAIM],
        estimates=grouped[ClaimClassification.ESTIMATE],
        hypotheses=grouped[ClaimClassification.HYPOTHESIS],
        weak_signals=grouped[ClaimClassification.SECONDARY] + grouped[ClaimClassification.WEAK_SIGNAL],
        conflicts=conflicts,
        calculations=calculation_list,
        assumptions=list(dict.fromkeys(assumptions)),
        data_gaps=list(dict.fromkeys(missing_inputs + [str(item) for item in blocking_gaps] + [str(item) for item in supporting_gaps] + conflict_gaps + [str(item.get("error", "source_error")) for item in source_errors])),
        actions=actions,
        what_would_have_to_be_true=[
            f"Debe validarse: {item}." for item in list(dict.fromkeys(missing_inputs + [str(item) for item in blocking_gaps] + conflict_gaps))[:6]
        ] or ["Un responsable operativo debe validar fuentes, supuestos y restricciones antes de ejecutar una acción."],
        kill_criteria=_kill_criteria(plan, source_errors, calculation_list, conflicts),
        evidence_coverage=coverage,
        data_boundary=data_boundary,
    )


def _normalize_claim(value: dict[str, Any]) -> EvidenceClaim:
    source_type = str(value.get("source_type") or value.get("claim_type") or "weak_signal")
    classification = _CLASSIFICATION_BY_SOURCE_TYPE.get(
        str(value.get("classification") or source_type).lower(),
        ClaimClassification.WEAK_SIGNAL,
    )
    if str(value.get("review_status") or "").lower() in {"unreviewed", "unreviewed_live_query", "staged"}:
        classification = ClaimClassification.WEAK_SIGNAL
    if {"search_name_differs_from_returned_legal_name", "returned_legal_name_missing", "historical_version", "conflict_needs_review"}.intersection(value.get("review_flags") or []):
        classification = ClaimClassification.WEAK_SIGNAL
    return EvidenceClaim(
        claim_id=str(value.get("claim_id") or f"claim:{value.get('source_id', 'unknown')}:{value.get('field', 'record')}"),
        entity_key=str(value.get("entity_key") or "unknown"),
        field=str(value.get("field") or "record"),
        value=value.get("value"),
        classification=classification,
        source_id=str(value.get("source_id") or "unknown"),
        source_url=str(value.get("source_url") or "about:blank"),
        source_type=source_type,
        confidence=float(value.get("confidence", 0.5)),
        observed_at=str(value.get("observed_at") or value.get("retrieved_at") or "unknown"),
        retrieved_at=value.get("retrieved_at"),
        valid_until=value.get("valid_until"),
        review_status=str(value.get("review_status") or "unreviewed"),
        review_flags=list(value.get("review_flags") or []),
        snapshot_id=value.get("snapshot_id"),
        locator=value.get("locator"),
    )


def _lineage_to_claim(item: dict[str, Any]) -> EvidenceClaim:
    dataset_id = str(item.get("dataset_id") or "session")
    classification = ClaimClassification(str(item.get("classification") or "primary"))
    return EvidenceClaim(
        claim_id=f"lineage:{dataset_id}:{item.get('record_count', 0)}",
        entity_key=f"dataset:{dataset_id}",
        field="authorized_operational_data",
        value={"record_count": item.get("record_count", 0), "dataset_type": item.get("dataset_type", "unclassified")},
        classification=classification,
        source_id=f"workspace:{dataset_id}",
        source_url=f"workspace://{dataset_id}",
        source_type=str(item.get("source_type") or "authorized_workspace_dataset"),
        confidence=float(item.get("confidence", 1.0)),
        observed_at=str(item.get("created_at") or "session"),
        review_status=str(item.get("review_status") or "authorized_session_context"),
        locator=item.get("locator"),
    )


def _group_claims(claims: Iterable[EvidenceClaim]) -> dict[ClaimClassification, list[EvidenceClaim]]:
    grouped = {classification: [] for classification in ClaimClassification}
    for claim in claims:
        grouped[claim.classification].append(claim)
    return grouped


def _compact_calculation(value: dict[str, Any]) -> dict[str, Any]:
    return {str(key): item for key, item in value.items() if key not in {"raw_records", "records"}}


def _actions(
    status: DecisionStatus,
    missing_inputs: list[str],
    source_errors: list[dict[str, Any]],
    conflicts: list[dict[str, Any]],
) -> list[OperationalAction]:
    actions: list[OperationalAction] = []
    if missing_inputs:
        actions.append(OperationalAction(
            action=f"Recopilar y validar los inputs prioritarios: {', '.join(missing_inputs[:3])}.",
            urgency="now",
        ))
    if source_errors:
        actions.append(OperationalAction(
            action="Resolver los errores de fuente y conservarlos como huecos explícitos antes de reutilizar la conclusión.",
            owner="evidence_reviewer",
            urgency="now",
        ))
    if conflicts:
        actions.append(OperationalAction(
            action="Revisar las afirmaciones en conflicto y registrar qué fuente prevalece y por qué.",
            owner="evidence_reviewer",
            urgency="this_week",
        ))
    actions.append(OperationalAction(
        action="Validar la recomendación con el responsable operativo antes de aprobar proveedores, pedidos o cambios de proceso.",
        urgency="now" if status == DecisionStatus.NEEDS_EVIDENCE else "this_week",
    ))
    return actions


def _kill_criteria(
    plan: dict[str, Any], source_errors: list[dict[str, Any]], calculations: list[dict[str, Any]], conflicts: list[dict[str, Any]],
) -> list[str]:
    criteria = [
        "No convertir este brief en una aprobación de proveedor, pedido o cambio operativo sin revisión humana documentada.",
    ]
    if plan.get("source_plan"):
        criteria.append("Detener la decisión si las fuentes requeridas no son verificables, están caducadas o son contradictorias sin resolución.")
    if source_errors:
        criteria.append("Detener la decisión mientras exista un error no resuelto en una fuente crítica.")
    if conflicts:
        criteria.append("Detener la decisión mientras existan afirmaciones actuales contradictorias sin revisión documentada.")
    cost_methods = {"landed_cost", "landed_cost_sensitivity", "sourcing_case", "compare_sourcing_options"}
    if any(
        str(item.get("method", "")) in cost_methods or "unit_landed_cost" in item or "purchase_basis" in item
        for item in calculations
    ):
        criteria.append("No recomendar una alternativa de coste si los supuestos de flete, arancel, Incoterm, volumen o calidad no han sido validados.")
    return criteria
