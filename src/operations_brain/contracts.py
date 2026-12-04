"""Stable, serializable contracts shared by MCP tools, storage and the UI.

These models deliberately make provenance and uncertainty first-class.  They
are not a substitute for an approval workflow: a DecisionBrief records what
the system knows, what it assumes, and what a human owner still has to decide.
"""

from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Any, Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, field_validator


class ClaimClassification(str, Enum):
    OFFICIAL = "official"
    PRIMARY = "primary"
    CORPORATE_CLAIM = "corporate_claim"
    SECONDARY = "secondary"
    ESTIMATE = "estimate"
    HYPOTHESIS = "hypothesis"
    WEAK_SIGNAL = "weak_signal"


class DecisionStatus(str, Enum):
    GO = "go"
    NO_GO = "no_go"
    NEEDS_EVIDENCE = "needs_evidence"
    HUMAN_REVIEW_REQUIRED = "human_review_required"


class TenantContext(BaseModel):
    """Identity and authorization supplied by trusted local or gateway code.

    MCP tool arguments must never be able to override this object.  The local
    development context is intentionally explicit and is rejected in
    production by ConnectorSettings.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    tenant_id: str = Field(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")
    subject_id: str = Field(min_length=1, max_length=256)
    scopes: tuple[str, ...] = ("evidence.read", "scenario.run")
    request_id: str = Field(default_factory=lambda: str(uuid4()))
    origin: Literal["local", "gateway"] = "local"
    issued_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

    @field_validator("scopes", mode="before")
    @classmethod
    def normalize_scopes(cls, value: Any) -> tuple[str, ...]:
        if isinstance(value, str):
            value = [item.strip() for item in value.split(",")]
        if not isinstance(value, (list, tuple, set, frozenset)):
            raise ValueError("scopes must be a sequence")
        cleaned = tuple(dict.fromkeys(str(item).strip() for item in value if str(item).strip()))
        if not cleaned:
            raise ValueError("at least one scope is required")
        return cleaned

    def allows(self, scope: str) -> bool:
        return "*" in self.scopes or "admin" in self.scopes or scope in self.scopes

    def require_scope(self, scope: str) -> None:
        if not self.allows(scope):
            raise PermissionError(f"Scope is required for this operation: {scope}")


class EvidenceClaim(BaseModel):
    """A public or explicitly labelled operational assertion with provenance."""

    model_config = ConfigDict(extra="forbid")

    claim_id: str = Field(min_length=1, max_length=256)
    entity_key: str = Field(min_length=1, max_length=512)
    field: str = Field(min_length=1, max_length=128)
    value: Any
    classification: ClaimClassification = ClaimClassification.WEAK_SIGNAL
    source_id: str = Field(min_length=1, max_length=128)
    source_url: str = Field(min_length=1, max_length=2048)
    source_type: str = Field(default="public_signal", max_length=128)
    confidence: float = Field(default=0.5, ge=0.0, le=1.0)
    observed_at: str
    retrieved_at: str | None = None
    valid_until: str | None = None
    review_status: str = "unreviewed"
    review_flags: list[str] = Field(default_factory=list)
    snapshot_id: str | None = None
    locator: str | None = None


class DataQualitySummary(BaseModel):
    model_config = ConfigDict(extra="forbid")

    row_count: int = Field(ge=0)
    column_count: int = Field(ge=0)
    missing_by_column: dict[str, float] = Field(default_factory=dict)
    duplicate_rows: int = Field(default=0, ge=0)
    warnings: list[str] = Field(default_factory=list)


class DatasetManifest(BaseModel):
    """Private dataset metadata. It is intentionally never public-graph data."""

    model_config = ConfigDict(extra="forbid")

    dataset_id: str = Field(min_length=1, max_length=128)
    tenant_id: str = Field(min_length=1, max_length=128)
    subject_id: str | None = Field(default=None, max_length=256)
    session_id: str = Field(min_length=1, max_length=128)
    file_name: str = Field(min_length=1, max_length=512)
    file_type: str = Field(min_length=1, max_length=32)
    content_sha256: str = Field(min_length=64, max_length=64)
    created_at: str
    expires_at: str | None = None
    storage_class: Literal["session", "tenant"] = "session"
    storage_medium: Literal["filesystem", "memory"] = "filesystem"
    retention_days: int | None = Field(default=None, ge=1, le=3650)
    sensitivity: Literal["operational_private", "confidential", "synthetic"] = "operational_private"
    dataset_type: str = "unclassified"
    proposed_mapping: dict[str, str] = Field(default_factory=dict)
    confirmed_mapping: dict[str, str] = Field(default_factory=dict)
    quality: DataQualitySummary
    data_boundary: Literal["tenant_private_only"] = "tenant_private_only"


class OperationalAction(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: str
    owner: str = "operations_specialist"
    urgency: Literal["now", "this_week", "monitor"] = "monitor"


class DecisionBrief(BaseModel):
    """The single output contract for operational decisions."""

    model_config = ConfigDict(extra="forbid")

    decision_id: str = Field(default_factory=lambda: f"decision:{uuid4()}")
    question: str = Field(min_length=1)
    status: DecisionStatus
    executive_summary: str
    facts: list[EvidenceClaim] = Field(default_factory=list)
    corporate_claims: list[EvidenceClaim] = Field(default_factory=list)
    estimates: list[EvidenceClaim] = Field(default_factory=list)
    hypotheses: list[EvidenceClaim] = Field(default_factory=list)
    weak_signals: list[EvidenceClaim] = Field(default_factory=list)
    conflicts: list[dict[str, Any]] = Field(default_factory=list)
    calculations: list[dict[str, Any]] = Field(default_factory=list)
    assumptions: list[str] = Field(default_factory=list)
    data_gaps: list[str] = Field(default_factory=list)
    actions: list[OperationalAction] = Field(default_factory=list)
    what_would_have_to_be_true: list[str] = Field(default_factory=list)
    kill_criteria: list[str] = Field(default_factory=list)
    evidence_coverage: float = Field(default=0.0, ge=0.0, le=1.0)
    generated_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    contract_version: str = "1.0"
    data_boundary: Literal["public_evidence_and_authorized_session_context", "tenant_private_only"] = (
        "public_evidence_and_authorized_session_context"
    )
