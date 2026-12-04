import tempfile
import unittest
from pathlib import Path

from src.operations_brain.compiler import DecisionCompiler
from src.operations_brain.evidence_store import EvidenceStore
from src.operations_brain.planner import plan_operation_query
from src.operations_brain.public_sources import (
    ComtradeAdapter,
    GLEIFAdapter,
    PublicSourceError,
    PublicSourceService,
    SecEdgarAdapter,
    WitsAdapter,
    WtoTimeseriesAdapter,
)
from src.operations_brain.reconciliation import EvidenceReconciler
from src.operations_brain.decision_kernels import compare_sourcing_options, sensitivity_analysis
from src.operations_brain.operations_kernels import (
    assess_stockout_exposure,
    calculate_3pl_scorecard,
    classify_abc_xyz,
    incident_playbook,
    inventory_policy,
    prioritize_purchase_orders,
)
from src.operations_brain.public_graph import PublicEvidenceGraph
from src.operations_brain.research_pipeline import PublicResearchPipeline


class IntelligenceLayerTests(unittest.TestCase):
    def test_public_source_catalog_matches_planner_and_exposes_real_readiness(self):
        service = PublicSourceService(transport=lambda url, headers, timeout: {})
        service.wto.api_key = ""
        service.sec.user_agent = ""
        catalog = {row["source_id"]: row for row in service.catalog()}
        plan = plan_operation_query("Compare China and Country B port connectivity")
        planned_unctad = next(row for row in plan["source_plan"] if row["source_id"] == "unctad")

        self.assertEqual(catalog["unctad"]["adapter_status"], planned_unctad["adapter_status"])
        self.assertEqual(catalog["unctad"]["readiness"], "planned_no_adapter")
        self.assertIn("not wired into this MCP", catalog["unctad"]["access"])
        self.assertIn("not an individual lane's ETA", catalog["unctad"]["decision_limit"])
        self.assertEqual(catalog["wto_timeseries"]["readiness"], "requires_configuration")
        self.assertEqual(catalog["sec_edgar"]["readiness"], "requires_configuration")
        self.assertEqual(catalog["gleif"]["readiness"], "adapter_configured")
        with self.assertRaises(PublicSourceError):
            service.query("unctad", {})

        service.wto.api_key = "test-key"
        service.sec.user_agent = "test contact"
        configured = {row["source_id"]: row for row in service.catalog()}
        self.assertEqual(configured["wto_timeseries"]["readiness"], "adapter_configured")
        self.assertEqual(configured["sec_edgar"]["readiness"], "adapter_configured")

    def test_gleif_adapter_normalizes_records_without_network(self):
        def transport(url, headers, timeout):
            self.assertIn("api.gleif.org", url)
            return {"data": [{"id": "LEI-1", "attributes": {"entity": {"legalName": {"name": "Example Co"}}, "registration": {"status": "ISSUED"}}}]}

        result = GLEIFAdapter(transport).search_legal_entity("Example Co")
        self.assertEqual(result.records[0]["legal_name"], "Example Co")

    def test_comtrade_adapter_bounds_preview_query(self):
        def transport(url, headers, timeout):
            self.assertIn("reporterCode=156", url)
            return {"count": 1, "data": [{"primaryValue": 100}]}

        result = ComtradeAdapter(transport).preview_trade(156, "2025")
        self.assertEqual(result.metadata["record_count"], 1)
        with self.assertRaises(ValueError):
            ComtradeAdapter(transport).preview_trade(156, "not-a-period")

    def test_sec_requires_identifying_user_agent(self):
        with self.assertRaises(RuntimeError):
            SecEdgarAdapter(lambda url, headers, timeout: {}).submissions("1318605")

    def test_wits_and_wto_adapters_are_fixed_and_bounded(self):
        def transport(url, headers, timeout):
            if "wits.worldbank.org" in url:
                self.assertIn("tradestats-tariff", url)
                return {"data": [{"value": 2.1}]}
            self.assertIn("api.wto.org", url)
            self.assertEqual(headers["Ocp-Apim-Subscription-Key"], "test-key")
            return {"Dataset": [{"value": 2.1}]}

        wits = WitsAdapter(transport).trade_stats("tradestats-tariff", "ESP", "2024")
        self.assertEqual(len(wits.records), 1)
        wto = WtoTimeseriesAdapter(transport, api_key="test-key").query("ITS_MTV_AX")
        self.assertEqual(len(wto.records), 1)

    def test_store_and_reconciler_surface_conflict(self):
        with tempfile.TemporaryDirectory() as directory:
            store = EvidenceStore(Path(directory) / "evidence.sqlite3")
            store.add_claim({
                "claim_id": "c1", "entity_key": "supplier:one", "field": "country", "value": "CN",
                "source_id": "source-a", "source_url": "https://example.org/a", "source_type": "official_registry", "confidence": 0.9,
            })
            store.add_claim({
                "claim_id": "c2", "entity_key": "supplier:one", "field": "country", "value": "VN",
                "source_id": "source-b", "source_url": "https://example.org/b", "source_type": "company_claim", "confidence": 0.9,
            })
            claims = store.search("supplier:one")
            result = EvidenceReconciler().reconcile(claims)
            self.assertEqual(result["conflicts"], 1)
            self.assertEqual(result["items"][0]["selected"]["value"], "CN")

    def test_compiler_returns_plan_and_explicit_gap(self):
        with tempfile.TemporaryDirectory() as directory:
            store = EvidenceStore(Path(directory) / "evidence.sqlite3")
            result = DecisionCompiler(store).compile("Compare China and Country B landed cost")
            self.assertEqual(result["decision_status"], "not_yet")
            self.assertTrue(result["plan"]["source_plan"])
            self.assertTrue(result["next_actions"])

    def test_store_can_ingest_bounded_public_result(self):
        with tempfile.TemporaryDirectory() as directory:
            store = EvidenceStore(Path(directory) / "evidence.sqlite3")
            inserted = store.ingest_source_result({
                "source_id": "un_comtrade",
                "url": "https://example.org/comtrade",
                "retrieved_at": "2026-09-22T00:00:00+00:00",
                "records": [{"reporterCode": 156}, {"reporterCode": 704}],
            })
            self.assertEqual(inserted, 2)
            self.assertEqual(store.health()["claim_count"], 2)

    def test_public_results_have_immutable_snapshots_and_freshness_policy(self):
        with tempfile.TemporaryDirectory() as directory:
            store = EvidenceStore(Path(directory) / "evidence.sqlite3")
            store.register_source_policy("un_comtrade", freshness_hours=24, max_records=500)
            inserted = store.ingest_source_result({
                "source_id": "un_comtrade",
                "url": "https://example.org/comtrade",
                "retrieved_at": "2026-09-22T00:00:00+00:00",
                "records": [{"reporterCode": 156}],
                "metadata": {"dataset": "preview"},
            })
            self.assertEqual(inserted, 1)
            claim = store.search("source:un_comtrade")[0]
            self.assertEqual(claim["classification"], "weak_signal")
            snapshot = store.get_snapshot(claim["snapshot_id"], include_payload=True)
            self.assertEqual(snapshot["payload"]["records"][0]["reporterCode"], 156)
            self.assertEqual(snapshot["data_boundary"], "public_evidence_only")
            self.assertIn("un_comtrade", store.health()["source_freshness"])

    def test_decision_kernels_bound_scenarios_and_compare_options(self):
        base = {"purchase": 8, "freight": 1, "duty": 0.5, "quantity": 100}
        sensitivity = sensitivity_analysis(base, {"freight": [1, 2], "duty": [0, 0.5]})
        self.assertEqual(len(sensitivity["cases"]), 4)
        comparison = compare_sourcing_options([
            {"option_id": "vn", "scenario": base, "evidence_coverage": 0.75},
            {"option_id": "cn", "scenario": {**base, "freight": 2}, "evidence_coverage": 0.9},
        ])
        self.assertEqual(comparison["lowest_scenario_cost"], "vn")

    def test_public_research_is_staged_then_promoted_with_a_graph_revision(self):
        class FakeSources:
            def query(self, source_id, parameters):
                self_source = source_id
                return {
                    "source_id": self_source,
                    "url": "https://api.gleif.org/example",
                    "retrieved_at": "2026-09-22T00:00:00+00:00",
                    "records": [{"lei": "LEI-123", "legal_name": "Example Entity", "status": "ISSUED"}],
                }

        with tempfile.TemporaryDirectory() as directory:
            store = EvidenceStore(Path(directory) / "evidence.sqlite3")
            graph = PublicEvidenceGraph(store.path)
            pipeline = PublicResearchPipeline(store, graph, FakeSources())
            staged = pipeline.research_and_stage("gleif", {"name": "Example Entity"})
            self.assertEqual(staged["candidates_staged"], 1)
            duplicate = pipeline.research_and_stage("gleif", {"name": "Example Entity"})
            self.assertEqual(duplicate["candidates_staged"], 0)
            self.assertEqual(duplicate["candidate_ids"], staged["candidate_ids"])
            self.assertEqual(graph.health()["revision"], 0)
            promoted = pipeline.promote(staged["candidate_ids"], "Reviewed registry record for demo test")
            self.assertEqual(promoted["promoted"], 1)
            self.assertEqual(graph.health()["revision"], 1)
            self.assertEqual(graph.search("Example Entity")[0]["node_id"], "lei:LEI-123")
            self.assertEqual(store.staged_candidates("promoted")[0]["reviewer_note"], "Reviewed registry record for demo test")

    def test_unchanged_public_record_needs_a_new_review_after_freshness_expiry(self):
        class HistoricalSource:
            retrieved_at = "2026-08-01T00:00:00+00:00"
            status = "ISSUED"

            def query(self, source_id, parameters):
                return {
                    "source_id": source_id,
                    "url": "https://api.gleif.org/api/v1/lei-records?synthetic=true",
                    "retrieved_at": self.retrieved_at,
                    "records": [{"lei": "LEI-123", "legal_name": "Example Entity", "status": self.status}],
                }

        with tempfile.TemporaryDirectory() as directory:
            store = EvidenceStore(Path(directory) / "evidence.sqlite3")
            graph = PublicEvidenceGraph(store.path)
            source = HistoricalSource()
            pipeline = PublicResearchPipeline(store, graph, source)
            first = pipeline.research_and_stage("gleif", {"name": "Example Entity"})
            pipeline.promote(first["candidate_ids"], "Reviewed the initial synthetic record")
            self.assertEqual(graph.health()["revision"], 1)

            source.retrieved_at = "2026-08-02T00:00:00+00:00"
            still_fresh = pipeline.research_and_stage("gleif", {"name": "Example Entity"})
            self.assertEqual(still_fresh["candidate_ids"], [])
            self.assertEqual(still_fresh["unchanged_reviewed_records"], 1)
            self.assertEqual(graph.health()["revision"], 1)

            source.retrieved_at = "2026-09-15T00:00:00+00:00"
            refresh = pipeline.research_and_stage("gleif", {"name": "Example Entity"})
            self.assertEqual(refresh["candidates_staged"], 1)
            self.assertNotEqual(refresh["candidate_ids"], first["candidate_ids"])
            self.assertNotEqual(refresh["snapshot"]["snapshot_id"], first["snapshot"]["snapshot_id"])
            self.assertEqual(graph.health()["revision"], 1)
            pipeline.promote(refresh["candidate_ids"], "Rechecked the unchanged synthetic registry record")
            self.assertEqual(graph.health()["revision"], 2)
            self.assertEqual(len(store.staged_candidates("promoted")), 2)
            self.assertEqual(len(graph.reviewed_claims_for_entities(["lei:LEI-123"])), 2)

    def test_old_pending_public_candidate_is_superseded_after_refresh(self):
        class HistoricalSource:
            retrieved_at = "2026-08-01T00:00:00+00:00"

            def query(self, source_id, parameters):
                return {
                    "source_id": source_id, "url": "https://api.gleif.org/api/v1/lei-records?synthetic=true",
                    "retrieved_at": self.retrieved_at,
                    "records": [{"lei": "LEI-456", "legal_name": "Example Two", "status": "ISSUED"}],
                }

        with tempfile.TemporaryDirectory() as directory:
            store = EvidenceStore(Path(directory) / "evidence.sqlite3")
            source = HistoricalSource()
            pipeline = PublicResearchPipeline(store, PublicEvidenceGraph(store.path), source)
            old = pipeline.research_and_stage("gleif", {"name": "Example Two"})
            source.retrieved_at = "2026-09-15T00:00:00+00:00"
            current = pipeline.research_and_stage("gleif", {"name": "Example Two"})
            self.assertEqual(store.staged_candidates("superseded")[0]["candidate_id"], old["candidate_ids"][0])
            self.assertEqual(store.staged_candidates("staged")[0]["candidate_id"], current["candidate_ids"][0])
            with self.assertRaises(KeyError):
                pipeline.promote(old["candidate_ids"], "Old snapshot should no longer be promoted")

    def test_public_pipeline_rejects_false_source_identity_and_url(self):
        class UntrustedSource:
            payload = {}

            def query(self, source_id, parameters):
                return self.payload

        with tempfile.TemporaryDirectory() as directory:
            store = EvidenceStore(Path(directory) / "evidence.sqlite3")
            graph = PublicEvidenceGraph(store.path)
            source = UntrustedSource()
            pipeline = PublicResearchPipeline(store, graph, source)
            base = {
                "source_id": "gleif", "url": "https://api.gleif.org/api/v1/lei-records",
                "retrieved_at": "2026-09-22T00:00:00+00:00", "records": [],
            }
            for altered in (
                {**base, "source_id": "un_comtrade"},
                {**base, "url": "https://api.gleif.org.attacker.invalid/"},
                {**base, "records": {"data": []}},
            ):
                source.payload = altered
                with self.subTest(altered=altered), self.assertRaises(ValueError):
                    pipeline.research_and_stage("gleif", {"name": "Example Entity"})
            self.assertEqual(store.health()["snapshot_count"], 0)
            self.assertEqual(graph.health()["revision"], 0)

    def test_inventory_and_abc_xyz_kernels_are_explicit_scenarios(self):
        policy = inventory_policy([10, 12, 8, 10, 11], lead_time_days=5, current_stock=20)
        self.assertGreater(policy["reorder_point"], policy["lead_time_demand"])
        self.assertEqual(policy["recommended_action"], "replenishment_review_now")
        classified = classify_abc_xyz([
            {"item_id": "A", "annual_value": 800, "daily_demand": [10, 11, 9]},
            {"item_id": "B", "annual_value": 150, "daily_demand": [2, 2, 2]},
            {"item_id": "C", "annual_value": 50, "daily_demand": [0, 5, 0]},
        ])
        self.assertEqual(classified["items"][0]["abc_class"], "A")
        self.assertEqual(classified["items"][1]["xyz_class"], "X")

    def test_empirical_stockout_exposure_weights_observed_lead_times(self):
        result = assess_stockout_exposure([2] * 28, [2, 2, 3, 3, 3], 5, 0.8)
        self.assertEqual(result["scenario_count"], 132)
        self.assertEqual(result["observed_scenario_stockout_share"], 0.6)
        self.assertEqual(result["observed_expected_shortfall_units"], 0.6)
        self.assertEqual(result["minimum_usable_stock_for_target_units"], 6.0)
        self.assertEqual(result["additional_stock_to_target_units"], 1.0)
        self.assertEqual(result["decision_status"], "scenario_human_review_required")

    def test_stockout_exposure_sparse_or_incomplete_history_needs_evidence(self):
        sparse = assess_stockout_exposure([0, 4], [1, 1, 2], 0, 0.75)
        self.assertEqual(sparse["decision_status"], "needs_evidence")
        self.assertEqual(sparse["observed_scenario_stockout_share"], 0.666667)
        self.assertIsNone(sparse["minimum_usable_stock_for_target_units"])
        incomplete = assess_stockout_exposure([2, 2], [3], 1)
        self.assertEqual(incomplete["scenario_count"], 0)
        self.assertIsNone(incomplete["observed_scenario_stockout_share"])
        self.assertIn("longest observed lead time", " ".join(incomplete["data_gaps"]))

    def test_stockout_exposure_rejects_nonfinite_fractional_or_oversize_inputs(self):
        for kwargs in (
            {"daily_demand": [float("nan")], "observed_lead_times_days": [1], "usable_stock_units": 0},
            {"daily_demand": [1], "observed_lead_times_days": [1.5], "usable_stock_units": 0},
            {"daily_demand": [1], "observed_lead_times_days": [1], "usable_stock_units": float("inf")},
            {"daily_demand": [1], "observed_lead_times_days": [1], "usable_stock_units": True},
            {"daily_demand": [1e13], "observed_lead_times_days": [1], "usable_stock_units": 0},
            {"daily_demand": [1] * 731, "observed_lead_times_days": [1], "usable_stock_units": 0},
        ):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                assess_stockout_exposure(**kwargs)

    def test_po_3pl_and_incident_kernels_prioritize_human_follow_up(self):
        queue = prioritize_purchase_orders([
            {"purchase_order_id": "PO-1", "promised_date": "2026-09-20", "status": "open"},
            {"purchase_order_id": "PO-2", "status": "open"},
            {"purchase_order_id": "PO-3", "promised_date": "2026-10-05", "status": "delivered"},
        ], as_of="2026-09-22")
        self.assertEqual(queue["open_orders_assessed"], 2)
        self.assertEqual(queue["counts_by_priority"]["critical"], 2)
        scorecard = calculate_3pl_scorecard(
            [{"on_time": True, "in_full": True}, {"on_time": False, "in_full": True}],
            [{"expected_quantity": 10, "counted_quantity": 10}],
            [{"severity": "high"}],
        )
        self.assertEqual(scorecard["metrics"]["otif"], 0.5)
        self.assertEqual(scorecard["guardrails"]["high_or_critical_incidents"], "attention")
        self.assertEqual(incident_playbook("temperature excursion")["decision_status"], "human_owner_required")

    def test_3pl_scorecard_rejects_nonfinite_negative_counts_and_targets(self):
        for kwargs in (
            {"inventory_records": [{"expected_quantity": -1, "counted_quantity": 0}]},
            {"inventory_records": [{"expected_quantity": float("nan"), "counted_quantity": 0}]},
            {"inventory_records": [{"expected_quantity": True, "counted_quantity": 1}]},
            {"targets": {"otif": float("inf")}},
            {"targets": {"otif": 1.1}},
            {"targets": {"unapproved_metric": 0.9}},
        ):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                calculate_3pl_scorecard([], kwargs.get("inventory_records", []), [], kwargs.get("targets"))


if __name__ == "__main__":
    unittest.main()
