"""The release backup must be consistent, separate and fail closed."""

import json
import shutil
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from src.operations_brain.runtime_backup import backup_public_evidence


class RuntimeBackupTests(unittest.TestCase):
    def test_consistent_public_backup_without_private_workspace(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            runtime, output = root / "runtime", root / "backup"
            runtime.mkdir()
            output.mkdir()
            db_path = runtime / "global_evidence.sqlite3"
            with closing(sqlite3.connect(db_path)) as db:
                db.execute("CREATE TABLE evidence (value TEXT)")
                db.execute("INSERT INTO evidence VALUES ('reviewed-public-record')")
                db.commit()
            (runtime / "public_evidence_graph.json").write_text(
                json.dumps({"metadata": {"revision": 3}, "nodes": []}), encoding="utf-8"
            )
            private = runtime / "workspaces" / "company-secret.txt"
            private.parent.mkdir()
            private.write_text("not part of backup", encoding="utf-8")

            manifest = backup_public_evidence(runtime, output, "a" * 12)
            self.assertEqual(manifest["graph_revision"], 3)
            self.assertEqual(manifest["graph_storage"], "legacy_json")
            self.assertEqual(set(manifest["files"]), {"global_evidence.sqlite3", "public_evidence_graph.json"})
            self.assertFalse((output / "workspaces").exists())
            with closing(sqlite3.connect(output / "global_evidence.sqlite3")) as saved:
                self.assertEqual(saved.execute("SELECT value FROM evidence").fetchone()[0], "reviewed-public-record")
            with closing(sqlite3.connect(db_path)) as live:
                live.execute("INSERT INTO evidence VALUES ('later-value')")
                live.commit()
            with closing(sqlite3.connect(output / "global_evidence.sqlite3")) as saved:
                self.assertEqual(saved.execute("SELECT COUNT(*) FROM evidence").fetchone()[0], 1)
            self.assertEqual(json.loads((output / "manifest.json").read_text())["files"], manifest["files"])

    def test_sqlite_graph_revision_is_authoritative_and_legacy_snapshot_is_optional(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            runtime, output = root / "runtime", root / "backup"
            runtime.mkdir()
            output.mkdir()
            with closing(sqlite3.connect(runtime / "global_evidence.sqlite3")) as db:
                db.execute("CREATE TABLE public_graph_metadata (singleton INTEGER PRIMARY KEY, revision INTEGER)")
                db.execute("INSERT INTO public_graph_metadata VALUES (1, 7)")
                db.commit()

            manifest = backup_public_evidence(runtime, output, "c" * 12)
            self.assertEqual(manifest["graph_revision"], 7)
            self.assertEqual(manifest["graph_storage"], "sqlite")
            self.assertEqual(set(manifest["files"]), {"global_evidence.sqlite3"})

    def test_backup_notices_a_higher_legacy_revision_written_after_rollback(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            runtime, output = root / "runtime", root / "backup"
            runtime.mkdir()
            output.mkdir()
            with closing(sqlite3.connect(runtime / "global_evidence.sqlite3")) as db:
                db.execute("CREATE TABLE public_graph_metadata (singleton INTEGER PRIMARY KEY, revision INTEGER)")
                db.execute("INSERT INTO public_graph_metadata VALUES (1, 7)")
                db.commit()
            (runtime / "public_evidence_graph.json").write_text(
                json.dumps({"metadata": {"revision": 8}, "nodes": [], "edges": [], "evidence": []}),
                encoding="utf-8",
            )

            manifest = backup_public_evidence(runtime, output, "d" * 12)
            self.assertEqual(manifest["graph_revision"], 8)
            self.assertEqual(manifest["graph_storage"], "sqlite_plus_newer_legacy_json")

    def test_rejects_malformed_legacy_revision(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            runtime, output = root / "runtime", root / "backup"
            runtime.mkdir()
            output.mkdir()
            with closing(sqlite3.connect(runtime / "global_evidence.sqlite3")) as db:
                db.execute("CREATE TABLE evidence (value TEXT)")
                db.commit()
            (runtime / "public_evidence_graph.json").write_text(
                json.dumps({"metadata": {"revision": "latest"}}), encoding="utf-8"
            )

            with self.assertRaisesRegex(ValueError, "non-negative integer"):
                backup_public_evidence(runtime, output, "e" * 12)

    def test_rejects_same_volume_missing_sources_and_existing_output(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            runtime, output = root / "runtime", root / "backup"
            runtime.mkdir()
            output.mkdir()
            with self.assertRaises(ValueError):
                backup_public_evidence(runtime, runtime, "a" * 12)
            with self.assertRaises(FileNotFoundError):
                backup_public_evidence(runtime, output, "a" * 12)
            (output / "existing").write_text("preserve", encoding="utf-8")
            with self.assertRaises(ValueError):
                backup_public_evidence(runtime, output, "a" * 12)

    def test_refuses_graph_changed_during_backup(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            runtime, output = root / "runtime", root / "backup"
            runtime.mkdir()
            output.mkdir()
            with closing(sqlite3.connect(runtime / "global_evidence.sqlite3")) as db:
                db.execute("CREATE TABLE evidence (value TEXT)")
                db.commit()
            graph_path = runtime / "public_evidence_graph.json"
            graph_path.write_text(json.dumps({"metadata": {"revision": 1}}), encoding="utf-8")
            original_copy = shutil.copy2

            def change_after_copy(source, destination):
                copied = original_copy(source, destination)
                graph_path.write_text(json.dumps({"metadata": {"revision": 2}}), encoding="utf-8")
                return copied

            with patch("src.operations_brain.runtime_backup.shutil.copy2", side_effect=change_after_copy):
                with self.assertRaisesRegex(RuntimeError, "changed during backup"):
                    backup_public_evidence(runtime, output, "b" * 12)


if __name__ == "__main__":
    unittest.main()
