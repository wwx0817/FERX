"""Pure metadata validation rules for Module A (data)."""

import json
import re
import uuid
from datetime import UTC, datetime
from typing import Any

from ferx.modules.data.types import (
    ChecksumAlgorithm,
    ClassificationType,
    ErrorCode,
    ErrorEnvelope,
    make_error_envelope,
)

UUIDV4_PATTERN = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$",
    re.IGNORECASE,
)
SHA256_PATTERN = re.compile(r"^[0-9a-f]{64}$")
RFC3339_UTC_PATTERN = re.compile(
    r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|\+00:00|-00:00)$"
)

MAX_BODY_BYTES = 1048576  # 1 MiB


def validate_payload_size(
    data: Any, trace_id: str
) -> tuple[bool, ErrorEnvelope | None]:
    """Check that JSON payload does not exceed the 1MiB bound."""
    try:
        if isinstance(data, (bytes, bytearray)):
            size = len(data)
        elif isinstance(data, str):
            size = len(data.encode("utf-8"))
        else:
            size = len(json.dumps(data).encode("utf-8"))
    except (TypeError, ValueError):
        return False, make_error_envelope(
            code=ErrorCode.VALIDATION_FAILED,
            reason="SERIALIZATION_FAILED",
            trace_id=trace_id,
        )

    if size > MAX_BODY_BYTES:
        return False, make_error_envelope(
            code=ErrorCode.RESOURCE_LIMIT_EXCEEDED,
            trace_id=trace_id,
        )
    return True, None


def is_valid_uuidv4(value: Any) -> bool:
    """Check if string is a valid UUIDv4."""
    if not isinstance(value, str):
        return False
    if not UUIDV4_PATTERN.match(value):
        return False
    try:
        parsed = uuid.UUID(value, version=4)
        return parsed.version == 4
    except (ValueError, AttributeError):
        return False


def validate_source_name(source_name: Any) -> tuple[bool, str | None]:
    """Validate source_name per A-M0/M1 rules.

    Must be string, non-empty after stripping leading/trailing whitespace.
    Must not contain control characters, '/', '\\', or '..'.
    """
    if not isinstance(source_name, str):
        return False, None
    stripped = source_name.strip()
    if not stripped:
        return False, None
    for char in stripped:
        code = ord(char)
        if code < 32 or code == 127:
            return False, None
    if "/" in stripped or "\\" in stripped or ".." in stripped:
        return False, None
    return True, stripped


def parse_rfc3339_utc(
    time_str: Any, clock_now: datetime | None = None
) -> tuple[bool, datetime | None]:
    """Strictly parse RFC 3339 UTC timestamp and ensure it does not exceed trusted clock.

    Disallows non-UTC offsets, space separators, and compact ISO representations.
    """
    if not isinstance(time_str, str) or not time_str.strip():
        return False, None

    if not RFC3339_UTC_PATTERN.match(time_str):
        return False, None

    try:
        normalized = time_str.replace("Z", "+00:00").replace("-00:00", "+00:00")
        dt = datetime.fromisoformat(normalized)
    except ValueError:
        return False, None

    if dt.tzinfo is None:
        return False, None

    utc_dt = dt.astimezone(UTC)
    now = clock_now or datetime.now(UTC)
    if utc_dt > now:
        return False, None
    return True, utc_dt


def validate_checksum(
    checksum: Any, algorithm: Any
) -> tuple[bool, ErrorCode | None, str | None]:
    """Validate checksum and algorithm.

    Returns (is_valid, error_code, reason).
    """
    if algorithm != ChecksumAlgorithm.SHA256:
        return (
            False,
            ErrorCode.VALIDATION_FAILED,
            "CHECKSUM_ALGORITHM_UNSUPPORTED",
        )
    if not isinstance(checksum, str) or not SHA256_PATTERN.match(checksum):
        return False, ErrorCode.VALIDATION_FAILED, "METADATA_INVALID"
    return True, None, None


def validate_raw_asset_metadata(
    metadata: dict[str, Any],
    clock_now: datetime | None = None,
    trace_id: str = "validation-trace",
) -> tuple[bool, ErrorEnvelope | None]:
    """Validate raw asset metadata dict, distinguishing missing keys from explicit nulls and rejecting extra keys."""
    if not isinstance(metadata, dict):
        return False, make_error_envelope(
            code=ErrorCode.VALIDATION_FAILED,
            reason="METADATA_MISSING",
            field="asset_metadata",
            trace_id=trace_id,
        )

    allowed_keys = {
        "origin_reference",
        "origin_time",
        "original_version",
        "processed_version",
        "checksum",
        "checksum_algorithm",
        "parent_asset_id",
    }
    extra_keys = metadata.keys() - allowed_keys
    if extra_keys:
        first_extra = min(extra_keys)
        return False, make_error_envelope(
            code=ErrorCode.VALIDATION_FAILED,
            reason="EXTRA_FIELD_UNSUPPORTED",
            field=first_extra,
            trace_id=trace_id,
        )

    required_keys = allowed_keys
    missing_keys = required_keys - metadata.keys()
    if missing_keys:
        first_missing = min(missing_keys)
        return False, make_error_envelope(
            code=ErrorCode.VALIDATION_FAILED,
            reason="METADATA_MISSING",
            field=first_missing,
            trace_id=trace_id,
        )

    # origin_reference
    origin_ref = metadata["origin_reference"]
    if not isinstance(origin_ref, str) or not origin_ref.strip():
        return False, make_error_envelope(
            code=ErrorCode.VALIDATION_FAILED,
            reason="METADATA_MISSING",
            field="origin_reference",
            trace_id=trace_id,
        )

    # origin_time
    origin_time = metadata["origin_time"]
    valid_time, _ = parse_rfc3339_utc(origin_time, clock_now=clock_now)
    if not valid_time:
        return False, make_error_envelope(
            code=ErrorCode.VALIDATION_FAILED,
            reason="METADATA_INVALID",
            field="origin_time",
            trace_id=trace_id,
        )

    # original_version
    orig_ver = metadata["original_version"]
    if not isinstance(orig_ver, str) or not orig_ver.strip():
        return False, make_error_envelope(
            code=ErrorCode.VALIDATION_FAILED,
            reason="METADATA_MISSING",
            field="original_version",
            trace_id=trace_id,
        )

    # processed_version: must be None or string
    proc_ver = metadata["processed_version"]
    if proc_ver is not None and not isinstance(proc_ver, str):
        return False, make_error_envelope(
            code=ErrorCode.VALIDATION_FAILED,
            reason="METADATA_INVALID",
            field="processed_version",
            trace_id=trace_id,
        )

    # checksum & checksum_algorithm
    algo = metadata["checksum_algorithm"]
    csum = metadata["checksum"]
    valid_csum, err_code, reason = validate_checksum(csum, algo)
    if not valid_csum:
        return False, make_error_envelope(
            code=err_code or ErrorCode.VALIDATION_FAILED,
            reason=reason or "METADATA_INVALID",
            field="checksum"
            if reason != "CHECKSUM_ALGORITHM_UNSUPPORTED"
            else "checksum_algorithm",
            trace_id=trace_id,
        )

    # parent_asset_id: must be None or valid UUIDv4
    parent_id = metadata["parent_asset_id"]
    if parent_id is not None and (
        not isinstance(parent_id, str) or not is_valid_uuidv4(parent_id)
    ):
        return False, make_error_envelope(
            code=ErrorCode.VALIDATION_FAILED,
            reason="METADATA_INVALID",
            field="parent_asset_id",
            trace_id=trace_id,
        )

    return True, None


def validate_classification(
    classification: Any, trace_id: str = "validation-trace"
) -> tuple[bool, ErrorEnvelope | None]:
    """Validate classification type according to P1 enablement."""
    if not isinstance(classification, str):
        return False, make_error_envelope(
            code=ErrorCode.VALIDATION_FAILED,
            reason="CLASSIFICATION_INVALID",
            field="classification_type",
            trace_id=trace_id,
        )
    try:
        ctype = ClassificationType(classification)
    except ValueError:
        return False, make_error_envelope(
            code=ErrorCode.VALIDATION_FAILED,
            reason="CLASSIFICATION_INVALID",
            field="classification_type",
            trace_id=trace_id,
        )
    if ctype == ClassificationType.ENTERPRISE_PRIVATE:
        return False, make_error_envelope(
            code=ErrorCode.CAPABILITY_UNAVAILABLE,
            reason="CLASSIFICATION_NOT_ENABLED",
            field="classification_type",
            trace_id=trace_id,
        )
    return True, None
