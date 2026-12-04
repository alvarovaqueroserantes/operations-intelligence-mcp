import tempfile
import unittest
from pathlib import Path

from src.operations_brain.contracts import TenantContext
from src.operations_brain.daily_brief import compile_daily_operations_brief
from src.operations_brain.workspace import WorkspaceStore
from src.operations_brain.workbench import run_workspace_flow


class DailyBriefTests(unittest.TestCase):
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

    def _files(self, *, stock_date="2026-09-23", event_date="2026-09-22", confirm=True):
        files = {
            "purchase_orders": ("orders.csv", "PO Number,SKU,Promised Date,Status\nPO-A,A,2026-09-30,open\n"),
            "inventory_snapshot": (
                "inventory.csv",
                f'SKU,Current Stock,Daily Demand,Lead Time,Snapshot Date\nA,10,"3,3,3",7,{stock_date}\n',
            ),
            "three_pl_service": (
                "three_pl.csv",
                "On Time,In Full,Expected Quantity,Counted Quantity,Severity,Event Date\n"
                + f"No,Yes,,,,{event_date}\n"
                + "".join(f"Yes,Yes,,,,{event_date}\n" for _ in range(9))
                + f",,10,9,,{event_date}\n"
                + f",,,,high,{event_date}\n",
            ),
        }
        manifests = []
        records = []
        for profile, (name, content) in files.items():
            path = self.input_root / name
            path.write_text(content, encoding="utf-8")
            manifest = self.store.ingest_file(self.context, path, schema_hint=profile)
            if confirm:
                manifest = self.store.confirm_mapping(
                    self.context, manifest.dataset_id, manifest.proposed_mapping, dataset_type=profile
                )
            manifests.append(manifest)
            records.append(self.store.load_records(self.context, manifest.dataset_id))
        return manifests, records

    def test_valid_files_make_one_traceable_action_brief_without_auto_approval(self):
        manifests, records = self._files()
        result = compile_daily_operations_brief(
            manifests[0], records[0], manifests[1], records[1], manifests[2], records[2], as_of="2026-09-23"
        )
        self.assertEqual(result["metrics"]["critical_or_high_stock_skus"], 1)
        self.assertEqual(result["metrics"]["three_pl_eligible_orders"], 10)
        self.assertEqual(result["metrics"]["three_pl_otif"], 0.9)
        self.assertEqual(result["metrics"]["three_pl_inventory_accuracy"], 0.0)
        self.assertEqual(result["metrics"]["three_pl_high_or_critical_incidents"], 1)
        self.assertEqual(result["action_queue"][0]["reason"], "high_or_critical_3pl_incident")
        self.assertEqual(result["action_queue"][0]["source_rows"][0]["row"], 13)
        self.assertEqual(result["decision_brief"]["status"], "human_review_required")
        self.assertEqual(result["decision_brief"]["data_boundary"], "tenant_private_only")
        self.assertEqual(len(result["decision_brief"]["facts"]), 3)
        self.assertEqual(result["decision_brief"]["data_gaps"], [])
        self.assertTrue(all(item["requires_human_confirmation"] for item in result["action_queue"]))

    def test_stale_dates_and_unconfirmed_mapping_are_blocking_gaps(self):
        manifests, records = self._files(stock_date="2026-09-19", event_date="2026-08-01", confirm=False)
        result = compile_daily_operations_brief(
            manifests[0], records[0], manifests[1], records[1], manifests[2], records[2], as_of="2026-09-23"
        )
        gaps = result["decision_brief"]["data_gaps"]
        self.assertEqual(result["decision_brief"]["status"], "needs_evidence")
        self.assertTrue(any("inventory snapshot" in item for item in gaps))
        self.assertTrue(any("3PL events" in item for item in gaps))
        self.assertTrue(any("mapping" in item for item in gaps))

    def test_subject_and_tenant_boundary_not_bypassed_by_composition(self):
        manifests, records = self._files()
        outsider = self.context.model_copy(update={"subject_id": "other-person"})
        with self.assertRaises(KeyError):
            self.store.load_records(outsider, manifests[1].dataset_id)
        with self.assertRaises(PermissionError):
            compile_daily_operations_brief(
                manifests[0], records[0], manifests[1].model_copy(update={"tenant_id": "other"}), records[1],
                manifests[2], records[2], as_of="2026-09-23",
            )
        with self.assertRaises(PermissionError):
            compile_daily_operations_brief(
                manifests[0], records[0], manifests[1].model_copy(update={"subject_id": "other-person"}), records[1],
                manifests[2], records[2], as_of="2026-09-23",
            )
        with self.assertRaises(ValueError):
            compile_daily_operations_brief(
                manifests[0], records[0], manifests[1], records[1], manifests[1], records[1], as_of="2026-09-23"
            )

    def test_partial_3pl_flags_remain_in_missing_data_denominator(self):
        manifest = self.store.ingest_rows(
            self.context, [{"On Time": "Yes", "In Full": ""}, {"On Time": "Yes", "In Full": "Yes"}],
            schema_hint="three_pl_service",
        )
        result = run_workspace_flow("3pl", manifest, self.store.load_records(self.context, manifest.dataset_id))
        self.assertEqual(result["result"]["denominators"]["eligible_orders"], 1)
        self.assertEqual(result["result"]["missing_data"]["orders_without_complete_otif_flags"], 1)
        self.assertEqual(result["decision_brief"]["status"], "needs_evidence")
        self.assertEqual(result["decision_brief"]["data_boundary"], "tenant_private_only")


if __name__ == "__main__":
    unittest.main()
