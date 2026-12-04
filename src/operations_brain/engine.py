from __future__ import annotations

import json
from collections import deque
from pathlib import Path
from typing import Any

from .decision_kernels import landed_cost
from .models import EvidenceGraph


def hhi(shares: list[float]) -> float:
    """Herfindahl-Hirschman Index using shares expressed as decimals."""
    if not shares:
        return 0.0
    total = sum(shares)
    if total <= 0:
        return 0.0
    normalized = [share / total for share in shares]
    return round(sum(share * share for share in normalized), 4)


class OperationalBrain:
    def __init__(self, graph: EvidenceGraph):
        self.graph = graph

    @classmethod
    def from_json(cls, path: str | Path) -> "OperationalBrain":
        payload = json.loads(Path(path).read_text(encoding="utf-8"))
        return cls(EvidenceGraph.from_dict(payload))

    def supplier_profile(self, supplier_id: str) -> dict[str, Any]:
        node = self.graph.nodes.get(supplier_id)
        if node is None:
            raise KeyError(f"Unknown node: {supplier_id}")
        evidence = [self.graph.evidence[eid].__dict__ for eid in node.evidence_ids if eid in self.graph.evidence]
        capabilities = [
            edge.target
            for edge in self.graph.outgoing(supplier_id, {"has_capability"})
            if edge.target in self.graph.nodes
        ]
        return {
            "supplier_id": node.node_id,
            "name": node.name,
            "type": node.node_type,
            "attributes": node.attributes,
            "capabilities": [self.graph.nodes[item].name for item in capabilities],
            "evidence": evidence,
        }

    def evidence_coverage(self, entity_id: str, required_fields: list[str] | None = None) -> dict[str, Any]:
        node = self.graph.nodes.get(entity_id)
        if node is None:
            raise KeyError(f"Unknown node: {entity_id}")
        required = required_fields or ["legal_name", "country", "capability", "site"]
        present = [field for field in required if node.attributes.get(field)]
        supported = bool(node.evidence_ids)
        coverage = len(present) / len(required) if required else 1.0
        return {
            "entity_id": entity_id,
            "required_fields": required,
            "present_fields": present,
            "field_coverage": round(coverage, 3),
            "has_source_evidence": supported,
            "evidence_count": len(node.evidence_ids),
            "status": "ready_for_review" if supported and coverage >= 0.75 else "needs_validation",
        }

    def calculate_landed_cost(self, scenario: dict[str, Any]) -> dict[str, Any]:
        return {**landed_cost(scenario), "is_scenario": True}

    def simulate_disruption(self, node_id: str, horizon_days: int = 30) -> dict[str, Any]:
        if node_id not in self.graph.nodes:
            raise KeyError(f"Unknown node: {node_id}")
        if horizon_days <= 0:
            raise ValueError("horizon_days must be greater than zero")
        queue = deque([(node_id, 0, 1.0, [node_id])])
        seen: dict[str, float] = {node_id: 1.0}
        paths: dict[str, list[str]] = {node_id: [node_id]}
        allowed = {"supplies_to", "shipped_through", "depends_on"}
        while queue:
            current, depth, score, path = queue.popleft()
            for edge in self.graph.outgoing(current, allowed):
                next_score = round(score * float(edge.attributes.get("transmission", 0.65)), 4)
                if next_score <= 0.05 or next_score <= seen.get(edge.target, 0):
                    continue
                seen[edge.target] = next_score
                paths[edge.target] = path + [edge.target]
                queue.append((edge.target, depth + 1, next_score, path + [edge.target]))
        affected = [
            {
                "node_id": item,
                "name": self.graph.nodes[item].name,
                "impact_score": value,
                "path": paths[item],
                "depth": len(paths[item]) - 1,
            }
            for item, value in sorted(seen.items(), key=lambda pair: pair[1], reverse=True)
            if item != node_id
        ]
        return {
            "origin": {"node_id": node_id, "name": self.graph.nodes[node_id].name},
            "horizon_days": horizon_days,
            "method": "evidence_graph_bfs_with_edge_transmission",
            "affected": affected,
            "warning": "Scenario propagation, not a probabilistic forecast. Validate paths with operations data.",
        }

    def find_alternatives(self, capability: str, exclude_country: str | None = None) -> list[dict[str, Any]]:
        capability_lower = capability.lower()
        results = []
        for node in self.graph.nodes.values():
            if node.node_type != "supplier":
                continue
            country = str(node.attributes.get("country", ""))
            if exclude_country and country.lower() == exclude_country.lower():
                continue
            matched = capability_lower in str(node.attributes.get("capability", "")).lower()
            if not matched:
                matched = any(
                    capability_lower in self.graph.nodes[edge.target].name.lower()
                    for edge in self.graph.outgoing(node.node_id, {"has_capability"})
                    if edge.target in self.graph.nodes
                )
            if matched:
                coverage = self.evidence_coverage(node.node_id)["field_coverage"]
                results.append({
                    "supplier_id": node.node_id,
                    "name": node.name,
                    "country": country,
                    "evidence_coverage": coverage,
                    "status": "shortlist_for_validation",
                })
        return sorted(results, key=lambda row: row["evidence_coverage"], reverse=True)

    def analyze_sourcing_case(
        self,
        capability: str,
        scenarios_by_supplier: dict[str, dict[str, Any]] | None = None,
        exclude_country: str | None = None,
    ) -> dict[str, Any]:
        """Create an auditable shortlist from alternatives, cost and evidence."""
        scenarios_by_supplier = scenarios_by_supplier or {}
        alternatives = self.find_alternatives(capability, exclude_country)
        candidates = []
        for candidate in alternatives:
            supplier_id = candidate["supplier_id"]
            row = dict(candidate)
            row["evidence"] = self.evidence_coverage(supplier_id)
            scenario = scenarios_by_supplier.get(supplier_id)
            if scenario is None:
                row["landed_cost"] = None
                row["cost_status"] = "missing_scenario"
            else:
                row["landed_cost"] = self.calculate_landed_cost(scenario)
                row["cost_status"] = "scenario_only"
            candidates.append(row)
        candidates.sort(
            key=lambda row: (
                row["landed_cost"] is None,
                row["landed_cost"]["unit_landed_cost"] if row["landed_cost"] else float("inf"),
                -row["evidence_coverage"],
            )
        )
        return {
            "capability": capability,
            "exclude_country": exclude_country,
            "candidates": candidates,
            "decision_status": "human_review_required",
            "method": "alternatives_plus_landed_cost_plus_evidence_coverage",
            "warning": "Public evidence and scenarios are decision support, not supplier approval.",
        }
