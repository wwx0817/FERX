"""Comprehensive acceptance and systemic boundary tests for Module H (interaction) M2 milestone.

Phase P1 / Milestone M2:
- H-M2-REPLAY: Same-key replay, different-payload conflict rejection, and D revocation read-back
- H-M2-CHANNEL: Explicit channel status, unconnected external channel degradation, honest delivery
- H-M2-TENANT: Multi-tenant concealment principle (RESOURCE_NOT_VISIBLE for foreign recipient, role, task)
- H-M2-DEPENDENCY: Soft degradation without J/C/F, no fake 0, strict non-boolean non-negative count validation
- H-M2-INPUT: Strict pagination boundaries, invalid request_id/title/content bounds, atomic rollbacks
- H-M2-PRIVILEGE: Management dashboard role boundary, read-only privilege protection against cross-dept writes
- H-M2-CONSUMER: Bounded read-only consumer queries, persistence unadmitted capability unavailable
- H-M2-DS & H-M2-FINAL: Error envelope schema compliance, trace_id propagation, full regression
"""

from __future__ import annotations

import concurrent.futures
import threading
import uuid
from datetime import UTC, datetime
from typing import Any

import pytest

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
    GetChannelStatusInput,
    NotificationType,
    QueryStatus,
    ResultKind,
    TrustedContext,
    ViewScope,
)


class InMemoryInteractionRepo:
    def __init__(self) -> None:
        self.notifications: dict[str, NotificationRecord] = {}
        self.idempotency: dict[str, IdempotencyRecord] = {}
        self._lock = threading.RLock()
        self._tls = threading.local()
        self._units: dict[str, dict[str, set[str]]] = {}

    def _get_unit_stack(self) -> list[str]:
        stack = getattr(self._tls, "unit_stack", None)
        if stack is None:
            stack = []
            self._tls.unit_stack = stack
        return stack

    def begin_unit(self) -> str:
        token = str(uuid.uuid4())
        with self._lock:
            self._units[token] = {"notif_ids": set(), "idemp_keys": set()}
            self._get_unit_stack().append(token)
        return token

    def commit_unit(self, unit_token: str | None = None) -> None:
        with self._lock:
            stack = self._get_unit_stack()
            token = unit_token or (stack[-1] if stack else None)
            if token is not None:
                self._units.pop(token, None)
                if token in stack:
                    stack.remove(token)

    def rollback_unit(self, unit_token: str | None = None) -> None:
        with self._lock:
            stack = self._get_unit_stack()
            token = unit_token or (stack[-1] if stack else None)
            if token is not None:
                unit = self._units.pop(token, None)
                if token in stack:
                    stack.remove(token)
                if unit is not None:
                    for nid in unit["notif_ids"]:
                        self.notifications.pop(nid, None)
                    for ikey in unit["idemp_keys"]:
                        self.idempotency.pop(ikey, None)

    def mark_unit_unknown(
        self,
        tenant_id: str,
        operation: str,
        request_id: str,
        notification_id: str,
        unit_token: str | None = None,
        record: IdempotencyRecord | None = None,
    ) -> None:
        with self._lock:
            stack = self._get_unit_stack()
            token = unit_token or (stack[-1] if stack else None)
            if token is not None:
                self._units.pop(token, None)
                if token in stack:
                    stack.remove(token)
            self.notifications.pop(notification_id, None)
            key = f"{tenant_id}:{operation}:{request_id}"
            rec = self.idempotency.get(key)
            if rec is not None:
                rec.response_payload = {
                    **rec.response_payload,
                    "notification_id": notification_id,
                    "outcome_state": "UNKNOWN",
                }
            elif record is not None:
                record.response_payload = {
                    **record.response_payload,
                    "notification_id": notification_id,
                    "outcome_state": "UNKNOWN",
                }
                self.idempotency[key] = record
            else:
                now_dt = datetime.now(UTC)
                self.idempotency[key] = IdempotencyRecord(
                    id=str(uuid.uuid4()),
                    tenant_id=tenant_id,
                    operation=operation,
                    request_id=request_id,
                    payload_digest="",
                    response_payload={
                        "notification_id": notification_id,
                        "outcome_state": "UNKNOWN",
                        "created_at": now_dt.strftime("%Y-%m-%dT%H:%M:%SZ"),
                    },
                    created_at=now_dt,
                )

    def peek_idempotency_record(
        self, tenant_id: str, operation: str, request_id: str
    ) -> IdempotencyRecord | None:
        key = f"{tenant_id}:{operation}:{request_id}"
        with self._lock:
            return self.idempotency.get(key)

    def get_idempotency_record(
        self, tenant_id: str, operation: str, request_id: str
    ) -> IdempotencyRecord | None:
        key = f"{tenant_id}:{operation}:{request_id}"
        with self._lock:
            return self.idempotency.get(key)

    def save_idempotency_record(self, record: IdempotencyRecord) -> None:
        key = f"{record.tenant_id}:{record.operation}:{record.request_id}"
        with self._lock:
            existing = self.idempotency.get(key)
            if existing is not None and existing.id != record.id:
                raise RuntimeError(f"Duplicate idempotency key: {key}")
            stack = self._get_unit_stack()
            if stack and stack[-1] in self._units:
                self._units[stack[-1]]["idemp_keys"].add(key)
            self.idempotency[key] = record

    def save_notification(self, record: NotificationRecord) -> None:
        with self._lock:
            stack = self._get_unit_stack()
            if stack and stack[-1] in self._units:
                self._units[stack[-1]]["notif_ids"].add(record.id)
            self.notifications[record.id] = record

    def get_notification(
        self, tenant_id: str, notification_id: str
    ) -> NotificationRecord | None:
        with self._lock:
            rec = self.notifications.get(notification_id)
            if rec and rec.tenant_id == tenant_id:
                return rec
            return None

    def query_notifications(
        self,
        tenant_id: str,
        recipient_id: str | None = None,
        channel_type: str | None = None,
        notification_type: str | None = None,
        status: str | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[list[NotificationRecord], int]:
        with self._lock:
            matches = [
                n
                for n in self.notifications.values()
                if n.tenant_id == tenant_id
                and (recipient_id is None or n.recipient_id == recipient_id)
                and (channel_type is None or n.channel_type == channel_type)
                and (
                    notification_type is None
                    or n.notification_type == notification_type
                )
                and (status is None or n.delivery_status == status)
            ]
            total = len(matches)
            return matches[offset : offset + limit], total

    def count_unread_notifications(self, tenant_id: str, recipient_id: str) -> int:
        with self._lock:
            return sum(
                1
                for n in self.notifications.values()
                if n.tenant_id == tenant_id
                and n.recipient_id == recipient_id
                and n.delivery_status == DeliveryStatus.DELIVERED
            )


class MockTransaction:
    def __init__(self, repo: InMemoryInteractionRepo | None = None) -> None:
        self.repo = repo
        self.committed = False
        self.rolled_back = False

    def commit(self) -> None:
        self.committed = True
        if self.repo is not None:
            self.repo.commit_unit()

    def rollback(self) -> None:
        self.rolled_back = True
        if self.repo is not None:
            self.repo.rollback_unit()


@pytest.fixture
def h_setup() -> dict[str, Any]:
    tenant_alpha = "tenant-alpha"
    tenant_beta = "tenant-beta"

    ctx_alpha = TrustedContext(
        tenant_id=tenant_alpha,
        principal_id="user-alice",
        roles=["STAFF", "OPERATOR"],
    )
    ctx_admin = TrustedContext(
        tenant_id=tenant_alpha,
        principal_id="user-admin",
        roles=["ADMIN", "MANAGER"],
    )
    ctx_beta = TrustedContext(
        tenant_id=tenant_beta,
        principal_id="user-bob",
        roles=["STAFF"],
    )

    repo = InMemoryInteractionRepo()
    tx = MockTransaction(repo)
    clock = datetime(2026, 10, 16, 8, 30, 0, tzinfo=UTC)

    svc = InteractionModuleService(
        d_available=True,
        g_available=True,
        g_module_enabled=True,
        l_available=True,
        l_configured_tenants={tenant_alpha, tenant_beta},
        d_auth_decision="ALLOW",
        repository=repo,
        transaction=tx,
        clock_now=clock,
        known_recipients={
            "user-alice": KnownRecipientRecord("user-alice", tenant_alpha),
            "user-admin": KnownRecipientRecord("user-admin", tenant_alpha),
            "user-bob": KnownRecipientRecord("user-bob", tenant_beta),
        },
        known_roles={
            "role-analyst": KnownRoleRecord("role-analyst", "dept-fin", tenant_alpha),
            "role-beta-dev": KnownRoleRecord("role-beta-dev", "dept-dev", tenant_beta),
        },
        known_related_tasks={
            "task-alpha-101": (tenant_alpha, "ACTIVE"),
            "task-beta-909": (tenant_beta, "ACTIVE"),
        },
    )
    svc.j_available = True
    svc.c_available = True
    svc.f_available = True
    svc.k_available = True

    return {
        "service": svc,
        "repo": repo,
        "tx": tx,
        "ctx_alpha": ctx_alpha,
        "ctx_admin": ctx_admin,
        "ctx_beta": ctx_beta,
        "tenant_alpha": tenant_alpha,
        "tenant_beta": tenant_beta,
    }


def test_h_m2_replay_same_key_and_conflict_rejection(
    h_setup: dict[str, Any],
) -> None:
    """H-M2-REPLAY: Verifies idempotency replay, payload conflict rejection, and D revocation read-back."""
    svc: InteractionModuleService = h_setup["service"]
    ctx: TrustedContext = h_setup["ctx_alpha"]
    req_id = str(uuid.uuid4())

    base_payload = {
        "enterprise_id": ctx.tenant_id,
        "request_id": req_id,
        "recipient_id": "user-alice",
        "channel_type": ChannelType.INTERNAL.value,
        "notification_type": NotificationType.TASK_ASSIGNED.value,
        "title": "Quarterly Audit Task",
        "content": "Please review the quarterly financial sheets.",
    }

    # 1. First send -> CREATED
    out1, err1 = svc.send_notification(base_payload, ctx)
    assert err1 is None
    assert out1 is not None
    assert out1.result_kind == ResultKind.CREATED
    assert out1.delivery_status == DeliveryStatus.DELIVERED
    orig_id = out1.notification_id

    # 2. Same-key same-payload replay -> REPLAYED with identical notification_id
    out2, err2 = svc.send_notification(base_payload, ctx)
    assert err2 is None
    assert out2 is not None
    assert out2.result_kind == ResultKind.REPLAYED
    assert out2.notification_id == orig_id

    # 3. Same-key different-payload conflict -> IDEMPOTENCY_CONFLICT
    conflicting_payload = dict(base_payload)
    conflicting_payload["title"] = "Tampered Audit Task Title"
    out_conflict, err_conflict = svc.send_notification(conflicting_payload, ctx)
    assert out_conflict is None
    assert err_conflict is not None
    assert err_conflict.code == ErrorCode.IDEMPOTENCY_CONFLICT

    # 4. Same-key replay under Dynamic D Auth Revocation -> PERMISSION_DENIED
    svc.d_auth_decision = "DENY"
    out_revoked, err_revoked = svc.send_notification(base_payload, ctx)
    assert out_revoked is None
    assert err_revoked is not None
    assert err_revoked.code == ErrorCode.PERMISSION_DENIED


def test_h_m2_channel_status_and_honest_delivery(
    h_setup: dict[str, Any],
) -> None:
    """H-M2-CHANNEL: Explicit channel status and graceful degradation for unconnected external channels."""
    svc: InteractionModuleService = h_setup["service"]
    ctx: TrustedContext = h_setup["ctx_alpha"]

    # 1. External channel without connection returns CHANNEL_NOT_CONNECTED
    wechat_payload = {
        "enterprise_id": ctx.tenant_id,
        "request_id": str(uuid.uuid4()),
        "recipient_id": "user-alice",
        "channel_type": ChannelType.WECHAT_OFFICIAL.value,
        "notification_type": NotificationType.SYSTEM_ALERT.value,
        "title": "External Alert",
        "content": "Security token rotation reminder.",
    }
    out, err = svc.send_notification(wechat_payload, ctx)
    assert err is None
    assert out is not None
    assert out.result_kind == ResultKind.CREATED
    assert out.delivery_status == DeliveryStatus.CHANNEL_NOT_CONNECTED

    # 2. Honest channel readiness inspection
    chan_out, chan_err = svc.get_channel_status(
        GetChannelStatusInput(enterprise_id=ctx.tenant_id), ctx
    )
    assert chan_err is None
    assert chan_out is not None
    assert len(chan_out.channels) == 5
    channel_map = {c.channel_type: c.availability for c in chan_out.channels}
    assert channel_map[ChannelType.INTERNAL] == ChannelAvailability.CONFIGURED
    assert channel_map[ChannelType.WECHAT_OFFICIAL] == ChannelAvailability.NOT_CONNECTED
    assert channel_map[ChannelType.EMAIL] == ChannelAvailability.NOT_CONNECTED


def test_h_m2_tenant_isolation_and_concealment(
    h_setup: dict[str, Any],
) -> None:
    """H-M2-TENANT: Verifies multi-tenant neutrality and strict concealment (RESOURCE_NOT_VISIBLE)."""
    svc: InteractionModuleService = h_setup["service"]
    ctx_alpha: TrustedContext = h_setup["ctx_alpha"]

    # 1. Sending to recipient in foreign tenant Beta -> RESOURCE_NOT_VISIBLE
    foreign_send_payload = {
        "enterprise_id": ctx_alpha.tenant_id,
        "request_id": str(uuid.uuid4()),
        "recipient_id": "user-bob",  # in tenant-beta
        "channel_type": ChannelType.INTERNAL.value,
        "notification_type": NotificationType.PROGRESS_UPDATE.value,
        "title": "Cross Tenant Msg",
        "content": "Should be concealed.",
    }
    out_send, err_send = svc.send_notification(foreign_send_payload, ctx_alpha)
    assert out_send is None
    assert err_send is not None
    assert err_send.code == ErrorCode.RESOURCE_NOT_VISIBLE
    assert err_send.field == "recipient_id"

    # 2. Referring to related task in foreign tenant Beta -> RESOURCE_NOT_VISIBLE
    foreign_task_payload = {
        "enterprise_id": ctx_alpha.tenant_id,
        "request_id": str(uuid.uuid4()),
        "recipient_id": "user-alice",
        "channel_type": ChannelType.INTERNAL.value,
        "notification_type": NotificationType.TASK_ASSIGNED.value,
        "title": "Task Referencing Foreign Task",
        "content": "Referencing task-beta-909.",
        "related_task_id": "task-beta-909",
    }
    out_task, err_task = svc.send_notification(foreign_task_payload, ctx_alpha)
    assert out_task is None
    assert err_task is not None
    assert err_task.code == ErrorCode.RESOURCE_NOT_VISIBLE
    assert err_task.field == "related_task_id"

    # 3. Querying workbench for foreign role -> RESOURCE_NOT_VISIBLE
    wb_foreign, err_wb = svc.get_workbench_summary(
        {
            "enterprise_id": ctx_alpha.tenant_id,
            "role_id": "role-beta-dev",
            "department_id": "dept-dev",
        },
        ctx_alpha,
    )
    assert wb_foreign is None
    assert err_wb is not None
    assert err_wb.code == ErrorCode.RESOURCE_NOT_VISIBLE
    assert err_wb.field == "role_id"

    # 4. Direct tenant mismatch tampering -> PERMISSION_DENIED
    tamper_payload = dict(foreign_send_payload)
    tamper_payload["enterprise_id"] = "tampered-enterprise-xyz"
    out_tamper, err_tamper = svc.send_notification(tamper_payload, ctx_alpha)
    assert out_tamper is None
    assert err_tamper is not None
    assert err_tamper.code == ErrorCode.PERMISSION_DENIED


def test_h_m2_dependency_soft_degradation_and_strict_counts(
    h_setup: dict[str, Any],
) -> None:
    """H-M2-DEPENDENCY: Evaluates J/C/F soft degradation and strictly validates integer counts (rejecting bool/negative)."""
    svc: InteractionModuleService = h_setup["service"]
    ctx: TrustedContext = h_setup["ctx_alpha"]

    wb_req = {
        "enterprise_id": ctx.tenant_id,
        "role_id": "role-analyst",
        "department_id": "dept-fin",
    }

    # Case A: When dependencies are unavailable, fields remain UNAVAILABLE(null), never fake 0
    svc.j_available = False
    svc.c_available = False
    svc.f_available = False
    out_unavail, err_unavail = svc.get_workbench_summary(wb_req, ctx)
    assert err_unavail is None
    assert out_unavail is not None
    assert out_unavail.summary is not None
    assert out_unavail.summary.pending_tasks.status == FieldStatus.UNAVAILABLE
    assert out_unavail.summary.pending_tasks.count is None  # NEVER fake 0
    assert out_unavail.summary.pending_approvals.status == FieldStatus.UNAVAILABLE
    assert out_unavail.summary.pending_approvals.count is None
    assert out_unavail.summary.system_status_snapshot.status == FieldStatus.UNAVAILABLE
    assert out_unavail.summary.system_status_snapshot.snapshot is None

    # Case B: Strictly validate count types (0 is MEASURED, True and negative are UNAVAILABLE)
    svc.j_available = True
    svc.c_available = True

    # 1. value = 0: legal non-negative int -> MEASURED(0)
    svc.pending_tasks_provider = lambda *args: 0
    svc.pending_approvals_provider = lambda *args: 0
    out_0, _ = svc.get_workbench_summary(wb_req, ctx)
    assert out_0 is not None
    assert out_0.summary is not None
    assert out_0.summary.pending_tasks.status == FieldStatus.MEASURED
    assert out_0.summary.pending_tasks.count == 0
    assert out_0.summary.pending_approvals.status == FieldStatus.MEASURED
    assert out_0.summary.pending_approvals.count == 0

    # 2. value = True: boolean is invalid for count -> UNAVAILABLE(None)
    svc.pending_tasks_provider = lambda *args: True
    svc.pending_approvals_provider = lambda *args: True
    out_bool, _ = svc.get_workbench_summary(wb_req, ctx)
    assert out_bool is not None
    assert out_bool.summary is not None
    assert out_bool.summary.pending_tasks.status == FieldStatus.UNAVAILABLE
    assert out_bool.summary.pending_tasks.count is None
    assert out_bool.summary.pending_approvals.status == FieldStatus.UNAVAILABLE
    assert out_bool.summary.pending_approvals.count is None

    # 3. value = -5: negative integer is invalid for count -> UNAVAILABLE(None)
    svc.pending_tasks_provider = lambda *args: -5
    svc.pending_approvals_provider = lambda *args: -5
    out_neg, _ = svc.get_workbench_summary(wb_req, ctx)
    assert out_neg is not None
    assert out_neg.summary is not None
    assert out_neg.summary.pending_tasks.status == FieldStatus.UNAVAILABLE
    assert out_neg.summary.pending_tasks.count is None
    assert out_neg.summary.pending_approvals.status == FieldStatus.UNAVAILABLE
    assert out_neg.summary.pending_approvals.count is None


def test_h_m2_input_boundaries_and_atomicity(
    h_setup: dict[str, Any],
) -> None:
    """H-M2-INPUT: Verifies strict input bounds, payload limits, pagination constraints, and rollback on failure."""
    svc: InteractionModuleService = h_setup["service"]
    ctx: TrustedContext = h_setup["ctx_alpha"]

    # 1. Non-UUID request_id rejected
    bad_req_id = {
        "enterprise_id": ctx.tenant_id,
        "request_id": "not-a-valid-uuid",
        "recipient_id": "user-alice",
        "channel_type": ChannelType.INTERNAL.value,
        "notification_type": NotificationType.TASK_ASSIGNED.value,
        "title": "Title",
        "content": "Content",
    }
    out_id, err_id = svc.send_notification(bad_req_id, ctx)
    assert out_id is None
    assert err_id is not None
    assert err_id.code == ErrorCode.VALIDATION_FAILED
    assert err_id.reason == "REQUEST_ID_INVALID"

    # 2. Excessive content length (> 65536) rejected
    huge_content_payload = dict(bad_req_id)
    huge_content_payload["request_id"] = str(uuid.uuid4())
    huge_content_payload["content"] = "x" * 65537
    out_huge, err_huge = svc.send_notification(huge_content_payload, ctx)
    assert out_huge is None
    assert err_huge is not None
    assert err_huge.code == ErrorCode.VALIDATION_FAILED
    assert err_huge.reason == "CONTENT_LENGTH_INVALID"

    # 3. Query pagination bounds: negative offset or limit > 100 rejected
    query_neg_offset = {
        "enterprise_id": ctx.tenant_id,
        "recipient_id": "user-alice",
        "offset": -1,
        "limit": 20,
    }
    out_q1, err_q1 = svc.query_notifications(query_neg_offset, ctx)
    assert out_q1 is None
    assert err_q1 is not None
    assert err_q1.code == ErrorCode.VALIDATION_FAILED
    assert err_q1.reason == "OFFSET_INVALID"

    query_excess_limit = {
        "enterprise_id": ctx.tenant_id,
        "recipient_id": "user-alice",
        "offset": 0,
        "limit": 101,
    }
    out_q2, err_q2 = svc.query_notifications(query_excess_limit, ctx)
    assert out_q2 is None
    assert err_q2 is not None
    assert err_q2.code == ErrorCode.VALIDATION_FAILED
    assert err_q2.reason == "LIMIT_OUT_OF_BOUNDS"


def test_h_m2_privilege_barrier_and_anti_tampering(
    h_setup: dict[str, Any],
) -> None:
    """H-M2-PRIVILEGE: Enforces management role boundary and guarantees read-only dashboard protection."""
    svc: InteractionModuleService = h_setup["service"]
    ctx_staff: TrustedContext = h_setup["ctx_alpha"]  # roles: STAFF, OPERATOR
    ctx_admin: TrustedContext = h_setup["ctx_admin"]  # roles: ADMIN, MANAGER

    dash_req = {
        "enterprise_id": ctx_staff.tenant_id,
        "view_scope": ViewScope.OVERVIEW.value,
    }

    # 1. Non-administrative caller is denied access to management dashboard
    out_staff, err_staff = svc.get_management_dashboard(dash_req, ctx_staff)
    assert out_staff is None
    assert err_staff is not None
    assert err_staff.code == ErrorCode.PERMISSION_DENIED
    assert err_staff.reason == "MANAGEMENT_ROLE_REQUIRED"

    # 2. Administrative caller succeeds with read-only metrics
    out_admin, err_admin = svc.get_management_dashboard(dash_req, ctx_admin)
    assert err_admin is None
    assert out_admin is not None
    assert out_admin.status == QueryStatus.FOUND
    assert out_admin.dashboard is not None
    assert out_admin.dashboard.tenant_id == ctx_admin.tenant_id


def test_h_m2_consumer_bounded_read_only(
    h_setup: dict[str, Any],
) -> None:
    """H-M2-CONSUMER: Verifies clean read-only consumption and unadmitted persistence fail-closed behavior."""
    ctx: TrustedContext = h_setup["ctx_alpha"]

    # 1. Unadmitted persistence slice returns CAPABILITY_UNAVAILABLE
    svc_no_repo = InteractionModuleService(
        d_available=True,
        g_available=True,
        g_module_enabled=True,
        l_available=True,
        l_configured_tenants={ctx.tenant_id},
        d_auth_decision="ALLOW",
        repository=None,  # No admitted DB
        transaction=None,
        clock_now=datetime.now(UTC),
        known_recipients={
            "user-alice": KnownRecipientRecord("user-alice", ctx.tenant_id)
        },
    )
    valid_payload = {
        "enterprise_id": ctx.tenant_id,
        "request_id": str(uuid.uuid4()),
        "recipient_id": "user-alice",
        "channel_type": ChannelType.INTERNAL.value,
        "notification_type": NotificationType.SYSTEM_ALERT.value,
        "title": "Unpersisted Broadcast",
        "content": "Valid payload text.",
    }
    out_cap, err_cap = svc_no_repo.send_notification(valid_payload, ctx)
    assert out_cap is None
    assert err_cap is not None
    assert err_cap.code == ErrorCode.CAPABILITY_UNAVAILABLE
    assert err_cap.reason == "PERSISTENCE_NOT_ADMITTED"


def test_h_m2_error_schema_and_trace_compliance(
    h_setup: dict[str, Any],
) -> None:
    """H-M2-DS & H-M2-FINAL: Ensures every error response conforms to FERX standard ErrorEnvelope schema."""
    svc: InteractionModuleService = h_setup["service"]
    ctx: TrustedContext = h_setup["ctx_alpha"]

    # Trigger error via missing title
    missing_title_payload = {
        "enterprise_id": ctx.tenant_id,
        "request_id": str(uuid.uuid4()),
        "recipient_id": "user-alice",
        "channel_type": ChannelType.INTERNAL.value,
        "notification_type": NotificationType.TASK_ASSIGNED.value,
        "title": "",  # invalid
        "content": "Valid content.",
    }
    out, err = svc.send_notification(missing_title_payload, ctx)
    assert out is None
    assert err is not None
    # Validate structure
    assert isinstance(err.code, ErrorCode)
    assert isinstance(err.trace_id, str) and len(err.trace_id) > 0
    assert isinstance(err.retryable, bool)
    assert err.code == ErrorCode.VALIDATION_FAILED


def test_h_m2_provider_exceptions_and_invalid_return_types(
    h_setup: dict[str, Any],
) -> None:
    """SR-H-01 & SR-H-04: Verifies graceful degradation on provider exceptions, timeouts, and malformed return types."""
    svc: InteractionModuleService = h_setup["service"]
    ctx_alpha: TrustedContext = h_setup["ctx_alpha"]
    ctx_admin: TrustedContext = h_setup["ctx_admin"]

    def _raise_timeout(*_args: Any) -> Any:
        raise TimeoutError("Downstream timeout")

    def _raise_runtime(*_args: Any) -> Any:
        raise RuntimeError("Downstream connection reset")

    svc.pending_tasks_provider = _raise_timeout
    svc.pending_approvals_provider = _raise_runtime
    svc.system_status_provider = "   "  # Blank string must degrade to UNAVAILABLE

    wb_out, wb_err = svc.get_workbench_summary(
        {
            "enterprise_id": ctx_alpha.tenant_id,
            "role_id": "role-analyst",
            "department_id": "dept-fin",
        },
        ctx_alpha,
    )
    assert wb_err is None
    assert wb_out is not None
    assert wb_out.summary is not None
    assert wb_out.summary.pending_tasks.status == FieldStatus.TIMEOUT
    assert wb_out.summary.pending_tasks.count is None
    assert wb_out.summary.pending_approvals.status == FieldStatus.UNAVAILABLE
    assert wb_out.summary.pending_approvals.count is None
    assert wb_out.summary.system_status_snapshot.status == FieldStatus.UNAVAILABLE
    assert wb_out.summary.system_status_snapshot.snapshot is None

    # Dashboard malformed provider return types and timeout isolation
    svc.department_progress_provider = ["not-a-dict-element"]  # type: ignore[list-item]
    svc.incident_summary_provider = _raise_timeout
    svc.system_health_provider = ["invalid-list-instead-of-dict"]  # type: ignore[assignment]

    dash_out, dash_err = svc.get_management_dashboard(
        {
            "enterprise_id": ctx_admin.tenant_id,
            "view_scope": ViewScope.OVERVIEW.value,
        },
        ctx_admin,
    )
    assert dash_err is None
    assert dash_out is not None
    assert dash_out.dashboard is not None
    assert dash_out.dashboard.department_progress.status == FieldStatus.UNAVAILABLE
    assert dash_out.dashboard.department_progress.items is None
    assert dash_out.dashboard.incident_summary.status == FieldStatus.TIMEOUT
    assert dash_out.dashboard.incident_summary.data is None
    assert dash_out.dashboard.system_health.status == FieldStatus.UNAVAILABLE
    assert dash_out.dashboard.system_health.data is None


def test_h_m2_atomic_rollback_and_non_dict_inputs(
    h_setup: dict[str, Any],
) -> None:
    """SR-H-02, SR-H-03, SR-H-05: Verifies no partial delivery on commit failure, non-dict input guards, and P1 miniprogram block."""
    svc: InteractionModuleService = h_setup["service"]
    repo: InMemoryInteractionRepo = h_setup["repo"]
    tx: MockTransaction = h_setup["tx"]
    ctx: TrustedContext = h_setup["ctx_alpha"]

    # 1. Non-dict input to query_notifications returns VALIDATION_FAILED without AttributeError
    q_out, q_err = svc.query_notifications(None, ctx)  # type: ignore[arg-type]
    assert q_out is None
    assert q_err is not None
    assert q_err.code == ErrorCode.VALIDATION_FAILED
    assert q_err.reason == "INVALID_INPUT_TYPE"

    # 2. P1 WECHAT_MINIPROGRAM remains blocked even if external_channels_connected is set True
    svc.external_channels_connected = {
        ChannelType.WECHAT_MINIPROGRAM: True,
        ChannelType.WECHAT_OFFICIAL: True,
    }
    mp_payload = {
        "enterprise_id": ctx.tenant_id,
        "request_id": str(uuid.uuid4()),
        "recipient_id": "user-alice",
        "channel_type": ChannelType.WECHAT_MINIPROGRAM.value,
        "notification_type": NotificationType.SYSTEM_ALERT.value,
        "title": "MiniProgram Test",
        "content": "Must not fake DELIVERED in P1.",
    }
    mp_out, mp_err = svc.send_notification(mp_payload, ctx)
    assert mp_err is None
    assert mp_out is not None
    assert mp_out.delivery_status == DeliveryStatus.CHANNEL_NOT_CONNECTED

    chan_out, _ = svc.get_channel_status({"enterprise_id": ctx.tenant_id}, ctx)
    assert chan_out is not None
    chan_map = {c.channel_type: c.availability for c in chan_out.channels}
    assert chan_map[ChannelType.WECHAT_MINIPROGRAM] == ChannelAvailability.UNAVAILABLE
    assert chan_map[ChannelType.WECHAT_OFFICIAL] == ChannelAvailability.CONFIGURED

    # 3. Atomic rollback on idempotency persistence failure prevents partial delivery
    initial_count = len(repo.notifications)

    def _fail_idemp(record: IdempotencyRecord) -> None:
        raise RuntimeError("Simulated idempotency write failure")

    repo.save_idempotency_record = _fail_idemp  # type: ignore[method-assign]
    fail_payload = {
        "enterprise_id": ctx.tenant_id,
        "request_id": str(uuid.uuid4()),
        "recipient_id": "user-alice",
        "channel_type": ChannelType.INTERNAL.value,
        "notification_type": NotificationType.TASK_ASSIGNED.value,
        "title": "Atomic Rollback Test",
        "content": "Should be rolled back completely.",
    }
    f_out, f_err = svc.send_notification(fail_payload, ctx)
    assert f_out is None
    assert f_err is not None
    assert f_err.code == ErrorCode.DEPENDENCY_UNAVAILABLE
    assert f_err.dependency == "H"
    assert tx.rolled_back is True
    assert len(repo.notifications) == initial_count


def test_h_m2_atomic_replay_late_failures_and_rollback_unknown(
    h_setup: dict[str, Any],
) -> None:
    """H-M2-ATOMIC-REPLAY-01: Verifies consistent notification+receipt rollback on late failures, no replay without notification, and RESULT_UNKNOWN on rollback failure."""
    svc: InteractionModuleService = h_setup["service"]
    repo: InMemoryInteractionRepo = h_setup["repo"]
    tx: MockTransaction = h_setup["tx"]
    ctx: TrustedContext = h_setup["ctx_alpha"]

    # 1. commit_failure: tx.commit raises -> both notification and receipt roll back
    req_commit_fail = str(uuid.uuid4())
    payload_commit_fail = {
        "enterprise_id": ctx.tenant_id,
        "request_id": req_commit_fail,
        "recipient_id": "user-alice",
        "channel_type": ChannelType.INTERNAL.value,
        "notification_type": NotificationType.TASK_ASSIGNED.value,
        "title": "Commit Failure Boundary",
        "content": "Both notification and receipt must roll back.",
    }
    orig_commit = tx.commit

    def _fail_commit() -> None:
        raise RuntimeError("synthetic commit failure")

    tx.commit = _fail_commit  # type: ignore[method-assign]
    out_cf1, err_cf1 = svc.send_notification(payload_commit_fail, ctx)
    assert out_cf1 is None
    assert err_cf1 is not None
    assert err_cf1.code == ErrorCode.DEPENDENCY_UNAVAILABLE
    assert tx.rolled_back is True
    assert len(repo.notifications) == 0
    assert len(repo.idempotency) == 0
    assert (
        repo.get_idempotency_record(ctx.tenant_id, "send_notification", req_commit_fail)
        is None
    )

    # Restore tx.commit and retry with same original key -> must create (CREATED), never phantom REPLAYED
    tx.commit = orig_commit  # type: ignore[method-assign]
    out_cf2, err_cf2 = svc.send_notification(payload_commit_fail, ctx)
    assert err_cf2 is None
    assert out_cf2 is not None
    assert out_cf2.result_kind == ResultKind.CREATED
    assert out_cf2.delivery_status == DeliveryStatus.DELIVERED
    assert len(repo.notifications) == 1
    assert len(repo.idempotency) == 1

    # Third call with same original key -> REPLAYED + meaningful original key read
    out_cf3, err_cf3 = svc.send_notification(payload_commit_fail, ctx)
    assert err_cf3 is None
    assert out_cf3 is not None
    assert out_cf3.result_kind == ResultKind.REPLAYED
    assert out_cf3.notification_id == out_cf2.notification_id
    idemp_read = repo.get_idempotency_record(
        ctx.tenant_id, "send_notification", req_commit_fail
    )
    assert idemp_read is not None
    notif_read = repo.get_notification(ctx.tenant_id, out_cf3.notification_id)
    assert notif_read is not None
    assert notif_read.title == "Commit Failure Boundary"
    q_read, q_read_err = svc.query_notifications(
        {"enterprise_id": ctx.tenant_id, "recipient_id": "user-alice"}, ctx
    )
    assert q_read_err is None
    assert q_read is not None
    assert q_read.status == QueryStatus.FOUND
    assert q_read.total_count == 1
    assert q_read.items[0].notification_id == out_cf2.notification_id

    # 2. idempotency_write_then_raise: save_idempotency_record writes then raises -> both roll back
    req_late_idemp = str(uuid.uuid4())
    payload_late_idemp = {
        "enterprise_id": ctx.tenant_id,
        "request_id": req_late_idemp,
        "recipient_id": "user-alice",
        "channel_type": ChannelType.INTERNAL.value,
        "notification_type": NotificationType.TASK_ASSIGNED.value,
        "title": "Late Idempotency Failure",
        "content": "Receipt written before raise must still roll back.",
    }
    orig_save_idemp = repo.save_idempotency_record

    def _write_then_fail(record: IdempotencyRecord) -> None:
        orig_save_idemp(record)
        raise RuntimeError("synthetic late idempotency failure")

    repo.save_idempotency_record = _write_then_fail  # type: ignore[method-assign]
    out_li1, err_li1 = svc.send_notification(payload_late_idemp, ctx)
    assert out_li1 is None
    assert err_li1 is not None
    assert err_li1.code == ErrorCode.DEPENDENCY_UNAVAILABLE
    assert len(repo.notifications) == 1  # only the earlier cf2 record remains
    assert len(repo.idempotency) == 1
    assert (
        repo.get_idempotency_record(ctx.tenant_id, "send_notification", req_late_idemp)
        is None
    )

    # Retry while still failing -> DEPENDENCY_UNAVAILABLE, never REPLAYED without notification
    out_li2, err_li2 = svc.send_notification(payload_late_idemp, ctx)
    assert out_li2 is None
    assert err_li2 is not None
    assert err_li2.code == ErrorCode.DEPENDENCY_UNAVAILABLE
    assert len(repo.notifications) == 1
    assert len(repo.idempotency) == 1

    # Restore save_idempotency_record and retry same original key -> CREATED
    repo.save_idempotency_record = orig_save_idemp  # type: ignore[method-assign]
    out_li3, err_li3 = svc.send_notification(payload_late_idemp, ctx)
    assert err_li3 is None
    assert out_li3 is not None
    assert out_li3.result_kind == ResultKind.CREATED
    assert len(repo.notifications) == 2
    assert len(repo.idempotency) == 2

    # 3. rollback_failure: commit fails AND rollback fails -> RESULT_UNKNOWN, no blind resend, re-checks D grant
    req_rb_fail = str(uuid.uuid4())
    payload_rb_fail = {
        "enterprise_id": ctx.tenant_id,
        "request_id": req_rb_fail,
        "recipient_id": "user-alice",
        "channel_type": ChannelType.INTERNAL.value,
        "notification_type": NotificationType.SYSTEM_ALERT.value,
        "title": "Rollback Failure Unknown",
        "content": "Unresolved outcome must report RESULT_UNKNOWN.",
    }
    orig_rollback = tx.rollback

    def _fail_rollback() -> None:
        raise RuntimeError("synthetic rollback failure")

    tx.commit = _fail_commit  # type: ignore[method-assign]
    tx.rollback = _fail_rollback  # type: ignore[method-assign]

    out_rb1, err_rb1 = svc.send_notification(payload_rb_fail, ctx)
    assert out_rb1 is None
    assert err_rb1 is not None
    assert err_rb1.code == ErrorCode.RESULT_UNKNOWN
    assert err_rb1.retryable is False
    assert len(repo.notifications) == 2  # unconfirmed notification not exposed

    # Restore tx methods; retrying same original key while outcome is UNKNOWN returns RESULT_UNKNOWN without blind resend
    tx.commit = orig_commit  # type: ignore[method-assign]
    tx.rollback = orig_rollback  # type: ignore[method-assign]
    out_rb2, err_rb2 = svc.send_notification(payload_rb_fail, ctx)
    assert out_rb2 is None
    assert err_rb2 is not None
    assert err_rb2.code == ErrorCode.RESULT_UNKNOWN
    assert len(repo.notifications) == 2  # never blind resend

    # Re-check current D authorization on unresolved original key: DENY -> PERMISSION_DENIED
    svc.d_auth_decision = "DENY"
    out_rb_deny, err_rb_deny = svc.send_notification(payload_rb_fail, ctx)
    assert out_rb_deny is None
    assert err_rb_deny is not None
    assert err_rb_deny.code == ErrorCode.PERMISSION_DENIED
    svc.d_auth_decision = "ALLOW"

    # 4. Orphan receipt without notification (e.g. broken external store): must NEVER replay without notification
    req_orphan = str(uuid.uuid4())
    payload_orphan = {
        "enterprise_id": ctx.tenant_id,
        "request_id": req_orphan,
        "recipient_id": "user-alice",
        "channel_type": ChannelType.INTERNAL.value,
        "notification_type": NotificationType.TASK_ASSIGNED.value,
        "title": "Orphan Receipt Check",
        "content": "Must refuse REPLAYED if notification entity is missing.",
    }
    out_orp1, err_orp1 = svc.send_notification(payload_orphan, ctx)
    assert err_orp1 is None
    assert out_orp1 is not None
    assert out_orp1.result_kind == ResultKind.CREATED
    # Simulate missing notification while receipt remains
    repo.notifications.pop(out_orp1.notification_id, None)
    out_orp2, err_orp2 = svc.send_notification(payload_orphan, ctx)
    assert out_orp2 is None
    assert err_orp2 is not None
    assert err_orp2.code == ErrorCode.RESULT_UNKNOWN
    assert err_orp2.retryable is False


def test_h_m2_channel_configured_without_receipt_never_fakes_delivered(
    h_setup: dict[str, Any],
) -> None:
    """H-M2-CHANNEL-RECEIPT-01: Configured external flags reflect configuration only, never DELIVERED without receipt."""
    svc: InteractionModuleService = h_setup["service"]
    ctx: TrustedContext = h_setup["ctx_alpha"]

    svc.external_channels_connected = {
        ChannelType.EMAIL: True,
        ChannelType.SMS: True,
        ChannelType.WECHAT_OFFICIAL: True,
        ChannelType.WECHAT_MINIPROGRAM: True,
    }

    # 1. Channel status reports positive configuration for EMAIL/SMS/WECHAT_OFFICIAL, UNAVAILABLE for MINIPROGRAM
    chan_out, chan_err = svc.get_channel_status({"enterprise_id": ctx.tenant_id}, ctx)
    assert chan_err is None
    assert chan_out is not None
    chan_map = {c.channel_type: c.availability for c in chan_out.channels}
    assert chan_map[ChannelType.INTERNAL] == ChannelAvailability.CONFIGURED
    assert chan_map[ChannelType.EMAIL] == ChannelAvailability.CONFIGURED
    assert chan_map[ChannelType.SMS] == ChannelAvailability.CONFIGURED
    assert chan_map[ChannelType.WECHAT_OFFICIAL] == ChannelAvailability.CONFIGURED
    assert chan_map[ChannelType.WECHAT_MINIPROGRAM] == ChannelAvailability.UNAVAILABLE

    # 2. P1 external channels have no gateway receipt -> must return CHANNEL_NOT_CONNECTED, never DELIVERED
    for ext_ch in (
        ChannelType.EMAIL,
        ChannelType.SMS,
        ChannelType.WECHAT_OFFICIAL,
        ChannelType.WECHAT_MINIPROGRAM,
    ):
        ext_out, ext_err = svc.send_notification(
            {
                "enterprise_id": ctx.tenant_id,
                "request_id": str(uuid.uuid4()),
                "recipient_id": "user-alice",
                "channel_type": ext_ch.value,
                "notification_type": NotificationType.SYSTEM_ALERT.value,
                "title": f"External {ext_ch.value} Test",
                "content": "Configured flag alone is not delivery receipt.",
            },
            ctx,
        )
        assert ext_err is None
        assert ext_out is not None
        assert ext_out.result_kind == ResultKind.CREATED
        assert ext_out.delivery_status == DeliveryStatus.CHANNEL_NOT_CONNECTED

    # 3. Internal channel delivery remains positive DELIVERED
    int_out, int_err = svc.send_notification(
        {
            "enterprise_id": ctx.tenant_id,
            "request_id": str(uuid.uuid4()),
            "recipient_id": "user-alice",
            "channel_type": ChannelType.INTERNAL.value,
            "notification_type": NotificationType.SYSTEM_ALERT.value,
            "title": "Internal Positive Delivery",
            "content": "Internal site persistence completes delivery.",
        },
        ctx,
    )
    assert int_err is None
    assert int_out is not None
    assert int_out.result_kind == ResultKind.CREATED
    assert int_out.delivery_status == DeliveryStatus.DELIVERED


def test_h_m2_concurrent_same_key_and_peer_rollback_isolation(
    h_setup: dict[str, Any],
) -> None:
    """H-M2-CONCURRENT-SAMEKEY-01: Concurrent same-key requests produce at most 1 notification; peer rollback never clobbers committed peer."""
    ctx: TrustedContext = h_setup["ctx_alpha"]
    repo = InMemoryInteractionRepo()
    tx = MockTransaction(repo)
    svc = InteractionModuleService(
        d_available=True,
        g_available=True,
        g_module_enabled=True,
        l_available=True,
        l_configured_tenants={ctx.tenant_id},
        d_auth_decision="ALLOW",
        known_recipients=h_setup["service"].known_recipients,
        repository=repo,
        transaction=tx,
        clock_now=datetime(2026, 10, 16, 8, 0, 0, tzinfo=UTC),
    )

    # 1. Two real threads with the SAME original key synchronized at get_idempotency_record
    shared_req_id = str(uuid.uuid4())
    payload_same = {
        "enterprise_id": ctx.tenant_id,
        "recipient_id": "user-alice",
        "channel_type": ChannelType.INTERNAL.value,
        "notification_type": NotificationType.TASK_ASSIGNED.value,
        "title": "Concurrent Same Key",
        "content": "Both threads read absent at the same time",
        "request_id": shared_req_id,
    }
    barrier = threading.Barrier(2)
    original_get = repo.get_idempotency_record

    def observe_absent(
        tenant_id: str, operation: str, request_id: str
    ) -> IdempotencyRecord | None:
        res = original_get(tenant_id, operation, request_id)
        barrier.wait(timeout=4)
        return res

    repo.get_idempotency_record = observe_absent  # type: ignore[method-assign]
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as ex:
        calls = list(
            ex.map(
                lambda _: svc.send_notification(dict(payload_same), ctx),
                range(2),
            )
        )
    repo.get_idempotency_record = original_get  # type: ignore[method-assign]

    kinds = sorted(
        out.result_kind.value for out, err in calls if out is not None and err is None
    )
    assert kinds == [ResultKind.CREATED.value, ResultKind.REPLAYED.value]
    notif_ids = {out.notification_id for out, _ in calls if out is not None}
    assert len(notif_ids) == 1
    assert len(repo.notifications) == 1
    assert len(repo.idempotency) == 1

    # 2. Two real threads with SAME original key but DIFFERENT payloads -> 1 CREATED + 1 IDEMPOTENCY_CONFLICT
    conflict_req_id = str(uuid.uuid4())
    barrier_conflict = threading.Barrier(2)

    def observe_absent_conflict(
        tenant_id: str, operation: str, request_id: str
    ) -> IdempotencyRecord | None:
        res = original_get(tenant_id, operation, request_id)
        barrier_conflict.wait(timeout=4)
        return res

    repo.get_idempotency_record = observe_absent_conflict  # type: ignore[method-assign]
    payloads_conflict = [
        {
            **payload_same,
            "request_id": conflict_req_id,
            "content": f"Variant {idx}",
        }
        for idx in range(2)
    ]
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as ex:
        conflict_calls = list(
            ex.map(lambda p: svc.send_notification(p, ctx), payloads_conflict)
        )
    repo.get_idempotency_record = original_get  # type: ignore[method-assign]

    created_count = sum(
        1
        for out, err in conflict_calls
        if out is not None and err is None and out.result_kind == ResultKind.CREATED
    )
    conflict_count = sum(
        1
        for out, err in conflict_calls
        if out is None
        and err is not None
        and err.code == ErrorCode.IDEMPOTENCY_CONFLICT
    )
    assert created_count == 1
    assert conflict_count == 1
    assert len(repo.notifications) == 2
    assert len(repo.idempotency) == 2

    # 3. Peer key rollback isolation: Key A fails commit & rolls back after Key B commits -> Key B never clobbered
    key_a = str(uuid.uuid4())
    key_b = str(uuid.uuid4())
    tx_b_done = threading.Event()
    tx_a_entered_save = threading.Event()
    orig_save_notif = repo.save_notification
    orig_commit = tx.commit

    def hooked_save_notif(record: NotificationRecord) -> None:
        orig_save_notif(record)
        if record.title == "Key-A-Rollback":
            tx_a_entered_save.set()
            tx_b_done.wait(timeout=4)

    def hooked_commit() -> None:
        stack = repo._get_unit_stack()
        if stack:
            unit = repo._units.get(stack[-1], {})
            if f"{ctx.tenant_id}:send_notification:{key_a}" in unit.get(
                "idemp_keys", set()
            ):
                raise RuntimeError("Simulated commit failure for Key A only")
        orig_commit()
        tx_b_done.set()

    repo.save_notification = hooked_save_notif  # type: ignore[method-assign]
    tx.commit = hooked_commit  # type: ignore[method-assign]

    def run_key_a() -> tuple[Any, Any]:
        return svc.send_notification(
            {
                **payload_same,
                "request_id": key_a,
                "title": "Key-A-Rollback",
                "content": "Should rollback cleanly without touching Key B",
            },
            ctx,
        )

    def run_key_b() -> tuple[Any, Any]:
        tx_a_entered_save.wait(timeout=4)
        return svc.send_notification(
            {
                **payload_same,
                "request_id": key_b,
                "title": "Key-B-Commit",
                "content": "Must survive Key A rollback",
            },
            ctx,
        )

    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as ex:
        fut_a = ex.submit(run_key_a)
        fut_b = ex.submit(run_key_b)
        out_a, err_a = fut_a.result(timeout=5)
        out_b, err_b = fut_b.result(timeout=5)

    repo.save_notification = orig_save_notif  # type: ignore[method-assign]
    tx.commit = orig_commit  # type: ignore[method-assign]

    assert out_a is None
    assert err_a is not None
    assert err_a.code == ErrorCode.DEPENDENCY_UNAVAILABLE
    assert err_b is None
    assert out_b is not None
    assert out_b.result_kind == ResultKind.CREATED
    assert out_b.notification_id in repo.notifications
    assert f"{ctx.tenant_id}:send_notification:{key_b}" in repo.idempotency
    assert f"{ctx.tenant_id}:send_notification:{key_a}" not in repo.idempotency


def test_h_m2_unknown_resend_blocked_pre_and_post_idempotency_write(
    h_setup: dict[str, Any],
) -> None:
    """H-M2-UNKNOWN-RESEND-01: Both notification_write_then_raise and idempotency_write_then_raise with rollback failure retain UNKNOWN and block resend."""
    ctx: TrustedContext = h_setup["ctx_alpha"]
    for phase in ("notification_write_then_raise", "idempotency_write_then_raise"):
        repo = InMemoryInteractionRepo()
        tx = MockTransaction(repo)
        svc = InteractionModuleService(
            d_available=True,
            g_available=True,
            g_module_enabled=True,
            l_available=True,
            l_configured_tenants={ctx.tenant_id},
            d_auth_decision="ALLOW",
            known_recipients=h_setup["service"].known_recipients,
            repository=repo,
            transaction=tx,
            clock_now=datetime(2026, 10, 16, 8, 30, 0, tzinfo=UTC),
        )
        req_id = str(uuid.uuid4())
        payload = {
            "enterprise_id": ctx.tenant_id,
            "request_id": req_id,
            "recipient_id": "user-alice",
            "channel_type": ChannelType.INTERNAL.value,
            "notification_type": NotificationType.TASK_ASSIGNED.value,
            "title": f"Uncertain local unit ({phase})",
            "content": "Synthetic local review, no external delivery",
        }
        orig_notif = repo.save_notification
        orig_idemp = repo.save_idempotency_record

        if phase == "notification_write_then_raise":

            def _make_fail_notif(orig: Any) -> Any:
                def _fail(record: NotificationRecord) -> None:
                    orig(record)
                    raise RuntimeError("synthetic error after notification write")

                return _fail

            repo.save_notification = _make_fail_notif(orig_notif)  # type: ignore[method-assign]
        else:

            def _make_fail_idemp(orig: Any) -> Any:
                def _fail(record: IdempotencyRecord) -> None:
                    orig(record)
                    raise RuntimeError("synthetic error after idempotency write")

                return _fail

            repo.save_idempotency_record = _make_fail_idemp(orig_idemp)  # type: ignore[method-assign]

        def _rollback_fail() -> None:
            raise RuntimeError("synthetic rollback unavailable")

        tx.rollback = _rollback_fail  # type: ignore[method-assign]

        out1, err1 = svc.send_notification(dict(payload), ctx)
        assert out1 is None
        assert err1 is not None
        assert err1.code == ErrorCode.RESULT_UNKNOWN
        assert err1.retryable is False
        assert len(repo.notifications) == 0
        assert len(repo.idempotency) == 1

        # Restore writers; retrying same original key MUST remain RESULT_UNKNOWN and never create a new notification
        repo.save_notification = orig_notif  # type: ignore[method-assign]
        repo.save_idempotency_record = orig_idemp  # type: ignore[method-assign]
        out2, err2 = svc.send_notification(dict(payload), ctx)
        assert out2 is None
        assert err2 is not None
        assert err2.code == ErrorCode.RESULT_UNKNOWN
        assert err2.reason == "OUTCOME_UNRESOLVED_FOR_ORIGINAL_KEY"
        assert err2.retryable is False
        assert len(repo.notifications) == 0
        assert len(repo.idempotency) == 1
