"""Allowlisted public-data adapters.

The service deliberately has no generic URL-fetch tool. Every adapter owns a
fixed official host, a bounded query shape and a normalized return contract.
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable
from urllib.parse import urlencode
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener

from .source_registry import source_catalog


JsonTransport = Callable[[str, dict[str, str], int], dict[str, Any]]
_MAX_PUBLIC_JSON_BYTES = 4 * 1024 * 1024


class _NoPublicRedirects(HTTPRedirectHandler):
    """Do not let an official-source URL redirect the fetch to another host."""

    def redirect_request(self, request, fp, code, msg, headers, newurl):
        raise PublicSourceError("Public source redirected; a reviewed adapter update is required")


def _default_transport(url: str, headers: dict[str, str], timeout: int) -> dict[str, Any]:
    request = Request(url, headers=headers, method="GET")
    with build_opener(_NoPublicRedirects()).open(request, timeout=timeout) as response:
        declared = response.headers.get("Content-Length")
        if declared:
            try:
                if int(declared) > _MAX_PUBLIC_JSON_BYTES:
                    raise PublicSourceError("Public source response exceeds the 4 MiB limit")
            except ValueError:
                pass  # An invalid header cannot bypass the bounded read below.
        body = response.read(_MAX_PUBLIC_JSON_BYTES + 1)
        if len(body) > _MAX_PUBLIC_JSON_BYTES:
            raise PublicSourceError("Public source response exceeds the 4 MiB limit")
        try:
            return json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            raise PublicSourceError("Public source returned invalid UTF-8 JSON") from error


class CachedRateLimitedTransport:
    """Bounded cache and retry policy for public sources."""

    def __init__(self, ttl_seconds: int = 900, min_interval_seconds: float = 0.25):
        self.ttl_seconds = ttl_seconds
        self.min_interval_seconds = min_interval_seconds
        self._cache: dict[str, tuple[float, dict[str, Any]]] = {}
        self._last_request = 0.0
        self._lock = threading.Lock()

    def __call__(self, url: str, headers: dict[str, str], timeout: int) -> dict[str, Any]:
        now = time.monotonic()
        with self._lock:
            cached = self._cache.get(url)
            if cached and now - cached[0] < self.ttl_seconds:
                return cached[1]
            wait = self.min_interval_seconds - (now - self._last_request)
            if wait > 0:
                time.sleep(wait)
            self._last_request = time.monotonic()
        for attempt in range(3):
            try:
                payload = _default_transport(url, headers, timeout)
                with self._lock:
                    self._cache[url] = (time.monotonic(), payload)
                return payload
            except HTTPError as exc:
                if exc.code not in {429, 500, 502, 503, 504} or attempt == 2:
                    raise PublicSourceError(f"public source returned HTTP {exc.code}") from exc
                time.sleep(0.5 * (attempt + 1))
            except (URLError, TimeoutError) as exc:
                if attempt == 2:
                    raise PublicSourceError("public source request failed") from exc
                time.sleep(0.5 * (attempt + 1))
        raise PublicSourceError("public source request failed")


@dataclass(frozen=True)
class SourceResult:
    source_id: str
    url: str
    retrieved_at: str
    records: list[dict[str, Any]]
    metadata: dict[str, Any]
    warning: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "source_id": self.source_id,
            "url": self.url,
            "retrieved_at": self.retrieved_at,
            "records": self.records,
            "metadata": self.metadata,
            "warning": self.warning,
        }


class PublicSourceError(RuntimeError):
    pass


class GLEIFAdapter:
    source_id = "gleif"
    base_url = "https://api.gleif.org/api/v1/lei-records"

    def __init__(self, transport: JsonTransport | None = None):
        self.transport = transport or _default_transport

    def search_legal_entity(self, name: str, country: str | None = None, limit: int = 10) -> SourceResult:
        if not name.strip():
            raise ValueError("name must not be empty")
        if not 1 <= limit <= 50:
            raise ValueError("limit must be between 1 and 50")
        params: dict[str, Any] = {"filter[entity.legalName]": name.strip(), "page[size]": limit}
        if country:
            if not re.fullmatch(r"[A-Za-z]{2}", country):
                raise ValueError("country must be a two-letter code")
            params["filter[entity.legalAddress.country]"] = country.upper()
        url = f"{self.base_url}?{urlencode(params)}"
        payload = self.transport(url, {"Accept": "application/vnd.api+json"}, 20)
        records = []
        for row in payload.get("data", [])[:limit]:
            attrs = row.get("attributes", {})
            entity = attrs.get("entity", {})
            records.append({
                "lei": row.get("id"),
                "legal_name": entity.get("legalName", {}).get("name"),
                "legal_address": entity.get("legalAddress", {}),
                "status": attrs.get("registration", {}).get("status"),
                "last_update": attrs.get("registration", {}).get("lastUpdateDate"),
            })
        return SourceResult("gleif", url, _now(), records, {"record_count": len(records)})


class ComtradeAdapter:
    source_id = "un_comtrade"
    base_url = "https://comtradeapi.un.org/public/v1/preview/C/A/HS"

    def __init__(self, transport: JsonTransport | None = None):
        self.transport = transport or _default_transport

    def preview_trade(
        self,
        reporter_code: int,
        period: str,
        cmd_code: str = "TOTAL",
        partner_code: int = 0,
        flow_code: str = "X",
        max_records: int = 100,
    ) -> SourceResult:
        if reporter_code < 0 or partner_code < 0:
            raise ValueError("reporter_code and partner_code must be non-negative")
        if not re.fullmatch(r"\d{4}(\d{2})?", period):
            raise ValueError("period must be YYYY or YYYYMM")
        if flow_code not in {"X", "M", "X,M"}:
            raise ValueError("flow_code must be X, M or X,M")
        if not 1 <= max_records <= 500:
            raise ValueError("max_records must be between 1 and 500")
        params = {
            "reporterCode": reporter_code,
            "partnerCode": partner_code,
            "period": period,
            "cmdCode": cmd_code,
            "flowCode": flow_code,
            "maxRecords": max_records,
        }
        url = f"{self.base_url}?{urlencode(params)}"
        payload = self.transport(url, {"Accept": "application/json"}, 30)
        records = payload.get("data", [])[:max_records]
        return SourceResult(
            "un_comtrade",
            url,
            _now(),
            records,
            {"record_count": len(records), "dataset": "preview", "total": payload.get("count")},
            "UN Comtrade preview is rate-limited and is not a substitute for a licensed bulk extract.",
        )


class WitsAdapter:
    source_id = "wits_wto"
    base_url = "https://wits.worldbank.org/API/V1/SDMX/V21/datasource"

    def __init__(self, transport: JsonTransport | None = None):
        self.transport = transport or _default_transport

    def trade_stats(
        self,
        dataset: str,
        reporter: str,
        year: str,
        partner: str = "ALL",
        product: str = "ALL",
        indicator: str = "ALL",
    ) -> SourceResult:
        if dataset not in {"tradestats-trade", "tradestats-tariff", "tradestats-development"}:
            raise ValueError("unsupported WITS dataset")
        for value, label in ((reporter, "reporter"), (year, "year"), (partner, "partner"), (product, "product"), (indicator, "indicator")):
            if not re.fullmatch(r"[A-Za-z0-9;,_-]+", value):
                raise ValueError(f"invalid WITS {label}")
        path = f"{self.base_url}/{dataset}/reporter/{reporter}/year/{year}/partner/{partner}/product/{product}/indicator/{indicator}"
        url = f"{path}?format=JSON"
        payload = self.transport(url, {"Accept": "application/json"}, 30)
        records = payload.get("data", payload if isinstance(payload, list) else [{"payload": payload}])
        return SourceResult("wits_wto", url, _now(), records if isinstance(records, list) else [{"payload": records}], {"dataset": dataset})


class EurostatAdapter:
    source_id = "eurostat"
    base_url = "https://ec.europa.eu/eurostat/api/comext/dissemination/statistics/1.0/data"

    def __init__(self, transport: JsonTransport | None = None):
        self.transport = transport or _default_transport

    def fetch_dataset(self, dataset_code: str, parameters: dict[str, str] | None = None) -> SourceResult:
        if not re.fullmatch(r"[A-Za-z0-9_-]{2,60}", dataset_code):
            raise ValueError("dataset_code contains unsupported characters")
        params = parameters or {}
        if len(params) > 20:
            raise ValueError("too many Eurostat parameters")
        url = f"{self.base_url}/{dataset_code}"
        if params:
            url = f"{url}?{urlencode(params)}"
        payload = self.transport(url, {"Accept": "application/json"}, 30)
        return SourceResult("eurostat", url, _now(), [{"json_stat": payload}], {"dataset": dataset_code})


class WtoTimeseriesAdapter:
    source_id = "wto_timeseries"
    base_url = "https://api.wto.org/timeseries/v1/data"

    def __init__(self, transport: JsonTransport | None = None, api_key: str | None = None):
        self.transport = transport or _default_transport
        self.api_key = api_key or os.getenv("WTO_API_KEY", "")

    def query(self, indicator: str, reporters: str = "000", periods: str | None = None, extra: dict[str, str] | None = None) -> SourceResult:
        if not self.api_key:
            raise PublicSourceError("WTO_API_KEY is required for WTO Timeseries API requests")
        if not re.fullmatch(r"[A-Za-z0-9_.-]+", indicator):
            raise ValueError("invalid WTO indicator")
        if not re.fullmatch(r"[A-Za-z0-9,;_-]+", reporters):
            raise ValueError("invalid WTO reporters")
        params: dict[str, str] = {"i": indicator, "r": reporters}
        if periods:
            if not re.fullmatch(r"[0-9,;_-]+", periods):
                raise ValueError("invalid WTO periods")
            params["ps"] = periods
        params.update({str(key): str(value) for key, value in (extra or {}).items() if re.fullmatch(r"[A-Za-z0-9_]+", str(key))})
        url = f"{self.base_url}?{urlencode(params)}"
        payload = self.transport(url, {"Accept": "application/json", "Ocp-Apim-Subscription-Key": self.api_key}, 30)
        records = payload.get("Dataset", payload.get("data", []))
        if not isinstance(records, list):
            records = [{"payload": records}]
        return SourceResult("wto_timeseries", url, _now(), records, {"indicator": indicator})


class SecEdgarAdapter:
    source_id = "sec_edgar"
    base_url = "https://data.sec.gov/submissions/CIK{cik}.json"

    def __init__(self, transport: JsonTransport | None = None, user_agent: str | None = None):
        self.transport = transport or _default_transport
        self.user_agent = user_agent or os.getenv("SEC_USER_AGENT", "")

    def submissions(self, cik: str) -> SourceResult:
        cik_digits = str(cik).strip().zfill(10)
        if not re.fullmatch(r"\d{10}", cik_digits):
            raise ValueError("cik must contain up to ten digits")
        if not self.user_agent:
            raise PublicSourceError("SEC_USER_AGENT is required for SEC requests")
        url = self.base_url.format(cik=cik_digits)
        payload = self.transport(url, {"Accept": "application/json", "User-Agent": self.user_agent}, 30)
        recent = payload.get("filings", {}).get("recent", {})
        records = []
        for index, accession in enumerate(recent.get("accessionNumber", [])[:100]):
            records.append({
                "form": (recent.get("form") or [None])[index],
                "filing_date": (recent.get("filingDate") or [None])[index],
                "accession_number": accession,
                "primary_document": (recent.get("primaryDocument") or [None])[index],
            })
        return SourceResult("sec_edgar", url, _now(), records, {"record_count": len(records), "cik": cik_digits})


class PublicSourceService:
    """Facade exposing only fixed, named public-source operations."""

    def __init__(self, transport: JsonTransport | None = None):
        effective_transport = transport or CachedRateLimitedTransport()
        self.gleif = GLEIFAdapter(effective_transport)
        self.comtrade = ComtradeAdapter(effective_transport)
        self.wits = WitsAdapter(effective_transport)
        self.eurostat = EurostatAdapter(effective_transport)
        self.wto = WtoTimeseriesAdapter(transport=effective_transport)
        self.sec = SecEdgarAdapter(transport=effective_transport)

    def catalog(self) -> list[dict[str, str]]:
        rows = source_catalog()
        configured = {
            "wto_timeseries": bool(self.wto.api_key),
            "sec_edgar": bool(self.sec.user_agent),
        }
        for row in rows:
            source_id = row["source_id"]
            if row["adapter_status"] == "planned_no_adapter":
                row["readiness"] = "planned_no_adapter"
            elif source_id in configured and not configured[source_id]:
                row["readiness"] = "requires_configuration"
            else:
                row["readiness"] = "adapter_configured"
            row["readiness_scope"] = "adapter/configuration only; upstream availability is checked when queried"
        return rows

    def query(self, source_id: str, parameters: dict[str, Any]) -> dict[str, Any]:
        """Dispatch only to named adapters; arbitrary URLs are impossible."""
        if source_id == "gleif":
            return self.gleif.search_legal_entity(
                str(parameters.get("name", "")), parameters.get("country"), int(parameters.get("limit", 10))
            ).as_dict()
        if source_id == "un_comtrade":
            return self.comtrade.preview_trade(
                int(parameters["reporter_code"]),
                str(parameters["period"]),
                str(parameters.get("cmd_code", "TOTAL")),
                int(parameters.get("partner_code", 0)),
                str(parameters.get("flow_code", "X")),
                int(parameters.get("max_records", 100)),
            ).as_dict()
        if source_id == "wits_wto":
            return self.wits.trade_stats(
                str(parameters["dataset"]), str(parameters["reporter"]), str(parameters["year"]),
                str(parameters.get("partner", "ALL")), str(parameters.get("product", "ALL")), str(parameters.get("indicator", "ALL")),
            ).as_dict()
        if source_id == "wto_timeseries":
            return self.wto.query(
                str(parameters["indicator"]), str(parameters.get("reporters", "000")), parameters.get("periods"), parameters.get("extra"),
            ).as_dict()
        if source_id == "eurostat":
            return self.eurostat.fetch_dataset(str(parameters["dataset_code"]), parameters.get("parameters")).as_dict()
        if source_id == "sec_edgar":
            return self.sec.submissions(str(parameters["cik"])).as_dict()
        raise PublicSourceError(f"Source adapter is not enabled: {source_id}")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()
