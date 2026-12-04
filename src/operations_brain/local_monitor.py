"""Pure status classification for the private pilot's local health report."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any


def build_health_report(
    checks: list[dict[str, Any]],
    *,
    retention: dict[str, Any],
    runtime_storage: dict[str, Any] | None,
    checked_at: datetime | None = None,
) -> dict[str, Any]:
    """Classify observations without exposing secrets or taking corrective action."""

    failed_critical = any(check.get("status") == "failed" and check.get("severity") == "critical" for check in checks)
    has_advisory = any(check.get("status") != "ok" for check in checks)
    overall = "unavailable" if failed_critical else "degraded" if has_advisory else "healthy"
    timestamp = checked_at or datetime.now(timezone.utc)
    if timestamp.tzinfo is None:
        timestamp = timestamp.replace(tzinfo=timezone.utc)
    return {
        "schema_version": 1,
        "checked_at": timestamp.astimezone(timezone.utc).isoformat(),
        "overall": overall,
        "checks": checks,
        "retention": retention,
        "runtime_storage": runtime_storage,
        "scope": "local_pilot_health_only_no_customer_content_read",
    }
