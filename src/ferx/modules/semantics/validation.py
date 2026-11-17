"""Module I (semantics) validation utilities.

Phase P1 / Milestone M1: input size, string length, control character screening,
and fields payload structure verification.
"""

import json
from typing import Any

from ferx.modules.semantics.types import ErrorCode, ErrorEnvelope, make_error_envelope

MAX_PAYLOAD_BYTES = 1024 * 1024  # 1 MiB limit


def validate_payload_size(raw_data: Any, trace_id: str) -> tuple[bool, ErrorEnvelope | None]:
    """Validate JSON payload size does not exceed 1 MiB."""
    try:
        serialized = json.dumps(raw_data, ensure_ascii=False)
        byte_len = len(serialized.encode("utf-8"))
    except (TypeError, ValueError):
        byte_len = 0

    if byte_len > MAX_PAYLOAD_BYTES:
        return False, make_error_envelope(
            code=ErrorCode.RESOURCE_LIMIT_EXCEEDED,
            reason="PAYLOAD_EXCEEDS_1MIB",
            trace_id=trace_id,
        )
    return True, None


def validate_source_term(term: Any, trace_id: str) -> tuple[bool, str, ErrorEnvelope | None]:
    """Validate source term: 1-256 characters, no control characters."""
    if not isinstance(term, str):
        return False, "", make_error_envelope(
            code=ErrorCode.VALIDATION_FAILED,
            reason="SOURCE_TERM_INVALID",
            field="source_term",
            trace_id=trace_id,
        )

    stripped = term.strip()
    if not (1 <= len(stripped) <= 256):
        return False, "", make_error_envelope(
            code=ErrorCode.VALIDATION_FAILED,
            reason="SOURCE_TERM_LENGTH_INVALID",
            field="source_term",
            trace_id=trace_id,
        )

    # Check for forbidden control characters
    if any(ord(c) < 32 and c not in ("\t", "\n", "\r") for c in stripped) or any(127 <= ord(c) <= 159 for c in stripped):
        return False, "", make_error_envelope(
            code=ErrorCode.VALIDATION_FAILED,
            reason="SOURCE_TERM_CONTAINS_CONTROL_CHARS",
            field="source_term",
            trace_id=trace_id,
        )

    return True, stripped, None


def validate_fields_payload(
    fields: Any, trace_id: str
) -> tuple[bool, list[dict[str, Any]], ErrorEnvelope | None]:
    """Validate fields_payload: non-empty list of 1-100 field definitions."""
    if fields is None or not isinstance(fields, list) or len(fields) == 0:
        return False, [], make_error_envelope(
            code=ErrorCode.VALIDATION_FAILED,
            reason="EMPTY_NOT_ALLOWED",
            field="fields_payload",
            trace_id=trace_id,
        )

    if len(fields) > 100:
        return False, [], make_error_envelope(
            code=ErrorCode.VALIDATION_FAILED,
            reason="FIELDS_EXCEED_MAX_LIMIT_100",
            field="fields_payload",
            trace_id=trace_id,
        )

    clean_fields: list[dict[str, Any]] = []
    for idx, item in enumerate(fields):
        if not isinstance(item, dict):
            return False, [], make_error_envelope(
                code=ErrorCode.VALIDATION_FAILED,
                reason="FIELD_ITEM_MUST_BE_OBJECT",
                field=f"fields_payload[{idx}]",
                trace_id=trace_id,
            )

        f_name = item.get("field_name")
        if not isinstance(f_name, str) or not f_name.strip():
            return False, [], make_error_envelope(
                code=ErrorCode.VALIDATION_FAILED,
                reason="FIELD_NAME_REQUIRED",
                field=f"fields_payload[{idx}].field_name",
                trace_id=trace_id,
            )

        d_type = item.get("data_type")
        if not isinstance(d_type, str) or not d_type.strip():
            return False, [], make_error_envelope(
                code=ErrorCode.VALIDATION_FAILED,
                reason="DATA_TYPE_REQUIRED",
                field=f"fields_payload[{idx}].data_type",
                trace_id=trace_id,
            )

        clean_fields.append({
            "field_name": f_name.strip(),
            "data_type": d_type.strip(),
            "description": item.get("description"),
        })

    return True, clean_fields, None
