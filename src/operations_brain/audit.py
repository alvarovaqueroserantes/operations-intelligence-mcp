"""Minimal append-only audit trail for read-only connector calls."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def record_call(
    path: Path,
    *,
    tool: str,
    tenant_id: str,
    request_id: str,
    outcome: str,
    subject_id: str | None = None,
    required_scope: str | None = None,
    data_boundary: str | None = None,
) -> None:
    """Write one compact JSONL event; failures are surfaced to the caller."""
    path.parent.mkdir(parents=True, exist_ok=True)
    event: dict[str, Any] = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "tool": tool,
        "tenant_id": tenant_id,
        "request_id": request_id,
        "outcome": outcome,
    }
    if subject_id:
        event["subject_id"] = subject_id
    if required_scope:
        event["required_scope"] = required_scope
    if data_boundary:
        event["data_boundary"] = data_boundary
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(event, ensure_ascii=False) + "\n")
