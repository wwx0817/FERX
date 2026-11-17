"""Module H (interaction) service layer and 7-step evaluation pipeline.

Phase P1 / Milestone M1:
- send_notification: idempotency replay, channel status degradation, persistence
- query_notifications: deterministic pagination, multi-tenant isolation, FOUND vs NO_RECORD
- get_workbench_summary: soft dependency degradation, MEASURED vs UNAVAILABLE (never fakes 0)
- get_management_dashboard: role boundary enforcement, cross-module aggregation
- get_channel_status: honest channel readiness (WECHAT_MINIPROGRAM blocked in P1)
"""

import hashlib
import json
import threading
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from pydantic import ValidationError

from ferx.modules.interaction.models import (
    IdempotencyRecord,
    NotificationRecord,
)
from ferx.modules.interaction.repository import (
    InteractionRepositoryPort,
    TransactionPort,
)
from ferx.modules.interaction.types import (
    ChannelAvailability,
    ChannelStatusItem,
    ChannelType,
    DeliveryStatus,
    ErrorCode,
    ErrorEnvelope,
    FieldCount,
    FieldData,
    FieldItems,
    FieldSnapshot,
    FieldStatus,
    GetChannelStatusInput,
    GetChannelStatusOutput,
    GetManagementDashboardInput,
    GetManagementDashboardOutput,
    GetWorkbenchSummaryInput,
    GetWorkbenchSummaryOutput,
    ManagementDashboard,
    NotificationItem,
    QueryNotificationsInput,
    QueryNotificationsOutput,
    QueryStatus,
    ResultKind,
    SendNotificationInput,
    SendNotificationOutput,
    TrustedContext,
    WorkbenchSummary,
    make_error_envelope,
)
from ferx.modules.interaction.validation import (
    filter_sensitive_metadata,
    is_valid_uuidv4,
    validate_content,
    validate_pagination,
    validate_payload_size,
    validate_title,
)


def _compute_canonical_digest(
    tenant_id: str,
    principal_id: str,
    operation: str,
    recipient_id: str,
    channel_type: str,
    notification_type: str,
    title: str,
    content: str,
    related_task_id: str | None,
    metadata: dict[str, Any] | None,
) -> str:
    """Compute SHA-256 digest of sorted canonical JSON representation.

    Excludes volatile fields such as request_id, trace_id, or enterprise_id declaration.
    """
    clean_meta = filter_sensitive_metadata(metadata)
    canonical_dict = {
        "tenant_id": tenant_id,
        "principal_id": principal_id,
        "operation": operation,
        "recipient_id": recipient_id,
        "channel_type": str(channel_type),
        "notification_type": str(notification_type),
        "title": title,
        "content": content,
        "related_task_id": related_task_id if related_task_id is not None else "null",
        "metadata": clean_meta if clean_meta is not None else "null",
    }
    canonical_json = json.dumps(
        canonical_dict, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    )
    return hashlib.sha256(canonical_json.encode("utf-8")).hexdigest()


class KnownRecipientRecord:
    def __init__(self, recipient_id: str, tenant_id: str) -> None:
        self.recipient_id = recipient_id
        self.tenant_id = tenant_id


class KnownRoleRecord:
    def __init__(self, role_id: str, department_id: str, tenant_id: str) -> None:
        self.role_id = role_id
        self.department_id = department_id
        self.tenant_id = tenant_id


_REPO_KEY_LOCKS_GUARD = threading.Lock()
_REPO_KEY_LOCKS: dict[tuple[int, str, str, str], threading.RLock] = {}


class InteractionModuleService:
    """Core service for Module H operations following the canonical 7-step evaluation order."""

    def __init__(
        self,
        d_available: bool = False,
        g_available: bool = False,
        g_module_enabled: bool = False,
        l_available: bool = False,
        l_configured_tenants: set[str] | None = None,
        d_auth_decision: str
        | None = None,  # Explicit ALLOW required; None defaults to UNAVAILABLE
        d_decision_callback: Callable[[TrustedContext, str, str], str] | None = None,
        j_available: bool = False,
        c_available: bool = False,
        f_available: bool = False,
        k_available: bool = False,
        known_recipients: dict[str, KnownRecipientRecord] | None = None,
        known_roles: dict[str, KnownRoleRecord] | None = None,
        known_related_tasks: dict[str, tuple[str, str]]
        | None = None,  # task_id -> (tenant_id, module)
        external_channels_connected: dict[str, bool] | None = None,
        repository: InteractionRepositoryPort | None = None,
        transaction: TransactionPort | None = None,
        clock_now: datetime | None = None,
        department_progress_provider: Callable[[str, str], list[dict[str, Any]] | None]
        | list[dict[str, Any]]
        | None = None,
        incident_summary_provider: Callable[[str, str], dict[str, Any] | None]
        | dict[str, Any]
        | None = None,
        system_health_provider: Callable[[str], dict[str, Any] | None]
        | dict[str, Any]
        | None = None,
        pending_tasks_provider: Callable[[str, str], int | None] | int | None = None,
        pending_approvals_provider: Callable[[str, str], int | None]
        | int
        | None = None,
        system_status_provider: Callable[[str], str | None] | str | None = None,
    ) -> None:
        self.d_available = d_available
        self.g_available = g_available
        self.g_module_enabled = g_module_enabled
        self.l_available = l_available
        self.l_configured_tenants = (
            l_configured_tenants if l_configured_tenants is not None else set()
        )
        self.d_auth_decision = d_auth_decision
        self.d_decision_callback = d_decision_callback
        self.j_available = j_available
        self.c_available = c_available
        self.f_available = f_available
        self.k_available = k_available
        self.known_recipients = known_recipients or {}
        self.known_roles = known_roles or {}
        self.known_related_tasks = known_related_tasks or {}
        self.external_channels_connected = external_channels_connected or {}
        self.repository = repository
        self.transaction = transaction
        self.clock_now = clock_now or datetime.now(UTC)
        self.department_progress_provider = department_progress_provider
        self.incident_summary_provider = incident_summary_provider
        self.system_health_provider = system_health_provider
        self.pending_tasks_provider = pending_tasks_provider
        self.pending_approvals_provider = pending_approvals_provider
        self.system_status_provider = system_status_provider

    def _get_key_lock(
        self, tenant_id: str, operation: str, request_id: str
    ) -> threading.RLock:
        repo_id = id(self.repository) if self.repository is not None else id(self)
        key = (repo_id, tenant_id, operation, request_id)
        with _REPO_KEY_LOCKS_GUARD:
            lock = _REPO_KEY_LOCKS.get(key)
            if lock is None:
                lock = threading.RLock()
                _REPO_KEY_LOCKS[key] = lock
            return lock

    def _peek_idempotency_record(
        self, tenant_id: str, operation: str, request_id: str
    ) -> IdempotencyRecord | None:
        assert self.repository is not None
        peek_fn = getattr(self.repository, "peek_idempotency_record", None)
        if callable(peek_fn):
            rec: IdempotencyRecord | None = peek_fn(
                tenant_id=tenant_id,
                operation=operation,
                request_id=request_id,
            )
            return rec
        cls_get = getattr(type(self.repository), "get_idempotency_record", None)
        if callable(cls_get):
            res: IdempotencyRecord | None = cls_get(
                self.repository,
                tenant_id=tenant_id,
                operation=operation,
                request_id=request_id,
            )
            return res
        return self.repository.get_idempotency_record(
            tenant_id=tenant_id,
            operation=operation,
            request_id=request_id,
        )

    def _resolve_existing_idempotency(
        self,
        context: TrustedContext,
        recipient_id: str,
        digest: str,
        idemp_rec: IdempotencyRecord,
        trace_id: str,
    ) -> tuple[SendNotificationOutput | None, ErrorEnvelope | None]:
        assert self.repository is not None
        # Same-key replay/read: always re-check current D authorization first!
        auth_recheck = self._check_d_authorization(
            context, "h.notification.send", recipient_id, trace_id
        )
        if auth_recheck:
            return None, auth_recheck
        if idemp_rec.payload_digest != digest:
            return None, make_error_envelope(
                code=ErrorCode.IDEMPOTENCY_CONFLICT,
                trace_id=trace_id,
            )

        outcome_state = idemp_rec.response_payload.get("outcome_state", "COMPLETED")
        recorded_notif_id = idemp_rec.response_payload.get("notification_id")
        existing_notif = (
            self.repository.get_notification(context.tenant_id, str(recorded_notif_id))
            if recorded_notif_id is not None
            else None
        )
        if outcome_state != "COMPLETED" or existing_notif is None:
            return None, make_error_envelope(
                code=ErrorCode.RESULT_UNKNOWN,
                reason="OUTCOME_UNRESOLVED_FOR_ORIGINAL_KEY",
                dependency="H",
                field="request_id",
                trace_id=trace_id,
                retryable=False,
            )

        return SendNotificationOutput(
            result_kind=ResultKind.REPLAYED,
            notification_id=existing_notif.id,
            delivery_status=DeliveryStatus(existing_notif.delivery_status),
            created_at=idemp_rec.response_payload["created_at"],
        ), None

    def _generate_trace_id(self) -> str:
        return f"trace-{uuid.uuid4()}"

    def _check_system_prerequisites(
        self,
        enterprise_id: str,
        context: TrustedContext | None,
        trace_id: str,
    ) -> ErrorEnvelope | None:
        """Evaluate Steps 2-4: Context & Tenant, Module G switch, Instance L config."""
        # Step 2: Context & Tenant match
        if context is None:
            return make_error_envelope(
                code=ErrorCode.UNAUTHENTICATED,
                trace_id=trace_id,
            )
        if not self.d_available:
            return make_error_envelope(
                code=ErrorCode.DEPENDENCY_UNAVAILABLE,
                dependency="D",
                trace_id=trace_id,
            )
        if enterprise_id != context.tenant_id:
            return make_error_envelope(
                code=ErrorCode.PERMISSION_DENIED,
                field="enterprise_id",
                trace_id=trace_id,
            )

        # Step 3: Module G switch
        if not self.g_available:
            return make_error_envelope(
                code=ErrorCode.DEPENDENCY_UNAVAILABLE,
                dependency="G",
                trace_id=trace_id,
            )
        if not self.g_module_enabled:
            return make_error_envelope(
                code=ErrorCode.MODULE_DISABLED,
                dependency="G",
                trace_id=trace_id,
            )

        # Step 4: Instance L configuration
        if not self.l_available:
            return make_error_envelope(
                code=ErrorCode.DEPENDENCY_UNAVAILABLE,
                dependency="L",
                trace_id=trace_id,
            )
        if context.tenant_id not in self.l_configured_tenants:
            return make_error_envelope(
                code=ErrorCode.CONFIG_MISSING,
                dependency="L",
                trace_id=trace_id,
            )

        return None

    def _check_d_authorization(
        self,
        context: TrustedContext,
        action: str,
        resource: str,
        trace_id: str,
    ) -> ErrorEnvelope | None:
        """Evaluate Step 6 D authorization with strict default-deny."""
        if not self.d_available:
            return make_error_envelope(
                code=ErrorCode.DEPENDENCY_UNAVAILABLE,
                dependency="D",
                trace_id=trace_id,
            )

        decision: str | None = None
        if self.d_decision_callback is not None:
            try:
                decision = self.d_decision_callback(context, action, resource)
            except Exception:  # noqa: BLE001
                return make_error_envelope(
                    code=ErrorCode.DEPENDENCY_UNAVAILABLE,
                    dependency="D",
                    trace_id=trace_id,
                )
        else:
            decision = self.d_auth_decision

        if decision == "ALLOW":
            return None
        if decision == "DENY":
            return make_error_envelope(
                code=ErrorCode.PERMISSION_DENIED,
                trace_id=trace_id,
            )

        # Explicit ALLOW required: None, UNKNOWN, or unexpected values default to UNAVAILABLE
        return make_error_envelope(
            code=ErrorCode.DEPENDENCY_UNAVAILABLE,
            dependency="D",
            trace_id=trace_id,
        )

    # ---------------------------------------------------------------------------
    # Operation 1: send_notification
    # ---------------------------------------------------------------------------

    def send_notification(
        self,
        raw_data: dict[str, Any],
        context: TrustedContext | None,
    ) -> tuple[SendNotificationOutput | None, ErrorEnvelope | None]:
        trace_id = self._generate_trace_id()

        # Step 1: Input size & validation
        size_ok, size_err = validate_payload_size(raw_data, trace_id)
        if not size_ok and size_err:
            return None, size_err

        if not isinstance(raw_data, dict):
            return None, make_error_envelope(
                code=ErrorCode.VALIDATION_FAILED,
                reason="INVALID_INPUT_TYPE",
                trace_id=trace_id,
            )

        req_id = raw_data.get("request_id")
        if not is_valid_uuidv4(req_id):
            return None, make_error_envelope(
                code=ErrorCode.VALIDATION_FAILED,
                reason="REQUEST_ID_INVALID",
                field="request_id",
                trace_id=trace_id,
            )

        valid_title, clean_title, title_err = validate_title(
            raw_data.get("title"), trace_id
        )
        if not valid_title and title_err:
            return None, title_err

        valid_cnt, clean_cnt, cnt_err = validate_content(
            raw_data.get("content"), trace_id
        )
        if not valid_cnt and cnt_err:
            return None, cnt_err

        try:
            inp = SendNotificationInput.model_validate(raw_data)
        except ValidationError:
            return None, make_error_envelope(
                code=ErrorCode.VALIDATION_FAILED,
                reason="SCHEMA_VALIDATION_ERROR",
                trace_id=trace_id,
            )

        # Steps 2-4: Prerequisites
        sys_err = self._check_system_prerequisites(inp.enterprise_id, context, trace_id)
        if sys_err:
            return None, sys_err
        assert context is not None

        # Step 6: Object resolution & Authorization
        # Recipient resolution
        rec = self.known_recipients.get(inp.recipient_id)
        if rec is None or rec.tenant_id != context.tenant_id:
            return None, make_error_envelope(
                code=ErrorCode.RESOURCE_NOT_VISIBLE,
                field="recipient_id",
                trace_id=trace_id,
            )

        # Related task ID resolution (OPEN-H-09: never silently drop related_task_id!)
        if inp.related_task_id is not None:
            if not self.c_available and not self.k_available:
                return None, make_error_envelope(
                    code=ErrorCode.DEPENDENCY_UNAVAILABLE,
                    dependency="C",
                    field="related_task_id",
                    trace_id=trace_id,
                )
            task_info = self.known_related_tasks.get(inp.related_task_id)
            if task_info is None or task_info[0] != context.tenant_id:
                return None, make_error_envelope(
                    code=ErrorCode.RESOURCE_NOT_VISIBLE,
                    field="related_task_id",
                    trace_id=trace_id,
                )

        # D authorization check
        auth_err = self._check_d_authorization(
            context, "h.notification.send", inp.recipient_id, trace_id
        )
        if auth_err:
            return None, auth_err

        # Digest computation
        digest = _compute_canonical_digest(
            tenant_id=context.tenant_id,
            principal_id=context.principal_id,
            operation="send_notification",
            recipient_id=inp.recipient_id,
            channel_type=inp.channel_type,
            notification_type=inp.notification_type,
            title=clean_title,
            content=clean_cnt,
            related_task_id=inp.related_task_id,
            metadata=inp.metadata,
        )

        # Idempotency and persistence check
        if self.repository is not None:
            try:
                idemp_rec = self.repository.get_idempotency_record(
                    tenant_id=context.tenant_id,
                    operation="send_notification",
                    request_id=inp.request_id,
                )
            except Exception:  # noqa: BLE001
                return None, make_error_envelope(
                    code=ErrorCode.DEPENDENCY_UNAVAILABLE,
                    dependency="H",
                    trace_id=trace_id,
                    retryable=True,
                )

            if idemp_rec is not None:
                return self._resolve_existing_idempotency(
                    context=context,
                    recipient_id=inp.recipient_id,
                    digest=digest,
                    idemp_rec=idemp_rec,
                    trace_id=trace_id,
                )

            key_lock = self._get_key_lock(
                context.tenant_id, "send_notification", inp.request_id
            )
            with key_lock:
                try:
                    locked_idemp_rec = self._peek_idempotency_record(
                        tenant_id=context.tenant_id,
                        operation="send_notification",
                        request_id=inp.request_id,
                    )
                except Exception:  # noqa: BLE001
                    return None, make_error_envelope(
                        code=ErrorCode.DEPENDENCY_UNAVAILABLE,
                        dependency="H",
                        trace_id=trace_id,
                        retryable=True,
                    )

                if locked_idemp_rec is not None:
                    return self._resolve_existing_idempotency(
                        context=context,
                        recipient_id=inp.recipient_id,
                        digest=digest,
                        idemp_rec=locked_idemp_rec,
                        trace_id=trace_id,
                    )

                # Determine delivery status (H-M2-CHANNEL-RECEIPT-01 & SR-H-05):
                # In P1, external gateways are not connected and have no delivery receipt;
                # external_channels_connected indicates configuration only, never delivery completion.
                # Only INTERNAL local persistence completes delivery as DELIVERED.
                if inp.channel_type == ChannelType.INTERNAL:
                    status = DeliveryStatus.DELIVERED
                else:
                    status = DeliveryStatus.CHANNEL_NOT_CONNECTED

                notif_id = str(uuid.uuid4())
                created_at_str = self.clock_now.strftime("%Y-%m-%dT%H:%M:%SZ")

                notif_record = NotificationRecord(
                    id=notif_id,
                    tenant_id=context.tenant_id,
                    recipient_id=inp.recipient_id,
                    channel_type=inp.channel_type,
                    notification_type=inp.notification_type,
                    title=clean_title,
                    content=clean_cnt,
                    delivery_status=status,
                    related_task_id=inp.related_task_id,
                    metadata_json=filter_sensitive_metadata(inp.metadata),
                    revision=1,
                    created_at=self.clock_now,
                )
                out_payload = {
                    "notification_id": notif_id,
                    "delivery_status": status,
                    "created_at": created_at_str,
                    "outcome_state": "COMPLETED",
                }
                idemp_record = IdempotencyRecord(
                    id=str(uuid.uuid4()),
                    tenant_id=context.tenant_id,
                    operation="send_notification",
                    request_id=inp.request_id,
                    payload_digest=digest,
                    response_payload=out_payload,
                    created_at=self.clock_now,
                )
                unit_token: Any = None
                begin_fn = getattr(self.repository, "begin_unit", None)
                if callable(begin_fn):
                    unit_token = begin_fn()
                try:
                    self.repository.save_notification(notif_record)
                    self.repository.save_idempotency_record(idemp_record)
                    if self.transaction is not None:
                        self.transaction.commit()
                    commit_fn = getattr(self.repository, "commit_unit", None)
                    if callable(commit_fn):
                        try:
                            commit_fn(unit_token)
                        except TypeError:
                            commit_fn()
                except Exception:  # noqa: BLE001
                    rollback_ok = True
                    if self.transaction is not None:
                        try:
                            self.transaction.rollback()
                        except Exception:  # noqa: BLE001
                            rollback_ok = False
                    if rollback_ok:
                        rollback_fn = getattr(self.repository, "rollback_unit", None)
                        if callable(rollback_fn):
                            try:
                                rollback_fn(unit_token)
                            except TypeError:
                                rollback_fn()
                        return None, make_error_envelope(
                            code=ErrorCode.DEPENDENCY_UNAVAILABLE,
                            dependency="H",
                            trace_id=trace_id,
                            retryable=True,
                        )
                    idemp_record.response_payload["outcome_state"] = "UNKNOWN"
                    mark_unknown_fn = getattr(
                        self.repository, "mark_unit_unknown", None
                    )
                    if callable(mark_unknown_fn):
                        try:
                            mark_unknown_fn(
                                tenant_id=context.tenant_id,
                                operation="send_notification",
                                request_id=inp.request_id,
                                notification_id=notif_id,
                                unit_token=unit_token,
                                record=idemp_record,
                            )
                        except TypeError:
                            try:
                                mark_unknown_fn(
                                    tenant_id=context.tenant_id,
                                    operation="send_notification",
                                    request_id=inp.request_id,
                                    notification_id=notif_id,
                                    unit_token=unit_token,
                                )
                            except TypeError:
                                mark_unknown_fn(
                                    tenant_id=context.tenant_id,
                                    operation="send_notification",
                                    request_id=inp.request_id,
                                    notification_id=notif_id,
                                )
                    try:
                        if (
                            self._peek_idempotency_record(
                                tenant_id=context.tenant_id,
                                operation="send_notification",
                                request_id=inp.request_id,
                            )
                            is None
                        ):
                            cls_save = getattr(
                                type(self.repository), "save_idempotency_record", None
                            )
                            if callable(cls_save):
                                cls_save(self.repository, idemp_record)
                            else:
                                self.repository.save_idempotency_record(idemp_record)
                    except Exception:  # noqa: BLE001, S110
                        pass
                    return None, make_error_envelope(
                        code=ErrorCode.RESULT_UNKNOWN,
                        reason="TRANSACTION_ROLLBACK_FAILED_OUTCOME_UNKNOWN",
                        dependency="H",
                        field="request_id",
                        trace_id=trace_id,
                        retryable=False,
                    )

                return SendNotificationOutput(
                    result_kind=ResultKind.CREATED,
                    notification_id=notif_id,
                    delivery_status=status,
                    created_at=created_at_str,
                ), None

        # S1 non-persistent slice without repository returns CAPABILITY_UNAVAILABLE
        return None, make_error_envelope(
            code=ErrorCode.CAPABILITY_UNAVAILABLE,
            reason="PERSISTENCE_NOT_ADMITTED",
            trace_id=trace_id,
        )

    # ---------------------------------------------------------------------------
    # Operation 2: query_notifications
    # ---------------------------------------------------------------------------

    def query_notifications(
        self,
        raw_data: dict[str, Any],
        context: TrustedContext | None,
    ) -> tuple[QueryNotificationsOutput | None, ErrorEnvelope | None]:
        trace_id = self._generate_trace_id()

        # Step 1: Input validation
        size_ok, size_err = validate_payload_size(raw_data, trace_id)
        if not size_ok and size_err:
            return None, size_err

        if not isinstance(raw_data, dict):
            return None, make_error_envelope(
                code=ErrorCode.VALIDATION_FAILED,
                reason="INVALID_INPUT_TYPE",
                trace_id=trace_id,
            )

        limit_val, offset_val, pag_err = validate_pagination(
            raw_data.get("limit"), raw_data.get("offset"), trace_id
        )
        if pag_err:
            return None, pag_err

        try:
            inp = QueryNotificationsInput.model_validate(raw_data)
        except ValidationError:
            return None, make_error_envelope(
                code=ErrorCode.VALIDATION_FAILED,
                reason="SCHEMA_VALIDATION_ERROR",
                trace_id=trace_id,
            )

        # Steps 2-4: Prerequisites
        sys_err = self._check_system_prerequisites(inp.enterprise_id, context, trace_id)
        if sys_err:
            return None, sys_err
        assert context is not None

        # Effective recipient defaults to caller
        effective_recipient = inp.recipient_id or context.principal_id

        # Non-caller query requires management / administrative permission
        if effective_recipient != context.principal_id:
            auth_query_other = self._check_d_authorization(
                context, "h.notification.query_others", effective_recipient, trace_id
            )
            if auth_query_other:
                return None, auth_query_other

        # Check D authorization
        auth_err = self._check_d_authorization(
            context, "h.notification.query", effective_recipient, trace_id
        )
        if auth_err:
            return None, auth_err

        # Query persistence if repository is provided
        if self.repository is not None:
            try:
                records, total = self.repository.query_notifications(
                    tenant_id=context.tenant_id,
                    recipient_id=effective_recipient,
                    channel_type=inp.channel_type,
                    notification_type=inp.notification_type,
                    status=inp.status,
                    limit=limit_val,
                    offset=offset_val,
                )
            except Exception:  # noqa: BLE001
                return None, make_error_envelope(
                    code=ErrorCode.DEPENDENCY_UNAVAILABLE,
                    dependency="H",
                    trace_id=trace_id,
                    retryable=True,
                )
            if not records:
                return QueryNotificationsOutput(
                    status=QueryStatus.NO_RECORD,
                    items=[],
                    total_count=0,
                ), None

            items = [
                NotificationItem(
                    notification_id=r.id,
                    recipient_id=r.recipient_id,
                    channel_type=r.channel_type,
                    notification_type=r.notification_type,
                    title=r.title,
                    delivery_status=r.delivery_status,
                    created_at=r.created_at.strftime("%Y-%m-%dT%H:%M:%SZ"),
                    related_task_id=r.related_task_id,
                )
                for r in records
            ]
            return QueryNotificationsOutput(
                status=QueryStatus.FOUND,
                items=items,
                total_count=total,
            ), None

        # S1 non-persistent fallback (no records found)
        return QueryNotificationsOutput(
            status=QueryStatus.NO_RECORD,
            items=[],
            total_count=0,
        ), None

    # ---------------------------------------------------------------------------
    # Operation 3: get_workbench_summary
    # ---------------------------------------------------------------------------

    def get_workbench_summary(
        self,
        raw_data: dict[str, Any],
        context: TrustedContext | None,
    ) -> tuple[GetWorkbenchSummaryOutput | None, ErrorEnvelope | None]:
        trace_id = self._generate_trace_id()

        size_ok, size_err = validate_payload_size(raw_data, trace_id)
        if not size_ok and size_err:
            return None, size_err

        try:
            inp = GetWorkbenchSummaryInput.model_validate(raw_data)
        except ValidationError:
            return None, make_error_envelope(
                code=ErrorCode.VALIDATION_FAILED,
                reason="SCHEMA_VALIDATION_ERROR",
                trace_id=trace_id,
            )

        sys_err = self._check_system_prerequisites(inp.enterprise_id, context, trace_id)
        if sys_err:
            return None, sys_err
        assert context is not None

        # Role and department resolution via J (concealment principle)
        role = self.known_roles.get(inp.role_id)
        if role is None or role.tenant_id != context.tenant_id:
            return None, make_error_envelope(
                code=ErrorCode.RESOURCE_NOT_VISIBLE,
                field="role_id",
                trace_id=trace_id,
            )
        if role.department_id != inp.department_id:
            return None, make_error_envelope(
                code=ErrorCode.VALIDATION_FAILED,
                reason="ROLE_DEPARTMENT_MISMATCH",
                field="department_id",
                trace_id=trace_id,
            )

        # D authorization check
        auth_err = self._check_d_authorization(
            context, "h.workbench.view", inp.role_id, trace_id
        )
        if auth_err:
            return None, auth_err

        # Gather soft dependency counts with exception and type safety (SR-H-01, SR-H-04)
        if self.j_available and self.pending_tasks_provider is not None:
            try:
                tasks_count = (
                    self.pending_tasks_provider(context.tenant_id, inp.role_id)
                    if callable(self.pending_tasks_provider)
                    else self.pending_tasks_provider
                )
                if (
                    tasks_count is not None
                    and isinstance(tasks_count, int)
                    and not isinstance(tasks_count, bool)
                    and tasks_count >= 0
                ):
                    pending_tasks = FieldCount(
                        status=FieldStatus.MEASURED, count=tasks_count
                    )
                else:
                    pending_tasks = FieldCount(
                        status=FieldStatus.UNAVAILABLE, count=None
                    )
            except TimeoutError:
                pending_tasks = FieldCount(status=FieldStatus.TIMEOUT, count=None)
            except Exception:  # noqa: BLE001
                pending_tasks = FieldCount(status=FieldStatus.UNAVAILABLE, count=None)
        else:
            pending_tasks = FieldCount(status=FieldStatus.UNAVAILABLE, count=None)

        if self.c_available and self.pending_approvals_provider is not None:
            try:
                approvals_count = (
                    self.pending_approvals_provider(context.tenant_id, inp.role_id)
                    if callable(self.pending_approvals_provider)
                    else self.pending_approvals_provider
                )
                if (
                    approvals_count is not None
                    and isinstance(approvals_count, int)
                    and not isinstance(approvals_count, bool)
                    and approvals_count >= 0
                ):
                    pending_approvals = FieldCount(
                        status=FieldStatus.MEASURED, count=approvals_count
                    )
                else:
                    pending_approvals = FieldCount(
                        status=FieldStatus.UNAVAILABLE, count=None
                    )
            except TimeoutError:
                pending_approvals = FieldCount(status=FieldStatus.TIMEOUT, count=None)
            except Exception:  # noqa: BLE001
                pending_approvals = FieldCount(
                    status=FieldStatus.UNAVAILABLE, count=None
                )
        else:
            pending_approvals = FieldCount(status=FieldStatus.UNAVAILABLE, count=None)

        try:
            unread_count = (
                self.repository.count_unread_notifications(
                    context.tenant_id, context.principal_id
                )
                if self.repository is not None
                else None
            )
            if (
                unread_count is not None
                and isinstance(unread_count, int)
                and not isinstance(unread_count, bool)
                and unread_count >= 0
            ):
                unread_notifications = FieldCount(
                    status=FieldStatus.MEASURED, count=unread_count
                )
            else:
                unread_notifications = FieldCount(
                    status=FieldStatus.UNAVAILABLE, count=None
                )
        except Exception:  # noqa: BLE001
            unread_notifications = FieldCount(
                status=FieldStatus.UNAVAILABLE, count=None
            )

        if self.f_available and self.system_status_provider is not None:
            try:
                sys_snap = (
                    self.system_status_provider(context.tenant_id)
                    if callable(self.system_status_provider)
                    else self.system_status_provider
                )
                if isinstance(sys_snap, str) and len(sys_snap.strip()) > 0:
                    system_status = FieldSnapshot(
                        status=FieldStatus.MEASURED, snapshot=sys_snap
                    )
                else:
                    system_status = FieldSnapshot(
                        status=FieldStatus.UNAVAILABLE, snapshot=None
                    )
            except TimeoutError:
                system_status = FieldSnapshot(status=FieldStatus.TIMEOUT, snapshot=None)
            except Exception:  # noqa: BLE001
                system_status = FieldSnapshot(
                    status=FieldStatus.UNAVAILABLE, snapshot=None
                )
        else:
            system_status = FieldSnapshot(status=FieldStatus.UNAVAILABLE, snapshot=None)

        summary = WorkbenchSummary(
            role_id=inp.role_id,
            pending_tasks=pending_tasks,
            pending_approvals=pending_approvals,
            unread_notifications=unread_notifications,
            system_status_snapshot=system_status,
        )

        return GetWorkbenchSummaryOutput(
            status=QueryStatus.FOUND,
            summary=summary,
        ), None

    # ---------------------------------------------------------------------------
    # Operation 4: get_management_dashboard
    # ---------------------------------------------------------------------------

    def get_management_dashboard(
        self,
        raw_data: dict[str, Any],
        context: TrustedContext | None,
    ) -> tuple[GetManagementDashboardOutput | None, ErrorEnvelope | None]:
        trace_id = self._generate_trace_id()

        size_ok, size_err = validate_payload_size(raw_data, trace_id)
        if not size_ok and size_err:
            return None, size_err

        try:
            inp = GetManagementDashboardInput.model_validate(raw_data)
        except ValidationError:
            return None, make_error_envelope(
                code=ErrorCode.VALIDATION_FAILED,
                reason="SCHEMA_VALIDATION_ERROR",
                trace_id=trace_id,
            )

        sys_err = self._check_system_prerequisites(inp.enterprise_id, context, trace_id)
        if sys_err:
            return None, sys_err
        assert context is not None

        # Dashboard requires management role authority (OPEN-H-02)
        has_mgmt_role = any(
            str(r).lower() in ("admin", "manager", "platform_admin")
            for r in context.roles
        )
        if not has_mgmt_role and not context.is_platform_admin:
            return None, make_error_envelope(
                code=ErrorCode.PERMISSION_DENIED,
                reason="MANAGEMENT_ROLE_REQUIRED",
                field="roles",
                trace_id=trace_id,
            )

        auth_err = self._check_d_authorization(
            context, "h.dashboard.view", inp.view_scope, trace_id
        )
        if auth_err:
            return None, auth_err

        if self.j_available and self.department_progress_provider is not None:
            try:
                prog_items = (
                    self.department_progress_provider(
                        context.tenant_id, inp.view_scope.value
                    )
                    if callable(self.department_progress_provider)
                    else self.department_progress_provider
                )
                if isinstance(prog_items, list) and all(
                    isinstance(item, dict) for item in prog_items
                ):
                    dept_prog = FieldItems(
                        status=FieldStatus.MEASURED, items=prog_items
                    )
                else:
                    dept_prog = FieldItems(status=FieldStatus.UNAVAILABLE, items=None)
            except TimeoutError:
                dept_prog = FieldItems(status=FieldStatus.TIMEOUT, items=None)
            except Exception:  # noqa: BLE001
                dept_prog = FieldItems(status=FieldStatus.UNAVAILABLE, items=None)
        else:
            dept_prog = FieldItems(status=FieldStatus.UNAVAILABLE, items=None)

        if self.k_available and self.incident_summary_provider is not None:
            try:
                inc_data = (
                    self.incident_summary_provider(
                        context.tenant_id, inp.view_scope.value
                    )
                    if callable(self.incident_summary_provider)
                    else self.incident_summary_provider
                )
                if isinstance(inc_data, dict):
                    inc_summary = FieldData(status=FieldStatus.MEASURED, data=inc_data)
                else:
                    inc_summary = FieldData(status=FieldStatus.UNAVAILABLE, data=None)
            except TimeoutError:
                inc_summary = FieldData(status=FieldStatus.TIMEOUT, data=None)
            except Exception:  # noqa: BLE001
                inc_summary = FieldData(status=FieldStatus.UNAVAILABLE, data=None)
        else:
            inc_summary = FieldData(status=FieldStatus.UNAVAILABLE, data=None)

        if self.f_available and self.system_health_provider is not None:
            try:
                health_data = (
                    self.system_health_provider(context.tenant_id)
                    if callable(self.system_health_provider)
                    else self.system_health_provider
                )
                if isinstance(health_data, dict):
                    sys_health = FieldData(
                        status=FieldStatus.MEASURED, data=health_data
                    )
                else:
                    sys_health = FieldData(status=FieldStatus.UNAVAILABLE, data=None)
            except TimeoutError:
                sys_health = FieldData(status=FieldStatus.TIMEOUT, data=None)
            except Exception:  # noqa: BLE001
                sys_health = FieldData(status=FieldStatus.UNAVAILABLE, data=None)
        else:
            sys_health = FieldData(status=FieldStatus.UNAVAILABLE, data=None)

        dashboard = ManagementDashboard(
            tenant_id=context.tenant_id,
            view_scope=inp.view_scope,
            department_progress=dept_prog,
            incident_summary=inc_summary,
            system_health=sys_health,
        )

        return GetManagementDashboardOutput(
            status=QueryStatus.FOUND,
            dashboard=dashboard,
        ), None

    # ---------------------------------------------------------------------------
    # Operation 5: get_channel_status
    # ---------------------------------------------------------------------------

    def get_channel_status(
        self,
        raw_data: dict[str, Any] | GetChannelStatusInput,
        context: TrustedContext | None,
    ) -> tuple[GetChannelStatusOutput | None, ErrorEnvelope | None]:
        trace_id = self._generate_trace_id()

        size_ok, size_err = validate_payload_size(raw_data, trace_id)
        if not size_ok and size_err:
            return None, size_err

        try:
            inp = GetChannelStatusInput.model_validate(raw_data)
        except ValidationError:
            return None, make_error_envelope(
                code=ErrorCode.VALIDATION_FAILED,
                reason="SCHEMA_VALIDATION_ERROR",
                trace_id=trace_id,
            )

        sys_err = self._check_system_prerequisites(inp.enterprise_id, context, trace_id)
        if sys_err:
            return None, sys_err
        assert context is not None

        auth_err = self._check_d_authorization(
            context, "h.channel.status", inp.enterprise_id, trace_id
        )
        if auth_err:
            return None, auth_err

        def _ext_avail(ch: ChannelType) -> ChannelAvailability:
            return (
                ChannelAvailability.CONFIGURED
                if bool(self.external_channels_connected.get(ch, False))
                else ChannelAvailability.NOT_CONNECTED
            )

        # Channel availability definitions (requirement 66: WECHAT_MINIPROGRAM UNAVAILABLE in P1)
        all_channels = [
            ChannelStatusItem(
                channel_type=ChannelType.INTERNAL,
                availability=ChannelAvailability.CONFIGURED,
                readiness_note="Internal site notifications operational.",
            ),
            ChannelStatusItem(
                channel_type=ChannelType.WECHAT_MINIPROGRAM,
                availability=ChannelAvailability.UNAVAILABLE,
                readiness_note="WeChat Mini-Program qualifications not admitted in P1; remains blocked.",
            ),
            ChannelStatusItem(
                channel_type=ChannelType.WECHAT_OFFICIAL,
                availability=_ext_avail(ChannelType.WECHAT_OFFICIAL),
                readiness_note="External official account connector status.",
            ),
            ChannelStatusItem(
                channel_type=ChannelType.SMS,
                availability=_ext_avail(ChannelType.SMS),
                readiness_note="SMS gateway status.",
            ),
            ChannelStatusItem(
                channel_type=ChannelType.EMAIL,
                availability=_ext_avail(ChannelType.EMAIL),
                readiness_note="SMTP / transactional mail service status.",
            ),
        ]

        if inp.channel_type is not None:
            filtered = [c for c in all_channels if c.channel_type == inp.channel_type]
            return GetChannelStatusOutput(channels=filtered), None

        return GetChannelStatusOutput(channels=all_channels), None
