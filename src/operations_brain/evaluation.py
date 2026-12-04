"""Small reproducible evaluation harness for planning and operational kernels."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any, Callable

from .compiler import DecisionCompiler
from .contracts import DataQualitySummary, DatasetManifest
from .daily_brief import compile_daily_operations_brief
from .demand_plan import diagnose_demand_plan
from .decision_kernels import compare_sourcing_options, landed_cost, sensitivity_analysis
from .evidence_store import EvidenceStore
from .operations_kernels import assess_stockout_exposure, calculate_3pl_scorecard, incident_playbook, inventory_policy, prioritize_purchase_orders
from .planner import plan_operation_query
from .public_graph import PublicEvidenceGraph
from .shipment_triage import triage_shipments
from .workbench import run_po_inventory_exposure


def evaluate_cases(cases: list[dict[str, Any]], planner: Callable[[str], dict[str, Any]] = plan_operation_query) -> dict[str, Any]:
    results = []
    for case in cases:
        result = planner(case["question"])
        intents = set(result["intents"])
        expected = set(case.get("expected_intents", []))
        expected_sources = set(case.get("expected_sources", []))
        forbidden_sources = set(case.get("forbidden_sources", []))
        expected_methods = set(case.get("expected_methods", []))
        actual_sources = {row["source_id"] for row in result["source_plan"]}
        actual_methods = set(result["method_plan"])
        intent_ok = expected.issubset(intents)
        source_ok = expected_sources.issubset(actual_sources) and actual_sources.isdisjoint(forbidden_sources)
        method_ok = expected_methods.issubset(actual_methods)
        results.append({
            "case_id": case["case_id"],
            "intent_ok": intent_ok,
            "source_ok": source_ok,
            "method_ok": method_ok,
            "passed": intent_ok and source_ok and method_ok,
        })
    passed = sum(1 for result in results if result["passed"])
    return {"cases": len(results), "passed": passed, "pass_rate": round(passed / len(results), 3) if results else 0.0, "results": results}


_OPERATIONAL_CASE_RUNNERS: dict[str, Callable[[dict[str, Any]], dict[str, Any]]] = {
    "landed_cost": lambda inputs: landed_cost(inputs["scenario"]),
    "sensitivity_analysis": lambda inputs: sensitivity_analysis(inputs["base_scenario"], inputs["variables"]),
    "compare_sourcing_options": lambda inputs: compare_sourcing_options(inputs["options"]),
    "inventory_policy": lambda inputs: inventory_policy(**inputs),
    "stockout_exposure": lambda inputs: assess_stockout_exposure(**inputs),
    "prioritize_purchase_orders": lambda inputs: prioritize_purchase_orders(**inputs),
    "calculate_3pl_scorecard": lambda inputs: calculate_3pl_scorecard(**inputs),
    "incident_playbook": lambda inputs: incident_playbook(**inputs),
    "po_inventory_exposure": lambda inputs: _evaluate_po_inventory_exposure(inputs),
    "daily_operations_brief": lambda inputs: _evaluate_daily_operations_brief(inputs),
    "shipment_exception_triage": lambda inputs: triage_shipments(**inputs)[0],
    "demand_plan_diagnostics": lambda inputs: _evaluate_demand_plan(inputs),
}


def _synthetic_manifest(dataset_id: str, dataset_type: str, row_count: int) -> DatasetManifest:
    return DatasetManifest(
        dataset_id=dataset_id,
        tenant_id="synthetic-evaluation",
        subject_id="evaluation",
        session_id="evaluation",
        file_name=f"{dataset_id}.rows",
        file_type="rows",
        content_sha256="0" * 64,
        created_at="synthetic-evaluation",
        storage_medium="memory",
        sensitivity="synthetic",
        dataset_type=dataset_type,
        quality=DataQualitySummary(row_count=row_count, column_count=0),
    )


def _evaluate_po_inventory_exposure(inputs: dict[str, Any]) -> dict[str, Any]:
    """Run a synthetic two-dataset case without opening files or network URLs."""
    orders, inventory = inputs["purchase_orders"], inputs["inventory"]
    return run_po_inventory_exposure(
        _synthetic_manifest("eval-po", "purchase_orders", len(orders)), orders,
        _synthetic_manifest("eval-inventory", "inventory_snapshot", len(inventory)), inventory,
        as_of=inputs.get("as_of"),
    )


def _evaluate_daily_operations_brief(inputs: dict[str, Any]) -> dict[str, Any]:
    orders, inventory, service = inputs["purchase_orders"], inputs["inventory"], inputs["three_pl"]
    return compile_daily_operations_brief(
        _synthetic_manifest("daily-po", "purchase_orders", len(orders)), orders,
        _synthetic_manifest("daily-inventory", "inventory_snapshot", len(inventory)), inventory,
        _synthetic_manifest("daily-3pl", "three_pl_service", len(service)), service,
        as_of=inputs.get("as_of"),
    )


def _evaluate_demand_plan(inputs: dict[str, Any]) -> dict[str, Any]:
    result, gaps = diagnose_demand_plan(inputs["records"], as_of=inputs.get("as_of"))
    return {"result": result, "gaps": gaps}


def evaluate_operational_cases(cases: list[dict[str, Any]]) -> dict[str, Any]:
    """Check curated synthetic cases without calling an LLM or the Internet.

    The allowlist is intentional: evaluation data must never execute arbitrary
    imports, code, files or URLs. A nested expected field is addressed by a
    dotted path (for example ``metrics.otif`` or ``exceptions.0.priority``).
    """
    results: list[dict[str, Any]] = []
    for case in cases:
        case_id = str(case["case_id"])
        if not case.get("expected_fields") and not case.get("expected_error"):
            raise ValueError(f"Evaluation case has no assertion: {case_id}")
        runner = _OPERATIONAL_CASE_RUNNERS.get(str(case["operation"]))
        if runner is None:
            raise ValueError(f"Unknown operation in evaluation case: {case_id}")
        expected_error = case.get("expected_error")
        try:
            actual = runner(case["inputs"])
        except (ValueError, KeyError, TypeError) as error:
            error_ok = isinstance(expected_error, dict) and type(error).__name__ == expected_error.get("type")
            if error_ok and expected_error.get("contains"):
                error_ok = str(expected_error["contains"]) in str(error)
            results.append({"case_id": case_id, "passed": bool(error_ok), "error": type(error).__name__})
            continue
        if expected_error:
            results.append({"case_id": case_id, "passed": False, "reason": "expected_error_not_raised"})
            continue
        mismatches = _mismatched_fields(actual, case["expected_fields"])
        results.append({"case_id": case_id, "passed": not mismatches, "mismatched_fields": mismatches})
    passed = sum(result["passed"] for result in results)
    return {"cases": len(results), "passed": passed, "pass_rate": round(passed / len(results), 3) if results else 0.0, "results": results}


def evaluate_public_evidence_cases(cases: list[dict[str, Any]]) -> dict[str, Any]:
    """Exercise the public Decision Compiler offline with isolated reviewed fixtures."""
    results = []
    for case in cases:
        case_id = str(case["case_id"])
        expected = case.get("expected_fields")
        if not isinstance(expected, dict) or not expected:
            raise ValueError(f"Public evidence case has no assertion: {case_id}")
        with TemporaryDirectory() as directory:
            root = Path(directory)
            store = EvidenceStore(root / "evidence.sqlite3")
            graph = PublicEvidenceGraph(store.path)
            now = datetime.now(timezone.utc).isoformat()
            candidates = []
            for index, candidate in enumerate(case.get("reviewed_candidates", [])):
                candidates.append({
                    **candidate,
                    "candidate_id": f"eval:{case_id}:{index}",
                    "source_url": "https://example.org/synthetic-evaluation",
                    "source_type": candidate.get("source_type", "official_registry"),
                    "observed_at": now,
                    "evidence_span": "Synthetic evaluation fixture, not real public evidence",
                })
            graph.promote(candidates)
            actual = DecisionCompiler(store, graph=graph).compile(
                str(case["question"]), case.get("context", {}),
            )
        mismatches = _mismatched_fields(actual, expected)
        results.append({"case_id": case_id, "passed": not mismatches, "mismatched_fields": mismatches})
    passed = sum(result["passed"] for result in results)
    return {"cases": len(results), "passed": passed, "pass_rate": round(passed / len(results), 3) if results else 0.0, "results": results}


def _mismatched_fields(actual: dict[str, Any], expected_fields: dict[str, Any]) -> list[str]:
    mismatches = []
    for path, expected in expected_fields.items():
        try:
            value: Any = actual
            for part in path.split("."):
                value = value[int(part)] if isinstance(value, list) else value[part]
            if value != expected:
                mismatches.append(path)
        except (KeyError, IndexError, TypeError, ValueError):
            mismatches.append(path)
    return mismatches
