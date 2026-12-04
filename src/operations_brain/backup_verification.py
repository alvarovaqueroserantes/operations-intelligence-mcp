"""Read-only verification and isolated restore drill for public-evidence backups."""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import sqlite3
import tempfile
from pathlib import Path
from typing import Any

from .evidence_store import EvidenceStore
from .public_graph import PublicEvidenceGraph


_ALLOWED_BACKUP_FILES = {"global_evidence.sqlite3", "public_evidence_graph.json"}
_SHA256_PATTERN = re.compile(r"[0-9a-f]{64}")
_RELEASE_TAG_PATTERN = re.compile(r"[0-9a-f]{12,40}")
_GRAPH_STORAGE_VALUES = {"sqlite", "legacy_json", "sqlite_plus_newer_legacy_json"}


def verify_public_evidence_backup(backup_dir: str | Path) -> dict[str, Any]:
    """Verify a backup and open it through product stores in a temporary copy.

    The backup is never modified. The restored SQLite copy lives in a temporary
    directory, outside the backup, and is discarded when this function returns.
    No network, private workspace files, or running service are used.
    """
    backup = Path(backup_dir).resolve(strict=True)
    if not backup.is_dir():
        raise ValueError("backup_dir must be a directory")

    manifest_path = backup / "manifest.json"
    if not manifest_path.is_file() or manifest_path.is_symlink():
        raise ValueError("Backup manifest is missing or not a regular file")
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ValueError("Backup manifest is unreadable JSON") from error
    if not isinstance(manifest, dict):
        raise ValueError("Backup manifest must be an object")

    release_tag = manifest.get("release_tag")
    if not isinstance(release_tag, str) or not _RELEASE_TAG_PATTERN.fullmatch(release_tag):
        raise ValueError("Backup manifest has an invalid release tag")
    graph_revision = manifest.get("graph_revision")
    if isinstance(graph_revision, bool) or not isinstance(graph_revision, int) or graph_revision < 0:
        raise ValueError("Backup manifest has an invalid graph revision")
    if manifest.get("graph_storage") not in _GRAPH_STORAGE_VALUES:
        raise ValueError("Backup manifest has an unknown graph storage type")

    files = manifest.get("files")
    if not isinstance(files, dict) or "global_evidence.sqlite3" not in files:
        raise ValueError("Backup manifest must include the public evidence database")
    file_names = set(files)
    if not file_names.issubset(_ALLOWED_BACKUP_FILES):
        raise ValueError("Backup manifest contains a file outside the public backup allowlist")

    expected_entries = file_names | {"manifest.json"}
    actual_entries = {path.name for path in backup.iterdir()}
    if actual_entries != expected_entries:
        raise ValueError("Backup directory contents do not match the manifest allowlist")

    verified_files: list[dict[str, Any]] = []
    for name in sorted(file_names):
        path = backup / name
        if path.is_symlink() or not path.is_file():
            raise ValueError("Backup entries must be regular files")
        descriptor = files[name]
        if not isinstance(descriptor, dict):
            raise ValueError("Backup file descriptor is invalid")
        expected_hash = descriptor.get("sha256")
        expected_bytes = descriptor.get("bytes")
        if not isinstance(expected_hash, str) or not _SHA256_PATTERN.fullmatch(expected_hash):
            raise ValueError("Backup file descriptor has an invalid SHA-256")
        if isinstance(expected_bytes, bool) or not isinstance(expected_bytes, int) or expected_bytes < 0:
            raise ValueError("Backup file descriptor has an invalid byte count")
        actual_hash, actual_bytes = _digest(path)
        if actual_hash != expected_hash or actual_bytes != expected_bytes:
            raise ValueError(f"Backup integrity check failed for {name}")
        verified_files.append({"name": name, "bytes": actual_bytes, "sha256_verified": True})

    legacy_graph = backup / "public_evidence_graph.json"
    if legacy_graph.exists():
        try:
            legacy_payload = json.loads(legacy_graph.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
            raise ValueError("Legacy graph backup is unreadable JSON") from error
        if not isinstance(legacy_payload, dict) or not isinstance(legacy_payload.get("metadata"), dict):
            raise ValueError("Legacy graph backup has an invalid shape")
        if legacy_payload["metadata"].get("data_boundary", "public_evidence_only") != "public_evidence_only":
            raise ValueError("Legacy graph backup violates the public-evidence boundary")
        legacy_revision = legacy_payload["metadata"].get("revision")
        if isinstance(legacy_revision, bool) or not isinstance(legacy_revision, int) or legacy_revision < 0:
            raise ValueError("Legacy graph backup has an invalid revision")

    database = backup / "global_evidence.sqlite3"
    connection = sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)
    try:
        integrity = [row[0] for row in connection.execute("PRAGMA integrity_check").fetchall()]
        if integrity != ["ok"]:
            raise ValueError("Public evidence SQLite backup failed integrity_check")
    finally:
        connection.close()

    with tempfile.TemporaryDirectory(prefix="operations-intelligence-restore-") as temporary:
        restored_dir = Path(temporary)
        restored_database = restored_dir / "global_evidence.sqlite3"
        shutil.copyfile(database, restored_database)
        restored_legacy = None
        if legacy_graph.exists():
            restored_legacy = restored_dir / legacy_graph.name
            shutil.copyfile(legacy_graph, restored_legacy)

        # Exercise the same storage adapters used by the core, but only on the
        # disposable copy. Graph startup also tests legacy revision reconciliation.
        store_health = EvidenceStore(restored_database).health()
        graph_health = PublicEvidenceGraph(
            restored_database,
            legacy_json_path=restored_legacy,
        ).health()
        if graph_health["data_boundary"] != "public_evidence_only":
            raise ValueError("Restored graph violates the public-evidence boundary")
        if graph_health["revision"] < graph_revision:
            raise ValueError("Restored graph revision is older than the backup manifest")

    return {
        "status": "verified",
        "release_tag": release_tag,
        "manifest_graph_revision": graph_revision,
        "restored_graph_revision": graph_health["revision"],
        "graph": {
            "nodes": graph_health["nodes"],
            "edges": graph_health["edges"],
            "evidence": graph_health["evidence"],
            "data_boundary": graph_health["data_boundary"],
        },
        "evidence_store": {
            "sources": store_health["source_count"],
            "claims": store_health["claim_count"],
            "snapshots": store_health["snapshot_count"],
            "staged_evidence": sum(store_health["staged_evidence"].values()),
        },
        "verified_files": verified_files,
        "restore_test": "isolated_temporary_copy_opened_by_product_stores",
        "network_requests": 0,
        "backup_modified": False,
        "live_core_touched": False,
    }


def _digest(path: Path) -> tuple[str, int]:
    digest = hashlib.sha256()
    size = 0
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
            size += len(chunk)
    return digest.hexdigest(), size
