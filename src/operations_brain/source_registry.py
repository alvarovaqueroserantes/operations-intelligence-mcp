"""Single source of truth for public-source capabilities and limits.

These descriptions are decision guardrails, not a guarantee that a remote
provider is currently reachable. Runtime readiness only reflects whether the
local adapter and its required configuration are present.
"""

from __future__ import annotations


SOURCE_REGISTRY: dict[str, dict[str, str]] = {
    "gleif": {
        "purpose": "legal-entity identity, not supplier qualification",
        "url": "https://www.gleif.org/en/lei-data/gleif-api",
        "adapter_status": "enabled",
        "access": "public API",
        "setup_requirement": "none",
        "decision_limit": "An LEI or reported relationship is not proof of manufacturing capability, capacity, quality, or supplier qualification.",
    },
    "un_comtrade": {
        "purpose": "HS-level trade flows, not a supplier quote",
        "url": "https://uncomtrade.org/docs/un-comtrade-api/",
        "adapter_status": "enabled",
        "access": "bounded preview API",
        "setup_requirement": "none in the current adapter; upstream limits still apply",
        "decision_limit": "Aggregated trade flows are not supplier-specific purchases, current prices, contracts, or route lead times.",
    },
    "wits_wto": {
        "purpose": "trade and tariff indicators, not a binding duty decision",
        "url": "https://wits.worldbank.org/witsapiintro.aspx",
        "adapter_status": "enabled",
        "access": "public SDMX/API endpoints",
        "setup_requirement": "none in the current adapter",
        "decision_limit": "Country/product indicators are not a binding customs classification, origin ruling, or shipment-level duty quote.",
    },
    "wto_timeseries": {
        "purpose": "tariff/trade time series; API key required",
        "url": "https://apiportal.wto.org/",
        "adapter_status": "enabled_with_credentials",
        "access": "WTO API",
        "setup_requirement": "configure WTO_API_KEY in the server secret store",
        "decision_limit": "Time-series indicators support research; validate product code, origin rules, and the applicable customs decision separately.",
    },
    "eurostat": {
        "purpose": "EU goods trade, not a carrier rate",
        "url": "https://ec.europa.eu/eurostat/web/user-guides/data-browser/api-data-access/api-getting-started/comext-database",
        "adapter_status": "enabled",
        "access": "public API",
        "setup_requirement": "a valid Eurostat dataset code and dimensions",
        "decision_limit": "Trade statistics do not establish a supplier quote, current freight rate, or shipment-specific landed cost.",
    },
    "unctad": {
        "purpose": "port connectivity and transport indicators",
        "url": "https://unctadstat.unctad.org/datacentre/",
        "adapter_status": "planned_no_adapter",
        "access": "official Data Hub downloads/API; not wired into this MCP yet",
        "setup_requirement": "a documented, tested programmatic contract is still required",
        "decision_limit": "Connectivity indices are broad network proxies, not an individual lane's ETA, freight price, or supplier qualification.",
    },
    "sec_edgar": {
        "purpose": "public-company filings, not private supplier capability",
        "url": "https://www.sec.gov/search-filings/edgar-application-programming-interfaces",
        "adapter_status": "enabled_with_configuration",
        "access": "public SEC API",
        "setup_requirement": "configure an identifying SEC_USER_AGENT in the server environment",
        "decision_limit": "Coverage is for SEC registrants and filings; it does not establish the capability of a private supplier or subsidiary.",
    },
}


def source_catalog() -> list[dict[str, str]]:
    """Return detached catalog rows so callers cannot mutate the registry."""
    return [
        {"source_id": source_id, **details}
        for source_id, details in SOURCE_REGISTRY.items()
    ]
