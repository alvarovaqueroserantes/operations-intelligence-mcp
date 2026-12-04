import hashlib
import io
import tempfile
import unittest
import zipfile
from pathlib import Path

from src.operations_brain.contracts import TenantContext
from src.operations_brain.workspace import WorkspaceStore
from src.operations_brain.workbench import run_po_inventory_exposure, run_workspace_flow


class WorkspaceTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.root = Path(self.directory.name)
        self.input_root = self.root / "input"
        self.input_root.mkdir()
        self.csv = self.input_root / "purchase_orders.csv"
        self.csv.write_text(
            "PO Number,Supplier,Promised Date,Status,Open Quantity\nPO-1,Acme,2026-10-01,open,10\n",
            encoding="utf-8",
        )
        self.context = TenantContext(
            tenant_id="tenant-a", subject_id="tester", scopes=("*",), origin="local"
        )
        self.store = WorkspaceStore(self.root / "workspaces", [self.input_root])

    def tearDown(self):
        self.directory.cleanup()

    def test_ingestion_is_ephemeral_and_preserves_row_lineage(self):
        manifest = self.store.ingest_file(self.context, self.csv, session_id="session-a")
        self.assertEqual(manifest.storage_class, "session")
        self.assertEqual(manifest.dataset_type, "purchase_orders")
        records = self.store.load_records(self.context, manifest.dataset_id)
        self.assertEqual(records[0]["purchase_order_id"], "PO-1")
        self.assertEqual(records[0]["_provenance"]["row"], 2)
        self.assertEqual(self.store.lineage(self.context, manifest.dataset_id)["data_boundary"], "tenant_private_only")

    def test_saved_dataset_is_tenant_bound(self):
        manifest = self.store.ingest_file(self.context, self.csv)
        retained = self.store.save_dataset(self.context, manifest.dataset_id, retention_days=30)
        self.assertEqual(retained.storage_class, "tenant")
        same_tenant_other_subject = self.context.model_copy(update={"subject_id": "colleague"})
        self.assertEqual(
            self.store.load_records(same_tenant_other_subject, manifest.dataset_id)[0]["purchase_order_id"], "PO-1"
        )
        non_admin_colleague = same_tenant_other_subject.model_copy(update={"scopes": ("workspace.read", "workspace.ingest")})
        with self.assertRaises(PermissionError):
            self.store.confirm_mapping(
                non_admin_colleague, manifest.dataset_id, {"purchase_order_id": "PO Number"}
            )
        other = TenantContext(tenant_id="tenant-b", subject_id="other", scopes=("*",), origin="local")
        with self.assertRaises(KeyError):
            self.store.load_records(other, manifest.dataset_id)

    def test_filesystem_session_is_creator_only_and_legacy_unbound_session_is_denied(self):
        manifest = self.store.ingest_file(self.context, self.csv)
        other = self.context.model_copy(update={"subject_id": "colleague"})
        self.assertEqual(self.store.list_datasets(other), [])
        for operation in (
            lambda: self.store.get_manifest(other, manifest.dataset_id),
            lambda: self.store.load_records(other, manifest.dataset_id),
            lambda: self.store.confirm_mapping(other, manifest.dataset_id, {"purchase_order_id": "PO Number"}),
            lambda: self.store.save_dataset(other, manifest.dataset_id, retention_days=30),
            lambda: self.store.delete_dataset(other, manifest.dataset_id),
        ):
            with self.subTest(operation=operation), self.assertRaises(KeyError):
                operation()
        self.assertEqual(self.store.load_records(self.context, manifest.dataset_id)[0]["purchase_order_id"], "PO-1")

        directory = self.store._find_dataset_directory(self.context.tenant_id, manifest.dataset_id, include_session=True)
        legacy = directory / "manifest.json"
        import json
        payload = json.loads(legacy.read_text(encoding="utf-8"))
        payload.pop("subject_id")
        legacy.write_text(json.dumps(payload), encoding="utf-8")
        with self.assertRaises(KeyError):
            self.store.load_records(self.context, manifest.dataset_id)
        self.assertEqual(self.store.list_datasets(self.context), [])

    def test_files_outside_the_authorized_root_are_rejected(self):
        external = self.root / "outside.csv"
        external.write_text("x\n1\n", encoding="utf-8")
        with self.assertRaises(PermissionError):
            self.store.ingest_file(self.context, external)

    def test_po_flow_returns_private_lineage_and_decision_brief(self):
        manifest = self.store.ingest_file(self.context, self.csv)
        result = run_workspace_flow(
            "purchase_order_queue", manifest, self.store.load_records(self.context, manifest.dataset_id), as_of="2026-10-02"
        )
        self.assertEqual(result["data_boundary"], "tenant_private_only")
        self.assertEqual(result["result"]["counts_by_priority"]["critical"], 1)
        self.assertEqual(result["decision_brief"]["facts"][0]["source_type"], "authorized_workspace_dataset")

    def test_remote_rows_are_volatile_subject_isolated_and_traceable(self):
        remote = TenantContext(tenant_id="tenant-a", subject_id="remote-user", scopes=("workspace.ingest", "workspace.read", "scenario.run", "admin"), origin="gateway")
        manifest = self.store.ingest_rows(remote, [{"PO Number": "PO-2", "Supplier": "Example", "Promised Date": "2026-09-20"}], dataset_name="sample POs")
        self.assertEqual(manifest.storage_medium, "memory")
        self.assertEqual(manifest.dataset_type, "purchase_orders")
        confirmed = self.store.confirm_mapping(remote, manifest.dataset_id, {"purchase_order_id": "PO Number", "promised_date": "Promised Date"})
        self.assertEqual(confirmed.confirmed_mapping["purchase_order_id"], "PO Number")
        self.assertEqual(self.store.load_records(remote, manifest.dataset_id)[0]["_provenance"], {"origin": "caller_supplied_rows", "row": 1})
        result = run_workspace_flow("purchase_order_queue", manifest, self.store.load_records(remote, manifest.dataset_id), as_of="2026-09-23")
        self.assertEqual(result["result"]["counts_by_priority"]["critical"], 1)
        self.assertEqual(result["decision_brief"]["status"], "needs_evidence")
        self.assertEqual(result["decision_brief"]["facts"], [])
        self.assertEqual(result["decision_brief"]["weak_signals"][0]["source_type"], "conversation_supplied_unverified_rows")
        self.assertEqual(self.store.lineage(remote, manifest.dataset_id)["data_boundary"], "tenant_private_only")
        self.assertEqual(list((self.root / "workspaces").rglob("manifest.json")), [])
        with self.assertRaises(PermissionError):
            self.store.save_dataset(remote, manifest.dataset_id, retention_days=30)
        other_subject = remote.model_copy(update={"subject_id": "another-user"})
        other_tenant = remote.model_copy(update={"tenant_id": "tenant-b"})
        self.assertEqual(self.store.list_datasets(other_subject), [])
        for outsider in (other_subject, other_tenant):
            with self.assertRaises(KeyError):
                self.store.load_records(outsider, manifest.dataset_id)
        self.store.delete_dataset(remote, manifest.dataset_id)
        self.assertEqual(self.store.list_datasets(remote), [])

    def test_inline_rows_enforce_size_shape_and_scope(self):
        remote = TenantContext(tenant_id="tenant-a", subject_id="remote-user", scopes=("workspace.ingest", "workspace.read"), origin="gateway")
        invalid_rows = [
            [],
            [{"nested": {"not": "flat"}}],
            [{"_provenance": "forged"}],
            [{"value": float("nan")}],
            [{"text": "x" * (256 * 1024)}],
            [{"value": index} for index in range(501)],
        ]
        for rows in invalid_rows:
            with self.subTest(rows_type=str(type(rows)), rows_count=len(rows)):
                with self.assertRaises(ValueError):
                    self.store.ingest_rows(remote, rows)
        with self.assertRaises(ValueError):
            self.store.ingest_rows(remote, [{"value": 1}], dataset_name="../escape")
        read_only = remote.model_copy(update={"scopes": ("workspace.read",)})
        with self.assertRaises(PermissionError):
            self.store.ingest_rows(read_only, [{"value": 1}])
        with self.assertRaises(PermissionError):
            self.store.ingest_file(remote, self.csv)

    def test_po_inventory_exposure_joins_by_sku_and_keeps_both_lineages(self):
        remote = TenantContext(tenant_id="tenant-a", subject_id="remote-user", scopes=("workspace.ingest", "workspace.read", "scenario.run"), origin="gateway")
        orders = self.store.ingest_rows(remote, [
            {"PO Number": "PO-A", "SKU": "A", "Promised Date": "2026-09-30", "Status": "open"},
            {"PO Number": "PO-B", "SKU": "B", "Promised Date": "2026-09-20", "Status": "open"},
            {"PO Number": "PO-closed", "SKU": "A", "Promised Date": "2026-09-24", "Status": "received"},
        ], schema_hint="purchase_orders")
        stock = self.store.ingest_rows(remote, [
            {"SKU": "A", "Current Stock": 10, "Daily Demand": "3,3,3", "Lead Time": 7},
            {"SKU": "B", "Current Stock": 100, "Daily Demand": "1,1,1", "Lead Time": 7},
        ], schema_hint="inventory_snapshot")
        result = run_po_inventory_exposure(
            orders, self.store.load_records(remote, orders.dataset_id),
            stock, self.store.load_records(remote, stock.dataset_id), as_of="2026-09-23",
        )
        self.assertEqual(result["result"]["open_po_lines_assessed"], 2)
        self.assertEqual(result["result"]["matched_skus_assessed"], 2)
        self.assertEqual(result["result"]["skus_with_critical_or_high_priority"], 2)
        self.assertEqual(result["result"]["items"][0]["item_id"], "B")
        self.assertEqual(result["result"]["items"][0]["reason"], "first_po_promise_overdue")
        self.assertIsNone(result["result"]["items"][0]["estimated_shortfall_units"])
        self.assertEqual(result["result"]["skus_with_quantified_shortfall"], 1)
        self.assertEqual(result["result"]["items"][1]["estimated_shortfall_units"], 11.0)
        self.assertEqual(result["result"]["items"][1]["source_rows"]["first_purchase_orders"][0]["row"], 1)
        self.assertEqual(result["decision_brief"]["status"], "needs_evidence")
        self.assertEqual(len(result["decision_brief"]["weak_signals"]), 2)
        self.assertEqual(result["decision_brief"]["facts"], [])
        self.assertEqual(result["data_boundary"], "tenant_private_only")

    def test_verified_local_po_and_stock_files_still_require_human_review(self):
        po_file = self.input_root / "po_with_sku.csv"
        stock_file = self.input_root / "stock.csv"
        po_file.write_text("PO Number,SKU,Promised Date,Status\nPO-A,A,2026-09-30,open\n", encoding="utf-8")
        stock_file.write_text('SKU,Current Stock,Daily Demand,Lead Time\nA,10,"3,3,3",7\n', encoding="utf-8")
        orders = self.store.ingest_file(self.context, po_file)
        stock = self.store.ingest_file(self.context, stock_file)
        orders = self.store.confirm_mapping(self.context, orders.dataset_id, orders.proposed_mapping)
        stock = self.store.confirm_mapping(self.context, stock.dataset_id, stock.proposed_mapping)
        result = run_po_inventory_exposure(
            orders, self.store.load_records(self.context, orders.dataset_id),
            stock, self.store.load_records(self.context, stock.dataset_id), as_of="2026-09-23",
        )
        self.assertEqual(result["result"]["items"][0]["estimated_shortfall_units"], 11.0)
        self.assertEqual(result["decision_brief"]["status"], "human_review_required")
        self.assertEqual(len(result["decision_brief"]["facts"]), 2)
        self.assertEqual(result["decision_brief"]["data_gaps"], [])

    def test_po_inventory_exposure_refuses_ambiguous_or_cross_subject_data(self):
        remote = TenantContext(tenant_id="tenant-a", subject_id="remote-user", scopes=("workspace.ingest", "workspace.read"), origin="gateway")
        orders = self.store.ingest_rows(remote, [{"PO Number": "PO-A", "SKU": "A", "Promised Date": "2026-09-30", "Status": "open"}])
        stock = self.store.ingest_rows(remote, [
            {"SKU": "A", "Current Stock": 10, "Daily Demand": "3,3"},
            {"SKU": "A", "Current Stock": 20, "Daily Demand": "3,3"},
        ], schema_hint="inventory_snapshot")
        result = run_po_inventory_exposure(
            orders, self.store.load_records(remote, orders.dataset_id),
            stock, self.store.load_records(remote, stock.dataset_id), as_of="2026-09-23",
        )
        self.assertEqual(result["result"]["matched_skus_assessed"], 0)
        self.assertEqual(result["result"]["duplicate_inventory_skus"], ["A"])
        self.assertEqual(result["decision_brief"]["status"], "needs_evidence")
        with self.assertRaises(ValueError):
            run_po_inventory_exposure(orders, [], orders, [], as_of="2026-09-23")
        with self.assertRaises(PermissionError):
            run_po_inventory_exposure(
                orders, [], stock.model_copy(update={"subject_id": "other-user"}), [], as_of="2026-09-23"
            )
        with self.assertRaises(PermissionError):
            run_po_inventory_exposure(
                orders, [], stock.model_copy(update={"tenant_id": "tenant-b"}), [], as_of="2026-09-23"
            )
        outsider = remote.model_copy(update={"subject_id": "other-user"})
        with self.assertRaises(KeyError):
            self.store.load_records(outsider, stock.dataset_id)

    def test_po_inventory_exposure_rejects_nonfinite_inventory_values(self):
        remote = TenantContext(tenant_id="tenant-a", subject_id="remote-user", scopes=("workspace.ingest", "workspace.read"), origin="gateway")
        orders = self.store.ingest_rows(remote, [{"PO Number": "PO-A", "SKU": "A", "Promised Date": "2026-09-30", "Status": "open"}])
        stock = self.store.ingest_rows(remote, [{"SKU": "A", "Current Stock": "nan", "Daily Demand": "1,2"}], schema_hint="inventory_snapshot")
        result = run_po_inventory_exposure(
            orders, self.store.load_records(remote, orders.dataset_id),
            stock, self.store.load_records(remote, stock.dataset_id), as_of="2026-09-23",
        )
        self.assertEqual(result["result"]["matched_skus_assessed"], 0)
        self.assertIn("matched inventory SKU lacks valid nonnegative stock or demand history", result["decision_brief"]["data_gaps"])

    def test_po_inventory_does_not_silently_drop_bad_demand_observations(self):
        remote = TenantContext(tenant_id="tenant-a", subject_id="remote-user", scopes=("workspace.ingest", "workspace.read", "scenario.run"), origin="gateway")
        orders = self.store.ingest_rows(remote, [{"PO Number": "PO-A", "SKU": "A", "Promised Date": "2026-09-30", "Status": "open"}])
        stock = self.store.ingest_rows(remote, [
            {"SKU": "A", "Current Stock": 10, "Daily Demand": "3,nan,3"},
        ], schema_hint="inventory_snapshot")
        result = run_po_inventory_exposure(
            orders, self.store.load_records(remote, orders.dataset_id),
            stock, self.store.load_records(remote, stock.dataset_id), as_of="2026-09-23",
        )
        self.assertEqual(result["result"]["matched_skus_assessed"], 0)
        self.assertEqual(result["decision_brief"]["status"], "needs_evidence")

    def test_remote_csv_upload_is_hash_bound_private_and_memory_only(self):
        remote = TenantContext(tenant_id="tenant-a", subject_id="remote-user", scopes=("workspace.ingest", "workspace.read", "scenario.run", "admin"), origin="gateway")
        content = b"PO Number,SKU,Promised Date,Status\nPO-1,A,2026-09-20,open\n"
        digest = hashlib.sha256(content).hexdigest()
        manifest = self.store.ingest_uploaded_file(remote, "orders.csv", content, expected_sha256=digest)
        self.assertEqual(manifest.file_type, "csv")
        self.assertEqual(manifest.storage_medium, "memory")
        self.assertEqual(manifest.content_sha256, digest)
        records = self.store.load_records(remote, manifest.dataset_id)
        self.assertEqual(records[0]["purchase_order_id"], "PO-1")
        self.assertEqual(records[0]["_provenance"], {"file_name": "orders.csv", "sheet": None, "row": 2, "origin": "authenticated_upload"})
        self.assertEqual(
            run_workspace_flow("purchase_order_queue", manifest, records, as_of="2026-09-23")["decision_brief"]["status"],
            "needs_evidence",
        )
        manifest = self.store.confirm_mapping(remote, manifest.dataset_id, manifest.proposed_mapping)
        brief = run_workspace_flow("purchase_order_queue", manifest, records, as_of="2026-09-23")["decision_brief"]
        self.assertEqual(brief["status"], "human_review_required")
        self.assertEqual(brief["facts"][0]["source_type"], "authenticated_uploaded_workspace_file")
        self.assertEqual(self.store.lineage(remote, manifest.dataset_id)["content_sha256"], digest)
        self.assertEqual(list((self.root / "workspaces").rglob("source.csv")), [])
        self.assertEqual(list((self.root / "workspaces").rglob("manifest.json")), [])
        with self.assertRaises(PermissionError):
            self.store.save_dataset(remote, manifest.dataset_id, retention_days=30)
        for outsider in (remote.model_copy(update={"subject_id": "another-user"}), remote.model_copy(update={"tenant_id": "tenant-b"})):
            with self.assertRaises(KeyError):
                self.store.load_records(outsider, manifest.dataset_id)

    def test_remote_xlsx_upload_preserves_sheet_rows_without_formula_execution(self):
        from openpyxl import Workbook

        remote = TenantContext(tenant_id="tenant-a", subject_id="remote-user", scopes=("workspace.ingest", "workspace.read"), origin="gateway")
        workbook = Workbook()
        worksheet = workbook.active
        worksheet.title = "Stock"
        worksheet.append(["SKU", "Current Stock", "Daily Demand", "Lead Time"])
        worksheet.append(["A", 10, "3,3,3", 7])
        content = io.BytesIO()
        workbook.save(content)
        manifest = self.store.ingest_uploaded_file(remote, "stock.xlsx", content.getvalue(), schema_hint="inventory_snapshot")
        self.assertEqual(manifest.dataset_type, "inventory_snapshot")
        self.assertIn("cached values", manifest.quality.warnings[0])
        records = self.store.load_records(remote, manifest.dataset_id)
        self.assertEqual(records[0]["item_id"], "A")
        self.assertEqual(records[0]["_provenance"]["sheet"], "Stock")
        self.assertEqual(records[0]["_provenance"]["row"], 2)

    def test_remote_upload_rejects_paths_binary_mismatch_and_archive_abuse(self):
        remote = TenantContext(tenant_id="tenant-a", subject_id="remote-user", scopes=("workspace.ingest",), origin="gateway")
        for name, content in (
            ("../orders.csv", b"a\n1\n"),
            ("orders.exe", b"a\n1\n"),
            ("orders.csv", b"a\x00b\n1\n"),
            ("orders.csv", b"a,a\n1,2\n"),
            ("orders.xlsx", b"PK\x03\x04invalid"),
        ):
            with self.subTest(name=name, content=content):
                with self.assertRaises(ValueError):
                    self.store.ingest_uploaded_file(remote, name, content)
        with self.assertRaises(ValueError):
            self.store.ingest_uploaded_file(remote, "orders.csv", b"a\n1\n", expected_sha256="0" * 64)
        with self.assertRaises(ValueError):
            self.store.ingest_uploaded_file(remote, "orders.csv", b"x" * (8 * 1024 * 1024 + 1))
        archive = io.BytesIO()
        with zipfile.ZipFile(archive, "w") as output:
            output.writestr("[Content_Types].xml", "types")
            output.writestr("xl/workbook.xml", "workbook")
            output.writestr("xl/vbaProject.bin", "macro")
        with self.assertRaises(ValueError):
            self.store.ingest_uploaded_file(remote, "macro.xlsx", archive.getvalue())


if __name__ == "__main__":
    unittest.main()
