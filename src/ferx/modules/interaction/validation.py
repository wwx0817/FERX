"""Module H (interaction) validation utilities.

Phase P1 / Milestone M1: input size, string length, pagination,
control character screening, and sensitive field filtering.
"""

import json
import re
from typing import Any

from ferx.modules.interaction.types import ErrorCode, ErrorEnvelope, make_error_envelope

UUIDV4_PATTERN = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$",
    re.IGNORECASE,
)
MAX_PAYLOAD_BYTES = 1024 * 1024  # 1 MiB limit


def is_valid_uuidv4(val: Any) -> bool:
    if not isinstance(val, str):
        return False
    return bool(UUIDV4_PATTERN.match(val))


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


def validate_title(title: Any, trace_id: str) -> tuple[bool, str, ErrorEnvelope | None]:
    """Validate title: 1-256 characters, non-empty, and free of control characters."""
    if not isinstance(title, str):
        return False, "", make_error_envelope(
            code=ErrorCode.VALIDATION_FAILED,
            reason="TITLE_INVALID",
            field="title",
            trace_id=trace_id,
        )

    stripped = title.strip()
    if not (1 <= len(stripped) <= 256):
        return False, "", make_error_envelope(
            code=ErrorCode.VALIDATION_FAILED,
            reason="TITLE_LENGTH_INVALID",
            field="title",
            trace_id=trace_id,
        )

    # Check for forbidden control characters (excluding standard whitespace)
    if any(ord(c) < 32 and c not in ("\t", "\n", "\r") for c in stripped) or any(127 <= ord(c) <= 159 for c in stripped):
        return False, "", make_error_envelope(
            code=ErrorCode.VALIDATION_FAILED,
            reason="TITLE_CONTAINS_CONTROL_CHARS",
            field="title",
            trace_id=trace_id,
        )

    return True, stripped, None


def validate_content(content: Any, trace_id: str) -> tuple[bool, str, ErrorEnvelope | None]:
    """Validate content: 1-65536 characters."""
    if not isinstance(content, str) or not (1 <= len(content) <= 65536):
        return False, "", make_error_envelope(
            code=ErrorCode.VALIDATION_FAILED,
            reason="CONTENT_LENGTH_INVALID",
            field="content",
            trace_id=trace_id,
        )
    return True, content, None


def validate_pagination(
    limit: Any, offset: Any, trace_id: str
) -> tuple[int, int, ErrorEnvelope | None]:
    """Validate pagination limit and offset strictly without silent truncation."""
    parsed_limit = 20
    if limit is not None:
        if not isinstance(limit, int) or isinstance(limit, bool) or limit < 1 or limit > 100:
            return 0, 0, make_error_envelope(
                code=ErrorCode.VALIDATION_FAILED,
                reason="LIMIT_OUT_OF_BOUNDS",
                field="limit",
                trace_id=trace_id,
            )
        parsed_limit = limit

    parsed_offset = 0
    if offset is not None:
        if not isinstance(offset, int) or isinstance(offset, bool) or offset < 0:
            return 0, 0, make_error_envelope(
                code=ErrorCode.VALIDATION_FAILED,
                reason="OFFSET_INVALID",
                field="offset",
                trace_id=trace_id,
            )
        parsed_offset = offset

    return parsed_limit, parsed_offset, None


def is_secret_field(key: str) -> bool:
    """Screen out credential/secret aliases."""
    k_lower = key.lower()
    norm = re.sub(r"[_\-\s\.]+", "", k_lower)
    secret_terms = {
        "pwd",
        "passwd",
        "password",
        "apikey",
        "secretkey",
        "privatekey",
        "accesskey",
        "authkey",
        "masterkey",
        "token",
        "authtoken",
        "accesstoken",
        "bearer",
        "secret",
        "clientsecret",
        "credential",
        "credentials",
        "connectionstring",
        "connstr",
        "dsn",
    }
    return any(term in norm for term in secret_terms)


def filter_sensitive_metadata(meta: dict[str, Any] | None) -> dict[str, Any] | None:
    """Filter out any sensitive keys from metadata."""
    if meta is None:
        return None
    return {k: v for k, v in meta.items() if not is_secret_field(k)}
