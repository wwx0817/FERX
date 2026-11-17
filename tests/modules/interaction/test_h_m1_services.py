"""Tests for Module H (interaction) complete M1 application services and acceptance cases.

Phase P1 / Milestone M1:
- H-M1-BOUNDARY: Tenant message query, channel degradation (CHANNEL_NOT_CONNECTED),
  FOUND vs NO_RECORD, soft dependency degradation (UNAVAILABLE returns None, never fakes 0)
- H-M1-DENIAL: Cross-enterprise rejection (RESOURCE_NOT_VISIBLE), enterprise tampering (PERMISSION_DENIED),
  D default-deny, role boundary on management dashboard, idempotency conflict & revocation
"""

import uuid
from datetime import UTC, datetime
from typing import Any

from ferx.modules.interaction.models import (
    IdempotencyRecord,
    NotificationRecord,
)
from ferx.modules.interaction.service import (
    InteractionModuleService,
    KnownRecipientRecord,
    KnownRoleRecord,
)
from ferx.modules.interaction.types import (
    ChannelAvailability,
    ChannelType,
    DeliveryStatus,
    ErrorCode,
    FieldStatus,
    NotificationType,
    QueryStatus,
    ResultKind,
    TimeRange,
    TrustedContext,
    ViewScope,
)

SYNTHETIC_TENANT = "tenant-synthetic-h"
FOREIGN_TENANT = "tenant-foreign-h"
TEST_CLOCK = datetime(2026, 10, 6, 12, 0, 0, tzinfo=UTC)


class InMemoryInteractionRepository:
    """In-memory test implementation of InteractionRepositoryPort."""

    def __init__(self) -> None:
        self.notifications: dict[tuple[str, str], NotificationRecord] = {}  # (tenant_id, id) -> record
        self.idempotency: dict[tuple[str, str, str], IdempotencyRecord] = {}  # (tenant_id, op, req_id) -> record

    def save_notification(self, record: NotificationRecord) -> None:
        self.notifications[(record.tenant_id, record.id)] = record

    def get_notification(self, tenant_id: str, notification_id: str) -> NotificationRecord | None:
        return self.notifications.get((tenant_id, notification_id))

    def query_notifications(
        self,
        tenant_id: str,
        recipient_id: str | None,
        channel_type: str | None,
        notification_type: str | None,
        status: str | None,
        limit: int,
        offset: int,
    ) -> tuple[list[NotificationRecord], int]:
        matches = [
            n for n in self.notifications.values()
            if n.tenant_id == tenant_id
            and (recipient_id is None or n.recipient_id == recipient_id)
            and (channel_type is None or n.channel_type == channel_type)
            and (notification_type is None or n.notification_type == notification_type)
            and (status is None or n.delivery_status == status)
        ]
        # Sort descending by created_at
        matches.sort(key=lambda n: n.created_at, reverse=True)
        total = len(matches)
        paged = matches[offset : offset + limit]
        return paged, total

    def count_unread_notifications(self, tenant_id: str, recipient_id: str) -> int:
        return sum(
            1 for n in self.notifications.values()
            if n.tenant_id == tenant_id
            and n.recipient_id == recipient_id
            and n.delivery_status == "DELIVERED"
        )

    def get_idempotency_record(
        self, tenant_id: str, operation: str, request_id: str
    ) -> IdempotencyRecord | None:
        return self.idempotency.get((tenant_id, operation, request_id))

    def save_idempotency_record(self, record: IdempotencyRecord) -> None:
        self.idempotency[(record.tenant_id, record.operation, record.request_id)] = record


class MockTransaction:
    """Mock transaction implementation."""

    def __init__(self) -> None:
        self.committed = False
        self.rolled_back = False

    def commit(self) -> None:
        self.committed = True

    def rollback(self) -> None:
        self.rolled_back = True


def make_context(
    tenant_id: str = SYNTHETIC_TENANT,
    principal_id: str = "user-h-001",
    roles: list[str] | None = None,
    is_platform_admin: bool = False,
    platform_scope_ref: str | None = None,
) -> TrustedContext:
    return TrustedContext(
        tenant_id=tenant_id,
        principal_id=principal_id,
        roles=roles or ["operator"],
        is_platform_admin=is_platform_admin,
        platform_scope_ref=platform_scope_ref,
    )


def make_service(**kwargs: Any) -> InteractionModuleService:
    defaults: dict[str, Any] = {
        "d_available": True,
        "g_available": True,
        "g_module_enabled": True,
        "l_available": True,
        "l_configured_tenants": {SYNTHETIC_TENANT, FOREIGN_TENANT},
        "d_auth_decision": "ALLOW",
        "clock_now": TEST_CLOCK,
    }
    defaults.update(kwargs)
    return InteractionModuleService(**defaults)


# ---------------------------------------------------------------------------
# H-M1-BOUNDARY: Boundary, Success & Degradation Cases
# ---------------------------------------------------------------------------


def test_h_m1_send_notification_internal_delivered() -> None:
    """H-M1-BOUNDARY: Internal notification is marked DELIVERED and persisted."""
    repo = InMemoryInteractionRepository()
    tx = MockTransaction()
    context = make_context()
    recipient_id = "user-h-002"

    service = make_service(
        repository=repo,
        transaction=tx,
        known_recipients={recipient_id: KnownRecipientRecord(recipient_id, SYNTHETIC_TENANT)},
    )

    req_id = str(uuid.uuid4())
    payload = {
        "request_id": req_id,
        "enterprise_id": SYNTHETIC_TENANT,
        "recipient_id": recipient_id,
        "channel_type": ChannelType.INTERNAL,
        "notification_type": NotificationType.TASK_ASSIGNED,
        "title": "Task Assigned Notification",
        "content": "You have been assigned to task T-101.",
    }

    res, err = service.send_notification(payload, context)
    assert err is None
    assert res is not None
    assert res.result_kind == ResultKind.CREATED
    assert res.delivery_status == DeliveryStatus.DELIVERED
    assert tx.committed is True

    # Check repository state
    notif = repo.get_notification(SYNTHETIC_TENANT, res.notification_id)
    assert notif is not None
    assert notif.title == "Task Assigned Notification"
    assert notif.delivery_status == "DELIVERED"


def test_h_m1_send_notification_external_channel_not_connected() -> None:
    """H-M1-BOUNDARY: External notification with unconnected channel is CHANNEL_NOT_CONNECTED."""
    repo = InMemoryInteractionRepository()
    context = make_context()
    recipient_id = "user-h-002"

    service = make_service(
        repository=repo,
        known_recipients={recipient_id: KnownRecipientRecord(recipient_id, SYNTHETIC_TENANT)},
        external_channels_connected={ChannelType.WECHAT_OFFICIAL: False},
    )

    req_id = str(uuid.uuid4())
    payload = {
        "request_id": req_id,
        "enterprise_id": SYNTHETIC_TENANT,
        "recipient_id": recipient_id,
        "channel_type": ChannelType.WECHAT_OFFICIAL,
        "notification_type": NotificationType.APPROVAL_REQUEST,
        "title": "WeChat Approval Notification",
        "content": "Approval required for invoice #992.",
    }

    res, err = service.send_notification(payload, context)
    assert err is None
    assert res is not None
    assert res.result_kind == ResultKind.CREATED
    assert res.delivery_status == DeliveryStatus.CHANNEL_NOT_CONNECTED


def test_h_m1_send_notification_idempotency_replay() -> None:
    """H-M1-BOUNDARY: Replay with same request_id returns REPLAYED and same notification_id."""
    repo = InMemoryInteractionRepository()
    context = make_context()
    recipient_id = "user-h-002"

    service = make_service(
        repository=repo,
        known_recipients={recipient_id: KnownRecipientRecord(recipient_id, SYNTHETIC_TENANT)},
    )

    req_id = str(uuid.uuid4())
    payload = {
        "request_id": req_id,
        "enterprise_id": SYNTHETIC_TENANT,
        "recipient_id": recipient_id,
        "channel_type": ChannelType.INTERNAL,
        "notification_type": NotificationType.SYSTEM_ALERT,
        "title": "System Alert",
        "content": "Disk space warning.",
    }

    # First call: CREATED
    res1, err1 = service.send_notification(payload, context)
    assert err1 is None
    assert res1 is not None
    assert res1.result_kind == ResultKind.CREATED
    orig_id = res1.notification_id

    # Second call (replay): REPLAYED
    res2, err2 = service.send_notification(payload, context)
    assert err2 is None
    assert res2 is not None
    assert res2.result_kind == ResultKind.REPLAYED
    assert res2.notification_id == orig_id
    assert res2.delivery_status == res1.delivery_status


def test_h_m1_send_notification_different_request_id_allowed() -> None:
    """H-M1-BOUNDARY: Different request_id with same content creates new notification."""
    repo = InMemoryInteractionRepository()
    context = make_context()
    recipient_id = "user-h-002"

    service = make_service(
        repository=repo,
        known_recipients={recipient_id: KnownRecipientRecord(recipient_id, SYNTHETIC_TENANT)},
    )

    payload1 = {
        "request_id": str(uuid.uuid4()),
        "enterprise_id": SYNTHETIC_TENANT,
        "recipient_id": recipient_id,
        "channel_type": ChannelType.INTERNAL,
        "notification_type": NotificationType.SYSTEM_ALERT,
        "title": "Disk Warning",
        "content": "Warning 90% full.",
    }
    res1, err1 = service.send_notification(payload1, context)
    assert err1 is None
    assert res1 is not None
    assert res1.result_kind == ResultKind.CREATED

    payload2 = dict(payload1)
    payload2["request_id"] = str(uuid.uuid4())
    res2, err2 = service.send_notification(payload2, context)
    assert err2 is None
    assert res2 is not None
    assert res2.result_kind == ResultKind.CREATED
    assert res2.notification_id != res1.notification_id


def test_h_m1_query_notifications_found_and_no_record() -> None:
    """H-M1-BOUNDARY: query_notifications returns FOUND when records exist, NO_RECORD when empty."""
    repo = InMemoryInteractionRepository()
    context = make_context()
    service = make_service(repository=repo)

    # 1. Empty query returns NO_RECORD
    res_empty, err_empty = service.query_notifications({
        "enterprise_id": SYNTHETIC_TENANT,
    }, context)
    assert err_empty is None
    assert res_empty is not None
    assert res_empty.status == QueryStatus.NO_RECORD
    assert res_empty.items == []
    assert res_empty.total_count == 0

    # 2. Add records to repository
    notif_id = str(uuid.uuid4())
    repo.save_notification(
        NotificationRecord(
            id=notif_id,
            tenant_id=SYNTHETIC_TENANT,
            recipient_id=context.principal_id,
            channel_type="INTERNAL",
            notification_type="TASK_ASSIGNED",
            title="Assigned Task #1",
            content="Content for task #1",
            delivery_status="DELIVERED",
            related_task_id=None,
            metadata_json=None,
            revision=1,
            created_at=TEST_CLOCK,
        )
    )

    # 3. Query returns FOUND with matching item
    res_found, err_found = service.query_notifications({
        "enterprise_id": SYNTHETIC_TENANT,
    }, context)
    assert err_found is None
    assert res_found is not None
    assert res_found.status == QueryStatus.FOUND
    assert res_found.total_count == 1
    assert len(res_found.items) == 1
    assert res_found.items[0].notification_id == notif_id
    assert res_found.items[0].title == "Assigned Task #1"


def test_h_m1_query_notifications_pagination_boundaries() -> None:
    """H-M1-BOUNDARY: Strict pagination validation (no silent truncation)."""
    context = make_context()
    service = make_service()

    # Limit > 100 -> LIMIT_OUT_OF_BOUNDS
    _, err_lim_high = service.query_notifications({
        "enterprise_id": SYNTHETIC_TENANT,
        "limit": 101,
    }, context)
    assert err_lim_high is not None
    assert err_lim_high.code == ErrorCode.VALIDATION_FAILED
    assert err_lim_high.reason == "LIMIT_OUT_OF_BOUNDS"
    assert err_lim_high.field == "limit"

    # Limit < 1 -> LIMIT_OUT_OF_BOUNDS
    _, err_lim_zero = service.query_notifications({
        "enterprise_id": SYNTHETIC_TENANT,
        "limit": 0,
    }, context)
    assert err_lim_zero is not None
    assert err_lim_zero.reason == "LIMIT_OUT_OF_BOUNDS"

    # Offset < 0 -> OFFSET_INVALID
    _, err_off_neg = service.query_notifications({
        "enterprise_id": SYNTHETIC_TENANT,
        "offset": -1,
    }, context)
    assert err_off_neg is not None
    assert err_off_neg.code == ErrorCode.VALIDATION_FAILED
    assert err_off_neg.reason == "OFFSET_INVALID"
    assert err_off_neg.field == "offset"


def test_h_m1_workbench_summary_soft_degradation() -> None:
    """H-M1-BOUNDARY: Workbench summary degrades soft dependencies to UNAVAILABLE (never fakes 0)."""
    context = make_context()
    role_id = "role-ops-01"
    dept_id = "dept-ops"

    # 1. J, C, F are unavailable -> status is UNAVAILABLE, count/snapshot is None (NOT 0)
    service_unavail = make_service(
        j_available=False,
        c_available=False,
        f_available=False,
        known_roles={role_id: KnownRoleRecord(role_id, dept_id, SYNTHETIC_TENANT)},
    )
    res_u, err_u = service_unavail.get_workbench_summary({
        "enterprise_id": SYNTHETIC_TENANT,
        "role_id": role_id,
        "department_id": dept_id,
    }, context)
    assert err_u is None
    assert res_u is not None
    assert res_u.status == QueryStatus.FOUND
    assert res_u.summary is not None
    assert res_u.summary.pending_tasks.status == FieldStatus.UNAVAILABLE
    assert res_u.summary.pending_tasks.count is None  # NEVER 0!
    assert res_u.summary.pending_approvals.status == FieldStatus.UNAVAILABLE
    assert res_u.summary.pending_approvals.count is None  # NEVER 0!
    assert res_u.summary.system_status_snapshot.status == FieldStatus.UNAVAILABLE
    assert res_u.summary.system_status_snapshot.snapshot is None

    # 2. J, C, F are available with explicit simulated providers -> status is MEASURED
    service_avail = make_service(
        j_available=True,
        c_available=True,
        f_available=True,
        known_roles={role_id: KnownRoleRecord(role_id, dept_id, SYNTHETIC_TENANT)},
        pending_tasks_provider=3,
        pending_approvals_provider=1,
        system_status_provider="HEALTHY",
    )
    res_a, err_a = service_avail.get_workbench_summary({
        "enterprise_id": SYNTHETIC_TENANT,
        "role_id": role_id,
        "department_id": dept_id,
    }, context)
    assert err_a is None
    assert res_a is not None
    assert res_a.summary is not None
    assert res_a.summary.pending_tasks.status == FieldStatus.MEASURED
    assert res_a.summary.pending_tasks.count == 3
    assert res_a.summary.pending_approvals.status == FieldStatus.MEASURED
    assert res_a.summary.pending_approvals.count == 1
    assert res_a.summary.system_status_snapshot.status == FieldStatus.MEASURED
    assert res_a.summary.system_status_snapshot.snapshot == "HEALTHY"


def test_h_m1_management_dashboard_aggregation() -> None:
    """H-M1-BOUNDARY: Management dashboard aggregates cross-module health and progress."""
    context = make_context(roles=["admin"])
    service = make_service(
        j_available=True,
        k_available=True,
        f_available=True,
        department_progress_provider=[{"department_id": "dept-01", "progress": 85}],
        incident_summary_provider={"open_incidents": 2, "resolved_today": 5},
        system_health_provider={"status": "OPERATIONAL", "cpu_load": 0.42},
    )

    res, err = service.get_management_dashboard({
        "enterprise_id": SYNTHETIC_TENANT,
        "view_scope": ViewScope.OVERVIEW,
        "time_range": TimeRange.SEVEN_DAYS,
    }, context)
    assert err is None
    assert res is not None
    assert res.status == QueryStatus.FOUND
    assert res.dashboard is not None
    assert res.dashboard.department_progress.status == FieldStatus.MEASURED
    assert res.dashboard.incident_summary.status == FieldStatus.MEASURED
    assert res.dashboard.system_health.status == FieldStatus.MEASURED


def test_h_m1_r1_01_available_flags_without_providers_returns_unavailable() -> None:
    """H-M1-R1-01: Available flags without aggregate providers or simulated readings yield UNAVAILABLE."""
    context = make_context(roles=["admin"])
    service = make_service(
        j_available=True,
        k_available=True,
        f_available=True,
        c_available=True,
    )
    res, err = service.get_management_dashboard({
        "enterprise_id": SYNTHETIC_TENANT,
        "view_scope": ViewScope.OVERVIEW,
        "time_range": TimeRange.SEVEN_DAYS,
    }, context)
    assert err is None
    assert res is not None
    assert res.dashboard is not None
    assert res.dashboard.department_progress.status == FieldStatus.UNAVAILABLE
    assert res.dashboard.department_progress.items is None
    assert res.dashboard.incident_summary.status == FieldStatus.UNAVAILABLE
    assert res.dashboard.incident_summary.data is None
    assert res.dashboard.system_health.status == FieldStatus.UNAVAILABLE
    assert res.dashboard.system_health.data is None


def test_h_m1_get_channel_status_readiness() -> None:
    """H-M1-BOUNDARY: Channel status reports WECHAT_MINIPROGRAM as UNAVAILABLE in P1."""
    context = make_context()
    service = make_service()

    res, err = service.get_channel_status({
        "enterprise_id": SYNTHETIC_TENANT,
    }, context)
    assert err is None
    assert res is not None
    assert len(res.channels) == 5

    channel_map = {c.channel_type: c.availability for c in res.channels}
    assert channel_map[ChannelType.INTERNAL] == ChannelAvailability.CONFIGURED
    assert channel_map[ChannelType.WECHAT_MINIPROGRAM] == ChannelAvailability.UNAVAILABLE
    assert channel_map[ChannelType.WECHAT_OFFICIAL] == ChannelAvailability.NOT_CONNECTED


# ---------------------------------------------------------------------------
# H-M1-DENIAL: Multi-Tenant Concealment, D Authorization & Replay Revocation
# ---------------------------------------------------------------------------


def test_h_m1_tenant_tampering_rejected() -> None:
    """H-M1-DENIAL: Client tampering with enterprise_id in payload is rejected with PERMISSION_DENIED."""
    context = make_context(tenant_id=SYNTHETIC_TENANT)
    service = make_service()

    _, err = service.send_notification({
        "request_id": str(uuid.uuid4()),
        "enterprise_id": FOREIGN_TENANT,  # Tampered!
        "recipient_id": "user-001",
        "channel_type": ChannelType.INTERNAL,
        "notification_type": NotificationType.TASK_ASSIGNED,
        "title": "Tampered Notification",
        "content": "Test content",
    }, context)
    assert err is not None
    assert err.code == ErrorCode.PERMISSION_DENIED
    assert err.field == "enterprise_id"


def test_h_m1_foreign_recipient_concealed() -> None:
    """H-M1-DENIAL: Foreign or non-existent recipient returns RESOURCE_NOT_VISIBLE (concealment)."""
    context = make_context()
    foreign_rec = "user-foreign-999"
    service = make_service(
        known_recipients={foreign_rec: KnownRecipientRecord(foreign_rec, FOREIGN_TENANT)}
    )

    _, err = service.send_notification({
        "request_id": str(uuid.uuid4()),
        "enterprise_id": SYNTHETIC_TENANT,
        "recipient_id": foreign_rec,
        "channel_type": ChannelType.INTERNAL,
        "notification_type": NotificationType.TASK_ASSIGNED,
        "title": "Cross Tenant Message",
        "content": "Cross tenant attempt",
    }, context)
    assert err is not None
    assert err.code == ErrorCode.RESOURCE_NOT_VISIBLE
    assert err.field == "recipient_id"


def test_h_m1_foreign_workbench_role_concealed() -> None:
    """H-M1-DENIAL: Foreign role in workbench returns RESOURCE_NOT_VISIBLE (concealment)."""
    context = make_context()
    foreign_role = "role-foreign-ops"
    service = make_service(
        known_roles={foreign_role: KnownRoleRecord(foreign_role, "dept-foreign", FOREIGN_TENANT)}
    )

    _, err = service.get_workbench_summary({
        "enterprise_id": SYNTHETIC_TENANT,
        "role_id": foreign_role,
        "department_id": "dept-foreign",
    }, context)
    assert err is not None
    assert err.code == ErrorCode.RESOURCE_NOT_VISIBLE
    assert err.field == "role_id"


def test_h_m1_related_task_id_dependency_and_foreign_denial() -> None:
    """H-M1-DENIAL: OPEN-H-09 related_task_id failure rejects request, never silently wiped."""
    context = make_context()
    recipient_id = "user-h-002"

    # 1. Downstream ports C and K unavailable -> DEPENDENCY_UNAVAILABLE
    srv_no_dep = make_service(
        c_available=False,
        k_available=False,
        known_recipients={recipient_id: KnownRecipientRecord(recipient_id, SYNTHETIC_TENANT)},
    )
    _, err_no_dep = srv_no_dep.send_notification({
        "request_id": str(uuid.uuid4()),
        "enterprise_id": SYNTHETIC_TENANT,
        "recipient_id": recipient_id,
        "channel_type": ChannelType.INTERNAL,
        "notification_type": NotificationType.TASK_ASSIGNED,
        "title": "Task Related",
        "content": "Task message",
        "related_task_id": "task-ext-001",
    }, context)
    assert err_no_dep is not None
    assert err_no_dep.code == ErrorCode.DEPENDENCY_UNAVAILABLE
    assert err_no_dep.field == "related_task_id"

    # 2. Downstream task belongs to foreign tenant -> RESOURCE_NOT_VISIBLE
    srv_foreign_task = make_service(
        c_available=True,
        known_recipients={recipient_id: KnownRecipientRecord(recipient_id, SYNTHETIC_TENANT)},
        known_related_tasks={"task-foreign-002": (FOREIGN_TENANT, "C")},
    )
    _, err_foreign_task = srv_foreign_task.send_notification({
        "request_id": str(uuid.uuid4()),
        "enterprise_id": SYNTHETIC_TENANT,
        "recipient_id": recipient_id,
        "channel_type": ChannelType.INTERNAL,
        "notification_type": NotificationType.TASK_ASSIGNED,
        "title": "Task Related",
        "content": "Task message",
        "related_task_id": "task-foreign-002",
    }, context)
    assert err_foreign_task is not None
    assert err_foreign_task.code == ErrorCode.RESOURCE_NOT_VISIBLE
    assert err_foreign_task.field == "related_task_id"


def test_h_m1_d_authorization_default_deny() -> None:
    """H-M1-DENIAL: D authorization default-deny (None -> UNAVAILABLE, DENY -> PERMISSION_DENIED)."""
    context = make_context()
    recipient_id = "user-h-002"
    base_payload = {
        "request_id": str(uuid.uuid4()),
        "enterprise_id": SYNTHETIC_TENANT,
        "recipient_id": recipient_id,
        "channel_type": ChannelType.INTERNAL,
        "notification_type": NotificationType.SYSTEM_ALERT,
        "title": "Alert",
        "content": "Alert message",
    }

    # 1. d_auth_decision is None -> DEPENDENCY_UNAVAILABLE
    srv_none = make_service(
        d_auth_decision=None,
        known_recipients={recipient_id: KnownRecipientRecord(recipient_id, SYNTHETIC_TENANT)},
    )
    _, err_none = srv_none.send_notification(base_payload, context)
    assert err_none is not None
    assert err_none.code == ErrorCode.DEPENDENCY_UNAVAILABLE

    # 2. d_auth_decision is "DENY" -> PERMISSION_DENIED
    srv_deny = make_service(
        d_auth_decision="DENY",
        known_recipients={recipient_id: KnownRecipientRecord(recipient_id, SYNTHETIC_TENANT)},
    )
    _, err_deny = srv_deny.send_notification(base_payload, context)
    assert err_deny is not None
    assert err_deny.code == ErrorCode.PERMISSION_DENIED


def test_h_m1_management_dashboard_role_boundary() -> None:
    """H-M1-DENIAL: Non-management principal attempting to view dashboard is denied."""
    context_operator = make_context(roles=["operator"])
    service = make_service()

    _, err = service.get_management_dashboard({
        "enterprise_id": SYNTHETIC_TENANT,
        "view_scope": ViewScope.OVERVIEW,
    }, context_operator)
    assert err is not None
    assert err.code == ErrorCode.PERMISSION_DENIED
    assert err.field == "roles"


def test_h_m1_idempotency_conflict_and_revocation() -> None:
    """H-M1-DENIAL: Idempotency conflict on modified payload & revocation on replay."""
    repo = InMemoryInteractionRepository()
    context = make_context()
    recipient_id = "user-h-002"

    service = make_service(
        repository=repo,
        known_recipients={recipient_id: KnownRecipientRecord(recipient_id, SYNTHETIC_TENANT)},
    )

    req_id = str(uuid.uuid4())
    payload = {
        "request_id": req_id,
        "enterprise_id": SYNTHETIC_TENANT,
        "recipient_id": recipient_id,
        "channel_type": ChannelType.INTERNAL,
        "notification_type": NotificationType.TASK_ASSIGNED,
        "title": "Original Title",
        "content": "Original Content",
    }

    # 1. First execution succeeds: CREATED
    res1, err1 = service.send_notification(payload, context)
    assert err1 is None
    assert res1 is not None

    # 2. Same request_id, different content -> IDEMPOTENCY_CONFLICT
    conflict_payload = dict(payload)
    conflict_payload["title"] = "Modified Title Conflict"
    res_conf, err_conf = service.send_notification(conflict_payload, context)
    assert res_conf is None
    assert err_conf is not None
    assert err_conf.code == ErrorCode.IDEMPOTENCY_CONFLICT

    # 3. Same request_id, but authorization revoked -> PERMISSION_DENIED
    service.d_auth_decision = "DENY"
    res_rev, err_rev = service.send_notification(payload, context)
    assert res_rev is None
    assert err_rev is not None
    assert err_rev.code == ErrorCode.PERMISSION_DENIED


def test_h_m1_unadmitted_persistence_returns_capability_unavailable() -> None:
    """H-M1-DENIAL: When repository is None (S1 slice), send_notification returns CAPABILITY_UNAVAILABLE."""
    context = make_context()
    recipient_id = "user-h-002"
    service = make_service(
        repository=None,
        known_recipients={recipient_id: KnownRecipientRecord(recipient_id, SYNTHETIC_TENANT)},
    )

    payload = {
        "request_id": str(uuid.uuid4()),
        "enterprise_id": SYNTHETIC_TENANT,
        "recipient_id": recipient_id,
        "channel_type": ChannelType.INTERNAL,
        "notification_type": NotificationType.TASK_ASSIGNED,
        "title": "Title",
        "content": "Content",
    }
    res, err = service.send_notification(payload, context)
    assert res is None
    assert err is not None
    assert err.code == ErrorCode.CAPABILITY_UNAVAILABLE
    assert err.reason == "PERSISTENCE_NOT_ADMITTED"
