"""Module H (interaction) domain types, enums, and request/response models.

Phase P1 / Milestone M1: notification dispatch, workbench summary,
management dashboard, and channel readiness contracts.
"""

from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class ErrorCode(StrEnum):
    VALIDATION_FAILED = "VALIDATION_FAILED"
    RESOURCE_LIMIT_EXCEEDED = "RESOURCE_LIMIT_EXCEEDED"
    UNAUTHENTICATED = "UNAUTHENTICATED"
    PERMISSION_DENIED = "PERMISSION_DENIED"
    RESOURCE_NOT_VISIBLE = "RESOURCE_NOT_VISIBLE"
    MODULE_DISABLED = "MODULE_DISABLED"
    CONFIG_MISSING = "CONFIG_MISSING"
    DEPENDENCY_UNAVAILABLE = "DEPENDENCY_UNAVAILABLE"
    CAPABILITY_UNAVAILABLE = "CAPABILITY_UNAVAILABLE"
    IDEMPOTENCY_CONFLICT = "IDEMPOTENCY_CONFLICT"
    AUDIT_UNAVAILABLE = "AUDIT_UNAVAILABLE"
    RESULT_UNKNOWN = "RESULT_UNKNOWN"
    TIMEOUT = "TIMEOUT"


class ChannelType(StrEnum):
    INTERNAL = "INTERNAL"
    WECHAT_MINIPROGRAM = "WECHAT_MINIPROGRAM"
    WECHAT_OFFICIAL = "WECHAT_OFFICIAL"
    SMS = "SMS"
    EMAIL = "EMAIL"


class NotificationType(StrEnum):
    TASK_ASSIGNED = "TASK_ASSIGNED"
    APPROVAL_REQUEST = "APPROVAL_REQUEST"
    SYSTEM_ALERT = "SYSTEM_ALERT"
    PROGRESS_UPDATE = "PROGRESS_UPDATE"


class DeliveryStatus(StrEnum):
    PENDING = "PENDING"
    DELIVERED = "DELIVERED"
    CHANNEL_NOT_CONNECTED = "CHANNEL_NOT_CONNECTED"


class QueryStatus(StrEnum):
    FOUND = "FOUND"
    NO_RECORD = "NO_RECORD"


class ChannelAvailability(StrEnum):
    CONFIGURED = "CONFIGURED"
    NOT_CONNECTED = "NOT_CONNECTED"
    UNAVAILABLE = "UNAVAILABLE"


class FieldStatus(StrEnum):
    MEASURED = "MEASURED"
    UNAVAILABLE = "UNAVAILABLE"
    NOT_CONNECTED = "NOT_CONNECTED"
    TIMEOUT = "TIMEOUT"


class ResultKind(StrEnum):
    CREATED = "CREATED"
    REPLAYED = "REPLAYED"


class ViewScope(StrEnum):
    OVERVIEW = "OVERVIEW"
    DEPARTMENTS = "DEPARTMENTS"
    HEALTH_STATUS = "HEALTH_STATUS"


class TimeRange(StrEnum):
    ONE_DAY = "1D"
    SEVEN_DAYS = "7D"
    THIRTY_DAYS = "30D"


class TrustedContext(BaseModel):
    """Server-side verified security context provided by Module D."""

    model_config = ConfigDict(extra="forbid")

    tenant_id: str
    principal_id: str
    roles: list[str] = Field(default_factory=list)
    is_platform_admin: bool = False
    platform_scope_ref: str | None = None


class ErrorEnvelope(BaseModel):
    """Standardized error envelope across FERX modules."""

    model_config = ConfigDict(extra="forbid")

    code: ErrorCode
    reason: str | None = None
    dependency: str | None = None
    field: str | None = None
    trace_id: str
    retryable: bool = False


def make_error_envelope(
    code: ErrorCode,
    trace_id: str,
    reason: str | None = None,
    dependency: str | None = None,
    field: str | None = None,
    retryable: bool = False,
) -> ErrorEnvelope:
    return ErrorEnvelope(
        code=code,
        reason=reason,
        dependency=dependency,
        field=field,
        trace_id=trace_id,
        retryable=retryable,
    )


# --- send_notification models ---


class SendNotificationInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    request_id: str
    enterprise_id: str
    recipient_id: str
    channel_type: ChannelType
    notification_type: NotificationType
    title: str
    content: str
    related_task_id: str | None = None
    metadata: dict[str, Any] | None = None


class SendNotificationOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    result_kind: ResultKind
    notification_id: str
    delivery_status: DeliveryStatus
    created_at: str


# --- query_notifications models ---


class NotificationItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    notification_id: str
    recipient_id: str
    channel_type: str
    notification_type: str
    title: str
    delivery_status: str
    created_at: str
    related_task_id: str | None = None


class QueryNotificationsInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enterprise_id: str
    recipient_id: str | None = None
    channel_type: ChannelType | None = None
    notification_type: NotificationType | None = None
    status: DeliveryStatus | None = None
    limit: int = 20
    offset: int = 0


class QueryNotificationsOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: QueryStatus
    items: list[NotificationItem] = Field(default_factory=list)
    total_count: int = 0


# --- get_workbench_summary models ---


class FieldCount(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: FieldStatus
    count: int | None = None


class FieldSnapshot(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: FieldStatus
    snapshot: str | None = None


class WorkbenchSummary(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role_id: str
    pending_tasks: FieldCount
    pending_approvals: FieldCount
    unread_notifications: FieldCount
    system_status_snapshot: FieldSnapshot


class GetWorkbenchSummaryInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enterprise_id: str
    role_id: str
    department_id: str


class GetWorkbenchSummaryOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: QueryStatus
    summary: WorkbenchSummary | None = None


# --- get_management_dashboard models ---


class FieldItems(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: FieldStatus
    items: list[dict[str, Any]] | None = None


class FieldData(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: FieldStatus
    data: dict[str, Any] | None = None


class ManagementDashboard(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tenant_id: str
    view_scope: str
    department_progress: FieldItems
    incident_summary: FieldData
    system_health: FieldData


class GetManagementDashboardInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enterprise_id: str
    view_scope: ViewScope
    time_range: TimeRange = TimeRange.SEVEN_DAYS


class GetManagementDashboardOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: QueryStatus
    dashboard: ManagementDashboard | None = None


# --- get_channel_status models ---


class ChannelStatusItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    channel_type: str
    availability: ChannelAvailability
    readiness_note: str


class GetChannelStatusInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enterprise_id: str
    channel_type: ChannelType | None = None


class GetChannelStatusOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    channels: list[ChannelStatusItem] = Field(default_factory=list)
