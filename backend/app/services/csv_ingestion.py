"""Secure local-first CSV upload storage, validation, and 18-role mapping helpers (Phase 4.3.3).

Mirrors the exact 18-role column detection and validation semantics of
src/utils/csvParser.js using Python stdlib only (no paid SDKs or external services).
Processes files incrementally in bounded memory and never executes uploaded content.
"""

from __future__ import annotations

from collections.abc import Iterator
import codecs
import csv
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
import hashlib
import os
from pathlib import Path
import re
import tempfile
from typing import Any
import uuid

from fastapi import UploadFile

from app.core.errors import PowerWiseAPIError
from app.models.energy import DISRUPTION_STATUSES
from app.schemas.dataset import CSV_MAPPING_ROLES

UPLOAD_CHUNK_SIZE = 65_536  # 64 KiB streaming read chunks
MAX_CSV_COLUMNS = 256
MAX_DEDUP_TRACKED_ROWS = 250_000
MAX_SAMPLE_RECORDS = 10

ALLOWED_CSV_MIME_TYPES: frozenset[str] = frozenset(
    {
        "text/csv",
        "application/csv",
        "application/vnd.ms-excel",
        "text/plain",
    }
)

# Exact category required-role definitions matching src/utils/csvParser.js.
REQUIRED_COLUMNS_BY_CATEGORY: dict[str, dict[str, tuple[str, ...]]] = {
    "energy": {
        "timestamp": ("timestamp", "date", "datetime", "time", "recorded_at", "period"),
        "energy": (
            "energy_kwh",
            "energy",
            "consumption_kwh",
            "consumption",
            "kwh",
            "power_kwh",
            "electricity_kwh",
            "energy_mwh",
        ),
    },
    "production": {
        "timestamp": ("timestamp", "date", "datetime", "time", "recorded_at", "period"),
        "production": (
            "production_output",
            "production",
            "output",
            "units",
            "quantity",
            "units_produced",
        ),
    },
    "combined": {
        "timestamp": ("timestamp", "date", "datetime", "time", "recorded_at", "period"),
        "energy": (
            "energy_kwh",
            "energy",
            "consumption_kwh",
            "consumption",
            "kwh",
            "power_kwh",
            "electricity_kwh",
            "energy_mwh",
        ),
        "production": (
            "production_output",
            "production",
            "output",
            "units",
            "quantity",
            "units_produced",
        ),
    },
}

OPTIONAL_COLUMN_ALIASES: dict[str, tuple[str, ...]] = {
    "production": (
        "production_output",
        "production",
        "output",
        "units",
        "quantity",
        "units_produced",
    ),
    "energy": (
        "energy_kwh",
        "energy",
        "consumption_kwh",
        "consumption",
        "kwh",
        "power_kwh",
        "electricity_kwh",
        "energy_mwh",
    ),
    "shift": ("shift", "production_shift", "work_shift"),
    "equipment": ("equipment", "machine", "asset", "line", "machine_id", "equipment_id", "meter"),
    "category": (
        "operational_category",
        "production_category",
        "category",
        "mode",
        "status",
        "operation_type",
        "process",
    ),
    "cost": ("energy_cost", "electricity_cost", "cost", "total_cost", "cost_usd"),
    "tariff": ("tariff", "tariff_rate", "electricity_tariff", "rate", "price_per_kwh", "unit_cost"),
    "demand": ("demand_kw", "power_kw", "peak_kw", "load_kw", "active_power_kw", "demand"),
    "energySource": ("energy_source", "power_source", "supply_source", "source_type", "source"),
    "disruptionDurationMin": (
        "disruption_duration_min",
        "disruption_duration",
        "outage_duration_min",
        "outage_duration",
        "outage_minutes",
        "disruption_minutes",
    ),
    "gridDisruptionStatus": (
        "grid_disruption_status",
        "disruption_status",
        "grid_status",
        "outage_flag",
        "outage_status",
        "disruption_flag",
    ),
    "downtimeDurationMin": (
        "downtime_duration_min",
        "downtime_duration",
        "downtime_min",
        "downtime_minutes",
        "downtime",
    ),
    "lostProductionUnits": (
        "lost_production_units",
        "lost_units",
        "production_loss",
        "units_lost",
        "lost_output",
    ),
    "backupEnergyKwh": (
        "backup_energy_kwh",
        "backup_kwh",
        "generator_kwh",
        "backup_energy",
        "generator_energy_kwh",
    ),
    "backupEnergyCost": (
        "backup_energy_cost",
        "backup_cost",
        "generator_cost",
        "fuel_cost",
        "backup_fuel_cost",
    ),
    "productionOrderId": (
        "production_order_id",
        "order_id",
        "job_id",
        "work_order_id",
        "batch_id",
        "order_no",
    ),
    "productionDeadline": (
        "production_deadline",
        "deadline",
        "due_date",
        "delivery_deadline",
        "order_deadline",
    ),
}

_RESTRICTED_PREFIX_RE = re.compile(r"^(backup|generator|lost|disruption|outage|downtime)_")
_CONTROL_CHAR_RE = re.compile(r"[\x00-\x1f\x7f]")
_DISRUPTION_STATUS_RE = re.compile(
    r"^(yes|true|1|outage|disrupt|disrupted|down|interrupted|brownout|blackout|load.?shed)",
    re.IGNORECASE,
)
_TIMESTAMP_STRPTIME_FORMATS: tuple[str, ...] = (
    "%Y-%m-%d %H:%M:%S",
    "%Y-%m-%d %H:%M",
    "%Y-%m-%d",
    "%Y/%m/%d %H:%M:%S",
    "%Y/%m/%d %H:%M",
    "%Y/%m/%d",
    "%d/%m/%Y %H:%M:%S",
    "%d/%m/%Y %H:%M",
    "%d/%m/%Y",
    "%m/%d/%Y %H:%M:%S",
    "%m/%d/%Y %H:%M",
    "%m/%d/%Y",
)


def normalize_header(header: str) -> str:
    """Normalize a CSV column header for alias matching (mirrors csvParser.js)."""
    cleaned = re.sub(r"[^a-z0-9]+", "_", str(header or "").strip().lower())
    return cleaned.strip("_")


def sanitize_display_filename(raw_filename: str | None) -> str:
    """Strip directory paths and control characters from an untrusted upload filename."""
    candidate = str(raw_filename or "").replace("\\", "/").rsplit("/", 1)[-1]
    candidate = _CONTROL_CHAR_RE.sub("", candidate).strip()
    if candidate in {"", ".", ".."}:
        raise PowerWiseAPIError(
            status_code=400,
            code="INVALID_FILENAME",
            message="The uploaded file name is missing or invalid.",
        )
    if not candidate.lower().endswith(".csv"):
        raise PowerWiseAPIError(
            status_code=400,
            code="INVALID_FILE_TYPE",
            message="Invalid file format. Only standard comma-separated (.csv) files are accepted.",
        )
    if len(candidate) > 255:
        stem = candidate[:-4][:251]
        candidate = f"{stem}.csv"
    return candidate


def validate_upload_mime_type(content_type: str | None) -> None:
    """Validate optional Content-Type header against allowed CSV MIME types."""
    if not content_type:
        return
    base_mime = content_type.split(";", 1)[0].strip().lower()
    if base_mime and base_mime not in ALLOWED_CSV_MIME_TYPES:
        raise PowerWiseAPIError(
            status_code=400,
            code="INVALID_FILE_TYPE",
            message="Invalid file MIME type. Only comma-separated (.csv) uploads are accepted.",
        )


def _validate_uuid_segment(value: str, label: str) -> str:
    try:
        return str(uuid.UUID(str(value)))
    except ValueError as exc:
        raise PowerWiseAPIError(
            status_code=400,
            code="INVALID_STORAGE_SCOPE",
            message=f"Invalid {label} identifier for upload storage.",
        ) from exc


def build_storage_path(
    upload_dir: str,
    organization_id: str,
    dataset_id: str,
    upload_id: str,
) -> Path:
    """Construct a traversal-proof server-controlled storage path for an uploaded CSV."""
    root = Path(upload_dir).resolve()
    safe_org = _validate_uuid_segment(organization_id, "organization")
    safe_ds = _validate_uuid_segment(dataset_id, "dataset")
    safe_up = _validate_uuid_segment(upload_id, "upload")
    target = (root / safe_org / safe_ds / f"{safe_up}.csv").resolve()
    if not target.is_relative_to(root):
        raise PowerWiseAPIError(
            status_code=400,
            code="INVALID_STORAGE_PATH",
            message="Upload storage path validation failed.",
        )
    return target


def cleanup_file(path: Path | None) -> None:
    """Best-effort deletion of a temporary or rolled-back upload file."""
    if path is None:
        return
    try:
        if path.exists():
            path.unlink()
    except OSError:
        pass


def promote_staged_file(staged_path: Path, final_path: Path) -> None:
    """Atomically move a validated temp file into its final server-controlled path."""
    final_path.parent.mkdir(parents=True, exist_ok=True)
    os.replace(staged_path, final_path)


def _find_column(
    headers: list[str],
    aliases: tuple[str, ...],
    exclude: set[str],
    exact_only: bool,
) -> str | None:
    candidates = [(h, normalize_header(h)) for h in headers if h not in exclude]
    for alias in aliases:
        for raw, norm in candidates:
            if norm == alias:
                return raw
    if exact_only:
        return None
    for alias in aliases:
        for raw, norm in candidates:
            if alias in norm:
                return raw
    return None


def auto_detect_column_mapping(headers: list[str], category: str) -> dict[str, str | None]:
    """Two-pass exact-then-partial auto-detection matching frontend csvParser.js."""
    required_spec = REQUIRED_COLUMNS_BY_CATEGORY.get(category, REQUIRED_COLUMNS_BY_CATEGORY["combined"])
    alias_map: dict[str, tuple[str, ...]] = {
        role: required_spec.get(role) or OPTIONAL_COLUMN_ALIASES.get(role) or ()
        for role in CSV_MAPPING_ROLES
    }
    if not alias_map["timestamp"]:
        alias_map["timestamp"] = ("timestamp", "date", "datetime", "time")

    claimed: set[str] = set()
    mapping: dict[str, str | None] = {role: None for role in CSV_MAPPING_ROLES}

    # Pass 1: exact normalized header matches.
    for role in CSV_MAPPING_ROLES:
        match = _find_column(headers, alias_map[role], claimed, exact_only=True)
        if match is not None:
            mapping[role] = match
            claimed.add(match)

    # Pass 2: partial matches while preventing backup_/lost_/disruption_/downtime_ theft.
    restricted_primary = {"energy", "cost", "production", "demand"}
    for role in CSV_MAPPING_ROLES:
        if mapping[role] is not None:
            continue
        exclude = set(claimed)
        if role in restricted_primary:
            for h in headers:
                if _RESTRICTED_PREFIX_RE.match(normalize_header(h)):
                    exclude.add(h)
        match = _find_column(headers, alias_map[role], exclude, exact_only=False)
        if match is not None:
            mapping[role] = match
            claimed.add(match)

    return mapping


def validate_mapping_against_headers(
    mapping: dict[str, str | None],
    headers: list[str],
) -> dict[str, str | None]:
    """Ensure every mapped column name exists in the dataset's actual CSV headers."""
    header_set = set(headers)
    unknown: list[str] = []
    normalized: dict[str, str | None] = {}
    for role in CSV_MAPPING_ROLES:
        raw_col = mapping.get(role)
        col = raw_col.strip() if isinstance(raw_col, str) else None
        if col == "":
            col = None
        if col is not None and col not in header_set:
            unknown.append(f"{role}->{col}")
        normalized[role] = col
    if unknown:
        raise PowerWiseAPIError(
            status_code=400,
            code="INVALID_COLUMN_MAPPING",
            message="One or more mapped columns do not exist in this dataset's headers.",
            details={"unknown_columns": unknown},
        )
    return normalized


def evaluate_mapping_readiness(
    category: str,
    column_mapping: dict[str, str | None],
    record_count: int,
    valid_record_count: int | None = None,
    *,
    imported_record_count: int = 0,
) -> dict[str, Any]:
    """Evaluate mapping completeness, imported observations, and analysis readiness.

    A dataset is never marked analysisReady merely from CSV structure validation;
    it requires a complete mapping and at least one persisted EnergyRecord row.
    """
    required_spec = REQUIRED_COLUMNS_BY_CATEGORY.get(category, REQUIRED_COLUMNS_BY_CATEGORY["combined"])
    missing_required = [role for role in required_spec if not column_mapping.get(role)]
    mapping_complete = len(missing_required) == 0
    effective_valid = record_count if valid_record_count is None else valid_record_count
    analysis_ready = (
        record_count > 0
        and mapping_complete
        and effective_valid > 0
        and imported_record_count > 0
    )

    if record_count == 0:
        reason = "Header row only — add data records before approving for analysis."
    elif not mapping_complete:
        reason = f"Missing required column mapping: {', '.join(missing_required)}."
    elif effective_valid == 0:
        reason = "No records satisfy the required timestamp and numeric values."
    elif imported_record_count <= 0:
        reason = "Rows must be imported into energy records before approving for analysis."
    else:
        reason = "Ready for analysis"

    return {
        "missingRequiredColumns": missing_required,
        "mappingComplete": mapping_complete,
        "rowsImported": imported_record_count,
        "analysisReady": analysis_ready,
        "readinessReason": reason,
    }


def _parse_timestamp(raw_value: str) -> datetime | None:
    text = raw_value.strip()
    if not text:
        return None
    iso_candidate = f"{text[:-1]}+00:00" if text.endswith(("Z", "z")) else text
    try:
        dt = datetime.fromisoformat(iso_candidate)
        return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        pass
    for fmt in _TIMESTAMP_STRPTIME_FORMATS:
        try:
            return datetime.strptime(text, fmt).replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    return None


def _parse_decimal(raw_value: str, *, strip_currency: bool = False) -> Decimal | None:
    cleaned = raw_value.replace(",", "").strip()
    if strip_currency:
        cleaned = cleaned.replace("$", "").strip()
    if not cleaned:
        return None
    try:
        value = Decimal(cleaned)
    except InvalidOperation:
        return None
    if not value.is_finite():
        return None
    return value


def _cell(row: list[str], index: int | None) -> str:
    if index is None or index >= len(row):
        return ""
    return row[index].strip()


async def stream_upload_to_staging(
    upload_file: UploadFile,
    *,
    upload_dir: str,
    max_upload_size_bytes: int,
) -> tuple[Path, str, int, str]:
    """Stream an UploadFile to a server-controlled temp file with strict size and UTF-8 checks.

    Returns (staged_path, sanitized_original_filename, file_size_bytes, sha256_hex).
    Always unlinks the temp file on failure.
    """
    original_filename = sanitize_display_filename(upload_file.filename)
    validate_upload_mime_type(upload_file.content_type)

    root = Path(upload_dir).resolve()
    staging_dir = (root / "_staging").resolve()
    if not staging_dir.is_relative_to(root):
        raise PowerWiseAPIError(
            status_code=500,
            code="STORAGE_CONFIG_ERROR",
            message="Configured upload storage directory is invalid.",
        )
    staging_dir.mkdir(parents=True, exist_ok=True)

    hasher = hashlib.sha256()
    decoder = codecs.getincrementaldecoder("utf-8-sig")(errors="strict")
    total_bytes = 0
    staged_path: Path | None = None

    try:
        with tempfile.NamedTemporaryFile(
            mode="wb",
            dir=staging_dir,
            prefix="pw_upload_",
            suffix=".tmp",
            delete=False,
        ) as tmp:
            staged_path = Path(tmp.name).resolve()
            while True:
                chunk = await upload_file.read(UPLOAD_CHUNK_SIZE)
                if not chunk:
                    break
                total_bytes += len(chunk)
                if total_bytes > max_upload_size_bytes:
                    raise PowerWiseAPIError(
                        status_code=413,
                        code="PAYLOAD_TOO_LARGE",
                        message=f"File size exceeds the {max_upload_size_bytes // (1024 * 1024)} MB upload limit.",
                    )
                if b"\x00" in chunk:
                    raise PowerWiseAPIError(
                        status_code=400,
                        code="INVALID_CSV_CONTENT",
                        message="Binary content is not allowed. Upload a plain UTF-8 CSV file.",
                    )
                try:
                    decoder.decode(chunk, final=False)
                except UnicodeDecodeError as exc:
                    raise PowerWiseAPIError(
                        status_code=400,
                        code="INVALID_CSV_ENCODING",
                        message="The uploaded CSV file must use valid UTF-8 or UTF-8 BOM encoding.",
                    ) from exc
                hasher.update(chunk)
                tmp.write(chunk)

        if total_bytes == 0:
            raise PowerWiseAPIError(
                status_code=400,
                code="EMPTY_UPLOAD_FILE",
                message="The selected CSV file is empty (0 bytes).",
            )

        try:
            decoder.decode(b"", final=True)
        except UnicodeDecodeError as exc:
            raise PowerWiseAPIError(
                status_code=400,
                code="INVALID_CSV_ENCODING",
                message="The uploaded CSV file contains an incomplete or invalid UTF-8 sequence.",
            ) from exc

        return staged_path, original_filename, total_bytes, hasher.hexdigest()
    except Exception:
        cleanup_file(staged_path)
        raise


def validate_csv_file(
    file_path: Path,
    *,
    category: str,
    mapping_override: dict[str, str | None] | None = None,
) -> dict[str, Any]:
    """Stream-validate a UTF-8/UTF-8-BOM CSV file on disk and return schema + quality summary."""
    required_spec = REQUIRED_COLUMNS_BY_CATEGORY.get(category, REQUIRED_COLUMNS_BY_CATEGORY["combined"])
    try:
        with file_path.open("r", encoding="utf-8-sig", newline="") as handle:
            reader = csv.reader(handle, strict=True)
            header_row: list[str] | None = None
            for candidate in reader:
                if any(cell.strip() for cell in candidate):
                    header_row = candidate
                    break

            if header_row is None:
                raise PowerWiseAPIError(
                    status_code=400,
                    code="EMPTY_CSV_CONTENT",
                    message="The CSV file contains no readable headers or records.",
                )
            if len(header_row) > MAX_CSV_COLUMNS:
                raise PowerWiseAPIError(
                    status_code=400,
                    code="TOO_MANY_COLUMNS",
                    message=f"CSV header count exceeds the maximum allowed limit of {MAX_CSV_COLUMNS} columns.",
                )

            headers = [cell.strip() or f"column_{idx + 1}" for idx, cell in enumerate(header_row)]
            header_index = {name: idx for idx, name in enumerate(headers)}
            column_mapping = (
                validate_mapping_against_headers(mapping_override, headers)
                if mapping_override is not None
                else auto_detect_column_mapping(headers, category)
            )
            idx_map = {
                role: header_index.get(col) if col is not None else None
                for role, col in column_mapping.items()
            }

            is_mwh = bool(
                column_mapping.get("energy")
                and "mwh" in normalize_header(column_mapping["energy"] or "")
            )

            record_count = 0
            total_missing_values = 0
            duplicate_row_count = 0
            duplicate_timestamp_count = 0
            dedup_truncated = False
            invalid_timestamp_count = 0
            invalid_energy_count = 0
            negative_energy_count = 0
            invalid_numeric_count = 0
            valid_record_count = 0
            min_time: datetime | None = None
            max_time: datetime | None = None
            seen_rows: set[bytes] = set()
            seen_timestamps: set[str] = set()

            optional_non_neg_roles = (
                ("production", False),
                ("demand", False),
                ("tariff", True),
                ("cost", True),
                ("disruptionDurationMin", False),
                ("downtimeDurationMin", False),
                ("lostProductionUnits", False),
                ("backupEnergyKwh", False),
                ("backupEnergyCost", True),
            )

            for raw_row in reader:
                if not any(cell.strip() for cell in raw_row):
                    continue
                record_count += 1
                padded = [
                    raw_row[i].strip() if i < len(raw_row) else ""
                    for i in range(len(headers))
                ]
                total_missing_values += sum(1 for val in padded if val == "")

                if len(seen_rows) < MAX_DEDUP_TRACKED_ROWS:
                    row_digest = hashlib.sha256("\x1f".join(padded).encode("utf-8")).digest()
                    if row_digest in seen_rows:
                        duplicate_row_count += 1
                    else:
                        seen_rows.add(row_digest)
                else:
                    dedup_truncated = True

                parsed_ts: datetime | None = None
                if idx_map["timestamp"] is not None:
                    raw_ts = _cell(padded, idx_map["timestamp"])
                    if not raw_ts:
                        invalid_timestamp_count += 1
                    else:
                        parsed_ts = _parse_timestamp(raw_ts)
                        if parsed_ts is None:
                            invalid_timestamp_count += 1
                        else:
                            ts_key = parsed_ts.isoformat()
                            if len(seen_timestamps) < MAX_DEDUP_TRACKED_ROWS:
                                if ts_key in seen_timestamps:
                                    duplicate_timestamp_count += 1
                                else:
                                    seen_timestamps.add(ts_key)
                            else:
                                dedup_truncated = True
                            if min_time is None or parsed_ts < min_time:
                                min_time = parsed_ts
                            if max_time is None or parsed_ts > max_time:
                                max_time = parsed_ts

                energy_kwh: Decimal | None = None
                if idx_map["energy"] is not None:
                    raw_e = _cell(padded, idx_map["energy"])
                    if not raw_e:
                        invalid_energy_count += 1
                    else:
                        val_e = _parse_decimal(raw_e)
                        if val_e is None:
                            invalid_energy_count += 1
                            invalid_numeric_count += 1
                        elif val_e < 0:
                            negative_energy_count += 1
                            invalid_energy_count += 1
                        else:
                            energy_kwh = val_e * Decimal("1000") if is_mwh else val_e

                parsed_production: Decimal | None = None
                for role, strip_currency in optional_non_neg_roles:
                    col_idx = idx_map[role]
                    if col_idx is None:
                        continue
                    raw_val = _cell(padded, col_idx)
                    if not raw_val:
                        continue
                    dec_val = _parse_decimal(raw_val, strip_currency=strip_currency)
                    if dec_val is None or dec_val < 0:
                        invalid_numeric_count += 1
                    elif role == "production":
                        parsed_production = dec_val

                # Count records satisfying required category fields
                row_valid = True
                if "timestamp" in required_spec and parsed_ts is None:
                    row_valid = False
                if "energy" in required_spec and energy_kwh is None:
                    row_valid = False
                if "production" in required_spec and parsed_production is None:
                    row_valid = False
                if row_valid:
                    valid_record_count += 1

                # Reference disruption flag pattern to keep future ingestion aligned
                if idx_map["gridDisruptionStatus"] is not None:
                    _ = bool(_DISRUPTION_STATUS_RE.match(_cell(padded, idx_map["gridDisruptionStatus"])))

    except csv.Error as exc:
        raise PowerWiseAPIError(
            status_code=400,
            code="MALFORMED_CSV",
            message=f"The uploaded CSV file is malformed: {exc}",
        ) from exc
    except UnicodeDecodeError as exc:
        raise PowerWiseAPIError(
            status_code=400,
            code="INVALID_CSV_ENCODING",
            message="The uploaded CSV file must use valid UTF-8 or UTF-8 BOM encoding.",
        ) from exc

    total_cells = record_count * len(headers)
    completeness_percent = round(((total_cells - total_missing_values) / total_cells) * 100, 2) if total_cells > 0 else 0.0
    readiness = evaluate_mapping_readiness(category, column_mapping, record_count, valid_record_count)
    invalid_record_count = max(0, record_count - valid_record_count)

    validation_status = "validated"
    issues: list[str] = []
    if readiness["missingRequiredColumns"]:
        validation_status = "issues_detected"
        issues.append(f"Missing required column(s): {', '.join(readiness['missingRequiredColumns'])}.")
    if record_count == 0:
        validation_status = "issues_detected"
        issues.append("Header row was read, but no data records were found.")
    if invalid_timestamp_count > 0:
        if validation_status == "validated":
            validation_status = "warnings"
        issues.append(f"{invalid_timestamp_count} record(s) have empty or invalid timestamps.")
    if invalid_energy_count > 0:
        if validation_status == "validated":
            validation_status = "warnings"
        issues.append(f"{invalid_energy_count} record(s) contain missing, non-numeric, or negative energy values.")
    if invalid_numeric_count > 0:
        if validation_status == "validated":
            validation_status = "warnings"
        issues.append(f"{invalid_numeric_count} non-numeric value(s) detected across mapped numeric columns.")
    if duplicate_row_count > 0:
        if validation_status == "validated":
            validation_status = "warnings"
        issues.append(f"{duplicate_row_count} duplicate record(s) detected.")
    if dedup_truncated:
        issues.append(
            f"Duplicate detection was capped at the first {MAX_DEDUP_TRACKED_ROWS:,} rows to bound memory."
        )

    energy_source_unit = (
        "MWh (converted to kWh)"
        if is_mwh
        else ("kWh" if column_mapping.get("energy") else "Not mapped")
    )

    validation_summary: dict[str, Any] = {
        "status": validation_status,
        "mappingComplete": readiness["mappingComplete"],
        "rowsImported": readiness["rowsImported"],
        "analysisReady": readiness["analysisReady"],
        "readinessReason": readiness["readinessReason"],
        "completenessPercent": completeness_percent,
        "validRecordCount": valid_record_count,
        "invalidRecordCount": invalid_record_count,
        "missingRequiredColumns": readiness["missingRequiredColumns"],
        "totalMissingValues": total_missing_values,
        "duplicateRowCount": duplicate_row_count,
        "duplicateTimestampCount": duplicate_timestamp_count,
        "invalidTimestampCount": invalid_timestamp_count,
        "invalidEnergyCount": invalid_energy_count,
        "negativeEnergyCount": negative_energy_count,
        "invalidNumericCount": invalid_numeric_count,
        "deduplicationTruncated": dedup_truncated,
        "issues": issues,
        "coverageStart": min_time.isoformat() if min_time else None,
        "coverageEnd": max_time.isoformat() if max_time else None,
        "energySourceUnit": energy_source_unit,
    }

    return {
        "headers": headers,
        "column_mapping": column_mapping,
        "record_count": record_count,
        "valid_record_count": valid_record_count,
        "invalid_record_count": invalid_record_count,
        "period_start": min_time,
        "period_end": max_time,
        "validation_summary": validation_summary,
    }


_QUANT_4 = Decimal("0.0001")
_QUANT_2 = Decimal("0.01")
_QUANT_6 = Decimal("0.000001")
_MAX_14_4 = Decimal("9999999999.9999")
_MAX_12_2 = Decimal("9999999999.99")
_MAX_12_6 = Decimal("999999.999999")

_TRUE_TOKENS: frozenset[str] = frozenset({"yes", "true", "1", "y", "on"})
_FALSE_TOKENS: frozenset[str] = frozenset({"no", "false", "0", "n", "off"})
_ALLOWED_DISRUPTION_SET: frozenset[str] = frozenset(DISRUPTION_STATUSES)


def parse_boolean_flag(raw_value: str | None) -> bool | None:
    """Normalize common CSV boolean tokens (Yes/No, True/False, 1/0, Y/N)."""
    if raw_value is None:
        return None
    token = raw_value.strip().lower()
    if not token:
        return None
    if token in _TRUE_TOKENS:
        return True
    if token in _FALSE_TOKENS:
        return False
    return None


def normalize_disruption_status_and_flag(
    raw_status: str | None,
    disruption_duration_min: Decimal | None,
) -> tuple[str | None, bool]:
    """Normalize raw disruption status text into allowed DISRUPTION_STATUSES + boolean flag."""
    has_duration = disruption_duration_min is not None and disruption_duration_min > 0
    cleaned = (raw_status or "").strip()
    if not cleaned:
        return (None, has_duration)

    bool_val = parse_boolean_flag(cleaned)
    if bool_val is True:
        return ("disrupted", True)
    if bool_val is False:
        return ("normal", has_duration)

    norm = normalize_header(cleaned)
    if norm in _ALLOWED_DISRUPTION_SET:
        return (norm, norm != "normal" or has_duration)
    if norm in {"ok", "none", "stable", "clear", "grid_ok"}:
        return ("normal", has_duration)
    if "planned" in norm and "outage" in norm:
        return ("planned_outage", True)
    if "unplanned" in norm and "outage" in norm:
        return ("unplanned_outage", True)
    if "outage" in norm:
        return ("unplanned_outage", True)
    if "load_shed" in norm or "loadshed" in norm:
        return ("load_shedding", True)
    if "brownout" in norm:
        return ("brownout", True)
    if "blackout" in norm:
        return ("blackout", True)
    if "voltage_sag" in norm or norm == "sag":
        return ("voltage_sag", True)
    if "backup" in norm or "generator" in norm:
        return ("backup_active", True)
    if _DISRUPTION_STATUS_RE.match(cleaned):
        return ("disrupted", True)
    return ("unknown", has_duration)


def resolve_source_energy_unit(
    requested_unit: str,
    dataset_energy_unit: str,
    mapped_energy_header: str | None,
) -> str:
    """Determine whether mapped energy values must be converted from MWh to kWh."""
    if not mapped_energy_header:
        return "not_applicable"
    if requested_unit == "MWh":
        return "MWh"
    if requested_unit == "kWh":
        return "kWh"
    header_norm = normalize_header(mapped_energy_header)
    if "mwh" in header_norm:
        return "MWh"
    if "kwh" in header_norm:
        return "kWh"
    if dataset_energy_unit == "MWh":
        return "MWh"
    if dataset_energy_unit == "GJ":
        raise PowerWiseAPIError(
            status_code=400,
            code="UNSUPPORTED_SOURCE_UNIT",
            message=(
                "Automatic GJ-to-kWh energy conversion is not supported during ingestion. "
                "Specify source_energy_unit='kWh' or 'MWh' explicitly."
            ),
        )
    return "kWh"


def _quantize_non_negative(
    value: Decimal,
    quant: Decimal,
    max_val: Decimal,
) -> Decimal | None:
    if value < 0:
        return None
    rounded = value.quantize(quant, rounding=ROUND_HALF_UP)
    if rounded > max_val:
        return None
    return rounded


def _cap_text(value: str | None, max_len: int) -> str | None:
    if value is None:
        return None
    cleaned = value.strip()
    if not cleaned:
        return None
    return cleaned[:max_len]


def compute_energy_record_hash(fields: dict[str, Any]) -> str:
    """Compute canonical 64-char SHA-256 hex digest for deduplication of EnergyRecord rows."""
    parts = [
        fields["recorded_at"].isoformat(),
        str(fields["energy_kwh"]) if fields["energy_kwh"] is not None else "",
        str(fields["demand_kw"]) if fields["demand_kw"] is not None else "",
        str(fields["production_output"]) if fields["production_output"] is not None else "",
        fields["energy_source_label"] or "",
        fields["grid_disruption_status"] or "",
        "1" if fields["is_disruption_event"] else "0",
        str(fields["disruption_duration_min"]) if fields["disruption_duration_min"] is not None else "",
        str(fields["downtime_duration_min"]) if fields["downtime_duration_min"] is not None else "",
        str(fields["lost_production_units"]) if fields["lost_production_units"] is not None else "",
        str(fields["backup_energy_kwh"]) if fields["backup_energy_kwh"] is not None else "",
        str(fields["backup_energy_cost"]) if fields["backup_energy_cost"] is not None else "",
        fields["production_order_code"] or "",
        fields["production_deadline"].isoformat() if fields["production_deadline"] is not None else "",
        fields["equipment_label"] or "",
        fields["shift_label"] or "",
        fields["operational_category"] or "",
        str(fields["tariff_rate"]) if fields["tariff_rate"] is not None else "",
        str(fields["energy_cost"]) if fields["energy_cost"] is not None else "",
    ]
    return hashlib.sha256("\x1f".join(parts).encode("utf-8")).hexdigest()


def iter_energy_records_from_csv(
    file_path: Path,
    *,
    category: str,
    column_mapping: dict[str, str | None],
    source_energy_unit: str,
) -> Iterator[tuple[int, dict[str, Any] | None, str | None]]:
    """Stream validated canonical EnergyRecord field dicts from a stored CSV file.

    Yields (csv_row_number_1based, record_fields_or_None, error_reason_or_None).
    Never fabricates missing energy values or converts invalid numbers to zeros.
    """
    required_spec = REQUIRED_COLUMNS_BY_CATEGORY.get(category, REQUIRED_COLUMNS_BY_CATEGORY["combined"])
    convert_mwh = source_energy_unit == "MWh"

    try:
        with file_path.open("r", encoding="utf-8-sig", newline="") as handle:
            reader = csv.reader(handle, strict=True)
            header_row: list[str] | None = None
            for candidate in reader:
                if any(cell.strip() for cell in candidate):
                    header_row = candidate
                    break
            if header_row is None:
                raise PowerWiseAPIError(
                    status_code=400,
                    code="EMPTY_CSV_CONTENT",
                    message="The stored CSV file contains no readable headers or records.",
                )

            headers = [cell.strip() or f"column_{idx + 1}" for idx, cell in enumerate(header_row)]
            validated_mapping = validate_mapping_against_headers(column_mapping, headers)
            header_index = {name: idx for idx, name in enumerate(headers)}
            idx_map = {
                role: header_index.get(col) if col is not None else None
                for role, col in validated_mapping.items()
            }

            csv_row_num = 0
            for raw_row in reader:
                if not any(cell.strip() for cell in raw_row):
                    continue
                csv_row_num += 1
                padded = [
                    raw_row[i].strip() if i < len(raw_row) else ""
                    for i in range(len(headers))
                ]
                raw_row_json = {headers[i]: padded[i] for i in range(len(headers))}

                # Timestamp is mandatory (energy_records.recorded_at is NOT NULL).
                raw_ts = _cell(padded, idx_map["timestamp"])
                recorded_at = _parse_timestamp(raw_ts) if idx_map["timestamp"] is not None else None
                if recorded_at is None:
                    yield csv_row_num, None, "Missing or invalid timestamp."
                    continue

                def _parse_field(
                    role: str,
                    quant: Decimal,
                    max_val: Decimal,
                    *,
                    strip_currency: bool = False,
                    multiplier: Decimal | None = None,
                    required: bool = False,
                ) -> tuple[Decimal | None, str | None]:
                    col_idx = idx_map[role]
                    if col_idx is None:
                        if required:
                            return None, f"Required column '{role}' is not mapped."
                        return None, None
                    raw = _cell(padded, col_idx)
                    if not raw:
                        if required:
                            return None, f"Missing required value for '{role}'."
                        return None, None
                    dec = _parse_decimal(raw, strip_currency=strip_currency)
                    if dec is None:
                        return None, f"Invalid numeric value for '{role}'."
                    if multiplier is not None:
                        dec = dec * multiplier
                    bounded = _quantize_non_negative(dec, quant, max_val)
                    if bounded is None:
                        return None, f"Value for '{role}' must be non-negative and within column limits."
                    return bounded, None

                errors: list[str] = []

                energy_kwh, err = _parse_field(
                    "energy",
                    _QUANT_4,
                    _MAX_14_4,
                    multiplier=Decimal("1000") if convert_mwh else None,
                    required=("energy" in required_spec),
                )
                if err:
                    errors.append(err)

                demand_kw, err = _parse_field("demand", _QUANT_4, _MAX_14_4)
                if err:
                    errors.append(err)

                production_output, err = _parse_field(
                    "production",
                    _QUANT_4,
                    _MAX_14_4,
                    required=("production" in required_spec),
                )
                if err:
                    errors.append(err)

                disruption_duration_min, err = _parse_field("disruptionDurationMin", _QUANT_2, _MAX_12_2)
                if err:
                    errors.append(err)

                downtime_duration_min, err = _parse_field("downtimeDurationMin", _QUANT_2, _MAX_12_2)
                if err:
                    errors.append(err)

                lost_production_units, err = _parse_field("lostProductionUnits", _QUANT_4, _MAX_14_4)
                if err:
                    errors.append(err)

                backup_energy_kwh, err = _parse_field("backupEnergyKwh", _QUANT_4, _MAX_14_4)
                if err:
                    errors.append(err)

                backup_energy_cost, err = _parse_field(
                    "backupEnergyCost", _QUANT_4, _MAX_14_4, strip_currency=True
                )
                if err:
                    errors.append(err)

                tariff_rate, err = _parse_field("tariff", _QUANT_6, _MAX_12_6, strip_currency=True)
                if err:
                    errors.append(err)

                energy_cost, err = _parse_field("cost", _QUANT_4, _MAX_14_4, strip_currency=True)
                if err:
                    errors.append(err)

                if errors:
                    yield csv_row_num, None, " ".join(errors)
                    continue

                # Determine honest cost provenance without fabricating zeros.
                if energy_cost is not None:
                    cost_origin = "observed_upload"
                elif energy_kwh is not None and tariff_rate is not None:
                    computed = _quantize_non_negative(energy_kwh * tariff_rate, _QUANT_4, _MAX_14_4)
                    if computed is not None:
                        energy_cost = computed
                        cost_origin = "computed_from_tariff"
                    else:
                        cost_origin = "missing"
                else:
                    cost_origin = "missing"

                raw_disruption = _cell(padded, idx_map["gridDisruptionStatus"]) if idx_map["gridDisruptionStatus"] is not None else None
                grid_status, is_disruption = normalize_disruption_status_and_flag(
                    raw_disruption,
                    disruption_duration_min,
                )

                raw_deadline = _cell(padded, idx_map["productionDeadline"]) if idx_map["productionDeadline"] is not None else ""
                production_deadline = _parse_timestamp(raw_deadline) if raw_deadline else None

                fields: dict[str, Any] = {
                    "recorded_at": recorded_at,
                    "energy_kwh": energy_kwh,
                    "demand_kw": demand_kw,
                    "production_output": production_output,
                    "energy_source_label": _cap_text(_cell(padded, idx_map["energySource"]), 120)
                    if idx_map["energySource"] is not None
                    else None,
                    "grid_disruption_status": grid_status,
                    "is_disruption_event": is_disruption,
                    "disruption_duration_min": disruption_duration_min,
                    "downtime_duration_min": downtime_duration_min,
                    "lost_production_units": lost_production_units,
                    "backup_energy_kwh": backup_energy_kwh,
                    "backup_energy_cost": backup_energy_cost,
                    "production_order_code": _cap_text(_cell(padded, idx_map["productionOrderId"]), 120)
                    if idx_map["productionOrderId"] is not None
                    else None,
                    "production_deadline": production_deadline,
                    "equipment_label": _cap_text(_cell(padded, idx_map["equipment"]), 160)
                    if idx_map["equipment"] is not None
                    else None,
                    "shift_label": _cap_text(_cell(padded, idx_map["shift"]), 80)
                    if idx_map["shift"] is not None
                    else None,
                    "operational_category": _cap_text(_cell(padded, idx_map["category"]), 120)
                    if idx_map["category"] is not None
                    else None,
                    "tariff_rate": tariff_rate,
                    "energy_cost": energy_cost,
                    "data_origin": "observed_upload",
                    "energy_cost_origin": cost_origin,
                    "is_interpolated": False,
                    "raw_row_json": raw_row_json,
                }
                fields["record_hash"] = compute_energy_record_hash(fields)
                yield csv_row_num, fields, None
    except csv.Error as exc:
        raise PowerWiseAPIError(
            status_code=400,
            code="MALFORMED_CSV",
            message=f"The stored CSV file is malformed: {exc}",
        ) from exc
    except UnicodeDecodeError as exc:
        raise PowerWiseAPIError(
            status_code=400,
            code="INVALID_CSV_ENCODING",
            message="The stored CSV file must use valid UTF-8 or UTF-8 BOM encoding.",
        ) from exc
