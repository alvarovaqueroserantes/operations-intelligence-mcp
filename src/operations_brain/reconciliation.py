"""Evidence weighting and contradiction detection."""

from __future__ import annotations

from collections import defaultdict
import json
from typing import Any


SOURCE_WEIGHTS = {
    "official_registry": 0.95,
    "official_statistic": 0.95,
    "official_filing": 0.90,
    "regulatory_filing": 0.90,
    "academic_paper": 0.85,
    "company_claim": 0.55,
    "news_report": 0.50,
    "public_signal": 0.40,
    "estimate": 0.25,
    "hypothesis": 0.10,
}


class EvidenceReconciler:
    def reconcile(self, claims: list[dict[str, Any]]) -> dict[str, Any]:
        grouped: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
        for claim in claims:
            key = (str(claim.get("entity_key", "")), str(claim.get("field", "")))
            if not key[0] or not key[1]:
                continue
            weight = SOURCE_WEIGHTS.get(str(claim.get("source_type", claim.get("claim_type", "public_signal"))), 0.30)
            if str(claim.get("classification") or "").lower() == "estimate":
                weight *= 0.7
            review_status = str(claim.get("review_status") or "").lower()
            if review_status in {"unreviewed", "unreviewed_live_query", "staged"}:
                weight *= 0.25
            item = dict(claim)
            item["evidence_score"] = round(weight * float(claim.get("confidence", 0.5)), 4)
            item["review_rank"] = 1 if review_status in {"promoted", "reviewed", "authorized_session_context"} else 0
            grouped[key].append(item)

        reconciled = []
        for (entity_key, field), candidates in grouped.items():
            candidates.sort(key=lambda item: (item["review_rank"], item["evidence_score"]), reverse=True)
            current = [item for item in candidates if "historical_version" not in (item.get("review_flags") or [])]
            conflicting_attributes = _conflicting_attributes(field, current)
            conflict = bool(conflicting_attributes)
            reconciled.append({
                "entity_key": entity_key,
                "field": field,
                "selected": current[0] if current else None,
                "candidates": candidates,
                "has_conflict": conflict,
                "conflicting_attributes": conflicting_attributes,
                "status": "conflict_needs_review" if conflict else (
                    "historical_only_needs_review" if not current else
                    "provisional" if current[0]["review_rank"] else "unreviewed_needs_review"
                ),
            })
        return {
            "claims_received": len(claims),
            "fields_reconciled": len(reconciled),
            "conflicts": sum(1 for item in reconciled if item["has_conflict"]),
            "items": reconciled,
            "warning": "Source weights prioritize review; only overlapping attributes are compared in reviewed records. Historical versions remain auditable, not current facts.",
        }


def _conflicting_attributes(field: str, current: list[dict[str, Any]]) -> list[str]:
    """Compare overlapping reported attributes, not whole complementary records."""
    if field != "reviewed_record" or not all(
        isinstance(item.get("value"), dict) and isinstance(item["value"].get("attributes"), dict)
        for item in current
    ):
        values = {_canonical(item.get("value")) for item in current}
        return [field] if len(values) > 1 else []

    values_by_attribute: dict[str, set[str]] = defaultdict(set)
    for item in current:
        value = item["value"]
        name = value.get("name")
        if name not in (None, ""):
            values_by_attribute["name"].add(_canonical(name))
        for key, reported in value["attributes"].items():
            if reported is not None:
                values_by_attribute[f"attributes.{key}"].add(_canonical(reported))
    return sorted(key for key, values in values_by_attribute.items() if len(values) > 1)


def _canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=False, default=str)
