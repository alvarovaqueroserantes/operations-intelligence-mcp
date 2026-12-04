"""Decision Compiler acceptance cases: relevance, provenance and no writes."""

import tempfile
import unittest
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from src.operations_brain.compiler import DecisionCompiler, _assess_coverage
from src.operations_brain.evidence_store import EvidenceStore
from src.operations_brain.public_graph import PublicEvidenceGraph
from src.operations_brain.public_sources import PublicSourceError, _NoPublicRedirects, _default_transport
from src.operations_brain.reconciliation import EvidenceReconciler
from src.operations_brain.research_pipeline import PublicResearchPipeline
from src.operations_brain.research_planning import propose_public_queries


class FakeSources:
    def __init__(self, observed_at: str | None = None):
        self.calls = []
        self.observed_at = observed_at or datetime.now(timezone.utc).isoformat()
        self.status = "ISSUED"

    def query(self, source_id, parameters):
        self.calls.append((source_id, parameters))
        if source_id != "gleif":
            raise ValueError("Fake source has no record for this named adapter")
        return {
            "source_id": "gleif",
            "url": "https://api.gleif.org/api/v1/lei-records?filter=test",
            "retrieved_at": self.observed_at,
            "records": [{"lei": "TEST-LEI-123", "legal_name": "Public Example", "status": self.status}],
            "metadata": {"synthetic": True},
        }


class CompilerGapTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        root = Path(self.temporary.name)
        self.store = EvidenceStore(root / "evidence.sqlite3")
        self.graph = PublicEvidenceGraph(self.store.path)
        self.sources = FakeSources()
        self.compiler = DecisionCompiler(self.store, self.sources, graph=self.graph)

    def tearDown(self):
        self.temporary.cleanup()

    def test_internal_operational_question_does_not_invent_public_sources_or_make_requests(self):
        result = self.compiler.compile("Which purchase orders need follow-up before delivery?")
        self.assertEqual(result["plan"]["source_plan"], [])
        self.assertEqual(result["research_proposals"], [])
        self.assertEqual(result["decision_brief"]["status"], "needs_evidence")
        self.assertEqual(self.sources.calls, [])

    def test_topical_word_does_not_count_as_exact_entity_evidence(self):
        self.store.add_claim({
            "claim_id": "unrelated", "entity_key": "supplier:unrelated", "field": "country",
            "value": "Country B", "source_id": "gleif", "source_url": "https://api.gleif.org",
            "source_type": "official_registry", "confidence": 0.9,
        })
        result = self.compiler.compile(
            "Find an alternative supplier in Country B",
            {"entity_keys": ["supplier:target"], "supplier_name": "Public Example"},
        )
        self.assertEqual(result["stored_evidence"], [])
        self.assertEqual(result["source_coverage"]["reviewed_claim_count"], 0)
        self.assertIn("No fresh, reviewed public evidence", " ".join(result["decision_brief"]["data_gaps"]))
        self.assertEqual(self.sources.calls, [])

    def test_live_query_requires_consent_and_never_changes_store_or_graph(self):
        request = [{"source_id": "gleif", "parameters": {"name": "Public Example"}}]
        with self.assertRaisesRegex(ValueError, "public_query_consent"):
            self.compiler.compile("Find a supplier", research_requests=request)
        result = self.compiler.compile(
            "Find a supplier", {"public_query_consent": True}, research_requests=request,
        )
        self.assertEqual(result["research_budget"]["requests_executed"], 1)
        self.assertFalse(result["research_budget"]["stored_during_compilation"])
        self.assertEqual(result["source_coverage"]["unreviewed_claim_count"], 1)
        self.assertEqual(result["source_coverage"]["source_status"][0]["status"], "unreviewed_only")
        self.assertEqual(result["decision_brief"]["status"], "needs_evidence")
        self.assertEqual(result["decision_brief"]["facts"], [])
        self.assertEqual(len(result["decision_brief"]["weak_signals"]), 1)
        self.assertEqual(self.store.health()["claim_count"], 0)
        self.assertEqual(self.store.health()["snapshot_count"], 0)
        self.assertEqual(self.graph.health()["revision"], 0)

    def test_auto_query_uses_only_ready_named_adapters_with_three_request_budget(self):
        result = self.compiler.compile(
            "Find an alternative supplier",
            {"supplier_name": "Public Example", "public_query_consent": True},
            auto_public_research=True,
        )
        self.assertEqual(self.sources.calls, [("gleif", {"name": "Public Example", "limit": 10})])
        self.assertEqual(result["research_budget"]["requests_executed"], 1)
        self.assertEqual([item["status"] for item in result["research_proposals"]], ["ready", "needs_parameters"])
        self.assertEqual(self.store.health()["claim_count"], 0)
        with self.assertRaisesRegex(ValueError, "not enabled"):
            self.compiler.compile(
                "Compare China and Country B",
                {"public_query_consent": True},
                research_requests=[{"source_id": "unctad", "parameters": {}}],
            )

    def test_inventory_risk_does_not_invent_port_research(self):
        result = self.compiler.compile("What is the stockout risk for today's orders?")
        self.assertEqual(result["plan"]["source_plan"], [])
        self.assertEqual(result["research_proposals"], [])

    def test_promoted_record_keeps_its_own_snapshot_and_becomes_exact_entity_evidence(self):
        pipeline = PublicResearchPipeline(self.store, self.graph, self.sources)
        staged = pipeline.research_and_stage("gleif", {"name": "Public Example"})
        self.assertEqual(self.store.staged_candidates()[0]["snapshot_id"], staged["snapshot"]["snapshot_id"])
        pipeline.promote(staged["candidate_ids"], "Checked the synthetic registry record")
        result = self.compiler.compile(
            "Find an alternative supplier",
            {"entity_keys": ["lei:TEST-LEI-123"], "supplier_name": "Public Example"},
        )
        self.assertEqual(result["source_coverage"]["reviewed_claim_count"], 1)
        self.assertEqual(result["source_coverage"]["source_status"][0]["status"], "reviewed_fresh")
        self.assertEqual(result["reviewed_graph_evidence"][0]["snapshot_id"], staged["snapshot"]["snapshot_id"])
        self.assertEqual(result["reviewed_graph_evidence"][0]["value"]["attributes"]["lei"], "TEST-LEI-123")
        self.assertEqual(self.sources.calls, [("gleif", {"name": "Public Example"})])

    def test_stale_promoted_record_does_not_satisfy_current_coverage(self):
        old = (datetime.now(timezone.utc) - timedelta(days=45)).isoformat()
        pipeline = PublicResearchPipeline(self.store, self.graph, FakeSources(old))
        staged = pipeline.research_and_stage("gleif", {"name": "Public Example"})
        pipeline.promote(staged["candidate_ids"], "Checked the old synthetic registry record")
        result = self.compiler.compile(
            "Find an alternative supplier",
            {"entity_keys": ["lei:TEST-LEI-123"], "supplier_name": "Public Example"},
        )
        self.assertEqual(result["source_coverage"]["source_status"][0]["status"], "reviewed_stale")
        self.assertEqual(result["source_coverage"]["reviewed_source_coverage"], 0.0)
        self.assertEqual(result["decision_brief"]["status"], "needs_evidence")

    def test_newer_unreviewed_registry_change_blocks_previous_fact(self):
        pipeline = PublicResearchPipeline(self.store, self.graph, self.sources)
        first = pipeline.research_and_stage("gleif", {"name": "Public Example"})
        pipeline.promote(first["candidate_ids"], "Checked the initial synthetic registry record")
        self.sources.observed_at = (datetime.now(timezone.utc) + timedelta(seconds=1)).isoformat()
        self.sources.status = "LAPSED"
        change = pipeline.research_and_stage("gleif", {"name": "Public Example"})
        self.assertEqual(change["candidates_staged"], 1)
        self.assertEqual(self.graph.health()["revision"], 1)
        blocked = self.compiler.compile(
            "Find an alternative supplier",
            {"entity_keys": ["lei:TEST-LEI-123"], "supplier_name": "Public Example"},
        )
        self.assertEqual(blocked["source_coverage"]["source_status"][0]["status"], "newer_candidate_awaiting_review")
        self.assertEqual(blocked["decision_brief"]["status"], "needs_evidence")
        self.assertIn("newer_unreviewed_source_record", blocked["reviewed_graph_evidence"][0]["review_flags"])
        self.assertEqual(blocked["pending_public_updates"][0]["candidate_id"], change["candidate_ids"][0])
        pipeline.promote(change["candidate_ids"], "Checked the updated synthetic registry status")
        reviewed = self.compiler.compile(
            "Find an alternative supplier",
            {"entity_keys": ["lei:TEST-LEI-123"], "supplier_name": "Public Example"},
        )
        self.assertEqual(reviewed["source_coverage"]["source_status"][0]["status"], "reviewed_fresh")
        self.assertEqual(reviewed["reviewed_graph_evidence"][0]["value"]["attributes"]["registration_status"], "LAPSED")
        self.assertEqual(reviewed["reconciliation"]["items"][0]["selected"]["value"]["attributes"]["registration_status"], "LAPSED")
        self.assertEqual(reviewed["reconciliation"]["conflicts"], 0)
        self.assertIn("historical_version", reviewed["reviewed_graph_evidence"][1]["review_flags"])
        self.assertEqual(len(reviewed["decision_brief"]["facts"]), 1)
        self.assertEqual(len(reviewed["decision_brief"]["weak_signals"]), 1)

    def test_missing_supporting_source_is_visible_without_blocking_core_evidence(self):
        pipeline = PublicResearchPipeline(self.store, self.graph, self.sources)
        staged = pipeline.research_and_stage("gleif", {"name": "Public Example"})
        pipeline.promote(staged["candidate_ids"], "Checked the synthetic registry record")
        result = self.compiler.compile("Find an alternative supplier", {
            "entity_keys": ["lei:TEST-LEI-123"], "supplier_name": "Public Example",
            "quality_requirements": "documented", "certifications": "documented",
            "minimum_annual_capacity": 100,
        })
        self.assertEqual(result["source_coverage"]["reviewed_source_coverage"], 0.5)
        self.assertEqual(result["source_coverage"]["planned_source_count"], 2)
        self.assertEqual(result["source_coverage"]["missing_business_inputs"], [])
        self.assertEqual(result["source_coverage"]["blocking_gaps"], [])
        self.assertEqual(result["decision_brief"]["status"], "human_review_required")
        self.assertIn("sec_edgar", " ".join(result["decision_brief"]["data_gaps"]))

    def test_missing_required_source_blocks_even_when_supporting_source_is_fresh(self):
        now = datetime.now(timezone.utc).isoformat()
        plan = {
            "missing_inputs": [],
            "source_plan": [
                {"source_id": "gleif", "adapter_status": "enabled", "evidence_role": "required"},
                {"source_id": "sec_edgar", "adapter_status": "enabled_with_credentials", "evidence_role": "supporting"},
            ],
        }
        coverage = _assess_coverage(plan, {}, [{
            "source_id": "sec_edgar", "observed_at": now,
            "entity_key": "lei:TEST", "field": "reviewed_record",
            "classification": "official", "review_flags": [],
        }], [])
        self.assertEqual(coverage["reviewed_source_coverage"], 0.5)
        self.assertIn("gleif", " ".join(coverage["blocking_gaps"]))
        self.assertEqual(coverage["supporting_gaps"], [])

    def test_supplier_comparison_needs_reviewed_identity_for_both_exact_entities(self):
        observed = datetime.now(timezone.utc).isoformat()
        base = {
            "entity_type": "legal_entity", "source_id": "gleif",
            "source_url": "https://api.gleif.org/test", "source_type": "official_registry",
            "confidence": 0.9, "observed_at": observed, "evidence_span": "synthetic record",
        }
        self.graph.promote([{**base, "candidate_id": "first", "entity_key": "lei:FIRST",
                             "name": "First", "attributes": {"lei": "FIRST"}}])
        context = {
            "entity_keys": ["lei:FIRST", "lei:SECOND"], "supplier_name": "First and Second",
            "quality_requirements": "documented", "certifications": "documented",
            "minimum_annual_capacity": 100,
        }
        partial = self.compiler.compile("Compare alternative suppliers", context)
        gleif = next(item for item in partial["source_coverage"]["source_status"] if item["source_id"] == "gleif")
        self.assertEqual(gleif["status"], "partially_reviewed")
        self.assertEqual(gleif["covered_entity_keys"], ["lei:FIRST"])
        self.assertEqual(gleif["missing_entity_keys"], ["lei:SECOND"])
        self.assertEqual(partial["decision_brief"]["status"], "needs_evidence")
        self.assertIn("lei:SECOND", " ".join(partial["decision_brief"]["data_gaps"]))
        self.assertIn("lei:SECOND", " ".join(partial["next_actions"]))
        self.assertNotIn("lei:FIRST", " ".join(partial["next_actions"]))

        self.graph.promote([{**base, "candidate_id": "second", "entity_key": "lei:SECOND",
                             "name": "Second", "attributes": {"lei": "SECOND"}}])
        complete = self.compiler.compile("Compare alternative suppliers", context)
        gleif = next(item for item in complete["source_coverage"]["source_status"] if item["source_id"] == "gleif")
        self.assertEqual(gleif["status"], "reviewed_fresh")
        self.assertEqual(gleif["missing_entity_keys"], [])
        self.assertEqual(complete["decision_brief"]["status"], "human_review_required")
        self.assertNotIn("lei:SECOND", " ".join(complete["next_actions"]))

    def test_one_public_source_does_not_owe_coverage_for_another_sources_entity(self):
        now = datetime.now(timezone.utc).isoformat()
        plan = {
            "missing_inputs": [],
            "source_plan": [
                {"source_id": "un_comtrade", "adapter_status": "enabled", "evidence_role": "required"},
                {"source_id": "eurostat", "adapter_status": "enabled", "evidence_role": "supporting"},
            ],
        }
        context = {"entity_keys": ["public_observation:un_comtrade:ABC", "public_observation:eurostat:DEF"]}
        reviewed = [
            {"source_id": source_id, "entity_key": key, "observed_at": now, "review_flags": []}
            for source_id, key in (
                ("un_comtrade", context["entity_keys"][0]),
                ("eurostat", context["entity_keys"][1]),
            )
        ]
        coverage = _assess_coverage(plan, context, reviewed, [])
        self.assertEqual(coverage["reviewed_source_coverage"], 1.0)
        self.assertEqual(coverage["blocking_gaps"], [])
        self.assertEqual(coverage["supporting_gaps"], [])

    def test_reviewed_snapshot_retains_its_own_name_after_later_rename(self):
        now = datetime.now(timezone.utc)
        base = {
            "entity_key": "lei:RENAMED", "entity_type": "legal_entity",
            "source_id": "gleif", "source_url": "https://api.gleif.org/test",
            "source_type": "official_registry", "confidence": 0.9,
            "attributes": {"lei": "RENAMED"}, "evidence_span": "synthetic record",
        }
        self.graph.promote([
            {**base, "candidate_id": "earlier", "name": "Former Name",
             "observed_at": (now - timedelta(days=1)).isoformat()},
            {**base, "candidate_id": "later", "name": "Current Name",
             "observed_at": now.isoformat()},
        ])
        current, historical = self.graph.reviewed_claims_for_entities(["lei:RENAMED"])
        self.assertEqual(current["value"]["name"], "Current Name")
        self.assertEqual(historical["value"]["name"], "Former Name")
        self.assertIn("historical_version", historical["review_flags"])

    def test_reconciliation_does_not_prefer_unreviewed_registry_over_reviewed_record(self):
        shared = {"entity_key": "supplier:example", "field": "country", "confidence": 0.9}
        reviewed = {**shared, "value": "VN", "source_type": "company_claim", "review_status": "promoted"}
        unreviewed = {**shared, "value": "CN", "source_type": "official_registry", "review_status": "unreviewed"}
        result = EvidenceReconciler().reconcile([unreviewed, reviewed])
        self.assertEqual(result["items"][0]["selected"]["value"], "VN")
        self.assertEqual(result["items"][0]["status"], "conflict_needs_review")

    def test_canonical_record_values_do_not_create_false_conflicts(self):
        base = {"entity_key": "lei:ABC", "field": "reviewed_record", "source_type": "official_registry", "review_status": "promoted"}
        result = EvidenceReconciler().reconcile([
            {**base, "source_id": "one", "value": {"lei": "ABC", "status": "ISSUED"}},
            {**base, "source_id": "two", "value": {"status": "ISSUED", "lei": "ABC"}},
        ])
        self.assertEqual(result["conflicts"], 0)

    def test_equal_timestamp_different_values_are_not_assumed_historical(self):
        observed = datetime.now(timezone.utc).isoformat()
        base = {
            "entity_key": "lei:SAME", "entity_type": "legal_entity", "name": "Same",
            "source_id": "gleif", "source_url": "https://api.gleif.org/test",
            "source_type": "official_registry", "confidence": 0.9,
            "observed_at": observed, "evidence_span": "synthetic record",
        }
        self.graph.promote([
            {**base, "candidate_id": "one", "attributes": {"status": "ISSUED"}},
            {**base, "candidate_id": "two", "attributes": {"status": "LAPSED"}},
        ])
        claims = self.graph.reviewed_claims_for_entities(["lei:SAME"])
        self.assertTrue(all("historical_version" not in claim["review_flags"] for claim in claims))
        self.assertEqual(EvidenceReconciler().reconcile(claims)["conflicts"], 1)

    def test_overlapping_record_attribute_conflict_is_identified_precisely(self):
        base = {
            "entity_key": "lei:ABC", "field": "reviewed_record",
            "source_type": "official_registry", "review_status": "promoted",
        }
        result = EvidenceReconciler().reconcile([
            {**base, "source_id": "one", "value": {"name": "Example", "attributes": {"country": "VN", "sector": "pharma"}}},
            {**base, "source_id": "two", "value": {"name": "Example", "attributes": {"country": "CN", "headcount": 20}}},
        ])
        self.assertEqual(result["conflicts"], 1)
        self.assertEqual(result["items"][0]["conflicting_attributes"], ["attributes.country"])

    def test_full_source_coverage_does_not_override_a_real_conflict(self):
        now = datetime.now(timezone.utc).isoformat()
        base = {
            "entity_key": "lei:ABC", "entity_type": "legal_entity", "name": "Example",
            "confidence": 0.9, "observed_at": now, "evidence_span": "synthetic record",
        }
        self.graph.promote([
            {**base, "candidate_id": "one", "source_id": "gleif",
             "source_url": "https://api.gleif.org/test", "source_type": "official_registry",
             "attributes": {"country": "VN"}},
            {**base, "candidate_id": "two", "source_id": "sec_edgar",
             "source_url": "https://data.sec.gov/test", "source_type": "official_filing",
             "attributes": {"country": "CN"}},
        ])
        result = self.compiler.compile("Find an alternative supplier", {
            "entity_keys": ["lei:ABC"], "supplier_name": "Example",
            "quality_requirements": "documented", "certifications": "documented",
            "minimum_annual_capacity": 100,
        })
        self.assertEqual(result["source_coverage"]["reviewed_source_coverage"], 1.0)
        self.assertEqual(result["reconciliation"]["conflicts"], 1)
        self.assertEqual(result["decision_brief"]["status"], "needs_evidence")
        self.assertEqual(result["decision_brief"]["facts"], [])

    def test_research_request_bound_and_entity_key_validation(self):
        with self.assertRaisesRegex(ValueError, "three"):
            self.compiler.compile(
                "Find a supplier", {"public_query_consent": True},
                research_requests=[{"source_id": "gleif", "parameters": {"name": "Test"}}] * 4,
            )
        with self.assertRaisesRegex(ValueError, "entity_keys"):
            self.compiler.compile("Find a supplier", {"entity_keys": ["x"] * 11})

    def test_comtrade_proposal_requires_hs_code_and_never_defaults_to_total(self):
        source_plan = [{"source_id": "un_comtrade", "adapter_status": "enabled"}]
        missing = propose_public_queries(source_plan, {"reporter_code": 704, "period": "2025"})
        self.assertEqual(missing[0]["status"], "needs_parameters")
        self.assertIn("hs_code", missing[0]["missing_parameters"][0])
        ready = propose_public_queries(source_plan, {"reporter_code": 704, "period": "2025", "hs_code": "3004"})
        self.assertEqual(ready[0]["parameters"]["cmd_code"], "3004")
        self.assertEqual(ready[0]["parameters"]["max_records"], 20)

    def test_graph_does_not_attribute_merged_fields_to_the_wrong_source(self):
        now = datetime.now(timezone.utc).isoformat()
        base = {
            "entity_key": "lei:ABC", "entity_type": "legal_entity", "name": "Example",
            "source_type": "official_registry", "confidence": 0.9, "observed_at": now,
            "evidence_span": "synthetic record",
        }
        self.graph.promote([
            {**base, "candidate_id": "one", "attributes": {"country": "VN"},
             "source_id": "gleif", "source_url": "https://api.gleif.org/one"},
            {**base, "candidate_id": "two", "attributes": {"sector": "pharma"},
             "source_id": "sec_edgar", "source_url": "https://data.sec.gov/two"},
        ])
        claims = self.graph.reviewed_claims_for_entities(["lei:ABC"])
        self.assertEqual(len(claims), 2)
        by_source = {claim["source_id"]: claim["value"]["attributes"] for claim in claims}
        self.assertEqual(by_source["gleif"], {"country": "VN"})
        self.assertEqual(by_source["sec_edgar"], {"sector": "pharma"})
        self.assertEqual(EvidenceReconciler().reconcile(claims)["conflicts"], 0)
        self.assertEqual(self.graph.snapshot()["nodes"][0]["attributes"], {"country": "VN", "sector": "pharma"})

    def test_existing_store_schema_migrates_snapshot_link_without_data_loss(self):
        db_path = Path(self.temporary.name) / "legacy.sqlite3"
        db = sqlite3.connect(db_path)
        try:
            db.execute("CREATE TABLE staged_evidence (candidate_id TEXT PRIMARY KEY, run_id TEXT, entity_key TEXT, entity_type TEXT, name TEXT, attributes_json TEXT, evidence_span TEXT, source_id TEXT, source_url TEXT, source_type TEXT, confidence REAL, observed_at TEXT, fingerprint TEXT, review_status TEXT, reviewer_note TEXT, promoted_at TEXT)")
            db.execute("INSERT INTO staged_evidence(candidate_id, run_id, entity_key, entity_type, name, attributes_json, evidence_span, source_id, source_url, source_type, confidence, observed_at, fingerprint, review_status) VALUES ('legacy', 'run', 'lei:ABC', 'legal_entity', 'Example', '{}', 'record', 'gleif', 'https://api.gleif.org', 'official_registry', 0.9, '2026-09-22', 'fingerprint', 'staged')")
            db.execute("CREATE UNIQUE INDEX idx_staged_fingerprint ON staged_evidence(fingerprint) WHERE fingerprint IS NOT NULL")
            db.commit()
        finally:
            db.close()
        migrated = EvidenceStore(db_path)
        self.assertEqual(migrated.staged_candidates()[0]["candidate_id"], "legacy")
        self.assertIsNone(migrated.staged_candidates()[0]["snapshot_id"])
        self.assertEqual(migrated.staged_candidates()[0]["relations"], [])
        self.assertIsNone(migrated.staged_candidates()[0]["classification"])
        self.assertEqual(migrated.staged_candidates()[0]["review_flags"], [])
        db = sqlite3.connect(db_path)
        try:
            index = db.execute("PRAGMA index_list(staged_evidence)").fetchall()
            fingerprint_index = next(row for row in index if row[1] == "idx_staged_fingerprint")
            self.assertEqual(fingerprint_index[2], 0)
        finally:
            db.close()

    def test_legacy_unreviewed_official_row_is_downgraded_once(self):
        path = Path(self.temporary.name) / "legacy_claims.sqlite3"
        initial = EvidenceStore(path)
        initial.add_claim({
            "claim_id": "legacy:official", "entity_key": "source:gleif", "field": "record",
            "value": {"lei": "TEST"}, "source_id": "gleif", "source_url": "https://api.gleif.org",
            "source_type": "official_registry", "confidence": 0.9,
        })
        db = sqlite3.connect(path)
        try:
            db.execute("UPDATE claims SET classification = 'official' WHERE claim_id = 'legacy:official'")
            db.execute("PRAGMA user_version = 0")
            db.commit()
        finally:
            db.close()
        migrated = EvidenceStore(path)
        self.assertEqual(migrated.search("source:gleif")[0]["classification"], "weak_signal")
        db = sqlite3.connect(path)
        try:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 1)
        finally:
            db.close()

    def test_public_transport_bounds_content_even_without_content_length(self):
        class Response:
            headers = {}
            def __enter__(self): return self
            def __exit__(self, *_): return False
            def read(self, size): return b"x" * size
        class Opener:
            def open(self, request, timeout):
                return Response()
        with patch("src.operations_brain.public_sources.build_opener", return_value=Opener()):
            with self.assertRaisesRegex(PublicSourceError, "4 MiB"):
                _default_transport("https://api.gleif.org/example", {}, 3)

    def test_public_transport_rejects_redirect_before_following_it(self):
        with self.assertRaisesRegex(PublicSourceError, "redirected"):
            _NoPublicRedirects().redirect_request(None, None, 302, "Found", {}, "http://127.0.0.1/private")


if __name__ == "__main__":
    unittest.main()
