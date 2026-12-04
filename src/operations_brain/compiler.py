"""Decision Compiler: exact-entity retrieval, guarded research and gaps.

Compilation is read-only. Even when the caller opts into an official-source
query, the records remain transient. Only the separate research pipeline
stages snapshots for human review and promotion to the shared public graph.
"""

from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timedelta, timezone
from typing import Any

from .decision_brief import build_decision_brief
from .evidence_store import EvidenceStore
from .planner import plan_operation_query
from .public_graph import PublicEvidenceGraph
from .public_sources import PublicSourceService
from .reconciliation import EvidenceReconciler
from .research_pipeline import SOURCE_POLICY
from .research_planning import propose_public_queries


_MAX_SOURCE_REQUESTS = 3
_MAX_RESULT_RECORDS = 20
_MAX_RESULT_BYTES = 128 * 1024
_IDENTITY_REVIEW_FLAGS = frozenset({"search_name_differs_from_returned_legal_name", "returned_legal_name_missing"})
_INPUT_ALIASES: dict[str, tuple[str, ...]] = {
    "product/category": ("product_category", "category", "product"),
    "origin candidates": ("origin_candidates",),
    "required capability": ("required_capability", "capability"),
    "expected volume": ("expected_volume", "volume", "quantity"),
    "supplier name": ("supplier_name",),
    "daily demand history": ("daily_demand_history", "daily_demand"),
    "current stock": ("current_stock", "stock"),
    "purchase order id": ("purchase_order_id", "po_id"),
    "promised date": ("promised_date",),
    "open quantity": ("open_quantity",),
    "hs code": ("hs_code",),
    "affected sku/order": ("affected_sku", "affected_order", "sku", "purchase_order_id"),
}


class DecisionCompiler:
    def __init__(
        self,
        store: EvidenceStore,
        public_sources: PublicSourceService | None = None,
        reconciler: EvidenceReconciler | None = None,
        graph: PublicEvidenceGraph | None = None,
    ):
        self.store = store
        self.public_sources = public_sources or PublicSourceService()
        self.reconciler = reconciler or EvidenceReconciler()
        self.graph = graph

    def compile(
        self,
        question: str,
        context: dict[str, Any] | None = None,
        research_requests: list[dict[str, Any]] | None = None,
        *,
        auto_public_research: bool = False,
    ) -> dict[str, Any]:
        if context is not None and not isinstance(context, dict):
            raise ValueError("context must be an object")
        context = context or {}
        plan = plan_operation_query(question)
        entity_keys = _entity_keys(context)
        reviewed = self.graph.reviewed_claims_for_entities(entity_keys) if self.graph else []
        pending_updates = self.store.pending_updates_for_entities(entity_keys)
        reviewed = [
            {**claim, "review_flags": list(dict.fromkeys(
                list(claim.get("review_flags") or []) + ["newer_unreviewed_source_record"]
            ))}
            if any(
                update["entity_key"] == claim.get("entity_key")
                and update["source_id"] == claim.get("source_id")
                and _observed_later(update["observed_at"], claim.get("observed_at"))
                for update in pending_updates
            ) else claim
            for claim in reviewed
        ]
        reviewed_relations = self.graph.reviewed_relations_for_entities(entity_keys) if self.graph else []
        reviewed_relations = [
            {**edge, "freshness_status": (
                "pending_newer_record" if any(
                    update["entity_key"] == edge.get("from_node_id")
                    and update["source_id"] == edge.get("source_id")
                    and _observed_later(update["observed_at"], edge.get("observed_at"))
                    for update in pending_updates
                ) else "fresh" if _is_fresh(edge, str(edge.get("source_id"))) else "stale"
            )}
            for edge in reviewed_relations
        ]
        stored = self.store.claims_for_entities(entity_keys)
        proposals = propose_public_queries(plan["source_plan"], context)
        allowed_sources = {
            item["source_id"] for item in plan["source_plan"]
            if item.get("adapter_status") != "planned_no_adapter"
        }
        requests = _validate_research_requests(research_requests or [], allowed_sources)
        if (requests or auto_public_research) and context.get("public_query_consent") is not True:
            raise ValueError("Public research requires context.public_query_consent=true; never send private operational inputs to a public API")
        if auto_public_research:
            for proposal in proposals:
                if proposal["status"] != "ready" or len(requests) >= _MAX_SOURCE_REQUESTS:
                    continue
                candidate = {"source_id": proposal["source_id"], "parameters": proposal["parameters"]}
                if candidate not in requests:
                    requests.append(candidate)

        public_results: list[dict[str, Any]] = []
        source_errors: list[dict[str, Any]] = []
        live_claims: list[dict[str, Any]] = []
        for request in requests:
            try:
                raw = self.public_sources.query(request["source_id"], request["parameters"])
                if raw.get("source_id") != request["source_id"]:
                    raise ValueError("Public adapter returned a different source identifier")
                result = _bounded_result(raw)
                public_results.append(result)
                live_claims.extend(_transient_claims(result))
            except Exception as exc:  # a source failure is a gap, not an invented record
                source_errors.append({"source_id": request["source_id"], "error": f"{type(exc).__name__}: {str(exc)[:200]}"})

        all_claims = _deduplicate_claims(reviewed + stored + live_claims)
        coverage = _assess_coverage(plan, context, reviewed, stored + live_claims)
        reconciliation = self.reconciler.reconcile(all_claims) if all_claims else {
            "claims_received": 0,
            "fields_reconciled": 0,
            "conflicts": 0,
            "items": [],
            "warning": "No entity-specific evidence was available for reconciliation.",
        }
        brief_plan = {
            **plan,
            "missing_inputs": coverage["missing_business_inputs"],
            "blocking_missing_inputs": coverage["blocking_gaps"],
            "nonblocking_data_gaps": coverage["supporting_gaps"],
            "evidence_coverage_override": coverage["reviewed_source_coverage"],
        }
        decision_brief = build_decision_brief(
            question,
            plan=brief_plan,
            claims=all_claims,
            reconciliation=reconciliation,
            source_errors=source_errors,
            additional_assumptions=[
                "La evidencia pública aporta contexto; no valida por sí sola costes cotizados, capacidad, calidad o cumplimiento.",
                "Los registros consultados en vivo no entran en el grafo revisado hasta que un responsable los prepare y promueva.",
            ],
        )
        return {
            "question": question,
            "context": context,
            "plan": plan,
            "reviewed_graph_evidence": reviewed,
            "reviewed_graph_relations": reviewed_relations,
            "pending_public_updates": pending_updates,
            "stored_evidence": stored,
            "public_research": public_results,
            "source_coverage": coverage,
            "research_proposals": proposals,
            "reconciliation": reconciliation,
            "source_errors": source_errors,
            "decision_status": "not_yet" if decision_brief.status.value == "needs_evidence" else "human_review_required",
            "decision_brief": decision_brief.model_dump(mode="json"),
            "research_budget": {
                "max_source_requests": _MAX_SOURCE_REQUESTS,
                "requests_executed": len(requests),
                "automatic_promotion": False,
                "stored_during_compilation": False,
                "policy": "Only named adapters; explicit public-query consent; staging and promotion use separate permissions.",
            },
            "next_actions": _next_actions(coverage, proposals, source_errors),
            "disclosure": "The compiler structures evidence and scenarios; it does not approve suppliers or guarantee forecasts.",
        }


def _entity_keys(context: dict[str, Any]) -> list[str]:
    raw = context.get("entity_keys", context.get("entity_key", []))
    if isinstance(raw, str):
        raw = [raw]
    if not isinstance(raw, list) or len(raw) > 10 or any(not isinstance(item, str) or not 1 <= len(item) <= 128 for item in raw):
        raise ValueError("context.entity_keys must contain at most ten exact identifiers")
    return list(dict.fromkeys(raw))


def _validate_research_requests(requests: list[dict[str, Any]], allowed_sources: set[str]) -> list[dict[str, Any]]:
    if not isinstance(requests, list) or len(requests) > _MAX_SOURCE_REQUESTS:
        raise ValueError("Decision Compiler is limited to three public-source requests per run")
    normalized = []
    for request in requests:
        if not isinstance(request, dict):
            raise ValueError("research_requests must contain objects")
        source_id = request.get("source_id")
        if source_id not in allowed_sources:
            raise ValueError(f"Source is not enabled in the approved plan for this question: {source_id}")
        parameters = request.get("parameters", {})
        if not isinstance(parameters, dict):
            raise ValueError("research request parameters must be an object")
        normalized.append({"source_id": source_id, "parameters": parameters})
    return normalized


def _bounded_result(result: dict[str, Any]) -> dict[str, Any]:
    records = result.get("records", [])
    if not isinstance(records, list):
        raise ValueError("Public adapter did not return a list of records")
    bounded = {**result, "records": records[:_MAX_RESULT_RECORDS], "records_total": len(records)}
    if len(records) > _MAX_RESULT_RECORDS:
        bounded["warning"] = "Only the first 20 public records are shown in this brief; use the research workflow for the full bounded snapshot."
    if len(json.dumps(bounded, ensure_ascii=False, default=str).encode("utf-8")) > _MAX_RESULT_BYTES:
        raise ValueError("Public source result exceeds the compiler's 128 KiB response budget")
    return bounded


def _transient_claims(result: dict[str, Any]) -> list[dict[str, Any]]:
    source_id = str(result["source_id"])
    source_type = SOURCE_POLICY.get(source_id, {}).get("source_type", "public_signal")
    observed_at = str(result.get("retrieved_at") or datetime.now(timezone.utc).isoformat())
    claims = []
    for index, record in enumerate(result.get("records", [])):
        digest = hashlib.sha256(json.dumps(record, sort_keys=True, ensure_ascii=False, default=str).encode("utf-8")).hexdigest()[:16]
        claims.append({
            "claim_id": f"live:{source_id}:{digest}:{index}",
            "entity_key": f"source:{source_id}",
            "field": "unreviewed_record",
            "value": record,
            "source_id": source_id,
            "source_url": str(result["url"]),
            "source_type": source_type,
            "confidence": 0.5,
            "observed_at": observed_at,
            "review_status": "unreviewed_live_query",
            "locator": f"record:{index}",
        })
    return claims


def _assess_coverage(
    plan: dict[str, Any], context: dict[str, Any], reviewed: list[dict[str, Any]], unreviewed: list[dict[str, Any]],
) -> dict[str, Any]:
    missing_business = [label for label in plan["missing_inputs"] if not _has_input(label, context)]
    exact_keys = _entity_keys(context)
    sources = []
    reviewed_fresh = 0
    executable_sources = 0
    for item in plan["source_plan"]:
        source_id = item["source_id"]
        role = item.get("evidence_role", "required")
        applicable_keys = _applicable_entity_keys(source_id, exact_keys)
        covered_keys: set[str] = set()
        if item.get("adapter_status") == "planned_no_adapter":
            status = "adapter_unavailable"
        else:
            executable_sources += 1
            reviewed_items = [claim for claim in reviewed if claim.get("source_id") == source_id]
            fresh_items = [claim for claim in reviewed_items if _is_fresh(claim, source_id)]
            fully_usable = [claim for claim in fresh_items if
                            claim.get("classification") != "estimate"
                            and "historical_version" not in (claim.get("review_flags") or [])
                            and not _IDENTITY_REVIEW_FLAGS.intersection(claim.get("review_flags") or [])]
            covered_keys = {str(claim.get("entity_key")) for claim in fully_usable}
            if any("newer_unreviewed_source_record" in (claim.get("review_flags") or []) for claim in reviewed_items):
                status = "newer_candidate_awaiting_review"
            elif fully_usable:
                status = "partially_reviewed" if any(key not in covered_keys for key in applicable_keys) else "reviewed_fresh"
            elif any(_IDENTITY_REVIEW_FLAGS.intersection(claim.get("review_flags") or []) for claim in fresh_items):
                status = "reviewed_identity_unresolved"
            elif fresh_items and all(claim.get("classification") == "estimate" for claim in fresh_items):
                status = "reviewed_estimate_only"
            elif reviewed_items:
                status = "reviewed_stale"
            elif any(claim.get("source_id") == source_id for claim in unreviewed):
                status = "unreviewed_only"
            else:
                status = "missing"
        if status == "reviewed_fresh":
            reviewed_fresh += 1
        sources.append({
            "source_id": source_id,
            "evidence_role": role,
            "status": status,
            "applicable_entity_keys": applicable_keys,
            "covered_entity_keys": [key for key in applicable_keys if key in covered_keys],
            "missing_entity_keys": [key for key in applicable_keys if key not in covered_keys],
        })
    blocking = list(missing_business)
    required_sources = [item for item in sources if item["evidence_role"] == "required"]
    if required_sources and not any(item["status"] == "reviewed_fresh" for item in required_sources):
        blocking.append("No fresh, reviewed public evidence is linked to the specified exact entities")
    supporting_gaps = []
    for item in sources:
        if item["status"] != "reviewed_fresh":
            gap = f"Planned public source {item['source_id']} is {item['status']}; resolve or explicitly revise the source plan"
            if item["status"] == "partially_reviewed":
                gap += f"; missing exact entities: {', '.join(item['missing_entity_keys'])}"
            (blocking if item["evidence_role"] == "required" else supporting_gaps).append(gap)
    if any(item["status"] == "reviewed_identity_unresolved" for item in required_sources):
        blocking.append("Confirm that the returned LEI and legal name belong to the intended supplier; the name search was non-exact")
    if any(item["status"] == "reviewed_estimate_only" for item in required_sources):
        blocking.append("Only reviewed estimates are linked for at least one source; find a reported observation or validate the estimate's method")
    if any(item["status"] == "newer_candidate_awaiting_review" for item in required_sources):
        blocking.append("A newer public-source record is staged for an exact entity; review the update before relying on the previous graph fact")
    coverage = round(reviewed_fresh / len(sources), 3) if sources else 0.0
    return {
        "entity_keys_checked": exact_keys,
        "source_status": sources,
        "reviewed_source_coverage": coverage,
        "planned_source_count": len(sources),
        "executable_source_count": executable_sources,
        "reviewed_claim_count": len(reviewed),
        "unreviewed_claim_count": len(unreviewed),
        "missing_business_inputs": missing_business,
        "blocking_gaps": blocking,
        "supporting_gaps": supporting_gaps,
        "method": "Fresh reviewed sources covering every applicable exact entity divided by all planned sources, including unavailable adapters.",
    }


def _applicable_entity_keys(source_id: str, exact_keys: list[str]) -> list[str]:
    """Only compare entities whose graph IDs belong to this source's schema."""
    if source_id == "gleif":
        prefix = "lei:"
    elif source_id == "sec_edgar":
        prefix = "sec_filing:"
    else:
        prefix = f"public_observation:{source_id}:"
    return [key for key in exact_keys if key.startswith(prefix)]


def _has_input(label: str, context: dict[str, Any]) -> bool:
    normalized = re.sub(r"[^a-z0-9]+", "_", label.lower()).strip("_")
    aliases = (normalized, *_INPUT_ALIASES.get(label.lower(), ()))
    return any(key in context and context[key] not in (None, "", [], {}) for key in aliases)


def _is_fresh(claim: dict[str, Any], source_id: str) -> bool:
    try:
        if "newer_unreviewed_source_record" in (claim.get("review_flags") or []):
            return False
        now = datetime.now(timezone.utc)
        observed = datetime.fromisoformat(str(claim["observed_at"]).replace("Z", "+00:00"))
        if observed.tzinfo is None:
            return False
        observed = observed.astimezone(timezone.utc)
        if observed > now + timedelta(minutes=5):
            return False
        hours = int(SOURCE_POLICY.get(source_id, {}).get("freshness_hours", 24 * 30))
        if observed + timedelta(hours=hours) < now:
            return False
        valid_until = claim.get("valid_until")
        if valid_until:
            expiry = datetime.fromisoformat(str(valid_until).replace("Z", "+00:00"))
            if expiry.tzinfo is None or expiry.astimezone(timezone.utc) < now:
                return False
        return True
    except (KeyError, TypeError, ValueError, OverflowError):
        return False


def _observed_later(candidate_at: Any, reviewed_at: Any) -> bool:
    try:
        candidate = datetime.fromisoformat(str(candidate_at).replace("Z", "+00:00"))
        reviewed = datetime.fromisoformat(str(reviewed_at).replace("Z", "+00:00"))
        return candidate.tzinfo is not None and reviewed.tzinfo is not None and candidate > reviewed
    except (TypeError, ValueError, OverflowError):
        return False


def _deduplicate_claims(claims: list[dict[str, Any]]) -> list[dict[str, Any]]:
    output = []
    seen = set()
    for claim in claims:
        key = str(claim.get("claim_id") or f"{claim.get('source_id')}:{claim.get('entity_key')}:{claim.get('field')}")
        if key not in seen:
            seen.add(key)
            output.append(claim)
    return output


def _next_actions(coverage: dict[str, Any], proposals: list[dict[str, Any]], errors: list[dict[str, Any]]) -> list[str]:
    actions = []
    if coverage["missing_business_inputs"]:
        actions.append(f"Collect missing inputs: {', '.join(coverage['missing_business_inputs'][:5])}.")
    for source in coverage["source_status"]:
        missing_entities = source.get("missing_entity_keys") or []
        if missing_entities:
            actions.append(
                f"Check and review {source['source_id']} evidence for these exact entities: "
                f"{', '.join(missing_entities)}; source status is {source['status']}."
            )
    if any(item["status"] == "ready" for item in proposals):
        actions.append("With permission, query the named public sources and stage relevant records for review.")
    if any(item["status"] in {"unreviewed_only", "reviewed_stale", "missing", "partially_reviewed"} for item in coverage["source_status"]):
        actions.append("Review or refresh records for each relevant entity; live, missing or stale results do not establish a current graph fact.")
    if any(item["status"] == "adapter_unavailable" for item in coverage["source_status"]):
        actions.append("Choose a verified alternative source or implement the unavailable adapter before relying on this part of the plan.")
    if any(item["status"] == "newer_candidate_awaiting_review" for item in coverage["source_status"]):
        actions.append("Review the staged public update before reusing the prior graph observation.")
    if any(item["status"] == "reviewed_identity_unresolved" for item in coverage["source_status"]):
        actions.append("Confirm the intended supplier's exact legal name and LEI before reusing the registry record.")
    if any(item["status"] == "reviewed_estimate_only" for item in coverage["source_status"]):
        actions.append("Validate the estimation method or find a reported observation before treating the figure as observed.")
    if errors:
        actions.append("Resolve source errors and keep them as explicit evidence gaps.")
    actions.append("Validate conclusions, calculations and kill criteria with an operations specialist.")
    return actions
