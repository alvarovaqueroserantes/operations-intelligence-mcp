"""Claude's built-in web research is captured with provenance, not fetched by the MCP."""

import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from src.operations_brain.evidence_store import EvidenceStore
from src.operations_brain.public_graph import PublicEvidenceGraph
from src.operations_brain.research_pipeline import PublicResearchPipeline


class NoNetworkSources:
    def query(self, *_args, **_kwargs):
        raise AssertionError("The MCP must not search or fetch Claude-supplied citations")


def sample_parameters(**overrides):
    parameters = {
        "public_only_confirmed": True,
        "query": "What public evidence is available about Example Logistics?",
        "sources": [{
            "url": "https://example.org/reports/logistics",
            "title": "Annual logistics report",
            "publisher": "Example Research",
            "published_at": "2026-08-01",
            "excerpt": "Example Logistics operates 12 regional distribution centers across Europe.",
            "claims": [{
                "entity_name": "Example Logistics",
                "field": "distribution_centers_europe",
                "value": 12,
                "supporting_quote": "operates 12 regional distribution centers across Europe",
            }],
        }],
    }
    parameters.update(overrides)
    return parameters


class ClaudeWebCaptureTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp.name) / "evidence.sqlite3"
        self.store = EvidenceStore(self.db_path)
        self.graph = PublicEvidenceGraph(self.db_path)
        self.pipeline = PublicResearchPipeline(self.store, self.graph, NoNetworkSources())

    def tearDown(self):
        self.temp.cleanup()

    def test_client_citation_is_snapshotted_and_staged_but_not_promoted(self):
        result = self.pipeline.research_and_stage("claude_web_search", sample_parameters())

        self.assertEqual(result["server_network_fetches"], 0)
        self.assertEqual(result["sources_captured"], 1)
        self.assertEqual(result["claims_submitted"], 1)
        self.assertEqual(result["candidates_staged"], 1)
        self.assertEqual(result["classification"], "weak_signal")
        self.assertEqual(self.graph.health()["revision"], 0)
        self.assertEqual(self.graph.search("Example Logistics"), [])

        staged = self.pipeline.review_queue()
        self.assertEqual(len(staged), 1)
        self.assertEqual(staged[0]["source_url"], "https://example.org/reports/logistics")
        self.assertEqual(staged[0]["classification"], "weak_signal")
        self.assertIn("client_supplied_search_capture", staged[0]["review_flags"])
        self.assertIn("external_text_untrusted", staged[0]["review_flags"])
        snapshot = self.store.get_snapshot(result["snapshots"][0]["snapshot_id"], include_payload=True)
        self.assertEqual(snapshot["payload"]["records"][0]["publisher"], "Example Research")
        self.assertEqual(snapshot["payload"]["metadata"]["verification_status"], "not_fetched_or_independently_verified")

        promotion = self.pipeline.promote(result["candidate_ids"], "Reviewed the cited public report excerpt")
        self.assertEqual(promotion["revision"], 1)
        claim = self.graph.reviewed_claims_for_entities([staged[0]["entity_key"]])[0]
        self.assertEqual(claim["value"]["attributes"]["field"], "distribution_centers_europe")
        self.assertEqual(claim["classification"], "weak_signal")
        self.assertEqual(claim["source_url"], "https://example.org/reports/logistics")

        with closing(sqlite3.connect(self.db_path)) as db:
            tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        self.assertIn("source_snapshots", tables)
        self.assertIn("staged_evidence", tables)
        self.assertIn("public_graph_nodes", tables)
        self.assertIn("public_graph_evidence", tables)
        self.assertIn("public_graph_edges", tables)

    def test_client_capture_rejects_non_public_or_untraceable_submissions(self):
        for url in (
            "http://example.org/report",
            "https://127.0.0.1/report",
            "https://user:password@example.org/report",
            "https://example.org:8443/report",
            "https://example.org/report?access_token=secret",
            "https://service.internal/report",
        ):
            params = sample_parameters()
            params["sources"][0]["url"] = url
            with self.subTest(url=url), self.assertRaises(ValueError):
                self.pipeline.research_and_stage("claude_web_search", params)

        params = sample_parameters(public_only_confirmed=False)
        with self.assertRaises(ValueError):
            self.pipeline.research_and_stage("claude_web_search", params)

        params = sample_parameters()
        params["sources"][0]["claims"][0]["supporting_quote"] = "quote not in the excerpt"
        with self.assertRaisesRegex(ValueError, "must appear"):
            self.pipeline.research_and_stage("claude_web_search", params)

        self.assertEqual(self.graph.health()["revision"], 0)
        self.assertEqual(self.pipeline.review_queue(), [])

    def test_graph_promotion_and_review_status_commit_or_rollback_together(self):
        staged_result = self.pipeline.research_and_stage("claude_web_search", sample_parameters())
        with patch.object(self.store, "mark_promoted", side_effect=RuntimeError("simulated write failure")):
            with self.assertRaisesRegex(RuntimeError, "simulated write failure"):
                self.pipeline.promote(staged_result["candidate_ids"], "Reviewed before test failure")

        self.assertEqual(self.graph.health()["revision"], 0)
        self.assertEqual(len(self.pipeline.review_queue()), 1)

    def test_graph_imports_legacy_json_once_into_the_evidence_database(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            db_path = root / "evidence.sqlite3"
            legacy_path = root / "public_evidence_graph.json"
            EvidenceStore(db_path)
            legacy = {
                "metadata": {
                    "schema_version": "1.0",
                    "graph_kind": "global_public_evidence",
                    "revision": 4,
                    "updated_at": None,
                    "data_boundary": "public_evidence_only",
                },
                "nodes": [{
                    "node_id": "public_observation:un_comtrade:legacy",
                    "node_type": "public_observation",
                    "name": "Legacy trade record",
                    "attributes": {"trade_value": 100},
                    "evidence_ids": ["public_evidence:legacy-record"],
                }],
                "edges": [],
                "evidence": [{
                    "evidence_id": "public_evidence:legacy-record",
                    "source_url": "https://comtradeapi.un.org/public/v1/preview/C/A/HS",
                    "source_type": "official_statistic",
                    "retrieved_at": "2026-09-22T00:00:00+00:00",
                    "evidence_span": "Legacy structured public record",
                    "confidence": 0.9,
                }],
            }
            legacy_bytes = json.dumps(legacy).encode()
            legacy_path.write_bytes(legacy_bytes)

            graph = PublicEvidenceGraph(db_path, legacy_json_path=legacy_path)
            self.assertEqual(graph.health()["revision"], 4)
            legacy_evidence = graph.snapshot()["evidence"][0]
            self.assertEqual(legacy_evidence["source_id"], "un_comtrade")
            self.assertEqual(legacy_evidence["classification"], "weak_signal")
            self.assertEqual(legacy_evidence["attributes"], {})
            self.assertIn("legacy_provenance_incomplete", legacy_evidence["review_flags"])
            self.assertEqual(graph.reviewed_claims_for_entities(["public_observation:un_comtrade:legacy"]), [])
            graph.promote([{
                "candidate_id": "candidate:new",
                "entity_key": "public_observation:new",
                "source_id": "claude_web_search",
                "source_url": "https://example.org/new",
                "name": "New record",
                "attributes": {"field": "value", "value": "new"},
                "classification": "weak_signal",
                "review_flags": ["client_supplied_search_capture"],
                "relations": [],
            }])

            migrated_again = PublicEvidenceGraph(db_path, legacy_json_path=legacy_path)
            self.assertEqual(migrated_again.health()["revision"], 5)
            self.assertEqual(len(migrated_again.snapshot()["nodes"]), 2)
            self.assertEqual(legacy_path.read_bytes(), legacy_bytes)

    def test_new_version_reconciles_a_higher_revision_written_by_a_rollback_release(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            db_path = root / "evidence.sqlite3"
            legacy_path = root / "public_evidence_graph.json"
            EvidenceStore(db_path)
            legacy = {
                "metadata": {"schema_version": "1.0", "revision": 1, "data_boundary": "public_evidence_only"},
                "nodes": [{"node_id": "legacy:before", "name": "Before rollback", "node_type": "public_observation", "attributes": {}, "evidence_ids": []}],
                "edges": [],
                "evidence": [],
            }
            legacy_path.write_text(json.dumps(legacy), encoding="utf-8")
            graph = PublicEvidenceGraph(db_path, legacy_json_path=legacy_path)
            self.assertEqual(graph.health()["revision"], 1)

            legacy["metadata"]["revision"] = 2
            legacy["nodes"].append({
                "node_id": "legacy:during",
                "name": "Written by rollback release",
                "node_type": "public_observation",
                "attributes": {},
                "evidence_ids": [],
            })
            legacy_path.write_text(json.dumps(legacy), encoding="utf-8")

            recovered = PublicEvidenceGraph(db_path, legacy_json_path=legacy_path)
            self.assertEqual(recovered.health()["revision"], 3)
            self.assertEqual({node["node_id"] for node in recovered.snapshot()["nodes"]}, {"legacy:before", "legacy:during"})


if __name__ == "__main__":
    unittest.main()
