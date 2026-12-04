from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class Evidence:
    evidence_id: str
    source_url: str
    source_type: str
    retrieved_at: str
    evidence_span: str
    confidence: float = 0.5


@dataclass
class Node:
    node_id: str
    node_type: str
    name: str
    attributes: dict[str, Any] = field(default_factory=dict)
    evidence_ids: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class Edge:
    source: str
    relation: str
    target: str
    attributes: dict[str, Any] = field(default_factory=dict)
    evidence_ids: tuple[str, ...] = ()


@dataclass
class EvidenceGraph:
    nodes: dict[str, Node]
    edges: list[Edge]
    evidence: dict[str, Evidence]

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "EvidenceGraph":
        nodes = {
            row["node_id"]: Node(
                node_id=row["node_id"],
                node_type=row["node_type"],
                name=row["name"],
                attributes=row.get("attributes", {}),
                evidence_ids=row.get("evidence_ids", []),
            )
            for row in payload.get("nodes", [])
        }
        edges = [
            Edge(
                source=row["source"],
                relation=row["relation"],
                target=row["target"],
                attributes=row.get("attributes", {}),
                evidence_ids=tuple(row.get("evidence_ids", [])),
            )
            for row in payload.get("edges", [])
        ]
        evidence = {
            row["evidence_id"]: Evidence(
                evidence_id=row["evidence_id"],
                source_url=row["source_url"],
                source_type=row["source_type"],
                retrieved_at=row["retrieved_at"],
                evidence_span=row["evidence_span"],
                confidence=float(row.get("confidence", 0.5)),
            )
            for row in payload.get("evidence", [])
        }
        return cls(nodes=nodes, edges=edges, evidence=evidence)

    def outgoing(self, node_id: str, relations: set[str] | None = None) -> list[Edge]:
        return [
            edge
            for edge in self.edges
            if edge.source == node_id and (relations is None or edge.relation in relations)
        ]

