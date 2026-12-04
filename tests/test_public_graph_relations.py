"""Provenance-bound public graph links; no supplier-site inference."""

import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from src.operations_brain.compiler import DecisionCompiler
from src.operations_brain.evidence_store import EvidenceStore
from src.operations_brain.public_graph import PublicEvidenceGraph
from src.operations_brain.research_pipeline import PublicResearchPipeline, _source_relations


class SyntheticSources:
    def query(self, source_id, parameters):
        now = datetime.now(timezone.utc).isoformat()
        if source_id == "gleif":
            records = [{
                "lei": "EXAMPLE-LEI", "legal_name": "Example Legal Entity",
                "legal_address": {"country": "VN", "city": "CityL"},
                "status": "ISSUED",
            }]
        elif source_id == "un_comtrade":
            records = [
                {"reporterCode": 704, "partnerCode": 156, "cmdCode": "3004", "period": 2025, "primaryValue": 1000,
                 "isReported": False, "isQtyEstimated": True, "isAggregate": True},
                {"reporterCode": 704, "partnerCode": 0, "cmdCode": "3004", "period": 2025, "primaryValue": 2000,
                 "isReported": True, "isAggregate": True},
            ]
        else:
            raise ValueError("Unsupported synthetic source")
        return {
            "source_id": source_id, "url": {
                "gleif": "https://api.gleif.org/api/v1/lei-records?synthetic=true",
                "un_comtrade": "https://comtradeapi.un.org/public/v1/preview/C/A/HS?synthetic=true",
            }[source_id],
            "retrieved_at": now, "records": records, "metadata": {"synthetic": True},
        }


class PublicGraphRelationTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        root = Path(self.temporary.name)
        self.store = EvidenceStore(root / "evidence.sqlite3")
        self.graph = PublicEvidenceGraph(self.store.path)
        self.sources = SyntheticSources()
        self.pipeline = PublicResearchPipeline(self.store, self.graph, self.sources)

    def tearDown(self):
        self.temporary.cleanup()

    def test_legal_address_edge_needs_promotion_and_keeps_snapshot(self):
        staged = self.pipeline.research_and_stage("gleif", {"name": "Example Legal Entity"})
        self.assertEqual(self.graph.health()["edges"], 0)
        candidate = self.store.staged_candidates()[0]
        self.assertEqual(candidate["relations"], [
            {"relation_type": "legal_address_in_country", "target_key": "country_iso2:VN"},
        ])
        self.pipeline.promote(staged["candidate_ids"], "Verified the synthetic legal address")
        links = self.graph.reviewed_relations_for_entities(["lei:EXAMPLE-LEI"])
        self.assertEqual(len(links), 1)
        self.assertEqual(links[0]["relation_type"], "legal_address_in_country")
        self.assertEqual(links[0]["to_node"]["node_id"], "country_iso2:VN")
        self.assertEqual(links[0]["snapshot_id"], staged["snapshot"]["snapshot_id"])
        self.assertEqual(links[0]["source_url"], "https://api.gleif.org/api/v1/lei-records?synthetic=true")
        self.assertEqual(self.graph.reviewed_relations_for_entities(["country_iso2:VN"]), links)
        self.assertEqual(self.graph.reviewed_claims_for_entities(["country_iso2:VN"]), [])
        self.assertEqual(self.graph.reviewed_relations_for_entities(["factory:EXAMPLE-LEI"]), [])
        self.assertEqual(self.graph.health()["edges"], 1)
        compiled = DecisionCompiler(self.store, self.sources, graph=self.graph).compile(
            "Find an alternative supplier",
            {"entity_keys": ["lei:EXAMPLE-LEI"], "supplier_name": "Example Legal Entity"},
        )
        self.assertEqual(compiled["reviewed_graph_relations"][0]["freshness_status"], "fresh")

    def test_comtrade_links_only_reporter_and_specific_partner_areas(self):
        staged = self.pipeline.research_and_stage("un_comtrade", {"reporter_code": 704, "period": "2025", "cmd_code": "3004"})
        candidates = self.store.staged_candidates()
        estimated = next(item for item in candidates if item["attributes"]["primaryValue"] == 1000)
        self.assertEqual(estimated["classification"], "estimate")
        self.assertIs(estimated["attributes"]["isReported"], False)
        self.assertIs(estimated["attributes"]["isQtyEstimated"], True)
        self.assertIn("source_marks_record_not_reported", estimated["review_flags"])
        self.assertIn("isQtyEstimated_true", estimated["review_flags"])
        self.pipeline.promote(staged["candidate_ids"], "Verified the two synthetic trade observations")
        links = self.graph.reviewed_relations_for_entities(["area_m49:704"])
        self.assertEqual(len(links), 2)
        self.assertTrue(all(item["relation_type"] == "trade_reporter_area" for item in links))
        partner = self.graph.reviewed_relations_for_entities(["area_m49:156"])
        self.assertEqual(len(partner), 1)
        self.assertEqual(partner[0]["relation_type"], "trade_partner_area")
        self.assertEqual(self.graph.reviewed_relations_for_entities(["area_m49:0"]), [])
        self.assertEqual(self.graph.health()["edges"], 3)
        compiled = DecisionCompiler(self.store, self.sources, graph=self.graph).compile(
            "Compare Country B and China sourcing",
            {"entity_keys": [estimated["entity_key"]], "product_category": "synthetic medicines"},
        )
        self.assertEqual(len(compiled["decision_brief"]["estimates"]), 1)
        self.assertEqual(compiled["decision_brief"]["facts"], [])
        self.assertIn("source_marks_record_not_reported", compiled["decision_brief"]["estimates"][0]["review_flags"])
        self.assertEqual(compiled["decision_brief"]["status"], "needs_evidence")
        self.assertIn("reviewed_estimate_only", [item["status"] for item in compiled["source_coverage"]["source_status"]])
        self.assertEqual(_source_relations("un_comtrade", {"reporterCode": 4, "partnerCode": 0}), [
            {"relation_type": "trade_reporter_area", "target_key": "area_m49:004"},
        ])

    def test_fuzzy_legal_name_is_flagged_without_merging_query_and_result(self):
        staged = self.pipeline.research_and_stage("gleif", {"name": "Example Co"})
        candidate = self.store.staged_candidates()[0]
        self.assertIn("search_name_differs_from_returned_legal_name", candidate["review_flags"])
        self.pipeline.promote(staged["candidate_ids"], "Reviewed the non-exact legal entity match")
        claims = self.graph.reviewed_claims_for_entities(["lei:EXAMPLE-LEI"])
        self.assertIn("search_name_differs_from_returned_legal_name", claims[0]["review_flags"])
        self.assertEqual(self.graph.reviewed_claims_for_entities(["name:Example Co"]), [])
        compiled = DecisionCompiler(self.store, self.sources, graph=self.graph).compile(
            "Find an alternative supplier",
            {"entity_keys": ["lei:EXAMPLE-LEI"], "supplier_name": "Example Co"},
        )
        self.assertEqual(compiled["decision_brief"]["status"], "needs_evidence")
        self.assertIn("reviewed_identity_unresolved", [item["status"] for item in compiled["source_coverage"]["source_status"]])
        self.assertEqual(compiled["decision_brief"]["facts"], [])
        self.assertEqual(len(compiled["decision_brief"]["weak_signals"]), 1)

    def test_cross_source_or_unapproved_relation_is_rejected_atomically(self):
        base = {
            "candidate_id": "candidate:manual", "entity_key": "lei:MANUAL", "entity_type": "legal_entity",
            "name": "Manual", "attributes": {}, "source_id": "gleif", "source_url": "https://api.gleif.org",
            "source_type": "official_registry", "confidence": 0.9,
        }
        for relation in (
            {"relation_type": "trade_partner_area", "target_key": "area_m49:704"},
            {"relation_type": "legal_address_in_country", "target_key": "country_iso2:VNM"},
            {"relation_type": "manufactures_in", "target_key": "country_iso2:VN"},
        ):
            with self.subTest(relation=relation), self.assertRaises(ValueError):
                self.graph.promote([{**base, "relations": [relation]}])
            self.assertEqual(self.graph.health()["revision"], 0)
            self.assertEqual(self.graph.health()["nodes"], 0)
        for extra in (
            {"classification": ["official"]},
            {"classification": "confirmed_supplier"},
            {"review_flags": ["factory_verified"]},
        ):
            with self.subTest(extra=extra), self.assertRaises(ValueError):
                self.graph.promote([{**base, **extra}])
            self.assertEqual(self.graph.health()["revision"], 0)

    def test_duplicate_promotion_does_not_duplicate_edge(self):
        candidate = {
            "candidate_id": "candidate:one", "entity_key": "lei:ONE", "entity_type": "legal_entity",
            "name": "One", "attributes": {}, "source_id": "gleif", "source_url": "https://api.gleif.org",
            "source_type": "official_registry", "confidence": 0.9,
            "relations": [{"relation_type": "legal_address_in_country", "target_key": "country_iso2:VN"}],
        }
        self.graph.promote([candidate])
        self.graph.promote([candidate])
        self.assertEqual(self.graph.health()["edges"], 1)
        self.assertEqual(self.graph.health()["evidence"], 1)


if __name__ == "__main__":
    unittest.main()
