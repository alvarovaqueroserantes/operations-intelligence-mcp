import unittest
from pathlib import Path

from src.operations_brain.engine import OperationalBrain, hhi
from src.operations_brain.planner import plan_operation_query


ROOT = Path(__file__).resolve().parents[1]


class OperationalBrainTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.brain = OperationalBrain.from_json(ROOT / "data" / "demo_graph.json")

    def test_landed_cost_and_unit_cost(self):
        result = self.brain.calculate_landed_cost({"quantity": 100, "purchase": 1000, "freight": 100, "duty": 50})
        self.assertEqual(result["total"], 1150.0)
        self.assertEqual(result["unit_landed_cost"], 11.5)

    def test_landed_cost_accepts_unit_price_without_silent_zero(self):
        result = self.brain.calculate_landed_cost({"quantity": 2, "unit_price": 10, "currency": "EUR"})
        self.assertEqual(result["lines"]["purchase"], 20)
        self.assertEqual(result["total"], 20)
        self.assertEqual(result["unit_landed_cost"], 10)
        self.assertEqual(result["missing_inputs"], ["freight", "duty"])
        self.assertEqual(result["cost_scope"], "provided_components_only")

    def test_landed_cost_requires_purchase_and_distinguishes_zero_duty(self):
        with self.assertRaisesRegex(ValueError, "Purchase cost is required"):
            self.brain.calculate_landed_cost({"quantity": 2, "freight": 3})
        result = self.brain.calculate_landed_cost({"quantity": 2, "unit_cost": 10, "duty": 0})
        self.assertEqual(result["missing_inputs"], ["freight"])
        with self.assertRaisesRegex(ValueError, "either purchase"):
            self.brain.calculate_landed_cost({"quantity": 2, "purchase": 20, "unit_price": 10})

    def test_supplier_profile_keeps_evidence(self):
        result = self.brain.supplier_profile("supplier_vn_001")
        self.assertEqual(result["country" if "country" in result else "attributes"]["country"], "Country B")
        self.assertEqual(result["evidence"][0]["source_type"], "company_claim")

    def test_alternatives_and_coverage(self):
        result = self.brain.find_alternatives("stamped metal", exclude_country="China")
        self.assertEqual(result[0]["supplier_id"], "supplier_vn_001")
        self.assertEqual(self.brain.evidence_coverage("supplier_vn_001")["status"], "ready_for_review")

    def test_disruption_propagates_to_customer(self):
        result = self.brain.simulate_disruption("supplier_cn_001")
        impacted_ids = {row["node_id"] for row in result["affected"]}
        self.assertIn("customer_eu_001", impacted_ids)

    def test_hhi_is_concentration(self):
        self.assertEqual(hhi([0.5, 0.5]), 0.5)
        self.assertEqual(hhi([1.0]), 1.0)

    def test_sourcing_case_combines_cost_and_evidence(self):
        result = self.brain.analyze_sourcing_case(
            "stamped metal",
            {
                "supplier_vn_001": {"purchase": 8, "freight": 1, "duty": 0, "quantity": 100},
            },
            exclude_country="China",
        )
        self.assertEqual(result["decision_status"], "human_review_required")
        self.assertEqual(result["candidates"][0]["supplier_id"], "supplier_vn_001")
        self.assertIsNotNone(result["candidates"][0]["landed_cost"])

    def test_query_planner_exposes_sources_and_gaps(self):
        result = plan_operation_query("Should we compare China and Country B landed cost and port risk?")
        self.assertIn("landed_cost", result["intents"])
        self.assertIn("network_risk", result["intents"])
        self.assertTrue(any(item["source_id"] == "unctad" for item in result["source_plan"]))
        self.assertIn("Incoterm", result["missing_inputs"])

    def test_shipment_planner_routes_private_rows_to_authorized_flow(self):
        result = plan_operation_query("Revisa el tracking de los envíos y las alertas de temperatura")
        self.assertIn("shipment_visibility", result["intents"])
        self.assertIn("shipment_exception_triage", result["method_plan"])
        self.assertEqual(result["workspace_handoff"]["flow"], "shipment_exceptions")
        self.assertEqual(result["workspace_handoff"]["data_boundary"], "tenant_private_only")
        self.assertEqual(result["source_plan"], [])


if __name__ == "__main__":
    unittest.main()
