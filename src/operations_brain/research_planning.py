"""Deterministic, adapter-shaped public-source proposals.

The planner never invents country codes, periods, HS codes, tariff rates or
URLs. Every proposal is an argument set for an existing named adapter. The
caller decides whether to execute it; the read-only compiler never persists
its results or promotes them to the reviewed graph.
"""

from __future__ import annotations

import re
from typing import Any


_TEXT = re.compile(r"^[\w .,'&()+/-]{2,100}$", re.UNICODE)
_CODE = re.compile(r"^[A-Za-z0-9;,_-]{1,60}$")
_YEAR = re.compile(r"^\d{4}$")
_PERIOD = re.compile(r"^\d{4}(?:\d{2})?$")


def propose_public_queries(source_plan: list[dict[str, Any]], context: dict[str, Any]) -> list[dict[str, Any]]:
    """Show executable queries only when public parameters are explicit."""
    proposals: list[dict[str, Any]] = []
    for item in source_plan:
        source_id = str(item["source_id"])
        if item.get("adapter_status") == "planned_no_adapter":
            proposals.append({
                "source_id": source_id,
                "status": "adapter_unavailable",
                "missing_parameters": [],
                "reason": "The source is relevant but no reviewed automated adapter exists yet.",
            })
            continue
        parameters, missing = _parameters(source_id, context)
        proposals.append({
            "source_id": source_id,
            "status": "ready" if not missing else "needs_parameters",
            "parameters": parameters if not missing else {},
            "missing_parameters": missing,
            "reason": "Only an existing named official-source adapter may execute this query; a result still requires review.",
        })
    return proposals


def _parameters(source_id: str, context: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    if source_id == "gleif":
        name = _safe_text(context.get("supplier_name"))
        if not name:
            return {}, ["supplier_name (public legal-entity name)"]
        country = context.get("supplier_country")
        parameters = {"name": name, "limit": 10}
        if isinstance(country, str) and re.fullmatch(r"[A-Za-z]{2}", country):
            parameters["country"] = country.upper()
        return parameters, []
    if source_id == "un_comtrade":
        reporter = _nonnegative_int(context.get("reporter_code"))
        period = str(context.get("period", ""))
        missing = []
        if reporter is None:
            missing.append("reporter_code (UN M49 numeric country code)")
        if not _PERIOD.fullmatch(period):
            missing.append("period (YYYY or YYYYMM)")
        if missing:
            return {}, missing
        parameters = {"reporter_code": reporter, "period": period, "max_records": 20}
        cmd_code = context.get("hs_code")
        if not isinstance(cmd_code, str) or not re.fullmatch(r"\d{2}(?:\d{2})?(?:\d{2})?", cmd_code):
            return {}, ["hs_code (2, 4 or 6 digits; never use TOTAL for a category decision)"]
        parameters["cmd_code"] = cmd_code
        partner = _nonnegative_int(context.get("partner_code"))
        if partner is not None:
            parameters["partner_code"] = partner
        return parameters, []
    if source_id == "wits_wto":
        dataset = context.get("wits_dataset")
        reporter = context.get("wits_reporter")
        year = str(context.get("year", ""))
        missing = []
        if dataset not in {"tradestats-trade", "tradestats-tariff", "tradestats-development"}:
            missing.append("wits_dataset")
        if not isinstance(reporter, str) or not _CODE.fullmatch(reporter):
            missing.append("wits_reporter")
        if not _YEAR.fullmatch(year):
            missing.append("year (YYYY)")
        return ({"dataset": dataset, "reporter": reporter, "year": year}, []) if not missing else ({}, missing)
    if source_id == "wto_timeseries":
        indicator = context.get("wto_indicator")
        if not isinstance(indicator, str) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,60}", indicator):
            return {}, ["wto_indicator (and a configured WTO API key)"]
        parameters = {"indicator": indicator}
        reporters = context.get("wto_reporters")
        if isinstance(reporters, str) and re.fullmatch(r"[A-Za-z0-9,;_-]{1,60}", reporters):
            parameters["reporters"] = reporters
        return parameters, []
    if source_id == "eurostat":
        dataset_code = context.get("eurostat_dataset_code")
        if not isinstance(dataset_code, str) or not re.fullmatch(r"[A-Za-z0-9_-]{2,60}", dataset_code):
            return {}, ["eurostat_dataset_code"]
        return {"dataset_code": dataset_code}, []
    if source_id == "sec_edgar":
        cik = str(context.get("sec_cik", ""))
        if not re.fullmatch(r"\d{1,10}", cik):
            return {}, ["sec_cik (and a configured SEC User-Agent)"]
        return {"cik": cik}, []
    return {}, ["No approved query builder for this source"]


def _safe_text(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    cleaned = value.strip()
    return cleaned if _TEXT.fullmatch(cleaned) else None


def _nonnegative_int(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, float) and not value.is_integer():
        return None
    try:
        number = int(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if 0 <= number <= 999 else None
