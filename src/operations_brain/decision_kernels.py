"""Transparent quantitative kernels used by the MCP tools."""

from __future__ import annotations

from itertools import product
from math import isfinite
from typing import Any


def landed_cost(scenario: dict[str, Any]) -> dict[str, Any]:
    """Sum supplied cost components; never treat a missing purchase as zero."""
    cost_fields = (
        "purchase", "origin_inland", "export_handling", "freight", "insurance",
        "duty", "destination_handling", "destination_inland", "carrying_cost", "risk_buffer",
    )
    unit_aliases = ("unit_purchase_cost", "unit_price", "unit_cost")
    context_fields = {"currency", "quantity", "note", "origin", "destination", "incoterm", "hs_code", "mode"}
    unknown = set(scenario) - set(cost_fields) - set(unit_aliases) - context_fields
    if unknown:
        raise ValueError(f"Unsupported landed-cost inputs: {', '.join(sorted(unknown))}")
    quantity = float(scenario.get("quantity", 1))
    if not isfinite(quantity) or quantity <= 0:
        raise ValueError("quantity must be a finite number greater than zero")
    supplied_unit_aliases = [name for name in unit_aliases if name in scenario]
    if "purchase" in scenario and supplied_unit_aliases:
        raise ValueError("Provide either purchase (total for the quantity) or one unit cost, not both")
    if len(supplied_unit_aliases) > 1:
        raise ValueError("Provide only one of unit_purchase_cost, unit_price, or unit_cost")
    if "purchase" in scenario:
        purchase = float(scenario["purchase"])
        purchase_basis = "total_purchase"
    elif supplied_unit_aliases:
        purchase = float(scenario[supplied_unit_aliases[0]]) * quantity
        purchase_basis = supplied_unit_aliases[0]
    else:
        raise ValueError("Purchase cost is required: use purchase for the total, or unit_purchase_cost for a per-unit price")
    lines = {
        "purchase": purchase,
        "origin_inland": float(scenario.get("origin_inland", 0)),
        "export_handling": float(scenario.get("export_handling", 0)),
        "freight": float(scenario.get("freight", 0)),
        "insurance": float(scenario.get("insurance", 0)),
        "duty": float(scenario.get("duty", 0)),
        "destination_handling": float(scenario.get("destination_handling", 0)),
        "destination_inland": float(scenario.get("destination_inland", 0)),
        "carrying_cost": float(scenario.get("carrying_cost", 0)),
        "risk_buffer": float(scenario.get("risk_buffer", 0)),
    }
    if any(not isfinite(value) or value < 0 for value in lines.values()):
        raise ValueError("Cost components must be finite, non-negative numbers")
    total = round(sum(lines.values()), 2)
    return {
        "currency": scenario.get("currency", "EUR"),
        "quantity": quantity,
        "lines": lines,
        "total": total,
        "unit_landed_cost": round(total / quantity, 4),
        "purchase_basis": purchase_basis,
        "cost_scope": "provided_components_only",
        "missing_inputs": [key for key in ("freight", "duty") if key not in scenario],
        "unprovided_components": [key for key in cost_fields[1:] if key not in scenario],
    }


def sensitivity_analysis(base_scenario: dict[str, Any], variables: dict[str, list[float]], max_cases: int = 250) -> dict[str, Any]:
    allowed = {"purchase", "origin_inland", "export_handling", "freight", "insurance", "duty", "destination_handling", "destination_inland", "carrying_cost", "risk_buffer", "quantity"}
    if not variables:
        raise ValueError("variables must not be empty")
    if any(name not in allowed for name in variables):
        raise ValueError("variables contain an unsupported cost field")
    if any(not values for values in variables.values()):
        raise ValueError("each variable needs at least one value")
    combinations = list(product(*[variables[name] for name in variables]))
    if len(combinations) > max_cases:
        raise ValueError(f"sensitivity grid exceeds {max_cases} cases")
    cases = []
    for values in combinations:
        scenario = dict(base_scenario)
        scenario.update(dict(zip(variables.keys(), values)))
        result = landed_cost(scenario)
        cases.append({"inputs": {name: value for name, value in zip(variables.keys(), values)}, "unit_landed_cost": result["unit_landed_cost"], "total": result["total"]})
    cases.sort(key=lambda row: row["unit_landed_cost"])
    return {
        "base_scenario": base_scenario,
        "variables": variables,
        "cases": cases,
        "best_case": cases[0],
        "worst_case": cases[-1],
        "range": round(cases[-1]["unit_landed_cost"] - cases[0]["unit_landed_cost"], 4),
        "status": "scenario_only_human_review_required",
    }


def compare_sourcing_options(options: list[dict[str, Any]]) -> dict[str, Any]:
    if not options:
        raise ValueError("options must not be empty")
    rows = []
    for option in options[:20]:
        if "scenario" not in option:
            raise ValueError("each option requires a scenario")
        cost = landed_cost(option["scenario"])
        coverage = float(option.get("evidence_coverage", 0))
        rows.append({
            "option_id": option.get("option_id", option.get("name", "unnamed")),
            "name": option.get("name", option.get("option_id", "unnamed")),
            "country": option.get("country"),
            "unit_landed_cost": cost["unit_landed_cost"],
            "evidence_coverage": coverage,
            "cost_missing_inputs": cost["missing_inputs"],
            "status": "shortlist_for_human_review",
        })
    rows.sort(key=lambda row: (row["unit_landed_cost"], -row["evidence_coverage"]))
    return {
        "options": rows,
        "lowest_scenario_cost": rows[0]["option_id"],
        "decision_status": "human_review_required",
        "warning": "Lowest modeled cost is not automatically the best sourcing decision.",
    }
