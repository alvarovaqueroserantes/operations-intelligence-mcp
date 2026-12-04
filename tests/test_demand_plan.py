import tempfile
import unittest
from io import BytesIO
from datetime import datetime
from pathlib import Path

from openpyxl import Workbook

from src.operations_brain.contracts import TenantContext
from src.operations_brain.demand_plan import diagnose_demand_plan
from src.operations_brain.workbench import run_workspace_flow
from src.operations_brain.workspace import WorkspaceStore


def plan_row(item="A", start="2026-09-01", end="2026-09-07", frozen="2026-08-31", forecast=12, actual=10, **other):
    return {
        "item_id": item, "site_id": "MAD", "unit_of_measure": "EA", "actual_basis": "demand",
        "period_start": start, "period_end": end, "forecast_as_of": frozen,
        "forecast_quantity": forecast, "actual_quantity": actual,
        "_provenance": {"row": 2}, **other,
    }


class DemandPlanTests(unittest.TestCase):
    def test_completed_frozen_periods_report_wape_and_signed_bias_without_service_claim(self):
        rows = [
            plan_row(forecast=12, actual=10),
            plan_row(start="2026-09-08", end="2026-09-14", frozen="2026-09-07", forecast=8, actual=10),
            plan_row(item="B", forecast=5, actual=0),
            plan_row(item="B", start="2026-09-08", end="2026-09-14", frozen="2026-09-07", forecast=0, actual=5),
        ]
        result, gaps = diagnose_demand_plan(rows, as_of="2026-09-23")
        self.assertEqual(gaps, [])
        self.assertEqual(result["eligible_pairs"], 4)
        self.assertEqual(result["portfolio"]["absolute_error_units"], 14.0)
        self.assertEqual(result["portfolio"]["signed_bias_units"], 0.0)
        self.assertEqual(result["portfolio"]["wape"], 0.56)
        self.assertEqual(result["portfolio"]["zero_actual_periods"], 1)
        self.assertEqual(result["portfolio_scope"]["period_days"], 7)
        self.assertIn("not a service-level measure", result["warning"])
        self.assertEqual(result["series"][0]["source_rows"][0]["row"], 2)

    def test_zero_actual_has_no_percentage_accuracy(self):
        result, gaps = diagnose_demand_plan([plan_row(forecast=5, actual=0)], as_of="2026-09-23")
        self.assertIsNone(result["portfolio"]["wape"])
        self.assertIsNone(result["portfolio"]["signed_bias_ratio"])
        self.assertEqual(result["portfolio"]["signed_bias_units"], 5.0)
        self.assertIn("undefined", " ".join(gaps))

    def test_duplicate_snapshots_are_both_excluded(self):
        result, gaps = diagnose_demand_plan([plan_row(), plan_row(forecast=8)], as_of="2026-09-23")
        self.assertEqual(result["eligible_pairs"], 0)
        self.assertEqual(result["rows_excluded"], 2)
        self.assertEqual(result["exclusion_counts"]["duplicate_item_site_period"], 2)
        self.assertIn("duplicate_item_site_period", " ".join(gaps))

    def test_hindsight_version_does_not_leave_a_convenient_original_selected(self):
        original = plan_row()
        revision = plan_row(frozen="2026-09-02", forecast=30)
        result, _ = diagnose_demand_plan([original, revision], as_of="2026-09-23")
        self.assertEqual(result["eligible_pairs"], 0)
        self.assertEqual(result["exclusion_counts"]["duplicate_item_site_period"], 2)
        self.assertEqual(result["exclusion_counts"]["forecast_not_frozen_before_period"], 1)

    def test_overlapping_periods_are_not_double_counted(self):
        rows = [plan_row(), plan_row(start="2026-09-07", end="2026-09-13", frozen="2026-09-06")]
        result, _ = diagnose_demand_plan(rows, as_of="2026-09-23")
        self.assertEqual(result["eligible_pairs"], 0)
        self.assertEqual(result["exclusion_counts"]["overlapping_item_site_periods"], 2)

    def test_hindsight_future_and_bad_quantity_are_excluded_with_lineage(self):
        rows = [
            plan_row(frozen="2026-09-01"),
            plan_row(item="B", start="2026-09-22", end="2026-09-28", frozen="2026-09-21"),
            plan_row(item="C", forecast="1,000"),
        ]
        result, gaps = diagnose_demand_plan(rows, as_of="2026-09-23")
        self.assertEqual(result["rows_excluded"], 3)
        self.assertEqual(result["exclusion_counts"]["forecast_not_frozen_before_period"], 1)
        self.assertEqual(result["exclusion_counts"]["period_not_completed_as_of_date"], 1)
        self.assertEqual(result["exclusion_counts"]["missing_or_invalid_nonnegative_quantity"], 1)
        self.assertEqual(result["excluded_row_examples"][0]["source_row"], {"row": 2})
        self.assertIn("no completed", " ".join(gaps))

    def test_mixed_units_or_horizons_withhold_portfolio_rollup(self):
        rows = [
            plan_row(),
            plan_row(item="B", unit_of_measure="KG"),
            plan_row(item="C", frozen="2026-08-30"),
        ]
        result, gaps = diagnose_demand_plan(rows, as_of="2026-09-23")
        self.assertEqual(result["series_count"], 3)
        self.assertIsNone(result["portfolio"])
        self.assertIn("portfolio roll-up withheld", " ".join(gaps))

    def test_excel_midnight_date_is_accepted_but_intraday_timestamp_is_not(self):
        row = plan_row(period_start="2026-09-01 00:00:00", period_end="2026-09-07 00:00:00",
                       forecast_as_of="2026-08-31 00:00:00")
        result, gaps = diagnose_demand_plan([row], as_of="2026-09-23")
        self.assertEqual(result["eligible_pairs"], 1)
        self.assertEqual(gaps, [])
        row["forecast_as_of"] = datetime(2026, 8, 31, 12, 0)
        invalid, _ = diagnose_demand_plan([row], as_of="2026-09-23")
        self.assertEqual(invalid["eligible_pairs"], 0)

    def test_workspace_csv_mapping_and_private_brief(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "plan.csv"
            source.write_text(
                "SKU,Warehouse,UOM,Actual Basis,Period Start,Period End,Forecast Freeze Date,Forecast Qty,Actual Qty\n"
                "A,MAD,EA,demand,2026-09-01,2026-09-07,2026-08-31,12,10\n",
                encoding="utf-8",
            )
            store = WorkspaceStore(root / "workspace", [root])
            context = TenantContext(tenant_id="t1", subject_id="owner", scopes=("*",), origin="local")
            manifest = store.ingest_file(context, source)
            self.assertEqual(manifest.dataset_type, "demand_plan")
            self.assertEqual(len(manifest.proposed_mapping), 9)
            provisional = run_workspace_flow("demand_plan_diagnostics", manifest, store.load_records(context, manifest.dataset_id), as_of="2026-09-23")
            self.assertEqual(provisional["decision_brief"]["status"], "needs_evidence")
            confirmed = store.confirm_mapping(context, manifest.dataset_id, manifest.proposed_mapping)
            result = run_workspace_flow("demand_plan_diagnostics", confirmed, store.load_records(context, manifest.dataset_id), as_of="2026-09-23")
            self.assertEqual(result["result"]["portfolio"]["wape"], 0.2)
            self.assertEqual(result["decision_brief"]["status"], "human_review_required")
            self.assertEqual(result["decision_brief"]["data_boundary"], "tenant_private_only")
            self.assertEqual(result["result"]["series"][0]["source_rows"][0]["row"], 2)
            outsider = context.model_copy(update={"tenant_id": "t2"})
            with self.assertRaises(KeyError):
                store.load_records(outsider, manifest.dataset_id)

    def test_uploaded_xlsx_date_cells_preserve_provenance_and_need_mapping_review(self):
        with tempfile.TemporaryDirectory() as directory:
            workbook = Workbook()
            sheet = workbook.active
            sheet.title = "plan"
            sheet.append(["SKU", "Warehouse", "UOM", "Actual Basis", "Period Start", "Period End",
                          "Forecast Freeze Date", "Forecast Qty", "Actual Qty"])
            sheet.append(["A", "MAD", "EA", "demand", datetime(2026, 9, 1), datetime(2026, 9, 7),
                          datetime(2026, 8, 31), 12, 10])
            payload = BytesIO()
            workbook.save(payload)
            context = TenantContext(tenant_id="t1", subject_id="owner",
                                    scopes=("workspace.ingest", "workspace.read", "scenario.run"), origin="gateway")
            store = WorkspaceStore(Path(directory) / "workspace")
            manifest = store.ingest_uploaded_file(context, "plan.xlsx", payload.getvalue(), schema_hint="demand_plan")
            provisional = run_workspace_flow("demand_plan_diagnostics", manifest, store.load_records(context, manifest.dataset_id), as_of="2026-09-23")
            self.assertEqual(provisional["result"]["eligible_pairs"], 1)
            self.assertEqual(provisional["decision_brief"]["status"], "needs_evidence")
            confirmed = store.confirm_mapping(context, manifest.dataset_id, manifest.proposed_mapping)
            result = run_workspace_flow("demand_plan_diagnostics", confirmed, store.load_records(context, manifest.dataset_id), as_of="2026-09-23")
            self.assertEqual(result["result"]["portfolio"]["wape"], 0.2)
            self.assertEqual(result["result"]["series"][0]["source_rows"][0]["sheet"], "plan")
            self.assertEqual(result["decision_brief"]["status"], "human_review_required")

    def test_conversation_rows_remain_unverified_even_after_mapping(self):
        with tempfile.TemporaryDirectory() as directory:
            store = WorkspaceStore(Path(directory) / "workspace")
            context = TenantContext(tenant_id="t1", subject_id="owner", scopes=("workspace.ingest", "workspace.read", "scenario.run"), origin="gateway")
            source = {key: value for key, value in plan_row().items() if key != "_provenance"}
            manifest = store.ingest_rows(context, [source], schema_hint="demand_plan")
            confirmed = store.confirm_mapping(context, manifest.dataset_id, manifest.proposed_mapping)
            result = run_workspace_flow("demand_plan_diagnostics", confirmed, store.load_records(context, manifest.dataset_id), as_of="2026-09-23")
            self.assertEqual(result["result"]["portfolio"]["wape"], 0.2)
            self.assertEqual(result["decision_brief"]["status"], "needs_evidence")
            self.assertEqual(result["decision_brief"]["facts"], [])
            self.assertEqual(result["decision_brief"]["weak_signals"][0]["source_type"], "conversation_supplied_unverified_rows")

    def test_common_spanish_headers_including_accents_are_proposed_not_assumed(self):
        with tempfile.TemporaryDirectory() as directory:
            store = WorkspaceStore(Path(directory) / "workspace")
            context = TenantContext(tenant_id="t1", subject_id="owner", scopes=("workspace.ingest", "workspace.read"), origin="gateway")
            manifest = store.ingest_rows(context, [{
                "Referencia": "A", "Almacén": "MAD", "Unidad de Medida": "EA", "Tipo Real": "demanda",
                "Periodo Inicio": "2026-09-01", "Periodo Fin": "2026-09-07",
                "Fecha de Previsión": "2026-08-31", "Previsión": 12, "Cantidad Real": 10,
            }], schema_hint="demand_plan")
            self.assertEqual(manifest.dataset_type, "demand_plan")
            self.assertEqual(len(manifest.proposed_mapping), 9)
            self.assertEqual(manifest.confirmed_mapping, {})
            confirmed = store.confirm_mapping(context, manifest.dataset_id, manifest.proposed_mapping)
            result = run_workspace_flow("demand_plan_diagnostics", confirmed, store.load_records(context, manifest.dataset_id), as_of="2026-09-23")
            self.assertEqual(result["result"]["portfolio_scope"]["actual_basis"], "demand")


if __name__ == "__main__":
    unittest.main()
