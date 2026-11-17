"""Departments application service implementation for Module J."""

from __future__ import annotations

import inspect
import json
from dataclasses import replace
from enum import Enum

from ferx.modules.departments.c_task_adapter import (
    ProviderShapeError,
    RepositoryMemberPort,
    member_set_digest,
)
from ferx.modules.departments.c_task_join import (
    CVisibleTaskPort,
    TallyStatus,
    TaskFilter,
    tally_department_tasks,
)
from ferx.modules.departments.repository import (
    BSessionProviderPort,
    CApprovalProviderPort,
    DAuthProviderPort,
    DepartmentsRepositoryPort,
    FHealthProviderPort,
    GModuleSwitchPort,
    LEnterpriseConfigPort,
    TransactionPort,
)
from ferx.modules.departments.types import (
    AgentMode,
    AgentProfile,
    ApprovalTasks,
    BindingScope,
    ConfigSource,
    DepartmentMember,
    DepartmentProgressSummary,
    DepartmentSummary,
    ErrorCode,
    FieldStatus,
    GetAgentProfileRequest,
    GetAgentProfileResponse,
    GetDepartmentProgressRequest,
    GetDepartmentProgressResponse,
    GetDepartmentStructureRequest,
    GetDepartmentStructureResponse,
    GetPipelineMonitorRequest,
    GetPipelineMonitorResponse,
    HealthStatus,
    ListDepartmentMembersRequest,
    ListDepartmentMembersResponse,
    PermissionLevel,
    PipelineBottleneck,
    PipelineSnapshot,
    PipelineTasksMetric,
    QueryStatus,
    ResolveRoleRequest,
    ResolveRoleResponse,
    RoleInfo,
    ServiceError,
    SessionBinding,
    SessionBindingStatus,
    SnapshotDepartmentMembersRequest,
    SnapshotDepartmentMembersResponse,
    SnapshotMember,
    TasksSummary,
    TrustedContext,
)
from ferx.modules.departments.validation import (
    validate_agent_profile_request,
    validate_department_progress_request,
    validate_department_structure_request,
    validate_list_department_members_request,
    validate_pipeline_monitor_request,
    validate_resolve_role_request,
    validate_snapshot_department_members_request,
    validate_trusted_context,
)

_SESSION_ID_MAX = 128



def _provider_available(provider: object | None) -> bool:
    """Soft provider availability; any raise or non-True answer is unavailable.

    J-M3-PROVIDER-BOUNDARY: ``is_available`` itself is inside the failure
    boundary, so a raising or malformed provider never escapes as a raw error.
    """
    if provider is None:
        return False
    try:
        answer = provider.is_available()  # type: ignore[attr-defined]
    except Exception:  # noqa: BLE001 -- provider failure means unavailable
        return False
    return answer is True


def _exact_enum[E: Enum](enum_cls: type[E], value: object) -> E | None:
    """Accept only the J enum itself or its exact string value; never bool/int."""
    if type(value) is enum_cls:
        return value
    if type(value) is str:
        try:
            return enum_cls(value)
        except ValueError:
            return None
    return None


def _session_id_text(value: object) -> str | None:
    if type(value) is not str:
        return None
    if not 1 <= len(value) <= _SESSION_ID_MAX or value.strip() != value:
        return None
    return value


def _progress_filter(request: GetDepartmentProgressRequest) -> TaskFilter | None:
    """Build the RPT-03 filter from an already validated request."""
    states = request.task_state_filter
    done = request.authoritative_completion_filter
    if states is None and done is None:
        return None
    return TaskFilter(
        task_states=frozenset(states) if states is not None else None,
        completions=tuple(done) if done is not None else None,
    )


def _storage_unavailable() -> ServiceError:
    """J's own stored row is unreadable or malformed: uniform, non-retryable."""
    return ServiceError(
        code=ErrorCode.DEPENDENCY_UNAVAILABLE,
        reason="J_STORAGE_UNAVAILABLE",
        retryable=False,
    )


def _snapshot_unavailable() -> ServiceError:
    """The repository has no consistent one-read member capability (R-H-01).

    Never a fallback to paging or to "all members"; never a legal empty set.
    """
    return ServiceError(
        code=ErrorCode.DEPENDENCY_UNAVAILABLE,
        reason="J_MEMBER_SNAPSHOT_UNAVAILABLE",
        retryable=False,
    )


def _not_visible() -> ServiceError:
    return ServiceError(code=ErrorCode.RESOURCE_NOT_VISIBLE, reason=None)


_SNAPSHOT_FIELD_MAX = 128


def _snapshot_field(value: object) -> str:
    if (
        type(value) is not str
        or not value
        or value.strip() != value
        or len(value) > _SNAPSHOT_FIELD_MAX
    ):
        raise ProviderShapeError("bad member field")
    return value


def _unavailable_binding() -> SessionBinding:
    return SessionBinding(
        status=SessionBindingStatus.UNAVAILABLE,
        session_id=None,
        binding_scope=None,
    )


class DepartmentsService:
    """Core domain service for Module J departments & roles."""

    def __init__(
        self,
        repository: DepartmentsRepositoryPort | None = None,
        transaction_port: TransactionPort | None = None,
        d_auth: DAuthProviderPort | None = None,
        g_switch: GModuleSwitchPort | None = None,
        l_config: LEnterpriseConfigPort | None = None,
        c_approval: CApprovalProviderPort | None = None,
        b_session: BSessionProviderPort | None = None,
        f_health: FHealthProviderPort | None = None,
        c_tasks: CVisibleTaskPort | None = None,
    ) -> None:
        self.repository = repository
        self.transaction_port = transaction_port
        self.d_auth = d_auth
        self.g_switch = g_switch
        self.l_config = l_config
        self.c_approval = c_approval
        self.b_session = b_session
        self.f_health = f_health
        self.c_tasks = c_tasks

    def _ensure_repository(self) -> DepartmentsRepositoryPort:
        """Enforce S1 persistence boundary."""
        if self.repository is None:
            raise ServiceError(
                code=ErrorCode.CAPABILITY_UNAVAILABLE,
                reason="PERSISTENCE_NOT_ADMITTED",
            )
        return self.repository

    def _check_g_module(self) -> None:
        """Step 3: Module enablement check."""
        if self.g_switch is None:
            raise ServiceError(
                code=ErrorCode.DEPENDENCY_UNAVAILABLE,
                reason="G_SWITCH_UNAVAILABLE",
                dependency="G",
            )
        try:
            available = self.g_switch.is_available()
        except Exception as exc:
            raise ServiceError(
                code=ErrorCode.DEPENDENCY_UNAVAILABLE,
                reason="G_SWITCH_UNAVAILABLE",
                dependency="G",
            ) from exc
        if type(available) is not bool or not available:
            raise ServiceError(
                code=ErrorCode.DEPENDENCY_UNAVAILABLE,
                reason="G_SWITCH_UNAVAILABLE",
                dependency="G",
            )
        try:
            enabled = self.g_switch.is_module_enabled("J")
        except Exception as exc:
            raise ServiceError(
                code=ErrorCode.DEPENDENCY_UNAVAILABLE,
                reason="G_SWITCH_ERROR",
                dependency="G",
            ) from exc
        if type(enabled) is not bool or not enabled:
            raise ServiceError(
                code=ErrorCode.MODULE_DISABLED,
                reason="MODULE_J_DISABLED",
            )

    def _check_l_config(self, tenant_id: str) -> None:
        """Step 4: Enterprise configuration check."""
        if self.l_config is None:
            raise ServiceError(
                code=ErrorCode.DEPENDENCY_UNAVAILABLE,
                reason="L_CONFIG_UNAVAILABLE",
                dependency="L",
            )
        try:
            available = self.l_config.is_available()
        except Exception as exc:
            raise ServiceError(
                code=ErrorCode.DEPENDENCY_UNAVAILABLE,
                reason="L_CONFIG_UNAVAILABLE",
                dependency="L",
            ) from exc
        if type(available) is not bool or not available:
            raise ServiceError(
                code=ErrorCode.DEPENDENCY_UNAVAILABLE,
                reason="L_CONFIG_UNAVAILABLE",
                dependency="L",
            )
        try:
            has_config = self.l_config.has_required_config(tenant_id, "J")
        except Exception as exc:
            raise ServiceError(
                code=ErrorCode.DEPENDENCY_UNAVAILABLE,
                reason="L_CONFIG_ERROR",
                dependency="L",
            ) from exc
        if type(has_config) is not bool or not has_config:
            raise ServiceError(
                code=ErrorCode.CONFIG_MISSING,
                reason="CONFIG_MISSING_FOR_MODULE_J",
                dependency="L",
            )

    def _check_d_identity(self, context: TrustedContext) -> None:
        """Step 2: D identity verification."""
        if self.d_auth is None:
            raise ServiceError(
                code=ErrorCode.DEPENDENCY_UNAVAILABLE,
                reason="D_AUTH_PORT_NOT_INJECTED",
                dependency="D",
            )
        try:
            verified = self.d_auth.verify_identity(context)
        except Exception as exc:
            raise ServiceError(
                code=ErrorCode.DEPENDENCY_UNAVAILABLE,
                reason="D_AUTH_VERIFY_ERROR",
                dependency="D",
            ) from exc
        if type(verified) is not bool or not verified:
            raise ServiceError(
                code=ErrorCode.UNAUTHENTICATED,
                reason="IDENTITY_VERIFICATION_FAILED",
                dependency="D",
            )

    def _check_d_authorization(
        self,
        context: TrustedContext,
        action: str,
        resource_id: str,
    ) -> None:
        """Step 6: D action authorization check with strict default-deny."""
        if self.d_auth is None:
            # Default deny if D auth engine is absent
            raise ServiceError(
                code=ErrorCode.PERMISSION_DENIED,
                reason="D_AUTH_PORT_NOT_INJECTED_DEFAULT_DENY",
                dependency="D",
            )
        try:
            authorized = self.d_auth.authorize_action(context, action, resource_id)
        except Exception as exc:
            raise ServiceError(
                code=ErrorCode.DEPENDENCY_UNAVAILABLE,
                reason="D_AUTH_EXCEPTION",
                dependency="D",
            ) from exc

        if type(authorized) is not bool or not authorized:
            raise ServiceError(
                code=ErrorCode.PERMISSION_DENIED,
                reason="ACTION_DENIED_BY_D",
                dependency="D",
            )

    def _resolve_session_binding(
        self,
        tenant_id: str,
        role_id: str,
        *,
        principal_id: str | None = None,
    ) -> SessionBinding:
        """J-01: consume B's real ``(status, session_id, scope)`` answer fail-closed.

        Only B's confirmed shapes are accepted: ``(BOUND, id, scope)`` with a
        non-empty id and a known scope, or ``(UNBOUND, None, None)``. Anything
        else (raise, wrong arity, unknown/foreign enum, bool, blank id, a
        BOUND without scope, an UNBOUND carrying an id) is UNAVAILABLE with no
        id, never a forged BOUND and never UNBOUND.
        """
        if not _provider_available(self.b_session):
            return _unavailable_binding()
        try:
            fn = self.b_session.get_session_binding  # type: ignore[union-attr]
            try:
                sig = inspect.signature(fn)
            except (ValueError, TypeError):
                # If the callable cannot be inspected, preserve identity and
                # make one modern call. A TypeError from its body is handled by
                # the outer provider-failure boundary; never retry without the
                # principal because that could duplicate reads or lose identity.
                answer = fn(tenant_id, role_id, principal_id=principal_id)
            else:
                principal_parameter = sig.parameters.get("principal_id")
                accepts_keyword = principal_parameter is not None and (
                    principal_parameter.kind
                    in (
                        inspect.Parameter.POSITIONAL_OR_KEYWORD,
                        inspect.Parameter.KEYWORD_ONLY,
                    )
                )
                accepts_kwargs = any(
                    parameter.kind is inspect.Parameter.VAR_KEYWORD
                    for parameter in sig.parameters.values()
                )
                accepts_varargs = any(
                    parameter.kind is inspect.Parameter.VAR_POSITIONAL
                    for parameter in sig.parameters.values()
                )
                if principal_parameter is not None and (
                    principal_parameter.kind is inspect.Parameter.POSITIONAL_ONLY
                ):
                    return _unavailable_binding()
                elif accepts_keyword or accepts_kwargs:
                    answer = fn(tenant_id, role_id, principal_id=principal_id)
                elif accepts_varargs:
                    # A variadic positional signature does not prove that this
                    # is the legacy two-argument contract. Do not drop identity.
                    return _unavailable_binding()
                else:
                    # Only a positively inspected legacy two-argument port
                    # keeps its established contract. Invocation errors are
                    # never reinterpreted as signature incompatibility.
                    answer = fn(tenant_id, role_id)
            if type(answer) is not tuple or len(answer) != 3:
                return _unavailable_binding()
            raw_status, raw_session, raw_scope = answer
        except Exception:  # noqa: BLE001 -- B failure is UNAVAILABLE
            return _unavailable_binding()
        status = _exact_enum(SessionBindingStatus, raw_status)
        if status is SessionBindingStatus.BOUND:
            session_id = _session_id_text(raw_session)
            scope = _exact_enum(BindingScope, raw_scope)
            if session_id is None or scope is None:
                return _unavailable_binding()
            return SessionBinding(
                status=SessionBindingStatus.BOUND,
                session_id=session_id,
                binding_scope=scope,
            )
        if (
            status is SessionBindingStatus.UNBOUND
            and raw_session is None
            and raw_scope is None
        ):
            return SessionBinding(
                status=SessionBindingStatus.UNBOUND,
                session_id=None,
                binding_scope=None,
            )
        return _unavailable_binding()

    def resolve_role_department(
        self,
        request: ResolveRoleRequest,
        context: TrustedContext | None,
    ) -> ResolveRoleResponse:
        """Resolve role department assignment with concealment and default-deny."""
        ctx = validate_trusted_context(context)
        validate_resolve_role_request(request, ctx)
        self._check_d_identity(ctx)
        self._check_g_module()
        self._check_l_config(ctx.tenant_id)

        repo = self._ensure_repository()

        # Step 6.1: Object resolution & concealment principle
        try:
            role_rec = repo.get_role(ctx.tenant_id, request.role_id)
            visible = role_rec is not None and role_rec.is_active is True
        except ServiceError:
            raise
        except Exception:  # noqa: BLE001 -- J storage failure is fail-closed
            raise _storage_unavailable() from None
        if not visible or role_rec is None:
            # Foreign or non-existent role: return RESOURCE_NOT_VISIBLE to avoid enumeration
            raise ServiceError(
                code=ErrorCode.RESOURCE_NOT_VISIBLE,
                reason=None,
            )

        # Step 6.2: D action authorization
        self._check_d_authorization(ctx, "j.role.resolve", request.role_id)

        # Step 6.3: stored row shape (after concealment and D, never defaulted)
        try:
            level = _exact_enum(PermissionLevel, role_rec.permission_level)
            rec_role_id = role_rec.role_id
            rec_department_id = role_rec.department_id
            rec_role_name = role_rec.role_name
            rec_tenant_id = role_rec.tenant_id
        except Exception:  # noqa: BLE001 -- malformed stored row
            raise _storage_unavailable() from None
        if (
            level is None
            or rec_tenant_id != ctx.tenant_id
            or rec_role_id != request.role_id
            or type(rec_department_id) is not str
            or not rec_department_id
            or type(rec_role_name) is not str
        ):
            raise _storage_unavailable()

        # Step 7: Business evaluation
        if (
            request.department_id is not None
            and request.department_id != rec_department_id
        ):
            return ResolveRoleResponse(status=QueryStatus.NO_RECORD, role_info=None)

        return ResolveRoleResponse(
            status=QueryStatus.FOUND,
            role_info=RoleInfo(
                role_id=rec_role_id,
                department_id=rec_department_id,
                role_name=rec_role_name,
                is_active=True,
                permission_level=level,
            ),
        )

    def get_department_structure(
        self,
        request: GetDepartmentStructureRequest,
        context: TrustedContext | None,
    ) -> GetDepartmentStructureResponse:
        """Query department tree hierarchy."""
        ctx = validate_trusted_context(context)
        validate_department_structure_request(request, ctx)
        self._check_d_identity(ctx)
        self._check_g_module()
        self._check_l_config(ctx.tenant_id)

        repo = self._ensure_repository()

        # If parent_department_id is provided, verify it belongs to this tenant
        if request.parent_department_id is not None:
            parent_dept = repo.get_department(
                ctx.tenant_id, request.parent_department_id
            )
            if parent_dept is None or not parent_dept.is_active:
                raise ServiceError(
                    code=ErrorCode.RESOURCE_NOT_VISIBLE,
                    reason=None,
                )

        self._check_d_authorization(
            ctx,
            "j.department.view",
            request.parent_department_id or ctx.tenant_id,
        )

        dept_recs = repo.list_departments(ctx.tenant_id, request.parent_department_id)
        if not dept_recs:
            return GetDepartmentStructureResponse(
                status=QueryStatus.NO_RECORD,
                departments=[],
            )

        summaries = [
            DepartmentSummary(
                department_id=d.department_id,
                department_name=d.department_name,
                parent_id=d.parent_id,
                manager_role_id=d.manager_role_id,
                is_active=d.is_active,
            )
            for d in dept_recs
        ]
        return GetDepartmentStructureResponse(
            status=QueryStatus.FOUND,
            departments=summaries,
        )

    def get_department_progress(
        self,
        request: GetDepartmentProgressRequest,
        context: TrustedContext | None,
    ) -> GetDepartmentProgressResponse:
        """Query read-only department progress metrics."""
        ctx = validate_trusted_context(context)
        validate_department_progress_request(request, ctx)
        self._check_d_identity(ctx)
        self._check_g_module()
        self._check_l_config(ctx.tenant_id)

        repo = self._ensure_repository()

        dept = repo.get_department(ctx.tenant_id, request.department_id)
        if dept is None or not dept.is_active:
            raise ServiceError(
                code=ErrorCode.RESOURCE_NOT_VISIBLE,
                reason=None,
            )

        self._check_d_authorization(ctx, "j.progress.view", request.department_id)
        task_filter = _progress_filter(request)

        # C approval soft dependency evaluation & tasks metrics
        if not _provider_available(self.c_approval):
            approval_tasks = ApprovalTasks(
                status=FieldStatus.UNAVAILABLE,
                count=None,
            )
            tasks_summary = TasksSummary(
                status=FieldStatus.UNAVAILABLE,
                total_tasks=None,
                completed_tasks=None,
                in_progress_tasks=None,
                blocked_tasks=None,
            )
            status_snapshot = FieldStatus.UNAVAILABLE
        else:
            try:
                count = self.c_approval.get_approval_tasks_count(  # type: ignore[union-attr]
                    ctx.tenant_id,
                    request.department_id,
                )
            except Exception:  # noqa: BLE001
                count = None

            if (
                count is not None
                and type(count) is int
                and count >= 0
            ):
                approval_tasks = ApprovalTasks(
                    status=FieldStatus.MEASURED,
                    count=count,
                )
                tasks_summary = TasksSummary(
                    status=FieldStatus.UNAVAILABLE,
                    total_tasks=None,
                    completed_tasks=None,
                    in_progress_tasks=None,
                    blocked_tasks=None,
                )
                status_snapshot = FieldStatus.MEASURED
            else:
                approval_tasks = ApprovalTasks(
                    status=FieldStatus.UNAVAILABLE,
                    count=None,
                )
                tasks_summary = TasksSummary(
                    status=FieldStatus.UNAVAILABLE,
                    total_tasks=None,
                    completed_tasks=None,
                    in_progress_tasks=None,
                    blocked_tasks=None,
                )
                status_snapshot = FieldStatus.UNAVAILABLE

        # J-02 (M3): real visible-task denominator from C's trusted collection,
        # only after the G/L/D/department-visibility gates above (J-SR-03).
        if self.c_tasks is not None:
            tally = tally_department_tasks(
                ctx,
                request.department_id,
                members=RepositoryMemberPort(repo),
                tasks=self.c_tasks,
                d_auth=self.d_auth,
                task_filter=task_filter,
            )
            if tally.status is TallyStatus.DENIED:
                raise ServiceError(
                    code=ErrorCode.PERMISSION_DENIED,
                    reason="ACTION_DENIED_BY_D",
                    dependency="D",
                )
            if tally.status is TallyStatus.MEASURED:
                tasks_summary = TasksSummary(
                    status=FieldStatus.MEASURED,
                    total_tasks=tally.total,
                    completed_tasks=tally.completed,
                    in_progress_tasks=None,
                    blocked_tasks=None,
                    filter_applied=tally.filter_applied,
                    filtered_total=tally.filtered_total,
                    filtered_completed=tally.filtered_completed,
                    source_snapshot=tally.source_snapshot,
                    revision_kind=tally.revision_kind,
                )
                status_snapshot = FieldStatus.MEASURED
            else:
                tasks_summary = TasksSummary(status=FieldStatus.UNAVAILABLE)
        if task_filter is not None and not tasks_summary.filter_applied:
            # Filter requested but no measured collection: keys present, null.
            tasks_summary = replace(
                tasks_summary,
                filter_applied=True,
                filtered_total=None,
                filtered_completed=None,
            )

        return GetDepartmentProgressResponse(
            status=QueryStatus.FOUND,
            progress_summary=DepartmentProgressSummary(
                department_id=request.department_id,
                tasks_summary=tasks_summary,
                approval_tasks=approval_tasks,
                status_snapshot=status_snapshot,
            ),
        )

    def get_agent_profile(
        self,
        request: GetAgentProfileRequest,
        context: TrustedContext | None,
    ) -> GetAgentProfileResponse:
        """Query simulated agent profile configuration for role."""
        ctx = validate_trusted_context(context)
        validate_agent_profile_request(request, ctx)
        self._check_d_identity(ctx)
        self._check_g_module()
        self._check_l_config(ctx.tenant_id)

        repo = self._ensure_repository()

        role = repo.get_role(ctx.tenant_id, request.role_id)
        if role is None or not role.is_active:
            raise ServiceError(
                code=ErrorCode.RESOURCE_NOT_VISIBLE,
                reason=None,
            )

        self._check_d_authorization(ctx, "j.agent.profile", request.role_id)

        cfg = repo.get_agent_profile(ctx.tenant_id, request.role_id)
        if cfg is None:
            return GetAgentProfileResponse(
                status=QueryStatus.NO_RECORD,
                agent_profile=None,
            )

        # B session authority evaluation (J-01, fail closed)
        session_binding = self._resolve_session_binding(
            ctx.tenant_id, request.role_id, principal_id=ctx.principal_id
        )

        capabilities = (
            json.loads(cfg.capabilities_json) if cfg.capabilities_json else []
        )

        return GetAgentProfileResponse(
            status=QueryStatus.FOUND,
            agent_profile=AgentProfile(
                role_id=cfg.role_id,
                agent_name=cfg.agent_name,
                mode=AgentMode(cfg.mode),
                capabilities=capabilities,
                session_binding=session_binding,
                config_source=ConfigSource(
                    source_module="L",
                    config_version=cfg.config_source_version,
                    mode_selection_rule=cfg.mode_selection_rule,
                ),
                is_simulated=True,
            ),
        )

    def get_pipeline_monitor_snapshot(
        self,
        request: GetPipelineMonitorRequest,
        context: TrustedContext | None,
    ) -> GetPipelineMonitorResponse:
        """Query pipeline monitoring snapshot."""
        ctx = validate_trusted_context(context)
        validate_pipeline_monitor_request(request, ctx)
        self._check_d_identity(ctx)
        self._check_g_module()
        self._check_l_config(ctx.tenant_id)

        repo = self._ensure_repository()

        dept = repo.get_department(ctx.tenant_id, request.department_id)
        if dept is None or not dept.is_active:
            raise ServiceError(
                code=ErrorCode.RESOURCE_NOT_VISIBLE,
                reason=None,
            )

        self._check_d_authorization(ctx, "j.pipeline.monitor", request.department_id)

        snap = repo.get_pipeline_snapshot(
            ctx.tenant_id,
            request.department_id,
            request.pipeline_id,
        )
        if snap is None:
            return GetPipelineMonitorResponse(
                status=QueryStatus.NO_RECORD,
                snapshot=None,
            )

        # F / C soft dependency evaluation (fail closed, never forged HEALTHY/0)
        health_status = HealthStatus.UNAVAILABLE
        tasks_metric = PipelineTasksMetric(
            status=FieldStatus.UNAVAILABLE,
            active_tasks_count=None,
        )
        if _provider_available(self.f_health):
            try:
                answer = self.f_health.get_pipeline_health(  # type: ignore[union-attr]
                    ctx.tenant_id,
                    request.department_id,
                    snap.pipeline_id,
                )
                if type(answer) is tuple and len(answer) == 2:
                    raw_health, raw_count = answer
                else:
                    raw_health, raw_count = None, None
            except Exception:  # noqa: BLE001
                raw_health, raw_count = None, None
            parsed = _exact_enum(HealthStatus, raw_health)
            if parsed is not None and parsed is not HealthStatus.UNAVAILABLE:
                health_status = parsed
                if type(raw_count) is int and raw_count >= 0:
                    tasks_metric = PipelineTasksMetric(
                        status=FieldStatus.MEASURED,
                        active_tasks_count=raw_count,
                    )

        bottlenecks_data = (
            json.loads(snap.bottlenecks_json) if snap.bottlenecks_json else []
        )
        bottlenecks = [PipelineBottleneck(**b) for b in bottlenecks_data]

        return GetPipelineMonitorResponse(
            status=QueryStatus.FOUND,
            snapshot=PipelineSnapshot(
                department_id=snap.department_id,
                pipeline_id=snap.pipeline_id,
                health_status=health_status,
                tasks_metric=tasks_metric,
                bottlenecks=bottlenecks,
                is_simulated=True,
            ),
        )

    def list_department_members(
        self,
        request: ListDepartmentMembersRequest,
        context: TrustedContext | None,
    ) -> ListDepartmentMembersResponse:
        """List department members with pagination."""
        ctx = validate_trusted_context(context)
        validate_list_department_members_request(request, ctx)
        self._check_d_identity(ctx)
        self._check_g_module()
        self._check_l_config(ctx.tenant_id)

        repo = self._ensure_repository()

        dept = repo.get_department(ctx.tenant_id, request.department_id)
        if dept is None or not dept.is_active:
            raise ServiceError(
                code=ErrorCode.RESOURCE_NOT_VISIBLE,
                reason=None,
            )

        self._check_d_authorization(ctx, "j.member.list", request.department_id)

        members_recs, total = repo.list_department_members(
            ctx.tenant_id,
            request.department_id,
            request.limit,
            request.offset,
        )
        if total == 0:
            return ListDepartmentMembersResponse(
                status=QueryStatus.NO_RECORD,
                members=[],
                total_count=0,
            )

        members = [
            DepartmentMember(
                principal_id=m.principal_id,
                display_name=m.display_name,
                role_id=m.role_id,
                department_id=m.department_id,
            )
            for m in members_recs
        ]
        return ListDepartmentMembersResponse(
            status=QueryStatus.FOUND,
            members=members,
            total_count=total,
        )

    # -- R-H-01 service-level consistent member snapshot --------------------

    def _visible_department(self, repo: DepartmentsRepositoryPort, tenant: str, dept: str) -> None:
        """Same-tenant, exact, active department or uniform NOT_VISIBLE.

        Missing, foreign-tenant and inactive departments are indistinguishable
        to the caller (no cross-tenant existence leak); a raising or
        malformed stored row is J storage unavailable.
        """
        try:
            rec = repo.get_department(tenant, dept)
            if rec is None:
                raise _not_visible()
            ok = (
                rec.tenant_id == tenant
                and rec.department_id == dept
                and rec.is_active is True
            )
        except ServiceError:
            raise
        except Exception:  # noqa: BLE001 -- J storage failure is fail-closed
            raise _storage_unavailable() from None
        if not ok:
            raise _not_visible()

    def _snapshot_gates(
        self,
        ctx: TrustedContext,
        repo: DepartmentsRepositoryPort,
        dept: str,
    ) -> None:
        """Current D identity, G switch, L config, visibility, D action.

        Run before AND after the one member read so a revocation, module
        disable, config loss or department deactivation during the read never
        returns the old visible set.
        """
        self._check_d_identity(ctx)
        self._check_g_module()
        self._check_l_config(ctx.tenant_id)
        self._visible_department(repo, ctx.tenant_id, dept)
        self._check_d_authorization(ctx, "j.member.list", dept)

    def snapshot_department_members(
        self,
        request: SnapshotDepartmentMembersRequest,
        context: TrustedContext | None,
    ) -> SnapshotDepartmentMembersResponse:
        """The whole department member set from ONE consistent read + version.

        R-H-01 (GT 1253/07): the source is the repository capability
        ``snapshot_department_members(tenant, department)`` read exactly once;
        rows are validated strictly (exact tenant/department, non-empty ids,
        unique ``member_id``, size cap) and the version is
        ``member_set_digest`` over exactly those rows, computed without any
        further repository read. A repository without the capability is
        ``DEPENDENCY_UNAVAILABLE/J_MEMBER_SNAPSHOT_UNAVAILABLE`` (no paging
        fallback). Read only: no audit, message, table or ``create_all``.
        Action vocabulary reuses ``j.member.list`` (same roster data; D
        registration is OPEN-J-02).
        """
        ctx = validate_trusted_context(context)
        req = validate_snapshot_department_members_request(request, ctx)
        tenant, dept = ctx.tenant_id, req.department_id
        self._check_d_identity(ctx)
        self._check_g_module()
        self._check_l_config(tenant)
        repo = self._ensure_repository()
        self._visible_department(repo, tenant, dept)
        self._check_d_authorization(ctx, "j.member.list", dept)

        read = getattr(repo, "snapshot_department_members", None)
        if read is None or not callable(read):
            raise _snapshot_unavailable()
        try:
            raw = read(tenant, dept)  # the ONE member read
        except ServiceError:
            raise
        except Exception:  # noqa: BLE001 -- J storage failure is fail-closed
            raise _storage_unavailable() from None
        if type(raw) not in (list, tuple):
            raise _storage_unavailable()
        rows = tuple(raw)
        try:
            principals, version = member_set_digest(tenant, dept, rows)
            members: list[SnapshotMember] = []
            for r in rows:
                members.append(
                    SnapshotMember(
                        tenant_id=_snapshot_field(r.tenant_id),
                        department_id=_snapshot_field(r.department_id),
                        member_id=_snapshot_field(r.member_id),
                        principal_id=_snapshot_field(r.principal_id),
                        role_id=_snapshot_field(r.role_id),
                    )
                )
        except ProviderShapeError:
            raise _storage_unavailable() from None
        except Exception:  # noqa: BLE001 -- malformed stored row
            raise _storage_unavailable() from None
        if (
            any(m.tenant_id != tenant or m.department_id != dept for m in members)
            or sorted({m.principal_id for m in members}) != principals
        ):
            raise _storage_unavailable()
        members.sort(key=lambda m: (m.principal_id, m.member_id))

        # Gates again after the read: a late revocation/disable/drift wins.
        self._snapshot_gates(ctx, repo, dept)

        return SnapshotDepartmentMembersResponse(
            status=QueryStatus.FOUND if members else QueryStatus.NO_RECORD,
            tenant_id=tenant,
            department_id=dept,
            members=tuple(members),
            member_count=len(members),
            version=version,
        )
