"""Validation helpers and invariants for Module J."""

from __future__ import annotations

import json
from typing import Any

from ferx.modules.departments.types import (
    C_NATIVE_TASK_STATES,
    ErrorCode,
    GetAgentProfileRequest,
    GetDepartmentProgressRequest,
    GetDepartmentStructureRequest,
    GetPipelineMonitorRequest,
    ListDepartmentMembersRequest,
    ResolveRoleRequest,
    ServiceError,
    SnapshotDepartmentMembersRequest,
    TrustedContext,
)

MAX_REQUEST_PAYLOAD_BYTES = 1024 * 1024  # 1 MiB
ALLOWED_TIME_RANGES = {"1D", "7D", "30D"}


def validate_payload_size(raw_payload: bytes | str | None) -> None:
    """Ensure payload size does not exceed 1 MiB."""
    if raw_payload is None:
        return
    size = len(
        raw_payload.encode("utf-8") if isinstance(raw_payload, str) else raw_payload
    )
    if size > MAX_REQUEST_PAYLOAD_BYTES:
        raise ServiceError(
            code=ErrorCode.RESOURCE_LIMIT_EXCEEDED,
            reason="REQUEST_SIZE_LIMIT_EXCEEDED",
            field="payload",
        )


def validate_trusted_context(context: TrustedContext | None) -> TrustedContext:
    """Verify that trusted context is present and authenticated."""
    if context is None or not context.is_authenticated or not context.tenant_id:
        raise ServiceError(
            code=ErrorCode.UNAUTHENTICATED,
            reason="UNAUTHENTICATED_OR_MISSING_CONTEXT",
        )
    return context


def validate_tenant_match(enterprise_id: str, context: TrustedContext) -> None:
    """Enforce strict tenant match between declared enterprise_id and trusted context."""
    if not enterprise_id or enterprise_id != context.tenant_id:
        raise ServiceError(
            code=ErrorCode.PERMISSION_DENIED,
            reason="TENANT_MISMATCH",
            field="enterprise_id",
        )


def validate_resolve_role_request(
    request: ResolveRoleRequest,
    context: TrustedContext,
) -> None:
    """Validate input parameters for resolve_role_department."""
    validate_tenant_match(request.enterprise_id, context)
    if not request.role_id or not (1 <= len(request.role_id) <= 64):
        raise ServiceError(
            code=ErrorCode.VALIDATION_FAILED,
            reason="INVALID_ROLE_ID",
            field="role_id",
        )
    if request.department_id is not None and not (
        1 <= len(request.department_id) <= 64
    ):
        raise ServiceError(
            code=ErrorCode.VALIDATION_FAILED,
            reason="INVALID_DEPARTMENT_ID",
            field="department_id",
        )


def validate_department_structure_request(
    request: GetDepartmentStructureRequest,
    context: TrustedContext,
) -> None:
    """Validate input parameters for get_department_structure."""
    validate_tenant_match(request.enterprise_id, context)
    if request.parent_department_id is not None and not (
        1 <= len(request.parent_department_id) <= 64
    ):
        raise ServiceError(
            code=ErrorCode.VALIDATION_FAILED,
            reason="INVALID_PARENT_DEPARTMENT_ID",
            field="parent_department_id",
        )


def validate_department_progress_request(
    request: GetDepartmentProgressRequest,
    context: TrustedContext,
) -> None:
    """Validate input parameters for get_department_progress."""
    validate_tenant_match(request.enterprise_id, context)
    if not request.department_id or not (1 <= len(request.department_id) <= 64):
        raise ServiceError(
            code=ErrorCode.VALIDATION_FAILED,
            reason="INVALID_DEPARTMENT_ID",
            field="department_id",
        )
    if request.time_range not in ALLOWED_TIME_RANGES:
        raise ServiceError(
            code=ErrorCode.VALIDATION_FAILED,
            reason="INVALID_TIME_RANGE",
            field="time_range",
        )
    _validate_progress_filters(request)


def _filter_values(value: object) -> list[object] | None:
    if type(value) not in (tuple, list):
        return None
    items = list(value)  # type: ignore[call-overload]
    return items if items else None


def _validate_progress_filters(request: GetDepartmentProgressRequest) -> None:
    """RPT-03: filter parameters are typed/enumerated or VALIDATION_FAILED.

    An invalid filter is never turned into an empty collection.
    """
    states = getattr(request, "task_state_filter", None)
    if states is not None:
        items = _filter_values(states)
        if (
            items is None
            or len(items) > len(C_NATIVE_TASK_STATES)
            or any(type(v) is not str or v not in C_NATIVE_TASK_STATES for v in items)
            or len({repr(v) for v in items}) != len(items)
        ):
            raise ServiceError(
                code=ErrorCode.VALIDATION_FAILED,
                reason="INVALID_TASK_STATE_FILTER",
                field="task_state_filter",
            )
    done = getattr(request, "authoritative_completion_filter", None)
    if done is not None:
        items = _filter_values(done)
        if (
            items is None
            or len(items) > 3
            or any(v is not None and type(v) is not bool for v in items)
            or len({repr(v) for v in items}) != len(items)
        ):
            raise ServiceError(
                code=ErrorCode.VALIDATION_FAILED,
                reason="INVALID_COMPLETION_FILTER",
                field="authoritative_completion_filter",
            )


def validate_agent_profile_request(
    request: GetAgentProfileRequest,
    context: TrustedContext,
) -> None:
    """Validate input parameters for get_agent_profile."""
    validate_tenant_match(request.enterprise_id, context)
    if not request.role_id or not (1 <= len(request.role_id) <= 64):
        raise ServiceError(
            code=ErrorCode.VALIDATION_FAILED,
            reason="INVALID_ROLE_ID",
            field="role_id",
        )


def validate_pipeline_monitor_request(
    request: GetPipelineMonitorRequest,
    context: TrustedContext,
) -> None:
    """Validate input parameters for get_pipeline_monitor_snapshot."""
    validate_tenant_match(request.enterprise_id, context)
    if not request.department_id or not (1 <= len(request.department_id) <= 64):
        raise ServiceError(
            code=ErrorCode.VALIDATION_FAILED,
            reason="INVALID_DEPARTMENT_ID",
            field="department_id",
        )
    if request.pipeline_id is not None and not (1 <= len(request.pipeline_id) <= 64):
        raise ServiceError(
            code=ErrorCode.VALIDATION_FAILED,
            reason="INVALID_PIPELINE_ID",
            field="pipeline_id",
        )


def validate_list_department_members_request(
    request: ListDepartmentMembersRequest,
    context: TrustedContext,
) -> None:
    """Validate input parameters for list_department_members."""
    validate_tenant_match(request.enterprise_id, context)
    if not request.department_id or not (1 <= len(request.department_id) <= 64):
        raise ServiceError(
            code=ErrorCode.VALIDATION_FAILED,
            reason="INVALID_DEPARTMENT_ID",
            field="department_id",
        )
    if request.limit < 1 or request.limit > 100:
        raise ServiceError(
            code=ErrorCode.VALIDATION_FAILED,
            reason="LIMIT_OUT_OF_BOUNDS",
            field="limit",
        )
    if request.offset < 0:
        raise ServiceError(
            code=ErrorCode.VALIDATION_FAILED,
            reason="OFFSET_INVALID",
            field="offset",
        )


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


def validate_snapshot_department_members_request(
    request: object,
    context: TrustedContext,
) -> SnapshotDepartmentMembersRequest:
    """Strict shape for snapshot_department_members (R-H-01).

    Only the exact request dataclass with exact ``str`` identifiers; no
    subclass/dict/bool/int coercion. ``enterprise_id`` must equal the trusted
    tenant (a mismatch is TENANT-forbidden by the shared rule, never an
    existence probe).
    """
    if type(request) is not SnapshotDepartmentMembersRequest:
        raise ServiceError(
            code=ErrorCode.VALIDATION_FAILED,
            reason="INVALID_REQUEST",
            field="request",
        )
    if type(request.enterprise_id) is not str:
        raise ServiceError(
            code=ErrorCode.VALIDATION_FAILED,
            reason="INVALID_ENTERPRISE_ID",
            field="enterprise_id",
        )
    validate_tenant_match(request.enterprise_id, context)
    dept = request.department_id
    if (
        type(dept) is not str
        or not 1 <= len(dept) <= 64
        or dept.strip() != dept
    ):
        raise ServiceError(
            code=ErrorCode.VALIDATION_FAILED,
            reason="INVALID_DEPARTMENT_ID",
            field="department_id",
        )
    return request
