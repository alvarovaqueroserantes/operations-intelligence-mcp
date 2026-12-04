"""Offline backup of the public evidence SQLite runtime.

The release gate runs this inside a network-disabled container. SQLite's
backup API gives a consistent database copy while the previous core is live.
The destination is a separate host bind mount, not the shared runtime volume.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def backup_public_evidence(runtime: Path, output: Path, release_tag: str) -> dict[str, Any]:
    """Copy the public SQLite store and any legacy graph snapshot, never private workspaces."""
    if not re.fullmatch(r"[0-9a-f]{12,40}", release_tag):
        raise ValueError("release_tag must be a git commit hash")
    runtime = runtime.resolve(strict=True)
    output = output.resolve(strict=True)
    if output == runtime or output.is_relative_to(runtime):
        raise ValueError("Backup destination must be outside the runtime volume")
    if any(output.iterdir()):
        raise ValueError("Backup destination must be empty")
    source_db = runtime / "global_evidence.sqlite3"
    source_graph = runtime / "public_evidence_graph.json"
    if not source_db.is_file():
        raise FileNotFoundError("Public evidence database must exist before release")

    backup_db = output / source_db.name
    source = sqlite3.connect(source_db.as_uri() + "?mode=ro", uri=True)
    destination = sqlite3.connect(backup_db)
    try:
        source.backup(destination)
        if destination.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise RuntimeError("SQLite backup failed its integrity check")
    finally:
        destination.close()
        source.close()
    files = {source_db.name: _digest(backup_db)}
    sqlite_graph_revision = _sqlite_graph_revision(backup_db)
    graph_revision = sqlite_graph_revision
    graph_storage = "sqlite" if graph_revision is not None else "legacy_json"
    if source_graph.is_file():
        backup_graph = output / source_graph.name
        graph_before = _digest(source_graph)
        shutil.copy2(source_graph, backup_graph)
        graph_after = _digest(source_graph)
        copied_graph = _digest(backup_graph)
        if graph_before["sha256"] != graph_after["sha256"] or copied_graph["sha256"] != graph_before["sha256"]:
            raise RuntimeError("Legacy public graph changed during backup; retry before releasing")
        legacy_graph = json.loads(backup_graph.read_text(encoding="utf-8"))
        if not isinstance(legacy_graph, dict) or not isinstance(legacy_graph.get("metadata"), dict):
            raise ValueError("Legacy graph backup is not a valid public graph snapshot")
        files[source_graph.name] = copied_graph
        legacy_revision = _validated_revision(
            legacy_graph["metadata"].get("revision"), "legacy graph"
        )
        if graph_revision is None:
            graph_revision = legacy_revision
        elif legacy_revision is not None and legacy_revision > int(graph_revision):
            graph_revision = legacy_revision
            graph_storage = "sqlite_plus_newer_legacy_json"
    if graph_revision is None:
        raise ValueError("Neither SQLite nor the legacy snapshot contains a graph revision")
    manifest = {
        "release_tag": release_tag,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "files": files,
        "graph_revision": graph_revision,
        "graph_storage": graph_storage,
        "restoration": "Manual incident procedure only; do not overwrite a live volume automatically.",
    }
    (output / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True), encoding="utf-8")
    return manifest


def _sqlite_graph_revision(path: Path) -> int | None:
    connection = sqlite3.connect(path)
    try:
        exists = connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'public_graph_metadata'"
        ).fetchone()
        if not exists:
            return None
        row = connection.execute(
            "SELECT revision FROM public_graph_metadata WHERE singleton = 1"
        ).fetchone()
        return _validated_revision(row[0], "SQLite graph") if row else None
    finally:
        connection.close()


def _validated_revision(value: Any, label: str) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"{label} revision must be a non-negative integer")
    return value


def _digest(path: Path) -> dict[str, Any]:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return {"sha256": digest.hexdigest(), "bytes": path.stat().st_size}


def main() -> None:
    parser = argparse.ArgumentParser(description="Back up public evidence before a core release")
    parser.add_argument("--runtime", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--release-tag", required=True)
    args = parser.parse_args()
    manifest = backup_public_evidence(args.runtime, args.output, args.release_tag)
    print(json.dumps(manifest, sort_keys=True))


if __name__ == "__main__":
    main()
