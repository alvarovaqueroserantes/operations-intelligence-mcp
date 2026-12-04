import tempfile
import unittest
from pathlib import Path

from src.operations_brain.contracts import TenantContext
from src.operations_brain.shipment_triage import triage_shipments
from src.operations_brain.workbench import run_workspace_flow
from src.operations_brain.workspace import WorkspaceStore


class ShipmentTriageTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        root = Path(self.temp.name)
        self.input_root = root / "input"
        self.input_root.mkdir()
        self.store = WorkspaceStore(root / "workspaces", [self.input_root])
        self.context = TenantContext(
            tenant_id="portfolio", subject_id="operator", scopes=("workspace.ingest", "workspace.read", "scenario.run"),
            origin="local",
        )

    def tearDown(self):
        self.temp.cleanup()

    def test_csv_shipment_follow_up_is_traceable_and_keeps_qa_human_owned(self):
        path = self.input_root / "shipments.csv"
        path.write_text(
            "Shipment ID,Promised Delivery Date,Shipment Status,Carrier ETA,Last Event Date,Customs Status,"
            "Temperature Controlled,Temperature Alert,Shipment Value,Currency\n"
            "S-1,2026-09-20,in_transit,2026-09-25,2026-09-21,released,no,no,1000.00,EUR\n"
            "S-2,2026-09-27,in_transit,2026-09-29,2026-09-22,held,yes,yes,250.00,EUR\n"
            "S-3,2026-09-19,delivered,2026-09-19,2026-09-19,released,no,no,100.00,EUR\n"
            "S-4,2026-09-30,in_transit,2026-09-30,2026-09-23,released,no,no,50.00,EUR\n",
            encoding="utf-8",
        )
        manifest = self.store.ingest_file(self.context, path)
        self.assertEqual(manifest.dataset_type, "shipments")
        records = self.store.load_records(self.context, manifest.dataset_id)
        unconfirmed = run_workspace_flow("shipment_exceptions", manifest, records, as_of="2026-09-23", stale_after_days=1)
        self.assertEqual(unconfirmed["decision_brief"]["status"], "needs_evidence")
        manifest = self.store.confirm_mapping(self.context, manifest.dataset_id, manifest.proposed_mapping)
        result = run_workspace_flow("shipment_exceptions", manifest, records, as_of="2026-09-23", stale_after_days=1)
        details = result["result"]
        self.assertEqual(details["shipments_assessed_for_follow_up"], 3)
        self.assertEqual(details["closed_shipments_excluded"], 1)
        self.assertEqual(details["counts_by_priority"]["critical"], 2)
        self.assertEqual(details["overdue_vs_promise"], 1)
        self.assertEqual(details["reported_eta_slips"], 2)
        self.assertEqual(details["customs_holds_reported"], 1)
        self.assertEqual(details["temperature_alerts_reported"], 1)
        self.assertEqual(details["flagged_shipment_value_by_currency"], {"EUR": "1250.00"})
        self.assertEqual(details["items"][0]["days_overdue_vs_promise"], 3)
        self.assertEqual(details["items"][0]["source_row"]["row"], 2)
        self.assertEqual(details["items"][1]["owner"], "quality_and_operations")
        self.assertIn("QA", details["items"][1]["suggested_action"])
        self.assertEqual(result["decision_brief"]["status"], "human_review_required")
        self.assertEqual(result["decision_brief"]["data_boundary"], "tenant_private_only")
        self.assertEqual(result["decision_brief"]["data_gaps"], [])
        self.assertTrue(any("QA" in item["action"] for item in result["decision_brief"]["actions"]))
        self.assertTrue(any("No prometer" in item for item in result["decision_brief"]["kill_criteria"]))

    def test_duplicate_ids_and_invalid_values_are_not_silently_counted(self):
        rows = [
            {"shipment_id": "X", "shipment_status": "in_transit", "promised_delivery_date": "2026-09-20"},
            {"shipment_id": "X", "shipment_status": "in_transit", "promised_delivery_date": "2026-09-30"},
            {"shipment_id": "Y", "shipment_status": "in_transit", "promised_delivery_date": "bad-date",
             "last_event_date": "2026-09-25", "temperature_controlled": "yes", "shipment_value": "nan", "currency": "EUR"},
        ]
        result, gaps = triage_shipments(rows, as_of="2026-09-23", stale_after_days=2)
        self.assertEqual(result["duplicate_shipment_ids_excluded"], ["X"])
        self.assertEqual(result["shipments_assessed_for_follow_up"], 1)
        self.assertEqual(result["flagged_shipment_value_by_currency"], {})
        self.assertIsNone(result["items"][0]["days_since_tracking_event"])
        self.assertTrue(any("duplicate" in gap for gap in gaps))
        self.assertTrue(any("temperature-controlled" in gap for gap in gaps))
        self.assertTrue(any("future-dated" in gap for gap in gaps))
        self.assertTrue(any("invalid shipment value" in gap for gap in gaps))

    def test_remote_rows_remain_unverified_and_wrong_dataset_is_rejected(self):
        remote = self.context.model_copy(update={"origin": "gateway"})
        manifest = self.store.ingest_rows(remote, [
            {"Shipment ID": "S-1", "Promised Delivery Date": "2026-09-20", "Shipment Status": "in_transit"}
        ], schema_hint="shipments")
        result = run_workspace_flow("shipments", manifest, self.store.load_records(remote, manifest.dataset_id), as_of="2026-09-23")
        self.assertEqual(result["result"]["counts_by_priority"]["critical"], 1)
        self.assertEqual(result["decision_brief"]["status"], "needs_evidence")
        self.assertEqual(result["decision_brief"]["weak_signals"][0]["classification"], "weak_signal")
        with self.assertRaises(ValueError):
            run_workspace_flow("inventory_risk", manifest, [], as_of="2026-09-23")
        with self.assertRaises(ValueError):
            run_workspace_flow("shipment_exceptions", manifest, [], stale_after_days=0)
        with self.assertRaises(ValueError):
            run_workspace_flow("purchase_order_queue", manifest, [], stale_after_days=3)

    def test_closed_cold_chain_without_condition_evidence_stays_visible(self):
        rows = [
            {"shipment_id": "DELIVERED-1", "shipment_status": "delivered", "temperature_controlled": "yes",
             "temperature_alert": "", "promised_delivery_date": "2026-09-01", "customs_status": "held"},
            {"shipment_id": "DELIVERED-2", "shipment_status": "delivered", "temperature_controlled": "yes",
             "temperature_alert": "yes", "promised_delivery_date": "2026-09-01"},
            {"shipment_id": "DELIVERED-3", "shipment_status": "delivered", "temperature_controlled": "yes",
             "temperature_alert": "no", "promised_delivery_date": "2026-09-01"},
        ]
        result, gaps = triage_shipments(rows, as_of="2026-09-23")
        self.assertEqual(result["shipments_assessed_for_follow_up"], 2)
        self.assertEqual(result["closed_shipments_excluded"], 1)
        self.assertEqual(result["closed_quality_followups"], 2)
        self.assertEqual(result["temperature_conditions_unverified"], 1)
        self.assertEqual(result["overdue_vs_promise"], 0)
        self.assertEqual(result["customs_holds_reported"], 0)
        self.assertEqual(result["items"][0]["priority"], "critical")
        self.assertEqual(result["items"][1]["priority"], "high")
        self.assertEqual(result["items"][1]["owner"], "quality_and_operations")
        self.assertTrue(any("temperature-controlled" in gap for gap in gaps))

        clean, clean_gaps = triage_shipments([rows[2]], as_of="2026-09-23")
        self.assertEqual(clean["shipments_assessed_for_follow_up"], 0)
        self.assertEqual(clean_gaps, [])

    def test_flagged_value_never_adds_unlike_currencies_or_missing_currency(self):
        rows = [
            {"shipment_id": "E", "shipment_status": "open", "promised_delivery_date": "2026-09-20",
             "shipment_value": "100.25", "currency": "EUR"},
            {"shipment_id": "U", "shipment_status": "open", "promised_delivery_date": "2026-09-20",
             "shipment_value": "50.10", "currency": "USD"},
            {"shipment_id": "M", "shipment_status": "open", "promised_delivery_date": "2026-09-20",
             "shipment_value": "999.00"},
        ]
        result, gaps = triage_shipments(rows, as_of="2026-09-23")
        self.assertEqual(result["flagged_shipment_value_by_currency"], {"EUR": "100.25", "USD": "50.10"})
        self.assertTrue(any("currency" in gap for gap in gaps))


if __name__ == "__main__":
    unittest.main()
