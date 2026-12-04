"""Tenant-isolated, read-only session workspaces for operational files.

The workspace is deliberately separate from the public evidence graph.  A
dataset is ephemeral unless an administrator explicitly saves it with a
retention period.  This module only reads user-authorized local paths; a remote
connector will use a separate upload boundary rather than accepting paths.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import math
import re
import shutil
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from threading import RLock
from typing import Any, Iterable
from uuid import uuid4
from xml.etree import ElementTree

from .contracts import DataQualitySummary, DatasetManifest, TenantContext


_SUPPORTED_SUFFIXES = {".csv", ".xlsx", ".pdf", ".docx"}
_SAFE_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")
_MAX_INLINE_BYTES = 256 * 1024
_MAX_INLINE_RECORDS = 500
_MAX_INLINE_COLUMNS = 100
_MAX_VOLATILE_BYTES = 10 * 1024 * 1024
_MAX_REMOTE_FILE_BYTES = 8 * 1024 * 1024
_MAX_XLSX_UNCOMPRESSED_BYTES = 64 * 1024 * 1024
_MAX_XLSX_MEMBER_BYTES = 32 * 1024 * 1024
_MAX_XLSX_MEMBERS = 1_000

_DATASET_PROFILES: dict[str, dict[str, tuple[str, ...]]] = {
    "purchase_orders": {
        "purchase_order_id": ("purchase_order_id", "po", "po_number", "purchase_order", "order_id", "pedido"),
        "item_id": ("item_id", "sku", "product_id", "reference", "referencia"),
        "supplier": ("supplier", "vendor", "proveedor"),
        "promised_date": ("promised_date", "delivery_date", "eta", "fecha_entrega", "fecha_prometida"),
        "status": ("status", "estado", "po_status"),
        "open_quantity": ("open_quantity", "remaining_quantity", "cantidad_abierta"),
    },
    "inventory_snapshot": {
        "item_id": ("item_id", "sku", "product_id", "reference", "referencia"),
        "current_stock": ("current_stock", "on_hand", "stock", "available_stock", "stock_actual"),
        "daily_demand": ("daily_demand", "demand_history", "demanda_diaria"),
        "lead_time_days": ("lead_time_days", "lead_time", "plazo_dias"),
    },
    "three_pl_service": {
        "on_time": ("on_time", "on_time_delivery", "a_tiempo"),
        "in_full": ("in_full", "complete_delivery", "completo"),
        "expected_quantity": ("expected_quantity", "system_quantity", "cantidad_esperada"),
        "counted_quantity": ("counted_quantity", "physical_quantity", "cantidad_contada"),
        "severity": ("severity", "incident_severity", "severidad"),
    },
    "supplier_quotes": {
        "supplier": ("supplier", "vendor", "proveedor"),
        "item_id": ("item_id", "sku", "product_id", "reference", "referencia"),
        "unit_price": ("unit_price", "price", "precio_unitario"),
        "currency": ("currency", "moneda"),
        "moq": ("moq", "minimum_order_quantity", "cantidad_minima"),
    },
    "shipments": {
        "shipment_id": ("shipment_id", "tracking_number", "consignment_id", "awb", "bl_number", "numero_envio", "id_envio"),
        "promised_delivery_date": ("promised_delivery_date", "required_delivery_date", "customer_due_date", "fecha_compromiso_entrega"),
        "shipment_status": ("shipment_status", "transport_status", "estado_envio", "status"),
    },
    "demand_plan": {
        "item_id": ("item_id", "sku", "product_id", "reference", "referencia"),
        "site_id": ("site_id", "warehouse", "warehouse_id", "almacen", "almacén", "centro"),
        "unit_of_measure": ("unit_of_measure", "uom", "unit", "unidad_medida", "unidad_de_medida"),
        "actual_basis": ("actual_basis", "actual_type", "tipo_real", "base_real"),
        "period_start": ("period_start", "week_start", "periodo_inicio", "fecha_inicio"),
        "period_end": ("period_end", "week_end", "periodo_fin", "fecha_fin"),
        "forecast_as_of": ("forecast_as_of", "forecast_freeze_date", "fecha_prevision", "fecha_de_previsión", "fecha_congelacion", "fecha_congelación"),
        "forecast_quantity": ("forecast_quantity", "forecast_qty", "planned_quantity", "prevision", "previsión", "cantidad_prevista"),
        "actual_quantity": ("actual_quantity", "actual_qty", "observed_quantity", "real", "cantidad_real"),
    },
}

_OPTIONAL_DATASET_FIELDS: dict[str, dict[str, tuple[str, ...]]] = {
    "inventory_snapshot": {
        "snapshot_date": ("snapshot_date", "stock_date", "as_of_date", "fecha_stock", "fecha_inventario"),
    },
    "three_pl_service": {
        "event_date": ("event_date", "service_date", "delivery_date", "fecha_evento", "fecha_servicio"),
    },
    "shipments": {
        "reported_eta_date": ("reported_eta_date", "carrier_eta", "eta_date", "eta", "fecha_eta_transportista"),
        "last_event_date": ("last_event_date", "last_milestone_date", "tracking_update_date", "fecha_ultimo_evento"),
        "last_event_name": ("last_event_name", "last_milestone", "tracking_event", "ultimo_hito"),
        "last_event_location": ("last_event_location", "event_location", "ultimo_lugar"),
        "transport_mode": ("transport_mode", "mode", "modo_transporte"),
        "carrier": ("carrier", "transportista"),
        "origin": ("origin", "origen"),
        "destination": ("destination", "destino"),
        "customs_status": ("customs_status", "clearance_status", "estado_aduanas"),
        "temperature_controlled": ("temperature_controlled", "cold_chain", "control_temperatura"),
        "temperature_alert": ("temperature_alert", "temperature_excursion", "alerta_temperatura"),
        "shipment_value": ("shipment_value", "goods_value", "valor_envio"),
        "currency": ("currency", "moneda"),
    },
}


class WorkspaceStore:
    """Filesystem-backed local workspace with an explicit tenant boundary."""

    def __init__(
        self,
        root: str | Path,
        allowed_roots: Iterable[str | Path] = (),
        *,
        session_ttl_hours: int = 24,
        max_file_bytes: int = 25 * 1024 * 1024,
        max_records: int = 10_000,
    ):
        self.root = Path(root).resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.allowed_roots = tuple(Path(item).expanduser().resolve() for item in allowed_roots)
        self.session_ttl_hours = session_ttl_hours
        self.max_file_bytes = max_file_bytes
        self.max_records = max_records
        self._volatile: dict[tuple[str, str, str], tuple[DatasetManifest, list[dict[str, Any]], int]] = {}
        self._volatile_lock = RLock()

    def ingest_rows(
        self,
        context: TenantContext,
        rows: list[dict[str, Any]],
        *,
        dataset_name: str = "conversation_rows",
        session_id: str = "default",
        schema_hint: str | None = None,
    ) -> DatasetManifest:
        """Keep bounded caller-supplied tabular rows in RAM, never on disk.

        Rows sent by a chat client are not treated as source-file evidence.
        They are visible only to the same authenticated subject and tenant,
        expire with the session, and cannot be retained without a separate
        encrypted upload/storage boundary.
        """
        context.require_scope("workspace.ingest")
        session_id = _safe_id(session_id, "session_id")
        if not isinstance(dataset_name, str) or not 1 <= len(dataset_name.strip()) <= 80 or any(
            not char.isprintable() or char in "/\\" for char in dataset_name
        ):
            raise ValueError("dataset_name must be a short printable label, not a path")
        if not isinstance(rows, list) or not 1 <= len(rows) <= min(self.max_records, _MAX_INLINE_RECORDS):
            raise ValueError(f"rows must contain 1 to {min(self.max_records, _MAX_INLINE_RECORDS)} records")
        headers: list[str] = []
        seen: set[str] = set()
        for row in rows:
            if not isinstance(row, dict) or not row:
                raise ValueError("each row must be a non-empty object")
            for key, value in row.items():
                if not isinstance(key, str) or not key.strip() or len(key) > 128 or key == "_provenance":
                    raise ValueError("row columns must be short names and cannot override provenance")
                if not isinstance(value, (str, int, float, bool, type(None))):
                    raise ValueError("inline rows support only flat scalar cells")
                if isinstance(value, float) and not math.isfinite(value):
                    raise ValueError("inline numeric cells must be finite")
                if key not in seen:
                    seen.add(key)
                    headers.append(key)
                    if len(headers) > _MAX_INLINE_COLUMNS:
                        raise ValueError(f"inline rows are limited to {_MAX_INLINE_COLUMNS} columns")
        encoded = json.dumps(rows, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")
        if len(encoded) > _MAX_INLINE_BYTES:
            raise ValueError(f"inline rows exceed the {_MAX_INLINE_BYTES // 1024} KiB limit")
        records = [
            {**{header: _clean_cell(row.get(header)) for header in headers},
             "_provenance": {"origin": "caller_supplied_rows", "row": index}}
            for index, row in enumerate(rows, start=1)
        ]
        profile, proposed_mapping = _infer_profile(headers, schema_hint)
        quality = _quality_summary(records, headers, [
            "Conversation-supplied rows are not verified against an original file; confirm source and mapping before an operational decision."
        ])
        now = datetime.now(timezone.utc)
        manifest = DatasetManifest(
            dataset_id=uuid4().hex,
            tenant_id=context.tenant_id,
            subject_id=context.subject_id,
            session_id=session_id,
            file_name=dataset_name.strip(),
            file_type="rows",
            content_sha256=hashlib.sha256(encoded).hexdigest(),
            created_at=now.isoformat(),
            expires_at=(now + timedelta(hours=self.session_ttl_hours)).isoformat(),
            storage_class="session",
            storage_medium="memory",
            dataset_type=profile,
            proposed_mapping=proposed_mapping,
            quality=quality,
        )
        self._store_volatile(context, manifest, records)
        return manifest

    def ingest_uploaded_file(
        self,
        context: TenantContext,
        file_name: str,
        content: bytes,
        *,
        session_id: str = "default",
        schema_hint: str | None = None,
        expected_sha256: str | None = None,
    ) -> DatasetManifest:
        """Parse a bounded authenticated CSV/XLSX upload without writing raw bytes.

        The HTTPS upload route supplies a signed TenantContext. Only parsed
        records and a content hash survive in the process-local RAM session.
        A process restart or session expiry discards them; no public evidence
        graph, filesystem source copy or cross-user cache is updated.
        """
        context.require_scope("workspace.ingest")
        session_id = _safe_id(session_id, "session_id")
        if not isinstance(file_name, str) or not 1 <= len(file_name) <= 120 or any(
            not character.isprintable() or character in "/\\:" for character in file_name
        ) or file_name in {".", ".."}:
            raise ValueError("file_name must be a short basename without a path")
        suffix = Path(file_name).suffix.lower()
        if suffix not in {".csv", ".xlsx"}:
            raise ValueError("Remote upload accepts only .csv or .xlsx")
        if not isinstance(content, bytes) or not 1 <= len(content) <= _MAX_REMOTE_FILE_BYTES:
            raise ValueError("Remote file must contain 1 byte to 8 MiB")
        digest = hashlib.sha256(content).hexdigest()
        if expected_sha256 is not None and expected_sha256.lower() != digest:
            raise ValueError("Uploaded bytes do not match the expected SHA-256 digest")
        if suffix == ".csv":
            records, headers, warnings = _extract_uploaded_csv(content, file_name, self.max_records)
        else:
            _validate_xlsx_archive(content)
            records, headers, warnings = _extract_xlsx(io.BytesIO(content), self.max_records, file_name=file_name, strict=True)
            warnings.append("Excel formulas use the workbook's cached values; this service does not recalculate formulas.")
        if not records:
            raise ValueError("Uploaded file has no usable data rows")
        for row in records:
            if any(isinstance(value, float) and not math.isfinite(value) for value in row.values()):
                raise ValueError("Uploaded cells must contain finite numbers")
        profile, proposed_mapping = _infer_profile(headers, schema_hint)
        quality = _quality_summary(records, headers, warnings)
        now = datetime.now(timezone.utc)
        manifest = DatasetManifest(
            dataset_id=uuid4().hex,
            tenant_id=context.tenant_id,
            subject_id=context.subject_id,
            session_id=session_id,
            file_name=file_name,
            file_type=suffix.removeprefix("."),
            content_sha256=digest,
            created_at=now.isoformat(),
            expires_at=(now + timedelta(hours=self.session_ttl_hours)).isoformat(),
            storage_class="session",
            storage_medium="memory",
            dataset_type=profile,
            proposed_mapping=proposed_mapping,
            quality=quality,
        )
        self._store_volatile(context, manifest, records)
        return manifest

    def ingest_file(
        self,
        context: TenantContext,
        path: str | Path,
        *,
        session_id: str = "default",
        schema_hint: str | None = None,
    ) -> DatasetManifest:
        """Read an approved local file into an ephemeral tenant session."""
        context.require_scope("workspace.ingest")
        if context.origin != "local":
            raise PermissionError("Remote requests must use the dedicated upload boundary, not a local file path")
        session_id = _safe_id(session_id, "session_id")
        source = self._resolve_authorized_path(path)
        suffix = source.suffix.lower()
        if suffix not in _SUPPORTED_SUFFIXES:
            raise ValueError(f"Unsupported file type: {suffix or 'no extension'}")
        if source.stat().st_size > self.max_file_bytes:
            raise ValueError(f"File exceeds the {self.max_file_bytes // (1024 * 1024)} MB session limit")

        records, headers, warnings = self._extract(source)
        profile, proposed_mapping = _infer_profile(headers, schema_hint)
        quality = _quality_summary(records, headers, warnings)
        now = datetime.now(timezone.utc)
        dataset_id = uuid4().hex
        manifest = DatasetManifest(
            dataset_id=dataset_id,
            tenant_id=context.tenant_id,
            subject_id=context.subject_id,
            session_id=session_id,
            file_name=source.name,
            file_type=suffix.removeprefix("."),
            content_sha256=_sha256_file(source),
            created_at=now.isoformat(),
            expires_at=(now + timedelta(hours=self.session_ttl_hours)).isoformat(),
            storage_class="session",
            dataset_type=profile,
            proposed_mapping=proposed_mapping,
            quality=quality,
        )
        directory = self._session_directory(context.tenant_id, session_id) / dataset_id
        directory.mkdir(parents=True, exist_ok=False)
        shutil.copy2(source, directory / f"source{suffix}")
        _write_json(directory / "manifest.json", manifest.model_dump(mode="json"))
        _write_records(directory / "records.jsonl", records)
        return manifest

    def list_datasets(self, context: TenantContext, *, include_expired: bool = False) -> list[DatasetManifest]:
        context.require_scope("workspace.read")
        manifests = []
        with self._volatile_lock:
            for (tenant_id, subject_id, _), (manifest, _, _) in self._volatile.items():
                if tenant_id == context.tenant_id and subject_id == context.subject_id and (include_expired or not _is_expired(manifest)):
                    manifests.append(manifest)
        for directory in self._dataset_directories(context.tenant_id):
            manifest = _read_manifest(directory)
            if manifest is None:
                continue
            try:
                _require_manifest_access(context, manifest)
            except KeyError:
                continue
            if not include_expired and _is_expired(manifest):
                continue
            manifests.append(manifest)
        return sorted(manifests, key=lambda item: item.created_at, reverse=True)

    def get_manifest(self, context: TenantContext, dataset_id: str) -> DatasetManifest:
        context.require_scope("workspace.read")
        with self._volatile_lock:
            entry = self._volatile.get((context.tenant_id, context.subject_id, _safe_id(dataset_id, "dataset_id")))
            if entry:
                if _is_expired(entry[0]):
                    raise KeyError("Session dataset has expired")
                return entry[0]
        manifest = _read_manifest(self._find_dataset_directory(context.tenant_id, dataset_id, include_session=True))
        _require_manifest_access(context, manifest)
        if _is_expired(manifest):
            raise KeyError("Session dataset has expired")
        return manifest

    def confirm_mapping(
        self,
        context: TenantContext,
        dataset_id: str,
        mapping: dict[str, str],
        *,
        dataset_type: str | None = None,
    ) -> DatasetManifest:
        """Explicitly approve a column mapping before it drives decisions."""
        context.require_scope("workspace.ingest")
        if not mapping:
            raise ValueError("mapping must contain at least one canonical field")
        volatile_key = (context.tenant_id, context.subject_id, _safe_id(dataset_id, "dataset_id"))
        with self._volatile_lock:
            volatile_entry = self._volatile.get(volatile_key)
            if volatile_entry:
                manifest, records, byte_count = volatile_entry
                if _is_expired(manifest):
                    raise KeyError("Session dataset has expired")
                cleaned = _validated_mapping(mapping, set(records[0]) - {"_provenance"})
                updated = manifest.model_copy(update={
                    "confirmed_mapping": cleaned,
                    "dataset_type": dataset_type or manifest.dataset_type,
                })
                self._volatile[volatile_key] = (updated, records, byte_count)
                return updated
        directory = self._find_dataset_directory(context.tenant_id, dataset_id, include_session=True)
        manifest = _read_manifest(directory)
        _require_manifest_access(context, manifest)
        if _is_expired(manifest):
            raise KeyError("Session dataset has expired")
        if manifest.storage_class == "tenant":
            context.require_scope("admin")
        records = _read_records(directory / "records.jsonl", limit=1)
        available = set(records[0]) - {"_provenance"} if records else set()
        cleaned = _validated_mapping(mapping, available)
        updated = manifest.model_copy(update={
            "confirmed_mapping": cleaned,
            "dataset_type": dataset_type or manifest.dataset_type,
        })
        _write_json(directory / "manifest.json", updated.model_dump(mode="json"))
        return updated

    def load_records(self, context: TenantContext, dataset_id: str, *, limit: int = 10_000) -> list[dict[str, Any]]:
        context.require_scope("workspace.read")
        with self._volatile_lock:
            entry = self._volatile.get((context.tenant_id, context.subject_id, _safe_id(dataset_id, "dataset_id")))
            if entry:
                manifest, records, _ = entry
                if _is_expired(manifest):
                    raise KeyError("Session dataset has expired")
                return _mapped_records(manifest, records[:max(1, min(limit, self.max_records))])
        directory = self._find_dataset_directory(context.tenant_id, dataset_id, include_session=True)
        manifest = _read_manifest(directory)
        _require_manifest_access(context, manifest)
        if _is_expired(manifest):
            raise KeyError("Session dataset has expired")
        records = _read_records(directory / "records.jsonl", limit=max(1, min(limit, self.max_records)))
        return _mapped_records(manifest, records)

    def save_dataset(self, context: TenantContext, dataset_id: str, *, retention_days: int) -> DatasetManifest:
        """Copy an ephemeral dataset into its tenant-only retained workspace."""
        context.require_scope("admin")
        if not 1 <= retention_days <= 3650:
            raise ValueError("retention_days must be between 1 and 3650")
        with self._volatile_lock:
            if (context.tenant_id, context.subject_id, _safe_id(dataset_id, "dataset_id")) in self._volatile:
                raise PermissionError("Volatile session data cannot be retained until encrypted storage is configured")
        source = self._find_dataset_directory(context.tenant_id, dataset_id, include_session=True, session_only=True)
        source_manifest = _read_manifest(source)
        _require_manifest_access(context, source_manifest)
        if _is_expired(source_manifest):
            raise KeyError("Session dataset has expired")
        target = self._tenant_directory(context.tenant_id) / dataset_id
        if target.exists():
            raise FileExistsError("Dataset is already retained in this tenant workspace")
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(source, target)
        manifest = _read_manifest(target)
        now = datetime.now(timezone.utc)
        retained = manifest.model_copy(update={
            "storage_class": "tenant",
            "retention_days": retention_days,
            "expires_at": (now + timedelta(days=retention_days)).isoformat(),
        })
        _write_json(target / "manifest.json", retained.model_dump(mode="json"))
        return retained

    def delete_dataset(self, context: TenantContext, dataset_id: str) -> None:
        """Delete a retained tenant dataset after explicit administrative action."""
        context.require_scope("admin")
        with self._volatile_lock:
            key = (context.tenant_id, context.subject_id, _safe_id(dataset_id, "dataset_id"))
            if key in self._volatile:
                del self._volatile[key]
                return
        directory = self._find_dataset_directory(context.tenant_id, dataset_id, include_session=True)
        _require_manifest_access(context, _read_manifest(directory))
        if not _is_within(directory, self._tenant_root(context.tenant_id)):
            raise PermissionError("Refusing to delete a path outside the tenant workspace")
        shutil.rmtree(directory)

    def cleanup_expired(self, context: TenantContext) -> list[str]:
        """Remove only expired datasets inside the current tenant boundary."""
        context.require_scope("admin")
        deleted: list[str] = []
        with self._volatile_lock:
            for key, (manifest, _, _) in list(self._volatile.items()):
                if key[0] == context.tenant_id and _is_expired(manifest):
                    del self._volatile[key]
                    deleted.append(manifest.dataset_id)
        tenant_root = self._tenant_root(context.tenant_id)
        for directory in self._dataset_directories(context.tenant_id):
            manifest = _read_manifest(directory)
            if manifest and _is_expired(manifest):
                if not _is_within(directory, tenant_root):
                    raise PermissionError("Refusing cleanup outside the tenant workspace")
                shutil.rmtree(directory)
                deleted.append(manifest.dataset_id)
        return deleted

    def lineage(self, context: TenantContext, dataset_id: str) -> dict[str, Any]:
        manifest = self.get_manifest(context, dataset_id)
        return {
            "dataset_id": manifest.dataset_id,
            "dataset_type": manifest.dataset_type,
            "record_count": manifest.quality.row_count,
            "created_at": manifest.created_at,
            "content_sha256": manifest.content_sha256,
            "storage_class": manifest.storage_class,
            "data_boundary": manifest.data_boundary,
            "mapping_status": "confirmed" if manifest.confirmed_mapping else "proposed",
            "provenance": (
                "caller-supplied row indexes; original file not verified"
                if manifest.file_type == "rows" else
                "uploaded file hash plus row/sheet references; business origin not independently verified"
                if manifest.storage_medium == "memory" else
                "row/sheet references are retained in session records"
            ),
        }

    def _resolve_authorized_path(self, path: str | Path) -> Path:
        if not self.allowed_roots:
            raise PermissionError("No local folder is authorized. Set OPERATIONS_BRAIN_ALLOWED_ROOTS before starting Claude Code.")
        candidate = Path(path).expanduser().resolve(strict=True)
        if not candidate.is_file():
            raise ValueError("path must point to a file")
        if not any(_is_within(candidate, root) for root in self.allowed_roots):
            raise PermissionError("File is outside the explicitly authorized local folders")
        return candidate

    def _tenant_root(self, tenant_id: str) -> Path:
        return self.root / "tenants" / _safe_id(tenant_id, "tenant_id")

    def _session_directory(self, tenant_id: str, session_id: str) -> Path:
        return self._tenant_root(tenant_id) / "sessions" / _safe_id(session_id, "session_id")

    def _tenant_directory(self, tenant_id: str) -> Path:
        return self._tenant_root(tenant_id) / "datasets"

    def _dataset_directories(self, tenant_id: str) -> Iterable[Path]:
        tenant_root = self._tenant_root(tenant_id)
        if not tenant_root.exists():
            return []
        return [path.parent for path in tenant_root.rglob("manifest.json") if _is_within(path.parent, tenant_root)]

    def _find_dataset_directory(
        self,
        tenant_id: str,
        dataset_id: str,
        *,
        include_session: bool,
        session_only: bool = False,
    ) -> Path:
        safe_dataset_id = _safe_id(dataset_id, "dataset_id")
        candidates = [self._tenant_directory(tenant_id) / safe_dataset_id]
        if include_session:
            sessions_root = self._tenant_root(tenant_id) / "sessions"
            if sessions_root.exists():
                candidates.extend(path for path in sessions_root.glob(f"*/{safe_dataset_id}"))
        if session_only:
            candidates = [path for path in candidates if "sessions" in path.parts]
        for candidate in candidates:
            if candidate.is_dir() and (candidate / "manifest.json").is_file() and _is_within(candidate, self._tenant_root(tenant_id)):
                return candidate
        raise KeyError("Dataset does not exist in the current tenant workspace")

    def _extract(self, source: Path) -> tuple[list[dict[str, Any]], list[str], list[str]]:
        suffix = source.suffix.lower()
        if suffix == ".csv":
            return _extract_csv(source, self.max_records)
        if suffix == ".xlsx":
            return _extract_xlsx(source, self.max_records)
        if suffix == ".docx":
            return _extract_docx(source, self.max_records)
        return _extract_pdf(source, self.max_records)

    def _remove_expired_volatile(self) -> None:
        """Call only while holding the volatile lock."""
        for key, (manifest, _, _) in list(self._volatile.items()):
            if _is_expired(manifest):
                del self._volatile[key]

    def _store_volatile(self, context: TenantContext, manifest: DatasetManifest, records: list[dict[str, Any]]) -> None:
        stored_bytes = len(json.dumps(records, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8"))
        with self._volatile_lock:
            self._remove_expired_volatile()
            if sum(entry[2] for entry in self._volatile.values()) + stored_bytes > _MAX_VOLATILE_BYTES:
                raise MemoryError("Volatile workspace capacity is full; remove old session data or try a smaller file")
            self._volatile[(context.tenant_id, context.subject_id, manifest.dataset_id)] = (manifest, records, stored_bytes)


def _extract_csv(path: Path, max_records: int) -> tuple[list[dict[str, Any]], list[str], list[str]]:
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        headers = [header.strip() for header in reader.fieldnames or [] if header and header.strip()]
        if not headers:
            raise ValueError("CSV needs a header row")
        records = []
        for line_number, row in enumerate(reader, start=2):
            if len(records) >= max_records:
                break
            records.append({
                **{header: _clean_cell(row.get(header)) for header in headers},
                "_provenance": {"file_name": path.name, "sheet": None, "row": line_number},
            })
    warnings = [f"Only the first {max_records} rows were imported."] if len(records) >= max_records else []
    return records, headers, warnings


def _extract_uploaded_csv(content: bytes, file_name: str, max_records: int) -> tuple[list[dict[str, Any]], list[str], list[str]]:
    if b"\x00" in content:
        raise ValueError("CSV upload contains binary NUL bytes")
    try:
        decoded = content.decode("utf-8-sig")
    except UnicodeDecodeError as error:
        raise ValueError("CSV upload must be UTF-8 encoded") from error
    with io.StringIO(decoded, newline="") as handle:
        reader = csv.DictReader(handle)
        raw_headers = reader.fieldnames or []
        headers = [header.strip() if isinstance(header, str) else "" for header in raw_headers]
        if not headers or len(headers) > 100 or any(not header or header == "_provenance" for header in headers) or len(set(headers)) != len(headers):
            raise ValueError("CSV upload needs 1 to 100 unique non-empty column headers")
        records = []
        try:
            for line_number, row in enumerate(reader, start=2):
                if None in row:
                    raise ValueError("CSV row has more cells than its header")
                if len(records) >= max_records:
                    raise ValueError(f"CSV upload exceeds the {max_records} row limit")
                records.append({
                    **{header: _clean_cell(row.get(raw_headers[index])) for index, header in enumerate(headers)},
                    "_provenance": {"file_name": file_name, "sheet": None, "row": line_number, "origin": "authenticated_upload"},
                })
        except csv.Error as error:
            raise ValueError("CSV upload could not be parsed safely") from error
    return records, headers, []


def _validate_xlsx_archive(content: bytes) -> None:
    if not content.startswith(b"PK\x03\x04"):
        raise ValueError("XLSX upload does not have a ZIP file signature")
    try:
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            members = archive.infolist()
            names = {member.filename for member in members}
            if len(members) > _MAX_XLSX_MEMBERS or not {"[Content_Types].xml", "xl/workbook.xml"}.issubset(names):
                raise ValueError("XLSX upload has too many members or lacks required workbook parts")
            if any(
                member.flag_bits & 1
                or member.file_size > _MAX_XLSX_MEMBER_BYTES
                or ".." in member.filename.split("/")
                or member.filename.startswith("/")
                or any(part in member.filename.lower() for part in ("vbaproject", "externallinks/", "activex/", "embeddings/"))
                for member in members
            ):
                raise ValueError("XLSX upload contains an unsafe or oversized member")
            if sum(member.file_size for member in members) > _MAX_XLSX_UNCOMPRESSED_BYTES:
                raise ValueError("XLSX upload exceeds the uncompressed-size limit")
    except zipfile.BadZipFile as error:
        raise ValueError("XLSX upload is not a valid ZIP archive") from error


def _extract_xlsx(
    source: Path | io.BytesIO,
    max_records: int,
    *,
    file_name: str | None = None,
    strict: bool = False,
) -> tuple[list[dict[str, Any]], list[str], list[str]]:
    try:
        from openpyxl import load_workbook
    except ImportError as exc:  # pragma: no cover - depends on optional extra
        raise RuntimeError("XLSX support requires `pip install -e '.[workspace]'`") from exc
    try:
        workbook = load_workbook(source, read_only=True, data_only=True, keep_links=False)
    except (zipfile.BadZipFile, KeyError, ValueError, ElementTree.ParseError, OSError, EOFError) as error:
        raise ValueError("XLSX upload could not be parsed safely") from error
    records: list[dict[str, Any]] = []
    headers: list[str] = []
    warnings: list[str] = []
    try:
        for sheet in workbook.worksheets:
            if strict and sheet.max_column and sheet.max_column > 100:
                raise ValueError("XLSX upload exceeds the 100-column limit")
            rows = sheet.iter_rows(values_only=True)
            raw_headers = next(rows, None)
            if not raw_headers:
                continue
            sheet_headers = [str(value).strip() if value is not None else "" for value in raw_headers]
            if not any(sheet_headers):
                continue
            if strict and (
                len(sheet_headers) > 100
                or any(header == "_provenance" for header in sheet_headers)
                or len([header for header in sheet_headers if header]) != len(set(header for header in sheet_headers if header))
            ):
                raise ValueError("XLSX upload needs at most 100 unique column headers")
            if not headers:
                headers = [header for header in sheet_headers if header]
            elif strict and [header for header in sheet_headers if header] != headers:
                raise ValueError("XLSX sheets have different headers; upload one schema at a time")
            for row_number, values in enumerate(rows, start=2):
                if not strict and len(records) >= max_records:
                    warnings.append(f"Only the first {max_records} rows were imported.")
                    return records, headers, warnings
                row = {header: _clean_cell(values[index] if index < len(values) else None) for index, header in enumerate(sheet_headers) if header}
                if any(value is not None for value in row.values()):
                    if strict and len(records) >= max_records:
                        raise ValueError(f"XLSX upload exceeds the {max_records} row limit")
                    row["_provenance"] = {
                        "file_name": file_name or source.name,
                        "sheet": sheet.title,
                        "row": row_number,
                        **({"origin": "authenticated_upload"} if strict else {}),
                    }
                    records.append(row)
    except Exception as error:
        if strict and not isinstance(error, ValueError):
            raise ValueError("XLSX upload could not be parsed safely") from error
        raise
    finally:
        workbook.close()
    if not headers:
        raise ValueError("XLSX needs at least one non-empty header row")
    return records, headers, warnings


def _extract_docx(path: Path, max_records: int) -> tuple[list[dict[str, Any]], list[str], list[str]]:
    with zipfile.ZipFile(path) as document:
        xml = document.read("word/document.xml")
    root = ElementTree.fromstring(xml)
    namespace = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    paragraphs = []
    for index, paragraph in enumerate(root.iter(f"{namespace}p"), start=1):
        text = "".join(node.text or "" for node in paragraph.iter(f"{namespace}t")).strip()
        if text:
            paragraphs.append({"text": text[:10_000], "_provenance": {"file_name": path.name, "section": index}})
        if len(paragraphs) >= max_records:
            break
    return paragraphs, ["text"], ["Document text is evidence context, not a structured operational dataset."]


def _extract_pdf(path: Path, max_records: int) -> tuple[list[dict[str, Any]], list[str], list[str]]:
    try:
        from pypdf import PdfReader
    except ImportError as exc:  # pragma: no cover - depends on optional extra
        raise RuntimeError("PDF support requires `pip install -e '.[workspace]'`") from exc
    reader = PdfReader(str(path))
    pages = []
    for page_number, page in enumerate(reader.pages[:max_records], start=1):
        text = (page.extract_text() or "").strip()
        if text:
            pages.append({"text": text[:50_000], "_provenance": {"file_name": path.name, "page": page_number}})
    return pages, ["text"], ["PDF text is evidence context, not a structured operational dataset."]


def _infer_profile(headers: list[str], schema_hint: str | None) -> tuple[str, dict[str, str]]:
    normalized = {_normalize_header(header): header for header in headers}
    candidates: list[tuple[float, str, dict[str, str]]] = []
    profiles = [schema_hint] if schema_hint else list(_DATASET_PROFILES)
    for profile in profiles:
        if profile not in _DATASET_PROFILES:
            raise ValueError(f"Unsupported schema_hint: {profile}")
        mapping = {}
        for canonical, aliases in _DATASET_PROFILES[profile].items():
            for alias in aliases:
                source = normalized.get(_normalize_header(alias))
                if source:
                    mapping[canonical] = source
                    break
        candidates.append((len(mapping) / len(_DATASET_PROFILES[profile]), profile, mapping))
    score, profile, mapping = max(candidates, default=(0.0, "unclassified", {}))
    if score < 0.25:
        return "unclassified", mapping
    for canonical, aliases in _OPTIONAL_DATASET_FIELDS.get(profile, {}).items():
        for alias in aliases:
            source = normalized.get(_normalize_header(alias))
            if source:
                mapping[canonical] = source
                break
    return profile, mapping


def _validated_mapping(mapping: dict[str, str], available: set[str]) -> dict[str, str]:
    cleaned: dict[str, str] = {}
    for canonical, source in mapping.items():
        canonical_name = _safe_field(canonical)
        if source not in available:
            raise ValueError(f"Mapping source column does not exist: {source}")
        cleaned[canonical_name] = source
    return cleaned


def _mapped_records(manifest: DatasetManifest, records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    mapping = manifest.confirmed_mapping or manifest.proposed_mapping
    if not mapping:
        return [{**row, "_provenance": dict(row.get("_provenance", {}))} for row in records]
    return [
        {**{canonical: row.get(source) for canonical, source in mapping.items()},
         "_provenance": dict(row.get("_provenance", {}))}
        for row in records
    ]


def _quality_summary(records: list[dict[str, Any]], headers: list[str], warnings: list[str]) -> DataQualitySummary:
    missing = {}
    for header in headers:
        empty = sum(row.get(header) in {None, ""} for row in records)
        missing[header] = round(empty / len(records), 4) if records else 1.0
    fingerprints = [json.dumps({key: value for key, value in row.items() if key != "_provenance"}, sort_keys=True, default=str) for row in records]
    return DataQualitySummary(
        row_count=len(records),
        column_count=len(headers),
        missing_by_column=missing,
        duplicate_rows=max(0, len(fingerprints) - len(set(fingerprints))),
        warnings=warnings,
    )


def _read_manifest(directory: Path) -> DatasetManifest:
    return DatasetManifest.model_validate(json.loads((directory / "manifest.json").read_text(encoding="utf-8")))


def _require_manifest_access(context: TenantContext, manifest: DatasetManifest) -> None:
    """Session files are creator-only; explicitly retained tenant data is shared."""
    if manifest.tenant_id != context.tenant_id:
        raise KeyError("Dataset does not exist in the current workspace")
    if manifest.storage_class == "session" and manifest.subject_id != context.subject_id:
        # Legacy session manifests without a subject are intentionally denied.
        raise KeyError("Dataset does not exist in the current workspace")


def _read_records(path: Path, *, limit: int) -> list[dict[str, Any]]:
    records = []
    with path.open("r", encoding="utf-8") as handle:
        for line in handle:
            if len(records) >= limit:
                break
            records.append(json.loads(line))
    return records


def _write_records(path: Path, records: Iterable[dict[str, Any]]) -> None:
    with path.open("w", encoding="utf-8") as handle:
        for record in records:
            handle.write(json.dumps(record, ensure_ascii=False, default=str) + "\n")


def _write_json(path: Path, value: dict[str, Any]) -> None:
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def _clean_cell(value: Any) -> Any:
    if isinstance(value, str):
        return value.strip() or None
    if isinstance(value, (int, float, bool)) or value is None:
        return value
    return str(value)


def _normalize_header(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", value.strip().lower()).strip("_")


def _safe_id(value: str, label: str) -> str:
    normalized = str(value).strip()
    if not _SAFE_ID.fullmatch(normalized):
        raise ValueError(f"{label} contains unsupported characters")
    return normalized


def _safe_field(value: str) -> str:
    normalized = _normalize_header(str(value))
    if not normalized:
        raise ValueError("mapping contains an empty canonical field")
    return normalized


def _is_within(candidate: Path, root: Path) -> bool:
    try:
        candidate.resolve().relative_to(root.resolve())
        return True
    except ValueError:
        return False


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _is_expired(manifest: DatasetManifest) -> bool:
    if not manifest.expires_at:
        return False
    return datetime.fromisoformat(manifest.expires_at) <= datetime.now(timezone.utc)
