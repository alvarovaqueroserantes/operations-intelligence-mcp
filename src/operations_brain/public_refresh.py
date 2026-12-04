"""Bounded, opt-in refresh of explicitly selected public registry queries.

This is not a crawler. The first approved schedule supports GLEIF LEI records
only because its reference data is free/CC0. Other adapters remain available
for manual research but need a separate licensing and query-policy review
before unattended refresh is enabled.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

from .evidence_store import EvidenceStore
from .public_graph import PublicEvidenceGraph
from .research_pipeline import PublicResearchPipeline
from .settings import ConnectorSettings


_PLAN_KEYS = {"version", "queries"}
_QUERY_KEYS = {"query_id", "source_id", "parameters", "interval_hours", "purpose"}
_GLEIF_PARAMETERS = {"name", "country", "limit"}
_RETRY_HOURS = 24


@dataclass(frozen=True)
class RefreshQuery:
    query_id: str
    source_id: str
    parameters: dict[str, Any]
    interval_hours: int
    purpose: str

    @property
    def query_key(self) -> str:
        serialized = json.dumps(
            {"source_id": self.source_id, "parameters": self.parameters},
            ensure_ascii=False, sort_keys=True, separators=(",", ":"),
        )
        return hashlib.sha256(serialized.encode("utf-8")).hexdigest()


def load_refresh_plan(path: str | Path) -> list[RefreshQuery]:
    """Reject unreviewed sources, broad searches, duplicate queries and URLs."""
    path = Path(path)
    if path.stat().st_size > 16_384:
        raise ValueError("Public refresh plan exceeds 16 KiB")
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict) or set(payload) != _PLAN_KEYS or payload["version"] != 1:
        raise ValueError("Unsupported public refresh plan")
    raw_queries = payload["queries"]
    if not isinstance(raw_queries, list) or not 1 <= len(raw_queries) <= 10:
        raise ValueError("Public refresh plan must contain 1-10 queries")
    result: list[RefreshQuery] = []
    seen_ids: set[str] = set()
    seen_keys: set[str] = set()
    for item in raw_queries:
        if not isinstance(item, dict) or set(item) != _QUERY_KEYS:
            raise ValueError("Public refresh query has unsupported fields")
        query_id = item["query_id"]
        source_id = item["source_id"]
        parameters = item["parameters"]
        interval_hours = item["interval_hours"]
        purpose = item["purpose"]
        if not isinstance(query_id, str) or not re.fullmatch(r"[a-z0-9_-]{3,60}", query_id):
            raise ValueError("Invalid public refresh query_id")
        if query_id in seen_ids:
            raise ValueError("Duplicate public refresh query_id")
        if source_id != "gleif":
            raise ValueError("Unattended refresh is currently approved only for GLEIF")
        if not isinstance(parameters, dict) or set(parameters) != _GLEIF_PARAMETERS:
            raise ValueError("GLEIF refresh needs exactly name, country and limit")
        name, country, limit = parameters["name"], parameters["country"], parameters["limit"]
        if (not isinstance(name, str) or not 3 <= len(name) <= 100 or
                not name.strip() == name or not re.fullmatch(r"[\w .,&+()'/-]+", name, re.UNICODE)):
            raise ValueError("GLEIF refresh requires a specific public legal name")
        if not isinstance(country, str) or not re.fullmatch(r"[A-Z]{2}", country):
            raise ValueError("GLEIF refresh requires an ISO-2 country")
        if type(limit) is not int or not 1 <= limit <= 10:
            raise ValueError("GLEIF refresh limit must be 1-10")
        if type(interval_hours) is not int or not 720 <= interval_hours <= 8760:
            raise ValueError("Refresh interval must be 30-365 days")
        if not isinstance(purpose, str) or not 10 <= len(purpose) <= 200:
            raise ValueError("Public refresh purpose must be explicit")
        query = RefreshQuery(query_id, source_id, parameters, interval_hours, purpose)
        if query.query_key in seen_keys:
            raise ValueError("Duplicate public refresh query")
        seen_ids.add(query_id)
        seen_keys.add(query.query_key)
        result.append(query)
    return result


def _parse_timestamp(value: str | None) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return parsed.astimezone(timezone.utc) if parsed.tzinfo else None
    except (TypeError, ValueError, OverflowError):
        return None


def due_status(store: EvidenceStore, query: RefreshQuery, now: datetime) -> tuple[str, str | None]:
    """Use exact-query history: stale GLEIF data never authorizes a crawl."""
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    now_utc = now.astimezone(timezone.utc)
    successful = store.latest_successful_research_run(query.source_id, query.parameters)
    success_at = _parse_timestamp(successful["retrieved_at"]) if successful else None
    if success_at and now_utc < success_at + timedelta(hours=query.interval_hours):
        return "fresh", (success_at + timedelta(hours=query.interval_hours)).isoformat()
    latest = store.latest_research_run(query.source_id, query.parameters)
    if latest and latest["status"] != "staged":
        attempted_at = _parse_timestamp(latest["requested_at"])
        if attempted_at and now_utc < attempted_at + timedelta(hours=_RETRY_HOURS):
            return "backoff", (attempted_at + timedelta(hours=_RETRY_HOURS)).isoformat()
    return "due", None


def run_refresh(
    queries: list[RefreshQuery], store: EvidenceStore, pipeline: PublicResearchPipeline,
    *, apply: bool = False, max_queries: int = 2, now: datetime | None = None,
) -> dict[str, Any]:
    """Stage due public observations; no path can promote to the graph."""
    if not 1 <= max_queries <= 2:
        raise ValueError("max_queries must be 1 or 2")
    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    results: list[dict[str, Any]] = []
    executed = 0
    for query in queries:
        status, next_at = due_status(store, query, current)
        if status != "due":
            results.append({"query_id": query.query_id, "status": status, "next_at": next_at})
            continue
        if not apply:
            results.append({"query_id": query.query_id, "status": "due_dry_run"})
            continue
        if executed >= max_queries:
            results.append({"query_id": query.query_id, "status": "budget_exhausted"})
            continue
        holder = str(uuid4())
        if not store.try_acquire_refresh_lease(query.query_key, holder, now=current):
            results.append({"query_id": query.query_id, "status": "already_running"})
            continue
        try:
            # A second process might have completed between our first check and lease acquisition.
            status, next_at = due_status(store, query, current)
            if status != "due":
                results.append({"query_id": query.query_id, "status": status, "next_at": next_at})
                continue
            executed += 1
            try:
                staged = pipeline.research_and_stage(query.source_id, query.parameters)
                results.append({
                    "query_id": query.query_id,
                    "status": "staged_for_review" if staged["candidate_ids"] else "no_new_review_candidate",
                    "records_retrieved": staged["records_retrieved"],
                    "candidates_staged": staged["candidates_staged"],
                    "run_id": staged["run_id"],
                })
            except Exception as exc:
                results.append({"query_id": query.query_id, "status": "failed", "error": type(exc).__name__})
        finally:
            store.release_refresh_lease(query.query_key, holder)
    return {
        "mode": "apply" if apply else "dry_run",
        "queries_executed": executed,
        "results": results,
        "graph_promotion": "never_automatic",
        "data_boundary": "public_evidence_only",
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Refresh reviewed public-source query plan into a staging queue")
    parser.add_argument("--plan", type=Path, default=Path("data/public_refresh_plan.json"))
    parser.add_argument("--apply", action="store_true", help="Use the network and stage due public records")
    parser.add_argument("--max-queries", type=int, default=2, choices=(1, 2))
    args = parser.parse_args()
    settings = ConnectorSettings.from_env()
    settings.validate()
    if args.apply:
        settings.require_evidence_mutation()
    queries = load_refresh_plan(args.plan)
    store = EvidenceStore(settings.evidence_db)
    graph = PublicEvidenceGraph(settings.evidence_db, legacy_json_path=settings.public_graph_path)
    pipeline = PublicResearchPipeline(store, graph)
    result = run_refresh(queries, store, pipeline, apply=args.apply, max_queries=args.max_queries)
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    return 1 if any(item["status"] == "failed" for item in result["results"]) else 0


if __name__ == "__main__":
    raise SystemExit(main())
