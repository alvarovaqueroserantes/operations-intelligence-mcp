"""Small global SQLite evidence store; no customer-system integration."""

from __future__ import annotations

import json
import hashlib
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any


class EvidenceStore:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path)
        connection.row_factory = sqlite3.Row
        return connection

    @contextmanager
    def _db(self):
        connection = self._connect()
        try:
            yield connection
            connection.commit()
        finally:
            connection.close()

    @contextmanager
    def transaction(self, *, immediate: bool = False):
        """Share one SQLite transaction across evidence and graph operations."""
        with self._db() as db:
            if immediate:
                db.execute("BEGIN IMMEDIATE")
            yield db

    def _init_schema(self) -> None:
        with self._db() as db:
            db.executescript(
                """
                CREATE TABLE IF NOT EXISTS sources (
                    source_id TEXT PRIMARY KEY,
                    source_url TEXT NOT NULL,
                    source_type TEXT NOT NULL,
                    publisher TEXT,
                    retrieved_at TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'active'
                );
                CREATE TABLE IF NOT EXISTS claims (
                    claim_id TEXT PRIMARY KEY,
                    entity_key TEXT NOT NULL,
                    field TEXT NOT NULL,
                    value_json TEXT NOT NULL,
                    value_text TEXT NOT NULL,
                    claim_type TEXT NOT NULL,
                    source_id TEXT NOT NULL,
                    source_url TEXT NOT NULL,
                    confidence REAL NOT NULL,
                    observed_at TEXT NOT NULL,
                    valid_until TEXT,
                    review_status TEXT NOT NULL DEFAULT 'unreviewed',
                    FOREIGN KEY(source_id) REFERENCES sources(source_id)
                );
                CREATE INDEX IF NOT EXISTS idx_claim_search
                    ON claims(entity_key, field, value_text);
                CREATE INDEX IF NOT EXISTS idx_claim_source
                    ON claims(source_id, observed_at);
                CREATE TABLE IF NOT EXISTS research_runs (
                    run_id TEXT PRIMARY KEY,
                    source_id TEXT NOT NULL,
                    source_url TEXT,
                    parameters_json TEXT NOT NULL,
                    requested_at TEXT NOT NULL,
                    retrieved_at TEXT,
                    status TEXT NOT NULL,
                    record_count INTEGER NOT NULL DEFAULT 0,
                    error_text TEXT
                );
                CREATE INDEX IF NOT EXISTS idx_research_query
                    ON research_runs(source_id, parameters_json, requested_at DESC);
                CREATE TABLE IF NOT EXISTS public_refresh_leases (
                    query_key TEXT PRIMARY KEY,
                    holder TEXT NOT NULL,
                    expires_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS source_snapshots (
                    snapshot_id TEXT PRIMARY KEY,
                    source_id TEXT NOT NULL,
                    source_url TEXT NOT NULL,
                    retrieved_at TEXT NOT NULL,
                    content_sha256 TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    record_count INTEGER NOT NULL DEFAULT 0,
                    byte_count INTEGER NOT NULL DEFAULT 0,
                    data_boundary TEXT NOT NULL DEFAULT 'public_evidence_only',
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_snapshot_source
                    ON source_snapshots(source_id, retrieved_at);
                CREATE TABLE IF NOT EXISTS source_policies (
                    source_id TEXT PRIMARY KEY,
                    freshness_hours INTEGER NOT NULL,
                    max_records INTEGER NOT NULL,
                    access_policy TEXT NOT NULL,
                    license_url TEXT,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS staged_evidence (
                    candidate_id TEXT PRIMARY KEY,
                    run_id TEXT NOT NULL,
                    entity_key TEXT NOT NULL,
                    entity_type TEXT NOT NULL,
                    name TEXT NOT NULL,
                    attributes_json TEXT NOT NULL,
                    evidence_span TEXT NOT NULL,
                    source_id TEXT NOT NULL,
                    source_url TEXT NOT NULL,
                    source_type TEXT NOT NULL,
                    confidence REAL NOT NULL,
                    observed_at TEXT NOT NULL,
                    snapshot_id TEXT,
                    relations_json TEXT NOT NULL DEFAULT '[]',
                    classification TEXT,
                    review_flags_json TEXT NOT NULL DEFAULT '[]',
                    fingerprint TEXT,
                    review_status TEXT NOT NULL DEFAULT 'staged',
                    reviewer_note TEXT,
                    promoted_at TEXT,
                    FOREIGN KEY(run_id) REFERENCES research_runs(run_id)
                );
                CREATE INDEX IF NOT EXISTS idx_staged_review
                    ON staged_evidence(review_status, observed_at);
                """
            )
            staged_columns = {row["name"] for row in db.execute("PRAGMA table_info(staged_evidence)").fetchall()}
            if "fingerprint" not in staged_columns:
                db.execute("ALTER TABLE staged_evidence ADD COLUMN fingerprint TEXT")
            if "snapshot_id" not in staged_columns:
                db.execute("ALTER TABLE staged_evidence ADD COLUMN snapshot_id TEXT")
            if "relations_json" not in staged_columns:
                db.execute("ALTER TABLE staged_evidence ADD COLUMN relations_json TEXT NOT NULL DEFAULT '[]'")
            if "classification" not in staged_columns:
                db.execute("ALTER TABLE staged_evidence ADD COLUMN classification TEXT")
            if "review_flags_json" not in staged_columns:
                db.execute("ALTER TABLE staged_evidence ADD COLUMN review_flags_json TEXT NOT NULL DEFAULT '[]'")
            # A fingerprint identifies content, not a forever-valid review.
            # Older databases enforced global uniqueness here, preventing an
            # unchanged official record from being reviewed again when stale.
            fingerprint_index = db.execute(
                "SELECT sql FROM sqlite_master WHERE type = 'index' AND name = 'idx_staged_fingerprint'"
            ).fetchone()
            if fingerprint_index and fingerprint_index["sql"] and "UNIQUE" in fingerprint_index["sql"].upper():
                db.execute("DROP INDEX idx_staged_fingerprint")
            db.execute(
                """CREATE INDEX IF NOT EXISTS idx_staged_fingerprint
                   ON staged_evidence(fingerprint, observed_at DESC) WHERE fingerprint IS NOT NULL"""
            )
            claim_columns = {row["name"] for row in db.execute("PRAGMA table_info(claims)").fetchall()}
            if "classification" not in claim_columns:
                db.execute("ALTER TABLE claims ADD COLUMN classification TEXT NOT NULL DEFAULT 'weak_signal'")
            if "snapshot_id" not in claim_columns:
                db.execute("ALTER TABLE claims ADD COLUMN snapshot_id TEXT")
            if "locator" not in claim_columns:
                db.execute("ALTER TABLE claims ADD COLUMN locator TEXT")
            if int(db.execute("PRAGMA user_version").fetchone()[0]) < 1:
                db.execute("""UPDATE claims SET classification = 'weak_signal'
                              WHERE review_status IN ('unreviewed', 'staged', 'unreviewed_live_query')
                              AND classification != 'weak_signal'""")
                db.execute("PRAGMA user_version = 1")

    def upsert_source(self, source: dict[str, Any]) -> None:
        with self._db() as db:
            db.execute(
                """INSERT INTO sources(source_id, source_url, source_type, publisher, retrieved_at, status)
                   VALUES (?, ?, ?, ?, ?, ?)
                   ON CONFLICT(source_id) DO UPDATE SET
                     source_url=excluded.source_url,
                     source_type=excluded.source_type,
                     publisher=excluded.publisher,
                     retrieved_at=excluded.retrieved_at,
                     status=excluded.status""",
                (
                    source["source_id"],
                    source["source_url"],
                    source.get("source_type", "public_signal"),
                    source.get("publisher"),
                    source.get("retrieved_at", _now()),
                    source.get("status", "active"),
                ),
            )

    def register_source_policy(
        self,
        source_id: str,
        *,
        freshness_hours: int,
        max_records: int = 500,
        access_policy: str = "allowlisted_adapter_only",
        license_url: str | None = None,
    ) -> None:
        """Register bounded source metadata without turning it into evidence."""
        if not source_id.strip():
            raise ValueError("source_id must not be empty")
        if not 1 <= int(freshness_hours) <= 24 * 365:
            raise ValueError("freshness_hours must be between 1 and 8760")
        if not 1 <= int(max_records) <= 10_000:
            raise ValueError("max_records must be between 1 and 10000")
        with self._db() as db:
            db.execute(
                """INSERT INTO source_policies(
                    source_id, freshness_hours, max_records, access_policy, license_url, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(source_id) DO UPDATE SET
                    freshness_hours=excluded.freshness_hours,
                    max_records=excluded.max_records,
                    access_policy=excluded.access_policy,
                    license_url=excluded.license_url,
                    updated_at=excluded.updated_at""",
                (source_id.strip(), int(freshness_hours), int(max_records), access_policy, license_url, _now()),
            )

    def capture_snapshot(
        self,
        result: dict[str, Any],
        *,
        max_bytes: int = 2 * 1024 * 1024,
    ) -> dict[str, Any]:
        """Persist a bounded immutable public-source snapshot and its hash."""
        source_id = str(result["source_id"])
        source_url = str(result["url"])
        retrieved_at = str(result.get("retrieved_at", _now()))
        compact_result = {
            "source_id": source_id,
            "url": source_url,
            "retrieved_at": retrieved_at,
            "records": list(result.get("records", []))[:500],
            "metadata": result.get("metadata", {}),
            "warning": result.get("warning"),
        }
        encoded = json.dumps(compact_result, ensure_ascii=False, sort_keys=True, default=str).encode("utf-8")
        if len(encoded) > max_bytes:
            raise ValueError("Public-source response exceeds the snapshot size limit")
        content_sha256 = hashlib.sha256(encoded).hexdigest()
        snapshot_id = f"snapshot:{content_sha256}"
        with self._db() as db:
            db.execute(
                """INSERT OR IGNORE INTO source_snapshots(
                    snapshot_id, source_id, source_url, retrieved_at, content_sha256,
                    payload_json, record_count, byte_count, data_boundary, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'public_evidence_only', ?)""",
                (
                    snapshot_id,
                    source_id,
                    source_url,
                    retrieved_at,
                    content_sha256,
                    encoded.decode("utf-8"),
                    len(compact_result["records"]),
                    len(encoded),
                    _now(),
                ),
            )
        return {
            "snapshot_id": snapshot_id,
            "content_sha256": content_sha256,
            "record_count": len(compact_result["records"]),
            "byte_count": len(encoded),
            "data_boundary": "public_evidence_only",
        }

    def get_snapshot(self, snapshot_id: str, *, include_payload: bool = False) -> dict[str, Any]:
        with self._db() as db:
            row = db.execute("SELECT * FROM source_snapshots WHERE snapshot_id = ?", (snapshot_id,)).fetchone()
        if row is None:
            raise KeyError("Public source snapshot does not exist")
        result = dict(row)
        if include_payload:
            result["payload"] = json.loads(result.pop("payload_json"))
        else:
            result.pop("payload_json", None)
        return result

    def add_claim(self, claim: dict[str, Any]) -> None:
        review_status = str(claim.get("review_status", "unreviewed"))
        classification = claim.get("classification") or _classification_for_source_type(claim.get("source_type", "public_signal"))
        if review_status in {"unreviewed", "staged", "unreviewed_live_query"}:
            classification = "weak_signal"
        source = {
            "source_id": claim["source_id"],
            "source_url": claim["source_url"],
            "source_type": claim.get("source_type", "public_signal"),
            "publisher": claim.get("publisher"),
            "retrieved_at": claim.get("observed_at", _now()),
        }
        self.upsert_source(source)
        value = claim.get("value")
        with self._db() as db:
            db.execute(
                """INSERT OR REPLACE INTO claims(
                    claim_id, entity_key, field, value_json, value_text, claim_type,
                    source_id, source_url, confidence, observed_at, valid_until, review_status,
                    classification, snapshot_id, locator
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    claim["claim_id"],
                    claim["entity_key"],
                    claim["field"],
                    json.dumps(value, ensure_ascii=False, sort_keys=True),
                    str(value),
                    claim.get("claim_type", claim.get("source_type", "public_signal")),
                    claim["source_id"],
                    claim["source_url"],
                    max(0.0, min(1.0, float(claim.get("confidence", 0.5)))),
                    claim.get("observed_at", _now()),
                    claim.get("valid_until"),
                    review_status,
                    classification,
                    claim.get("snapshot_id"),
                    claim.get("locator"),
                ),
            )

    def ingest_source_result(
        self,
        result: dict[str, Any],
        source_type: str = "official_statistic",
        *,
        snapshot_id: str | None = None,
    ) -> int:
        """Persist bounded public records as reviewable source claims."""
        source_id = str(result["source_id"])
        source_url = str(result["url"])
        observed_at = str(result.get("retrieved_at", _now()))
        snapshot_id = snapshot_id or self.capture_snapshot(result)["snapshot_id"]
        self.upsert_source({
            "source_id": source_id,
            "source_url": source_url,
            "source_type": source_type,
            "publisher": source_id,
            "retrieved_at": observed_at,
        })
        inserted = 0
        for index, record in enumerate(result.get("records", [])[:500]):
            self.add_claim({
                "claim_id": f"{source_id}:{snapshot_id}:{index}",
                "entity_key": f"source:{source_id}",
                "field": "record",
                "value": record,
                "source_id": source_id,
                "source_url": source_url,
                "source_type": source_type,
                "confidence": 0.75,
                "observed_at": observed_at,
                "classification": "weak_signal",
                "snapshot_id": snapshot_id,
                "locator": f"record:{index}",
            })
            inserted += 1
        return inserted

    def record_research_run(
        self,
        run_id: str,
        source_id: str,
        parameters: dict[str, Any],
        *,
        status: str,
        source_url: str | None = None,
        retrieved_at: str | None = None,
        record_count: int = 0,
        error_text: str | None = None,
    ) -> None:
        """Retain an inspectable audit record for one bounded public query."""
        with self._db() as db:
            db.execute(
                """INSERT INTO research_runs(
                    run_id, source_id, source_url, parameters_json, requested_at,
                    retrieved_at, status, record_count, error_text
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(run_id) DO UPDATE SET
                    source_url=excluded.source_url,
                    retrieved_at=excluded.retrieved_at,
                    status=excluded.status,
                    record_count=excluded.record_count,
                    error_text=excluded.error_text""",
                (
                    run_id,
                    source_id,
                    source_url,
                    json.dumps(parameters, ensure_ascii=False, sort_keys=True),
                    _now(),
                    retrieved_at,
                    status,
                    max(0, int(record_count)),
                    error_text,
                ),
            )

    def latest_research_run(self, source_id: str, parameters: dict[str, Any]) -> dict[str, Any] | None:
        """Read the latest attempt for an exact public query, not a source-wide proxy."""
        canonical = json.dumps(parameters, ensure_ascii=False, sort_keys=True)
        with self._db() as db:
            row = db.execute(
                """SELECT run_id, requested_at, retrieved_at, status, record_count
                   FROM research_runs WHERE source_id = ? AND parameters_json = ?
                   ORDER BY requested_at DESC, rowid DESC LIMIT 1""",
                (source_id, canonical),
            ).fetchone()
        return dict(row) if row else None

    def latest_successful_research_run(self, source_id: str, parameters: dict[str, Any]) -> dict[str, Any] | None:
        canonical = json.dumps(parameters, ensure_ascii=False, sort_keys=True)
        with self._db() as db:
            row = db.execute(
                """SELECT run_id, requested_at, retrieved_at, status, record_count
                   FROM research_runs WHERE source_id = ? AND parameters_json = ? AND status = 'staged'
                   ORDER BY retrieved_at DESC, rowid DESC LIMIT 1""",
                (source_id, canonical),
            ).fetchone()
        return dict(row) if row else None

    def try_acquire_refresh_lease(
        self, query_key: str, holder: str, *, now: datetime, lease_minutes: int = 10
    ) -> bool:
        """Serialize scheduled fetches for one query across CLI processes."""
        if not query_key or not holder or not 1 <= lease_minutes <= 60:
            raise ValueError("Invalid public-refresh lease")
        if now.tzinfo is None:
            raise ValueError("Public-refresh lease time must be timezone-aware")
        now_utc = now.astimezone(timezone.utc)
        expires_at = (now_utc + timedelta(minutes=lease_minutes)).isoformat()
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                "SELECT holder, expires_at FROM public_refresh_leases WHERE query_key = ?", (query_key,)
            ).fetchone()
            if row and (_utc_timestamp(row["expires_at"]) or now_utc) > now_utc:
                return False
            db.execute(
                """INSERT INTO public_refresh_leases(query_key, holder, expires_at) VALUES (?, ?, ?)
                   ON CONFLICT(query_key) DO UPDATE SET holder=excluded.holder, expires_at=excluded.expires_at""",
                (query_key, holder, expires_at),
            )
        return True

    def release_refresh_lease(self, query_key: str, holder: str) -> None:
        with self._db() as db:
            db.execute(
                "DELETE FROM public_refresh_leases WHERE query_key = ? AND holder = ?", (query_key, holder)
            )

    def reject_candidates_from_failed_run(self, run_id: str) -> None:
        """Keep partial stage artifacts in the audit trail but out of review."""
        with self._db() as db:
            db.execute(
                """UPDATE staged_evidence SET review_status = 'rejected',
                   reviewer_note = 'Research run failed before staging completed.'
                   WHERE run_id = ? AND review_status = 'staged'""",
                (run_id,),
            )

    def stage_candidate(self, candidate: dict[str, Any], *, freshness_hours: int) -> tuple[str | None, bool]:
        """Stage new content or a fresh review cycle; never renew approval silently.

        A same-content result inside the source freshness window reuses only an
        unreviewed candidate. A previously reviewed record produces no new
        review item until the window expires. Once expired, a new snapshot can
        be staged while the older promoted evidence remains in the audit trail.
        """
        if not 1 <= freshness_hours <= 24 * 365:
            raise ValueError("freshness_hours must be between 1 and 8760")
        current_time = _utc_timestamp(candidate["observed_at"])
        if current_time is None or current_time > datetime.now(timezone.utc) + timedelta(minutes=5):
            raise ValueError("Public candidate must have a plausible timezone-aware retrieval time")
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            fingerprint = candidate.get("fingerprint")
            if fingerprint:
                previous = db.execute(
                    """SELECT s.candidate_id, s.observed_at, s.review_status FROM staged_evidence s
                       LEFT JOIN research_runs r ON r.run_id = s.run_id
                       WHERE s.fingerprint = ? AND (r.run_id IS NULL OR r.status = 'staged')
                       ORDER BY s.observed_at DESC LIMIT 1""",
                    (fingerprint,),
                ).fetchone()
                if previous:
                    previous_time = _utc_timestamp(previous["observed_at"])
                    if previous_time is not None and current_time < previous_time:
                        raise ValueError("Public candidate predates the latest source observation")
                if previous and _within_freshness_window(
                    previous["observed_at"], candidate["observed_at"], freshness_hours
                ):
                    if previous["review_status"] == "staged":
                        return str(previous["candidate_id"]), False
                    return None, False
            latest_entity = db.execute(
                """SELECT s.observed_at FROM staged_evidence s
                   LEFT JOIN research_runs r ON r.run_id = s.run_id
                   WHERE s.source_id = ? AND s.entity_key = ?
                     AND (r.run_id IS NULL OR r.status = 'staged')
                   ORDER BY s.observed_at DESC LIMIT 1""",
                (candidate["source_id"], candidate["entity_key"]),
            ).fetchone()
            if latest_entity:
                latest_time = _utc_timestamp(latest_entity["observed_at"])
                if latest_time is not None and current_time < latest_time:
                    raise ValueError("Public candidate predates the latest entity observation")
                db.execute(
                    """UPDATE staged_evidence SET review_status = 'superseded',
                       reviewer_note = 'Superseded by a newer public-source snapshot for this entity.'
                       WHERE source_id = ? AND entity_key = ? AND review_status = 'staged'
                         AND (NOT EXISTS (SELECT 1 FROM research_runs r WHERE r.run_id = staged_evidence.run_id)
                              OR EXISTS (SELECT 1 FROM research_runs r WHERE r.run_id = staged_evidence.run_id AND r.status = 'staged'))""",
                    (candidate["source_id"], candidate["entity_key"]),
                )
            cursor = db.execute(
                """INSERT OR IGNORE INTO staged_evidence(
                    candidate_id, run_id, entity_key, entity_type, name,
                    attributes_json, evidence_span, source_id, source_url,
                    source_type, confidence, observed_at, snapshot_id, relations_json,
                    classification, review_flags_json, fingerprint, review_status
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'staged')""",
                (
                    candidate["candidate_id"],
                    candidate["run_id"],
                    candidate["entity_key"],
                    candidate.get("entity_type", "public_observation"),
                    candidate.get("name") or candidate["entity_key"],
                    json.dumps(candidate.get("attributes", {}), ensure_ascii=False, sort_keys=True),
                    candidate.get("evidence_span", "Public source record"),
                    candidate["source_id"],
                    candidate["source_url"],
                    candidate.get("source_type", "public_signal"),
                    max(0.0, min(1.0, float(candidate.get("confidence", 0.5)))),
                    candidate.get("observed_at", _now()),
                    candidate.get("snapshot_id"),
                    json.dumps(candidate.get("relations", []), ensure_ascii=False, sort_keys=True),
                    candidate.get("classification"),
                    json.dumps(candidate.get("review_flags", []), ensure_ascii=False, sort_keys=True),
                    candidate.get("fingerprint"),
                ),
            )
            if cursor.rowcount:
                return str(candidate["candidate_id"]), True
        # A duplicate candidate ID is a broken run identifier and must not be
        # reported as promotable without proof of a fresh snapshot.
        raise RuntimeError("Could not stage or resolve public-evidence candidate")

    def staged_candidates(self, review_status: str = "staged", limit: int = 50) -> list[dict[str, Any]]:
        limit = max(1, min(int(limit), 100))
        with self._db() as db:
            rows = db.execute(
                """SELECT s.* FROM staged_evidence s
                   LEFT JOIN research_runs r ON r.run_id = s.run_id
                   WHERE s.review_status = ?
                     AND (? != 'staged' OR r.run_id IS NULL OR r.status = 'staged')
                   ORDER BY s.observed_at DESC LIMIT ?""",
                (review_status, review_status, limit),
            ).fetchall()
        return [_decode_candidate(row) for row in rows]

    def pending_updates_for_entities(self, entity_keys: list[str]) -> list[dict[str, str]]:
        """Expose only candidate metadata for exact public entities, never raw rows."""
        cleaned = list(dict.fromkeys(item for item in entity_keys if isinstance(item, str) and 1 <= len(item) <= 128))
        if not cleaned:
            return []
        if len(cleaned) > 10:
            raise ValueError("entity_keys is limited to ten exact identifiers")
        placeholders = ",".join("?" for _ in cleaned)
        with self._db() as db:
            rows = db.execute(
                f"""SELECT s.candidate_id, s.entity_key, s.source_id, s.observed_at FROM staged_evidence s
                    LEFT JOIN research_runs r ON r.run_id = s.run_id
                    WHERE s.review_status = 'staged' AND s.entity_key IN ({placeholders})
                      AND (r.run_id IS NULL OR r.status = 'staged')
                    ORDER BY s.observed_at DESC LIMIT 200""",  # noqa: S608 - placeholders are bound
                cleaned,
            ).fetchall()
        return [dict(row) for row in rows]

    def staged_by_ids(
        self,
        candidate_ids: list[str],
        *,
        connection: sqlite3.Connection | None = None,
    ) -> list[dict[str, Any]]:
        cleaned = list(dict.fromkeys(str(item) for item in candidate_ids if str(item).strip()))
        if not cleaned:
            return []
        if len(cleaned) > 100:
            raise ValueError("candidate_ids is limited to 100 values")
        placeholders = ",".join("?" for _ in cleaned)
        query = (
            f"""SELECT s.* FROM staged_evidence s
                LEFT JOIN research_runs r ON r.run_id = s.run_id
                WHERE s.candidate_id IN ({placeholders}) AND s.review_status = 'staged'
                  AND (r.run_id IS NULL OR r.status = 'staged')"""  # noqa: S608 - placeholders are bound
        )
        if connection is not None:
            rows = connection.execute(query, cleaned).fetchall()
        else:
            with self._db() as db:
                rows = db.execute(query, cleaned).fetchall()
        found = [_decode_candidate(row) for row in rows]
        found_ids = {row["candidate_id"] for row in found}
        missing = [item for item in cleaned if item not in found_ids]
        if missing:
            raise KeyError(f"Staged candidates not found or already promoted: {', '.join(missing)}")
        return found

    def mark_promoted(
        self,
        candidate_ids: list[str],
        reviewer_note: str,
        *,
        connection: sqlite3.Connection | None = None,
    ) -> None:
        cleaned = list(dict.fromkeys(str(item) for item in candidate_ids if str(item).strip()))
        if not cleaned:
            return
        placeholders = ",".join("?" for _ in cleaned)
        query = (
            f"""UPDATE staged_evidence
                SET review_status = 'promoted', reviewer_note = ?, promoted_at = ?
                WHERE candidate_id IN ({placeholders}) AND review_status = 'staged'"""  # noqa: S608 - placeholders are bound
        )
        if connection is not None:
            connection.execute(query, [reviewer_note, _now(), *cleaned])
        else:
            with self._db() as db:
                db.execute(query, [reviewer_note, _now(), *cleaned])

    def set_review_status(self, candidate_ids: list[str], status: str, reviewer_note: str) -> None:
        if status not in {"rejected", "superseded"}:
            raise ValueError("status must be rejected or superseded")
        cleaned = list(dict.fromkeys(str(item) for item in candidate_ids if str(item).strip()))
        if not cleaned:
            return
        if not reviewer_note or len(reviewer_note.strip()) < 8:
            raise ValueError("reviewer_note must explain the evidence disposition")
        placeholders = ",".join("?" for _ in cleaned)
        with self._db() as db:
            db.execute(
                f"""UPDATE staged_evidence
                    SET review_status = ?, reviewer_note = ?
                    WHERE candidate_id IN ({placeholders}) AND review_status = 'staged'""",  # noqa: S608 - placeholders are bound
                [status, reviewer_note.strip(), *cleaned],
            )

    def search(self, query: str, limit: int = 20) -> list[dict[str, Any]]:
        if not query.strip():
            return []
        limit = max(1, min(limit, 100))
        pattern = f"%{query.strip()}%"
        with self._db() as db:
            rows = db.execute(
                """SELECT * FROM claims
                   WHERE entity_key LIKE ? OR field LIKE ? OR value_text LIKE ? OR source_url LIKE ?
                   ORDER BY confidence DESC, observed_at DESC LIMIT ?""",
                (pattern, pattern, pattern, pattern, limit),
            ).fetchall()
        return [dict(row) | {"value": json.loads(row["value_json"])} for row in rows]

    def claims_for_entities(self, entity_keys: list[str], limit: int = 50) -> list[dict[str, Any]]:
        """Read only exact entity matches; a topical word is not evidence."""
        cleaned = list(dict.fromkeys(item for item in entity_keys if isinstance(item, str) and 1 <= len(item) <= 128))
        if not cleaned:
            return []
        if len(cleaned) > 10:
            raise ValueError("entity_keys is limited to ten exact identifiers")
        limit = max(1, min(int(limit), 100))
        placeholders = ",".join("?" for _ in cleaned)
        with self._db() as db:
            rows = db.execute(
                f"""SELECT * FROM claims WHERE entity_key IN ({placeholders})
                    ORDER BY observed_at DESC, confidence DESC LIMIT ?""",  # noqa: S608 - bound placeholders
                [*cleaned, limit],
            ).fetchall()
        return [dict(row) | {"value": json.loads(row["value_json"])} for row in rows]

    def conflicts(self, entity_key: str, field: str) -> dict[str, Any]:
        with self._db() as db:
            rows = db.execute(
                """SELECT value_text, COUNT(*) AS count, MAX(confidence) AS max_confidence
                   FROM claims WHERE entity_key = ? AND field = ?
                   GROUP BY value_text ORDER BY max_confidence DESC""",
                (entity_key, field),
            ).fetchall()
        values = [dict(row) for row in rows]
        return {"entity_key": entity_key, "field": field, "values": values, "has_conflict": len(values) > 1}

    def health(self) -> dict[str, Any]:
        with self._db() as db:
            source_count = db.execute("SELECT COUNT(*) FROM sources").fetchone()[0]
            claim_count = db.execute("SELECT COUNT(*) FROM claims").fetchone()[0]
            source_types = db.execute("SELECT source_type, COUNT(*) AS count FROM sources GROUP BY source_type").fetchall()
            staged_counts = db.execute("SELECT review_status, COUNT(*) AS count FROM staged_evidence GROUP BY review_status").fetchall()
            research_runs = db.execute("SELECT COUNT(*) FROM research_runs").fetchone()[0]
            snapshot_count = db.execute("SELECT COUNT(*) FROM source_snapshots").fetchone()[0]
            policies = db.execute("SELECT * FROM source_policies ORDER BY source_id").fetchall()
            latest_snapshots = {
                row["source_id"]: row["retrieved_at"]
                for row in db.execute(
                    """SELECT source_id, MAX(retrieved_at) AS retrieved_at
                       FROM source_snapshots GROUP BY source_id"""
                ).fetchall()
            }
        now = datetime.now(timezone.utc)
        source_freshness = {}
        for policy in policies:
            latest = latest_snapshots.get(policy["source_id"])
            stale = True
            if latest:
                try:
                    stale = datetime.fromisoformat(latest) + timedelta(hours=int(policy["freshness_hours"])) < now
                except ValueError:
                    stale = True
            source_freshness[policy["source_id"]] = {
                "latest_snapshot_at": latest,
                "freshness_hours": policy["freshness_hours"],
                "status": "stale" if stale else "fresh",
                "interpretation": "Source snapshot recency only; reviewed entity evidence may still be stale or awaiting review.",
            }
        return {
            "path": str(self.path),
            "source_count": source_count,
            "claim_count": claim_count,
            "source_types": {row["source_type"]: row["count"] for row in source_types},
            "staged_evidence": {row["review_status"]: row["count"] for row in staged_counts},
            "research_runs": research_runs,
            "snapshot_count": snapshot_count,
            "source_freshness": source_freshness,
            "status": "empty" if claim_count == 0 else "ready_for_review",
        }


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _within_freshness_window(previous: str, current: str, freshness_hours: int) -> bool:
    old = _utc_timestamp(previous)
    new = _utc_timestamp(current)
    return bool(old and new and timedelta(0) <= new - old < timedelta(hours=freshness_hours))


def _utc_timestamp(value: str) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return parsed.astimezone(timezone.utc) if parsed.tzinfo is not None else None
    except (TypeError, ValueError, OverflowError):
        return None


def _classification_for_source_type(source_type: str) -> str:
    normalized = str(source_type).lower()
    if normalized.startswith("official"):
        return "official"
    if normalized in {"company_claim", "corporate_claim"}:
        return "corporate_claim"
    if normalized in {"estimate", "hypothesis", "secondary", "primary", "weak_signal"}:
        return normalized
    return "weak_signal"


def _decode_candidate(row: sqlite3.Row) -> dict[str, Any]:
    payload = dict(row)
    payload["attributes"] = json.loads(payload.pop("attributes_json"))
    payload["relations"] = json.loads(payload.pop("relations_json", "[]"))
    payload["review_flags"] = json.loads(payload.pop("review_flags_json", "[]"))
    return payload
