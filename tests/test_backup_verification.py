"""Backup verification is isolated, integrity-checked, and fail-closed."""

from __future__ import annotations

import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from src.operations_brain.backup_verification import verify_public_evidence_backup
from src.operations_brain.evidence_store import EvidenceStore
from src.operations_brain.public_graph import PublicEvidenceGraph
from src.operations_brain.runtime_backup import backup_public_evidence


class BackupVerificationTests(unittest.TestCase):
    def _make_backup(self, root: Path, *, legacy_revision: int | None = None) -> Path:
        runtime = root / "runtime"
        backup = root / "backup"
        runtime.mkdir()
        backup.mkdir()
        database = runtime / "global_evidence.sqlite3"
        EvidenceStore(database)
        PublicEvidenceGraph(database)
        if legacy_revision is not None:
            (runtime / "public_evidence_graph.json").write_text(
                json.dumps({
                    "metadata": {
                        "revision": legacy_revision,
                        "data_boundary": "public_evidence_only",
                    },
                    "nodes": [],
                    "edges": [],
                    "evidence": [],
                }),
                encoding="utf-8",
            )
        backup_public_evidence(runtime, backup, "f" * 40)
        return backup

    def test_backup_opens_through_product_stores_in_isolated_copy(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            backup = self._make_backup(root)
            before = (backup / "global_evidence.sqlite3").read_bytes()

            result = verify_public_evidence_backup(backup)

            self.assertEqual(result["status"], "verified")
            self.assertEqual(result["graph"]["data_boundary"], "public_evidence_only")
            self.assertEqual(result["restore_test"], "isolated_temporary_copy_opened_by_product_stores")
            self.assertEqual(result["network_requests"], 0)
            self.assertFalse(result["live_core_touched"])
            self.assertEqual((backup / "global_evidence.sqlite3").read_bytes(), before)

    def test_rejects_modified_backup_file_before_restore(self):
        with tempfile.TemporaryDirectory() as directory:
            backup = self._make_backup(Path(directory))
            with (backup / "global_evidence.sqlite3").open("ab") as handle:
                handle.write(b"tampered")
            with self.assertRaisesRegex(ValueError, "integrity check failed"):
                verify_public_evidence_backup(backup)

    def test_rejects_unlisted_files_and_path_traversal(self):
        with tempfile.TemporaryDirectory() as directory:
            backup = self._make_backup(Path(directory))
            (backup / "unexpected.txt").write_text("not part of backup", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "contents do not match"):
                verify_public_evidence_backup(backup)

        with tempfile.TemporaryDirectory() as directory:
            backup = self._make_backup(Path(directory))
            manifest_path = backup / "manifest.json"
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            manifest["files"]["../outside.txt"] = {"bytes": 0, "sha256": "0" * 64}
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "outside the public backup allowlist"):
                verify_public_evidence_backup(backup)

    def test_legacy_graph_restore_reconciles_a_higher_revision(self):
        with tempfile.TemporaryDirectory() as directory:
            backup = self._make_backup(Path(directory), legacy_revision=2)
            result = verify_public_evidence_backup(backup)
            self.assertEqual(result["manifest_graph_revision"], 2)
            self.assertGreaterEqual(result["restored_graph_revision"], 2)

    def test_rejects_non_sqlite_database_even_with_matching_manifest_hash(self):
        with tempfile.TemporaryDirectory() as directory:
            backup = self._make_backup(Path(directory))
            database = backup / "global_evidence.sqlite3"
            database.write_bytes(b"not a SQLite database")
            manifest_path = backup / "manifest.json"
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            import hashlib

            manifest["files"][database.name] = {
                "bytes": database.stat().st_size,
                "sha256": hashlib.sha256(database.read_bytes()).hexdigest(),
            }
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
            with self.assertRaises(sqlite3.DatabaseError):
                verify_public_evidence_backup(backup)


if __name__ == "__main__":
    unittest.main()
