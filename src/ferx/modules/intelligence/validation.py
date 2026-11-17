"""Validation helpers and invariants for Module K."""

from __future__ import annotations

import json
from typing import Any

from ferx.modules.intelligence.types import (
    AnalyzeIncidentRequest,
    DetectIncidentsRequest,
    DispatchIncidentRequest,
    ErrorCode,
    GetIncidentOwnerRequest,
    GetIncidentSummaryRequest,
    IncidentSourceScope,
    ServiceError,
    TrustedContext,
)

MAX_REQUEST_PAYLOAD_BYTES = 1024 * 1024  # 1 MiB
ALLOWED_TIME_RANGES = {"1D", "7D", "30D"}


def validate_payload_size(raw_payload: bytes | str | None) -> None:
    """Ensure payload size does not exceed 1 MiB."""
    if raw_payload is None:
        return
    size = len(raw_payload.encode("utf-8") if isinstance(raw_payload, str) else raw_payload)
    if size > MAX_REQUEST_PAYLOAD_BYTES:
        raise ServiceError(
            code=ErrorCode.RESOURCE_LIMIT_EXCEEDED,
            reason="REQUEST_SIZE_LIMIT_EXCEEDED",
            field="payload",
        )


def _is_valid_id_string(val: object) -> bool:
    """Return True if val is a non-empty string (1..64 chars) with no control characters."""
    return (
        isinstance(val, str)
        and bool(val.strip())
        and 1 <= len(val) <= 64
        and not any(ord(ch) < 32 or ord(ch) == 127 for ch in val)
    )


def validate_trusted_context(context: TrustedContext | None) -> TrustedContext:
    """Verify that trusted context is present and authenticated."""
    if (
        context is None
        or type(context.is_authenticated) is not bool
        or not context.is_authenticated
        or not isinstance(context.tenant_id, str)
        or not context.tenant_id.strip()
        or not isinstance(context.principal_id, str)
        or not context.principal_id.strip()
    ):
        raise ServiceError(
            code=ErrorCode.UNAUTHENTICATED,
            reason="UNAUTHENTICATED_OR_MISSING_CONTEXT",
        )
    return context


def validate_tenant_match(enterprise_id: str, context: TrustedContext) -> None:
    """Enforce strict tenant match between declared enterprise_id and trusted context."""
    if not isinstance(enterprise_id, str) or not enterprise_id.strip() or enterprise_id != context.tenant_id:
        raise ServiceError(
            code=ErrorCode.PERMISSION_DENIED,
            reason="TENANT_MISMATCH",
            field="enterprise_id",
        )


def validate_detect_incidents_request(
    request: DetectIncidentsRequest,
    context: TrustedContext | None,
    raw_payload: bytes | str | None = None,
) -> TrustedContext:
    """Validate input parameters for detect_incidents (Step 1 -> Step 2)."""
    validate_payload_size(raw_payload)
    if not isinstance(request.source_scope, IncidentSourceScope):
        raise ServiceError(
            code=ErrorCode.VALIDATION_FAILED,
            reason="INVALID_SOURCE_SCOPE",
            field="source_scope",
        )
    if not isinstance(request.time_range, str) or request.time_range not in ALLOWED_TIME_RANGES:
        raise ServiceError(
            code=ErrorCode.VALIDATION_FAILED,
            reason="INVALID_TIME_RANGE",
            field="time_range",
        )
    ctx = validate_trusted_context(context)
    validate_tenant_match(request.enterprise_id, ctx)
    return ctx


def validate_analyze_incident_request(
    request: AnalyzeIncidentRequest,
    context: TrustedContext | None,
    raw_payload: bytes | str | None = None,
) -> TrustedContext:
    """Validate input parameters for analyze_incident (Step 1 -> Step 2)."""
    validate_payload_size(raw_payload)
    if not _is_valid_id_string(request.incident_id):
        raise ServiceError(
            code=ErrorCode.VALIDATION_FAILED,
            reason="INVALID_INCIDENT_ID",
            field="incident_id",
        )
    ctx = validate_trusted_context(context)
    validate_tenant_match(request.enterprise_id, ctx)
    return ctx


def validate_dispatch_incident_request(
    request: DispatchIncidentRequest,
    context: TrustedContext | None,
    raw_payload: bytes | str | None = None,
) -> TrustedContext:
    """Validate input parameters for dispatch_incident (Step 1 -> Step 2)."""
    validate_payload_size(raw_payload)
    if not _is_valid_id_string(request.incident_id):
        raise ServiceError(
            code=ErrorCode.VALIDATION_FAILED,
            reason="INVALID_INCIDENT_ID",
            field="incident_id",
        )
    if request.target_department_id is not None and not _is_valid_id_string(
        request.target_department_id
    ):
        raise ServiceError(
            code=ErrorCode.VALIDATION_FAILED,
            reason="INVALID_TARGET_DEPARTMENT_ID",
            field="target_department_id",
        )
    ctx = validate_trusted_context(context)
    validate_tenant_match(request.enterprise_id, ctx)
    return ctx


def validate_get_incident_owner_request(
    request: GetIncidentOwnerRequest,
    context: TrustedContext | None,
    raw_payload: bytes | str | None = None,
) -> TrustedContext:
    """Validate input parameters for get_incident_owner (Step 1 -> Step 2)."""
    validate_payload_size(raw_payload)
    if not _is_valid_id_string(request.incident_id):
        raise ServiceError(
            code=ErrorCode.VALIDATION_FAILED,
            reason="INVALID_INCIDENT_ID",
            field="incident_id",
        )
    ctx = validate_trusted_context(context)
    validate_tenant_match(request.enterprise_id, ctx)
    return ctx


def validate_get_incident_summary_request(
    request: GetIncidentSummaryRequest,
    context: TrustedContext | None,
    raw_payload: bytes | str | None = None,
) -> TrustedContext:
    """Validate input parameters for get_incident_summary (Step 1 -> Step 2)."""
    validate_payload_size(raw_payload)
    if not isinstance(request.time_range, str) or request.time_range not in ALLOWED_TIME_RANGES:
        raise ServiceError(
            code=ErrorCode.VALIDATION_FAILED,
            reason="INVALID_TIME_RANGE",
            field="time_range",
        )
    ctx = validate_trusted_context(context)
    validate_tenant_match(request.enterprise_id, ctx)
    return ctx


def compute_canonical_digest(data: dict[str, Any]) -> str:
    """Compute canonical SHA-256 digest of dictionary payload."""
    import hashlib

    canonical_json = json.dumps(
        data,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return hashlib.sha256(canonical_json.encode("utf-8")).hexdigest()
