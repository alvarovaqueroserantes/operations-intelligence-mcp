"""Versioned graph for globally sourced public evidence.

This store intentionally contains only public, source-backed records.  It is
not a memory of user conversations and is not an ERP or customer database.
Records reach this graph only after they have been staged and explicitly
promoted by the research workflow.
"""

from __future__ import annotations

import json
import re
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit


_RELATION_TYPES = {
    "legal_address_in_country": ("gleif", "country_iso2:", r"[A-Z]{2}", "country", "ISO 3166-1 "),
    "trade_reporter_area": ("un_comtrade", "area_m49:", r"[0-9]{3}", "geographic_area", "UN M49 "),
    "trade_partner_area": ("un_comtrade", "area_m49:", r"[0-9]{3}", "geographic_area", "UN M49 "),
}
_REVIEW_FLAGS = frozenset({
    "search_name_differs_from_returned_legal_name", "returned_legal_name_missing",
    "source_marks_record_not_reported", "reporting_status_not_supplied",
    "aggregate_not_supplier_level", "isQtyEstimated_true", "isNetWgtEstimated_true",
    "isAltQtyEstimated_true", "client_supplied_search_capture", "external_text_untrusted",
    "legacy_provenance_incomplete",
})
_CLASSIFICATIONS = frozenset({
    "official", "primary", "corporate_claim", "secondary", "estimate", "hypothesis", "weak_signal",
})


class PublicEvidenceGraph:
    """Small local SQLite graph for public evidence only.

    Nodes, source-bound evidence and edges share the local SQLite database with
    the evidence store. A legacy JSON snapshot can be imported once at startup;
    it is never written after migration. The promotion contract stays portable
    so a later graph database can replace this adapter without changing tools.
    """

    def __init__(self, path: str | Path, *, legacy_json_path: str | Path | None = None):
        self.path = Path(path)
        self.legacy_json_path = Path(legacy_json_path) if legacy_json_path else None
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if self.legacy_json_path:
            self.legacy_json_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path, timeout=30)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA busy_timeout = 30000")
        return connection

    @contextmanager
    def _db(self):
        connection = self._connect()
        try:
            yield connection
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def _init_schema(self) -> None:
        with self._db() as db:
            db.executescript(
                """
                CREATE TABLE IF NOT EXISTS public_graph_metadata (
                    singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
                    schema_version TEXT NOT NULL,
                    graph_kind TEXT NOT NULL,
                    revision INTEGER NOT NULL,
                    updated_at TEXT,
                    data_boundary TEXT NOT NULL,
                    last_promotion_count INTEGER NOT NULL DEFAULT 0
                );
                CREATE TABLE IF NOT EXISTS public_graph_nodes (
                    node_id TEXT PRIMARY KEY,
                    node_type TEXT NOT NULL,
                    name TEXT NOT NULL,
                    attributes_json TEXT NOT NULL,
                    evidence_ids_json TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_public_graph_node_type
                    ON public_graph_nodes(node_type);
                CREATE TABLE IF NOT EXISTS public_graph_evidence (
                    evidence_id TEXT PRIMARY KEY,
                    subject_node_id TEXT NOT NULL,
                    source_id TEXT NOT NULL,
                    source_url TEXT NOT NULL,
                    source_type TEXT NOT NULL,
                    retrieved_at TEXT NOT NULL,
                    evidence_span TEXT NOT NULL,
                    name TEXT NOT NULL,
                    confidence REAL NOT NULL,
                    attributes_json TEXT NOT NULL,
                    snapshot_id TEXT,
                    classification TEXT,
                    review_flags_json TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_public_graph_evidence_subject
                    ON public_graph_evidence(subject_node_id, retrieved_at);
                CREATE INDEX IF NOT EXISTS idx_public_graph_evidence_source
                    ON public_graph_evidence(source_id, retrieved_at);
                CREATE TABLE IF NOT EXISTS public_graph_edges (
                    edge_id TEXT PRIMARY KEY,
                    from_node_id TEXT NOT NULL,
                    to_node_id TEXT NOT NULL,
                    relation_type TEXT NOT NULL,
                    source_evidence_id TEXT NOT NULL,
                    source_id TEXT NOT NULL,
                    snapshot_id TEXT,
                    observed_at TEXT NOT NULL,
                    confidence REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_public_graph_edge_from
                    ON public_graph_edges(from_node_id, relation_type);
                CREATE INDEX IF NOT EXISTS idx_public_graph_edge_to
                    ON public_graph_edges(to_node_id, relation_type);
                """
            )
            db.execute("BEGIN IMMEDIATE")
            exists = db.execute(
                "SELECT 1 FROM public_graph_metadata WHERE singleton = 1"
            ).fetchone()
            if not exists:
                payload = self._empty_payload()
                if self.legacy_json_path and self.legacy_json_path.is_file():
                    payload = self._load_legacy_payload()
                self._write(payload, db)
            elif self.legacy_json_path and self.legacy_json_path.is_file():
                current = self._read(db)
                legacy = self._load_legacy_payload()
                if int(legacy["metadata"].get("revision", 0)) > int(current["metadata"]["revision"]):
                    merged = _merge_legacy_rollback(current, legacy)
                    merged["metadata"]["revision"] = max(
                        int(current["metadata"]["revision"]),
                        int(legacy["metadata"].get("revision", 0)),
                    ) + 1
                    merged["metadata"]["updated_at"] = _now()
                    self._write(merged, db)

    def _load_legacy_payload(self) -> dict[str, Any]:
        assert self.legacy_json_path is not None
        payload = json.loads(self.legacy_json_path.read_text(encoding="utf-8"))
        if not isinstance(payload, dict) or not isinstance(payload.get("metadata"), dict):
            raise ValueError("Legacy public graph is not a valid graph snapshot")
        if payload["metadata"].get("data_boundary", "public_evidence_only") != "public_evidence_only":
            raise ValueError("Refusing to import a graph outside the public-evidence data boundary")
        return _normalize_legacy_payload(payload)

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            with self._db() as db:
                return self._read(db)

    def health(self) -> dict[str, Any]:
        payload = self.snapshot()
        metadata = payload["metadata"]
        return {
            "graph_kind": metadata["graph_kind"],
            "revision": metadata["revision"],
            "updated_at": metadata.get("updated_at"),
            "nodes": len(payload["nodes"]),
            "edges": len(payload["edges"]),
            "evidence": len(payload["evidence"]),
            "data_boundary": metadata["data_boundary"],
            "status": "empty" if not payload["nodes"] else "reviewed_public_evidence_available",
        }

    def search(self, query: str, limit: int = 20) -> list[dict[str, Any]]:
        term = query.strip().lower()
        if not term:
            return []
        limit = max(1, min(int(limit), 100))
        payload = self.snapshot()
        matches: list[dict[str, Any]] = []
        for node in payload["nodes"]:
            haystack = " ".join(
                [
                    str(node.get("node_id", "")),
                    str(node.get("node_type", "")),
                    str(node.get("name", "")),
                    json.dumps(node.get("attributes", {}), ensure_ascii=False, sort_keys=True),
                ]
            ).lower()
            if term in haystack:
                matches.append(
                    {
                        "node_id": node["node_id"],
                        "node_type": node["node_type"],
                        "name": node["name"],
                        "attributes": node.get("attributes", {}),
                        "evidence_ids": node.get("evidence_ids", []),
                        "evidence_count": len(node.get("evidence_ids", [])),
                    }
                )
        return matches[:limit]

    def promote(
        self,
        candidates: list[dict[str, Any]],
        *,
        connection: sqlite3.Connection | None = None,
    ) -> dict[str, Any]:
        """Add reviewed public candidates atomically and advance graph revision."""
        if not candidates:
            return {"promoted": 0, "revision": self.health()["revision"], "candidate_ids": []}
        if len(candidates) > 100:
            raise ValueError("promotion is limited to 100 staged candidates")

        with self._lock, self._write_transaction(connection) as db:
            payload = self._read(db)
            nodes = {row["node_id"]: row for row in payload["nodes"]}
            evidence = {row["evidence_id"]: row for row in payload["evidence"]}
            edges = list(payload["edges"])
            edge_ids = {row.get("edge_id") for row in edges}
            promoted_ids: list[str] = []

            for candidate in candidates:
                candidate_id = str(candidate["candidate_id"])
                node_id = str(candidate["entity_key"])
                evidence_id = f"public_evidence:{candidate_id}"
                attributes = _safe_attributes(candidate.get("attributes", {}))
                source_id = str(candidate["source_id"])
                relations = _validated_relations(source_id, candidate.get("relations", []))
                classification = candidate.get("classification")
                if classification is not None and (not isinstance(classification, str) or classification not in _CLASSIFICATIONS):
                    raise ValueError("Public graph candidate classification is not approved")
                review_flags = _validated_review_flags(candidate.get("review_flags", []))
                if evidence_id not in evidence:
                    evidence[evidence_id] = {
                        "evidence_id": evidence_id,
                        "subject_node_id": node_id,
                        "source_id": source_id,
                        "source_url": str(candidate["source_url"]),
                        "source_type": str(candidate.get("source_type", "public_signal")),
                        "retrieved_at": str(candidate.get("observed_at", _now())),
                        "evidence_span": str(candidate.get("evidence_span", "Public source record")),
                        "name": str(candidate.get("name") or node_id),
                        "confidence": _confidence(candidate.get("confidence", 0.5)),
                        "attributes": attributes,
                        "snapshot_id": candidate.get("snapshot_id"),
                        "classification": classification,
                        "review_flags": review_flags,
                    }
                if node_id not in nodes:
                    nodes[node_id] = {
                        "node_id": node_id,
                        "node_type": str(candidate.get("entity_type", "public_observation")),
                        "name": str(candidate.get("name") or node_id),
                        "attributes": attributes,
                        "evidence_ids": [evidence_id],
                    }
                else:
                    node = nodes[node_id]
                    node["attributes"] = {**node.get("attributes", {}), **attributes}
                    node["name"] = str(candidate.get("name") or node.get("name") or node_id)
                    existing_evidence = list(node.get("evidence_ids", []))
                    if evidence_id not in existing_evidence:
                        existing_evidence.append(evidence_id)
                    node["evidence_ids"] = existing_evidence
                for relation in relations:
                    relation_type = relation["relation_type"]
                    target_key = relation["target_key"]
                    _, prefix, _, target_type, name_prefix = _RELATION_TYPES[relation_type]
                    if target_key not in nodes:
                        nodes[target_key] = {
                            "node_id": target_key,
                            "node_type": target_type,
                            "name": f"{name_prefix}{target_key[len(prefix):]}",
                            "attributes": {},
                            "evidence_ids": [evidence_id],
                        }
                    else:
                        target = nodes[target_key]
                        if target.get("node_type") != target_type:
                            raise ValueError(f"Relation target has an incompatible node type: {target_key}")
                        if evidence_id not in target.get("evidence_ids", []):
                            target.setdefault("evidence_ids", []).append(evidence_id)
                    edge_id = f"edge:{candidate_id}:{relation_type}:{target_key}"
                    if edge_id not in edge_ids:
                        edges.append({
                            "edge_id": edge_id,
                            "from_node_id": node_id,
                            "to_node_id": target_key,
                            "relation_type": relation_type,
                            "source_evidence_id": evidence_id,
                            "source_id": source_id,
                            "snapshot_id": candidate.get("snapshot_id"),
                            "observed_at": str(candidate.get("observed_at", _now())),
                            "confidence": _confidence(candidate.get("confidence", 0.5)),
                        })
                        edge_ids.add(edge_id)
                promoted_ids.append(candidate_id)

            payload["nodes"] = list(nodes.values())
            payload["edges"] = edges
            payload["evidence"] = list(evidence.values())
            payload["metadata"]["schema_version"] = "1.1"
            payload["metadata"]["revision"] = int(payload["metadata"].get("revision", 0)) + 1
            payload["metadata"]["updated_at"] = _now()
            payload["metadata"]["last_promotion_count"] = len(promoted_ids)
            # Read, graph rows and revision share the same write transaction.
            self._write(payload, db)
            return {
                "promoted": len(promoted_ids),
                "revision": payload["metadata"]["revision"],
                "candidate_ids": promoted_ids,
            }

    @contextmanager
    def _write_transaction(self, connection: sqlite3.Connection | None):
        if connection is not None:
            if not connection.in_transaction:
                connection.execute("BEGIN IMMEDIATE")
            yield connection
            return
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            yield db

    def reviewed_claims_for_entities(self, entity_keys: list[str], limit: int = 50) -> list[dict[str, Any]]:
        """Return exact-entity records with their own source-level provenance.

        Older graph evidence lacks per-record attributes. It is deliberately
        omitted here rather than attributing the node's merged attributes to
        a source that may not support them.
        """
        keys = {item for item in entity_keys if isinstance(item, str) and 1 <= len(item) <= 128}
        if not keys:
            return []
        if len(keys) > 10:
            raise ValueError("entity_keys is limited to ten exact identifiers")
        limit = max(1, min(int(limit), 100))
        payload = self.snapshot()
        evidence = {item["evidence_id"]: item for item in payload["evidence"]}
        claims: list[dict[str, Any]] = []
        for node in payload["nodes"]:
            if node.get("node_id") not in keys:
                continue
            for evidence_id in node.get("evidence_ids", []):
                item = evidence.get(evidence_id)
                if not item or not isinstance(item.get("attributes"), dict) or not item.get("attributes") or not item.get("source_id"):
                    continue
                if item.get("subject_node_id") and item["subject_node_id"] != node["node_id"]:
                    continue
                claims.append({
                    "claim_id": f"graph:{evidence_id}",
                    "entity_key": node["node_id"],
                    "field": "reviewed_record",
                    # A node's display name changes over time. Never attribute
                    # its current name to an older source snapshot.
                    "value": {"name": item.get("name"), "attributes": item["attributes"]},
                    "source_id": item["source_id"],
                    "source_url": item["source_url"],
                    "source_type": item["source_type"],
                    "confidence": item["confidence"],
                    "observed_at": item["retrieved_at"],
                    "review_status": "promoted",
                    "snapshot_id": item.get("snapshot_id"),
                    "classification": item.get("classification"),
                    "review_flags": item.get("review_flags", []),
                    "locator": item.get("evidence_span"),
                })
        # Keep earlier promoted observations for audit, but label them as
        # historical when the same source has a later reviewed observation.
        # Equal/unknown timestamps are not proof of supersession and must
        # still be reconciled as possible contradictions.
        claims.sort(key=lambda claim: _observed_utc(claim.get("observed_at")), reverse=True)
        latest_by_source: dict[tuple[str, str], datetime] = {}
        unknown = datetime.min.replace(tzinfo=timezone.utc)
        for claim in claims:
            key = (claim["entity_key"], claim["source_id"])
            observed = _observed_utc(claim.get("observed_at"))
            latest = latest_by_source.get(key)
            if latest is not None and observed != unknown and observed < latest:
                claim["review_flags"] = list(dict.fromkeys([*claim["review_flags"], "historical_version"]))
            elif observed != unknown:
                latest_by_source[key] = observed
        return claims[:limit]

    def reviewed_relations_for_entities(self, entity_keys: list[str], limit: int = 50) -> list[dict[str, Any]]:
        """Return only one-hop, promoted links with their supporting evidence."""
        keys = {item for item in entity_keys if isinstance(item, str) and 1 <= len(item) <= 128}
        if not keys:
            return []
        if len(keys) > 10:
            raise ValueError("entity_keys is limited to ten exact identifiers")
        limit = max(1, min(int(limit), 100))
        payload = self.snapshot()
        nodes = {item["node_id"]: item for item in payload["nodes"]}
        evidence = {item["evidence_id"]: item for item in payload["evidence"]}
        results = []
        for edge in payload["edges"]:
            origin = edge.get("from_node_id")
            target = edge.get("to_node_id")
            if origin not in keys and target not in keys:
                continue
            supporting = evidence.get(edge.get("source_evidence_id"))
            if not supporting or origin not in nodes or target not in nodes:
                continue
            if edge.get("source_id") != supporting.get("source_id") or edge.get("snapshot_id") != supporting.get("snapshot_id"):
                continue
            try:
                _validated_relations(str(edge["source_id"]), [{"relation_type": edge["relation_type"], "target_key": target}])
            except (KeyError, ValueError):
                continue
            results.append({
                **edge,
                "from_node": {"node_id": origin, "name": nodes[origin].get("name"), "node_type": nodes[origin].get("node_type")},
                "to_node": {"node_id": target, "name": nodes[target].get("name"), "node_type": nodes[target].get("node_type")},
                "source_url": supporting.get("source_url"),
                "review_status": "promoted",
            })
            if len(results) >= limit:
                break
        return results

    def _read(self, db: sqlite3.Connection) -> dict[str, Any]:
        metadata = db.execute(
            "SELECT * FROM public_graph_metadata WHERE singleton = 1"
        ).fetchone()
        if metadata is None:
            return self._empty_payload()
        return {
            "metadata": {
                "schema_version": metadata["schema_version"],
                "graph_kind": metadata["graph_kind"],
                "revision": metadata["revision"],
                "updated_at": metadata["updated_at"],
                "data_boundary": metadata["data_boundary"],
                "last_promotion_count": metadata["last_promotion_count"],
            },
            "nodes": [
                {
                    "node_id": row["node_id"],
                    "node_type": row["node_type"],
                    "name": row["name"],
                    "attributes": json.loads(row["attributes_json"]),
                    "evidence_ids": json.loads(row["evidence_ids_json"]),
                }
                for row in db.execute("SELECT * FROM public_graph_nodes ORDER BY rowid").fetchall()
            ],
            "edges": [dict(row) for row in db.execute("SELECT * FROM public_graph_edges ORDER BY rowid").fetchall()],
            "evidence": [
                {
                    "evidence_id": row["evidence_id"],
                    "subject_node_id": row["subject_node_id"],
                    "source_id": row["source_id"],
                    "source_url": row["source_url"],
                    "source_type": row["source_type"],
                    "retrieved_at": row["retrieved_at"],
                    "evidence_span": row["evidence_span"],
                    "name": row["name"],
                    "confidence": row["confidence"],
                    "attributes": json.loads(row["attributes_json"]),
                    "snapshot_id": row["snapshot_id"],
                    "classification": row["classification"],
                    "review_flags": json.loads(row["review_flags_json"]),
                }
                for row in db.execute("SELECT * FROM public_graph_evidence ORDER BY rowid").fetchall()
            ],
        }

    def _write(self, payload: dict[str, Any], db: sqlite3.Connection) -> None:
        payload.setdefault("metadata", {})
        metadata = payload["metadata"]
        metadata.setdefault("graph_kind", "global_public_evidence")
        metadata.setdefault("schema_version", "1.1")
        metadata.setdefault("revision", 0)
        metadata.setdefault("data_boundary", "public_evidence_only")
        metadata.setdefault("last_promotion_count", 0)
        if metadata["data_boundary"] != "public_evidence_only":
            raise ValueError("Public graph cannot contain data outside its public-evidence boundary")
        payload.setdefault("nodes", [])
        payload.setdefault("edges", [])
        payload.setdefault("evidence", [])

        db.execute("DELETE FROM public_graph_edges")
        db.execute("DELETE FROM public_graph_evidence")
        db.execute("DELETE FROM public_graph_nodes")
        db.executemany(
            """INSERT INTO public_graph_nodes(node_id, node_type, name, attributes_json, evidence_ids_json)
               VALUES (?, ?, ?, ?, ?)""",
            [(
                str(row["node_id"]), str(row.get("node_type", "public_observation")),
                str(row.get("name") or row["node_id"]),
                json.dumps(row.get("attributes", {}), ensure_ascii=False, sort_keys=True),
                json.dumps(row.get("evidence_ids", []), ensure_ascii=False, sort_keys=True),
            ) for row in payload["nodes"]],
        )
        db.executemany(
            """INSERT INTO public_graph_evidence(
                evidence_id, subject_node_id, source_id, source_url, source_type, retrieved_at,
                evidence_span, name, confidence, attributes_json, snapshot_id, classification, review_flags_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            [(
                str(row["evidence_id"]), str(row.get("subject_node_id", "")), str(row["source_id"]),
                str(row["source_url"]), str(row.get("source_type", "public_signal")),
                str(row.get("retrieved_at") or _now()), str(row.get("evidence_span", "Public source record")),
                str(row.get("name") or row.get("subject_node_id") or "Public evidence"),
                _confidence(row.get("confidence", 0.5)),
                json.dumps(row.get("attributes", {}), ensure_ascii=False, sort_keys=True),
                row.get("snapshot_id"), row.get("classification"),
                json.dumps(row.get("review_flags", []), ensure_ascii=False, sort_keys=True),
            ) for row in payload["evidence"]],
        )
        db.executemany(
            """INSERT INTO public_graph_edges(
                edge_id, from_node_id, to_node_id, relation_type, source_evidence_id, source_id,
                snapshot_id, observed_at, confidence
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            [(
                str(row["edge_id"]), str(row["from_node_id"]), str(row["to_node_id"]),
                str(row["relation_type"]), str(row["source_evidence_id"]), str(row["source_id"]),
                row.get("snapshot_id"), str(row.get("observed_at") or _now()),
                _confidence(row.get("confidence", 0.5)),
            ) for row in payload["edges"]],
        )
        db.execute(
            """INSERT INTO public_graph_metadata(
                singleton, schema_version, graph_kind, revision, updated_at, data_boundary, last_promotion_count
            ) VALUES (1, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(singleton) DO UPDATE SET
                schema_version=excluded.schema_version, graph_kind=excluded.graph_kind,
                revision=excluded.revision, updated_at=excluded.updated_at,
                data_boundary=excluded.data_boundary, last_promotion_count=excluded.last_promotion_count""",
            (
                str(metadata["schema_version"]), str(metadata["graph_kind"]), int(metadata["revision"]),
                metadata.get("updated_at"), str(metadata["data_boundary"]), int(metadata["last_promotion_count"]),
            ),
        )

    @staticmethod
    def _empty_payload() -> dict[str, Any]:
        return {
            "metadata": {
                "schema_version": "1.1",
                "graph_kind": "global_public_evidence",
                "revision": 0,
                "updated_at": None,
                "data_boundary": "public_evidence_only",
            },
            "nodes": [],
            "edges": [],
            "evidence": [],
        }


def _safe_attributes(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict):
        return {}
    # The source-specific pipeline has already selected compact fields.  This
    # guard protects the graph from accidental non-JSON payloads.
    return json.loads(json.dumps(value, ensure_ascii=False, default=str))


def _normalize_legacy_payload(payload: dict[str, Any]) -> dict[str, Any]:
    """Adapt the first JSON graph format without inventing source attribution."""
    normalized = dict(payload)
    normalized["metadata"] = dict(payload.get("metadata", {}))
    normalized["metadata"]["schema_version"] = "1.1"
    nodes = payload.get("nodes", [])
    evidence_rows = payload.get("evidence", [])
    edges = payload.get("edges", [])
    if not all(isinstance(value, list) for value in (nodes, evidence_rows, edges)):
        raise ValueError("Legacy public graph nodes, evidence and edges must be arrays")

    node_by_evidence: dict[str, str] = {}
    node_names: dict[str, str] = {}
    for node in nodes:
        if not isinstance(node, dict) or not isinstance(node.get("node_id"), str):
            raise ValueError("Legacy public graph contains an invalid node")
        node_id = node["node_id"]
        node_names[node_id] = str(node.get("name") or node_id)
        for evidence_id in node.get("evidence_ids", []):
            if isinstance(evidence_id, str):
                node_by_evidence.setdefault(evidence_id, node_id)

    source_by_host = {
        "api.gleif.org": "gleif",
        "comtradeapi.un.org": "un_comtrade",
        "wits.worldbank.org": "wits_wto",
        "api.wto.org": "wto_timeseries",
        "ec.europa.eu": "eurostat",
        "data.sec.gov": "sec_edgar",
    }
    normalized_evidence = []
    source_by_evidence: dict[str, str] = {}
    for raw in evidence_rows:
        if not isinstance(raw, dict) or not isinstance(raw.get("evidence_id"), str):
            raise ValueError("Legacy public graph contains an invalid evidence record")
        row = dict(raw)
        evidence_id = row["evidence_id"]
        source_url = str(row.get("source_url") or "")
        hostname = (urlsplit(source_url).hostname or "").lower()
        source_id = row.get("source_id") or source_by_host.get(hostname) or "legacy_unknown"
        subject_node_id = row.get("subject_node_id") or node_by_evidence.get(evidence_id)
        incomplete = any(key not in row for key in ("source_id", "subject_node_id", "attributes", "classification", "snapshot_id"))
        if not subject_node_id:
            subject_node_id = f"legacy_unlinked:{evidence_id}"
            incomplete = True
        attributes = row.get("attributes")
        if not isinstance(attributes, dict):
            attributes = {}
            incomplete = True
        classification = row.get("classification")
        if classification not in _CLASSIFICATIONS:
            classification = "weak_signal"
            incomplete = True
        flags = row.get("review_flags")
        if not isinstance(flags, list):
            flags = []
        flags = [flag for flag in flags if isinstance(flag, str) and flag in _REVIEW_FLAGS]
        if incomplete:
            flags = list(dict.fromkeys([*flags, "legacy_provenance_incomplete"]))
        normalized_evidence.append({
            **row,
            "subject_node_id": subject_node_id,
            "source_id": str(source_id),
            "source_url": source_url,
            "source_type": str(row.get("source_type") or "legacy_unknown"),
            "retrieved_at": str(row.get("retrieved_at") or row.get("observed_at") or _now()),
            "evidence_span": str(row.get("evidence_span") or "Legacy graph evidence; source-level provenance is incomplete."),
            "name": str(row.get("name") or node_names.get(subject_node_id) or subject_node_id),
            "confidence": _confidence(row.get("confidence", 0.5)),
            "attributes": attributes,
            "snapshot_id": row.get("snapshot_id"),
            "classification": classification,
            "review_flags": flags,
        })
        source_by_evidence[evidence_id] = str(source_id)

    normalized_edges = []
    for raw in edges:
        if not isinstance(raw, dict):
            raise ValueError("Legacy public graph contains an invalid edge")
        edge = dict(raw)
        edge["source_id"] = str(edge.get("source_id") or source_by_evidence.get(edge.get("source_evidence_id"), "legacy_unknown"))
        edge["snapshot_id"] = edge.get("snapshot_id")
        edge["observed_at"] = str(edge.get("observed_at") or _now())
        edge["confidence"] = _confidence(edge.get("confidence", 0.5))
        normalized_edges.append(edge)

    normalized["nodes"] = nodes
    normalized["evidence"] = normalized_evidence
    normalized["edges"] = normalized_edges
    return normalized


def _merge_legacy_rollback(current: dict[str, Any], legacy: dict[str, Any]) -> dict[str, Any]:
    """Merge append-only writes made by the previous JSON-backed release."""
    merged = {
        "metadata": {**legacy["metadata"], **current["metadata"]},
        "nodes": [],
        "edges": [],
        "evidence": [],
    }
    nodes_by_id = {row["node_id"]: dict(row) for row in legacy["nodes"]}
    for row in current["nodes"]:
        existing = nodes_by_id.get(row["node_id"])
        if existing is None:
            nodes_by_id[row["node_id"]] = dict(row)
            continue
        nodes_by_id[row["node_id"]] = {
            **existing,
            **row,
            "attributes": {**existing.get("attributes", {}), **row.get("attributes", {})},
            "evidence_ids": list(dict.fromkeys([*existing.get("evidence_ids", []), *row.get("evidence_ids", [])])),
        }
    merged["nodes"] = list(nodes_by_id.values())

    evidence_by_id = {row["evidence_id"]: dict(row) for row in legacy["evidence"]}
    for row in current["evidence"]:
        # The SQLite row has richer provenance than the older JSON record and
        # therefore wins for duplicate evidence identifiers.
        evidence_by_id[row["evidence_id"]] = {**evidence_by_id.get(row["evidence_id"], {}), **row}
    merged["evidence"] = list(evidence_by_id.values())

    edges_by_id = {row["edge_id"]: dict(row) for row in legacy["edges"]}
    for row in current["edges"]:
        edges_by_id[row["edge_id"]] = {**edges_by_id.get(row["edge_id"], {}), **row}
    merged["edges"] = list(edges_by_id.values())
    return merged


def _validated_relations(source_id: str, value: Any) -> list[dict[str, str]]:
    if not isinstance(value, list) or len(value) > 4:
        raise ValueError("Public graph relations must be a list of at most four links")
    results = []
    for relation in value:
        if not isinstance(relation, dict) or set(relation) != {"relation_type", "target_key"}:
            raise ValueError("Public graph relation must have only a type and target key")
        kind = relation["relation_type"]
        target_key = relation["target_key"]
        if not isinstance(kind, str) or not isinstance(target_key, str):
            raise ValueError("Public graph relation type or target is not approved")
        policy = _RELATION_TYPES.get(kind)
        if not policy:
            raise ValueError("Public graph relation type or target is not approved")
        expected_source, prefix, code_pattern, _, _ = policy
        code = target_key[len(prefix):] if target_key.startswith(prefix) else ""
        if source_id != expected_source or not re.fullmatch(code_pattern, code) or (prefix == "area_m49:" and int(code) == 0):
            raise ValueError("Public graph relation does not match its reviewed source schema")
        results.append({"relation_type": kind, "target_key": target_key})
    return results


def _validated_review_flags(value: Any) -> list[str]:
    if not isinstance(value, list) or len(value) > 10 or any(not isinstance(item, str) or item not in _REVIEW_FLAGS for item in value):
        raise ValueError("Public graph review flags are not approved")
    return list(dict.fromkeys(value))


def _confidence(value: Any) -> float:
    return max(0.0, min(1.0, float(value)))


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _observed_utc(value: Any) -> datetime:
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return parsed.astimezone(timezone.utc) if parsed.tzinfo is not None else datetime.min.replace(tzinfo=timezone.utc)
    except (TypeError, ValueError, OverflowError):
        return datetime.min.replace(tzinfo=timezone.utc)
