"""Module J (M3, J-01 & J-02): Real B session/run adapter and C task provider bridge.

Implements:
- J-01:
  - ``JRolePortForB``: adapts ``DepartmentsService.resolve_role_department`` to
    Module B's ``RolePort`` (``ferx.modules.ai_runtime.ports.RolePort``) so B
    validates role existence, ``is_active``, and ``department_id`` match before
    creating or resolving a role session.
  - ``BAiRuntimeSessionAdapter``: implements ``BSessionProviderPort`` over the
    real ``AiRuntimeService`` (``resolve_role_session_binding``), plus J-01
    role session creation (``create_role_session``) and run status / cancel
    evaluation (``evaluate_role_run_status``, ``cancel_role_run``) where
    ``CANCELLED``, ``TIMED_OUT``/``TIMEOUT``, ``RESULT_UNKNOWN``, and
    ``SIMULATED_RECORDED`` are never judged as work completed
    (``work_completed=False``).
- J-02:
  - ``CWorkflowUnitVisibleTaskProvider``: bridges Module C's real
    ``WorkflowService`` and ``InMemoryWorkflow`` to ``CWorkflowVisibleTaskAdapter``'s
    ``list_tasks(body, presented=...)`` contract, enforcing D identity/authz,
    G module switch, L enterprise profile, deterministic collection snapshot
    revision (``c-snap-sha256-...``), and operation-backed authoritative
    completion semantics without fabricating completion from ``task_state=CLOSED``.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from ferx.modules.ai_runtime.ports import RolePort, RoleResolution
from ferx.modules.ai_runtime.service import AiRuntimeService
from ferx.modules.departments.repository import BSessionProviderPort
from ferx.modules.departments.service import DepartmentsService
from ferx.modules.departments.types import (
    BindingScope,
    ErrorCode,
    QueryStatus,
    ResolveRoleRequest,
    ServiceError,
    SessionBindingStatus,
    TrustedContext,
)
from ferx.modules.workflow.memory import InMemoryWorkflow
from ferx.modules.workflow.ports import (
    IdentityPort as CIdentityPort,
)
from ferx.modules.workflow.ports import (
    ModuleGatePort as CModuleGatePort,
)
from ferx.modules.workflow.ports import (
    ProfilePort as CProfilePort,
)

_UUID4_RE = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$"
)


def _to_uuid4(value: str) -> str:
    """Return ``value`` if already UUID4, else deterministic UUID4 from SHA-256."""
    norm = value.strip().lower()
    if _UUID4_RE.match(norm):
        return norm
    digest = hashlib.sha256(value.encode("utf-8")).hexdigest()
    return (
        f"{digest[:8]}-{digest[8:12]}-4{digest[13:16]}-a{digest[17:20]}-{digest[20:32]}"
    )


@dataclass(frozen=True)
class RoleSessionResult:
    """Result of J-01 role session creation or lookup via B's AiRuntimeService."""

    status: str  # "CREATED" | "REPLAYED" | "BOUND" | "UNBOUND" | "REJECTED" | "TIMEOUT" | "UNAVAILABLE"
    tenant_id: str
    principal_id: str
    role_id: str
    department_id: str | None = None
    session_id: str | None = None
    binding_scope: BindingScope | None = None
    revision: int | None = None
    work_completed: bool = False
    error_code: str | None = None
    reason: str | None = None


@dataclass(frozen=True)
class RoleRunStatusResult:
    """Result of J-01 role run evaluation or cancellation via B's AiRuntimeService.

    Invariant: ``CANCELLED``, ``TIMED_OUT``, ``TIMEOUT``, ``RESULT_UNKNOWN``,
    ``SIMULATED_RECORDED``, and any error envelope MUST have
    ``work_completed=False``.
    """

    status: str  # "EVALUATED" | "CANCELLED" | "TIMEOUT" | "RESULT_UNKNOWN" | "REJECTED" | "UNAVAILABLE"
    tenant_id: str
    principal_id: str
    run_id: str
    session_id: str | None = None
    role_id: str | None = None
    department_id: str | None = None
    run_state: str | None = None
    work_completed: bool = False
    is_simulated: bool = True
    error_code: str | None = None
    reason: str | None = None


class JRolePortForB(RolePort):
    """Adapts ``DepartmentsService`` to B's ``RolePort`` contract (J-01).

    In M3 (``B-dcbe``), ``AiRuntimeService._resolve_role`` passes the
    D-verified caller ``principal_id=ready.context.principal_id``.
    ``JRolePortForB`` forwards that exact caller ``principal_id`` to
    ``DepartmentsService.resolve_role_department`` with standard
    authenticated caller scope (never a silent ``system`` role escalation),
    so D identity verification (``verify_identity``) and D action
    authorization (``authorize_action(..., "j.role.resolve", role_id)``)
    evaluate the actual caller.

    Missing, blank, non-string, unknown, or D-denied callers are
    rejected fail-closed.
    """

    def __init__(
        self,
        departments_service: DepartmentsService,
        *,
        service_principal_id: str | None = None,
        caller_roles: tuple[str, ...] = ("authenticated",),
        caller_roles_resolver: Callable[[str, str], tuple[str, ...]] | None = None,
    ) -> None:
        self._service = departments_service
        self._service_principal_id = service_principal_id
        self._caller_roles = caller_roles
        self._caller_roles_resolver = caller_roles_resolver

    def resolve_role_department(
        self,
        *,
        tenant_id: str,
        role_id: str,
        department_id: str | None,
        principal_id: str | None = None,
    ) -> RoleResolution:
        # Caller identity validation: accept verified caller, fallback to service caller for legacy M2 callers
        effective_principal: str | None = None
        if isinstance(principal_id, str) and bool(principal_id.strip()):
            effective_principal = principal_id.strip()
        elif principal_id is None and self._service_principal_id:
            effective_principal = self._service_principal_id

        if not effective_principal:
            # Missing, blank, or non-string caller without legacy service caller: fail closed
            return RoleResolution(status="NO_RECORD")

        try:
            roles = (
                self._caller_roles_resolver(tenant_id, effective_principal)
                if self._caller_roles_resolver is not None
                else self._caller_roles
            )
        except Exception:  # noqa: BLE001 -- resolver failure is unavailable, never authority
            return RoleResolution(status="UNAVAILABLE")
        if not isinstance(roles, tuple) or any(
            not isinstance(role, str) for role in roles
        ):
            return RoleResolution(status="UNAVAILABLE")
        ctx = TrustedContext(
            tenant_id=tenant_id,
            principal_id=effective_principal,
            roles=roles,
            is_authenticated=True,
        )
        req = ResolveRoleRequest(
            enterprise_id=tenant_id,
            role_id=role_id,
            department_id=department_id,
        )
        try:
            resp = self._service.resolve_role_department(req, ctx)
        except ServiceError as exc:
            if exc.code is ErrorCode.RESOURCE_NOT_VISIBLE:
                return RoleResolution(status="RESOURCE_NOT_VISIBLE")
            if exc.code in (
                ErrorCode.VALIDATION_FAILED,
                ErrorCode.PERMISSION_DENIED,
                ErrorCode.UNAUTHENTICATED,
            ):
                return RoleResolution(status="NO_RECORD")
            return RoleResolution(status="UNAVAILABLE")
        except Exception:  # noqa: BLE001 -- fail closed on service boundary
            return RoleResolution(status="UNAVAILABLE")

        if resp.status is QueryStatus.FOUND and resp.role_info is not None:
            return RoleResolution(
                status="FOUND",
                department_id=resp.role_info.department_id,
                is_active=resp.role_info.is_active,
            )
        return RoleResolution(status="NO_RECORD")


class BAiRuntimeSessionAdapter(BSessionProviderPort):
    """Real Module B ``AiRuntimeService`` adapter for Module J (J-01).

    Bridges:
    1. ``BSessionProviderPort.get_session_binding(tenant_id, role_id, principal_id)``
       -> ``AiRuntimeService.resolve_role_session_binding`` using the verified
       caller principal. The B public envelope is mapped to the 3-tuple expected
       by ``DepartmentsService._resolve_session_binding``; a missing principal
       fails closed instead of using a synthetic reader identity.
    2. ``create_role_session(context, ...)`` -> ``AiRuntimeService.create_session``
       with full ``tenant_id`` / ``principal_id`` / ``role_id`` / ``department_id``
       traceability.
    3. ``evaluate_role_run_status(context, ...)`` & ``cancel_role_run(context, ...)``
       -> ``AiRuntimeService.get_run`` / ``cancel_run``, ensuring ``cancel`` /
       ``TIMEOUT`` / ``RESULT_UNKNOWN`` / ``SIMULATED_RECORDED`` never set
       ``work_completed=True``.
    """

    def __init__(
        self,
        ai_runtime: AiRuntimeService,
        *,
        token_factory: Callable[[str, str], dict[str, object]] | None = None,
        available: bool = True,
    ) -> None:
        self._runtime = ai_runtime
        self._token_factory: Callable[[str, str], dict[str, object]] = (
            token_factory
            if token_factory is not None
            else (
                lambda tenant_id, principal_id: {
                    "token": f"tok:{tenant_id}:{principal_id}"
                }
            )
        )
        self._available = available

    def is_available(self) -> bool:
        return self._available

    def get_session_binding(
        self,
        tenant_id: str,
        role_id: str,
        *,
        principal_id: str | None = None,
    ) -> tuple[SessionBindingStatus, str | None, BindingScope | None]:
        if not self._available:
            return (SessionBindingStatus.UNAVAILABLE, None, None)
        if not isinstance(principal_id, str) or not principal_id.strip():
            return (SessionBindingStatus.UNAVAILABLE, None, None)
        caller = principal_id.strip()
        try:
            presented = self._token_factory(tenant_id, caller)
            raw = self._runtime.resolve_role_session_binding(
                {"role_id": role_id}, presented=presented
            )
        except Exception:  # noqa: BLE001 -- fail closed on B boundary
            return (SessionBindingStatus.UNAVAILABLE, None, None)

        if not isinstance(raw, Mapping) or "error" in raw or raw.get("ok") is False:
            return (SessionBindingStatus.UNAVAILABLE, None, None)
        payload = raw.get("output") if isinstance(raw.get("output"), Mapping) else raw
        if not isinstance(payload, Mapping):
            return (SessionBindingStatus.UNAVAILABLE, None, None)
        status_raw = payload.get("status")
        if status_raw == "UNBOUND":
            return (SessionBindingStatus.UNBOUND, None, None)
        if status_raw == "BOUND":
            session_id = payload.get("session_id")
            scope_raw = payload.get("binding_scope")
            if not isinstance(session_id, str) or not session_id:
                return (SessionBindingStatus.UNAVAILABLE, None, None)
            try:
                scope = (
                    BindingScope(str(scope_raw))
                    if scope_raw is not None
                    else BindingScope.ROLE_DEDICATED
                )
            except ValueError:
                return (SessionBindingStatus.UNAVAILABLE, None, None)
            return (SessionBindingStatus.BOUND, session_id, scope)
        return (SessionBindingStatus.UNAVAILABLE, None, None)

    def create_role_session(
        self,
        context: TrustedContext | None,
        *,
        role_id: str,
        department_id: str | None = None,
        idempotency_key: str,
    ) -> RoleSessionResult:
        """Create or replay a role-bound session in B with department/role traceability."""
        if context is None or not context.is_authenticated or not context.tenant_id:
            return RoleSessionResult(
                status="REJECTED",
                tenant_id="" if context is None else context.tenant_id,
                principal_id="" if context is None else context.principal_id,
                role_id=role_id,
                department_id=department_id,
                work_completed=False,
                error_code="UNAUTHENTICATED",
                reason="UNTRUSTED_OR_MISSING_CONTEXT",
            )
        if not self._available:
            return RoleSessionResult(
                status="UNAVAILABLE",
                tenant_id=context.tenant_id,
                principal_id=context.principal_id,
                role_id=role_id,
                department_id=department_id,
                work_completed=False,
                error_code="DEPENDENCY_UNAVAILABLE",
                reason="B_RUNTIME_UNAVAILABLE",
            )

        try:
            presented = self._token_factory(context.tenant_id, context.principal_id)
        except Exception:  # noqa: BLE001 -- token construction failure is unavailable
            return RoleSessionResult(
                status="UNAVAILABLE",
                tenant_id=context.tenant_id,
                principal_id=context.principal_id,
                role_id=role_id,
                department_id=department_id,
                work_completed=False,
                error_code="DEPENDENCY_UNAVAILABLE",
                reason="B_TOKEN_FACTORY_EXCEPTION",
            )
        body: dict[str, object] = {
            "role_id": role_id,
            "idempotency_key": _to_uuid4(f"sess:{context.tenant_id}:{idempotency_key}"),
        }
        if department_id is not None:
            body["department_id"] = department_id

        try:
            raw = self._runtime.create_session(body, presented=presented)
        except Exception:  # noqa: BLE001 -- fail closed on B boundary
            return RoleSessionResult(
                status="UNAVAILABLE",
                tenant_id=context.tenant_id,
                principal_id=context.principal_id,
                role_id=role_id,
                department_id=department_id,
                work_completed=False,
                error_code="DEPENDENCY_UNAVAILABLE",
                reason="B_CREATE_SESSION_EXCEPTION",
            )

        if not isinstance(raw, Mapping):
            return RoleSessionResult(
                status="UNAVAILABLE",
                tenant_id=context.tenant_id,
                principal_id=context.principal_id,
                role_id=role_id,
                department_id=department_id,
                work_completed=False,
                error_code="DEPENDENCY_UNAVAILABLE",
                reason="B_INVALID_ENVELOPE",
            )

        if raw.get("ok") is False or "error" in raw:
            err = raw.get("error")
            code = (
                err.get("code")
                if isinstance(err, Mapping)
                else "DEPENDENCY_UNAVAILABLE"
            )
            reason = err.get("reason") if isinstance(err, Mapping) else "B_ERROR"
            status_kind = "TIMEOUT" if code == "TIMEOUT" else "REJECTED"
            if code in ("DEPENDENCY_UNAVAILABLE", "CAPABILITY_UNAVAILABLE"):
                status_kind = "UNAVAILABLE"
            return RoleSessionResult(
                status=status_kind,
                tenant_id=context.tenant_id,
                principal_id=context.principal_id,
                role_id=role_id,
                department_id=department_id,
                work_completed=False,
                error_code=str(code) if code else "DEPENDENCY_UNAVAILABLE",
                reason=str(reason) if reason else None,
            )

        session_obj = (
            raw.get("output")
            if isinstance(raw.get("output"), Mapping)
            else raw.get("session")
        )
        if not isinstance(session_obj, Mapping):
            return RoleSessionResult(
                status="UNAVAILABLE",
                tenant_id=context.tenant_id,
                principal_id=context.principal_id,
                role_id=role_id,
                department_id=department_id,
                work_completed=False,
                error_code="DEPENDENCY_UNAVAILABLE",
                reason="B_MISSING_SESSION_PAYLOAD",
            )

        sess_tenant = str(session_obj.get("tenant_id", context.tenant_id))
        if sess_tenant != context.tenant_id:
            return RoleSessionResult(
                status="REJECTED",
                tenant_id=context.tenant_id,
                principal_id=context.principal_id,
                role_id=role_id,
                department_id=department_id,
                work_completed=False,
                error_code="RESOURCE_NOT_VISIBLE",
                reason="B_SESSION_TENANT_MISMATCH",
            )

        scope_raw = session_obj.get("binding_scope", "ROLE_DEDICATED")
        try:
            scope = BindingScope(str(scope_raw))
        except ValueError:
            scope = BindingScope.ROLE_DEDICATED

        replayed = bool(
            raw.get("replayed", False) or session_obj.get("result_kind") == "REPLAYED"
        )
        rev_raw = session_obj.get("revision")
        revision = int(rev_raw) if isinstance(rev_raw, int) else None
        return RoleSessionResult(
            status="REPLAYED" if replayed else "CREATED",
            tenant_id=sess_tenant,
            principal_id=str(session_obj.get("principal_id", context.principal_id)),
            role_id=str(session_obj.get("role_id", role_id)),
            department_id=(
                str(session_obj["department_id"])
                if session_obj.get("department_id") is not None
                else department_id
            ),
            session_id=str(session_obj.get("session_id", "")),
            binding_scope=scope,
            revision=revision,
            work_completed=False,
        )

    def evaluate_role_run_status(
        self,
        context: TrustedContext | None,
        *,
        run_id: str,
    ) -> RoleRunStatusResult:
        """Inspect a B run and enforce that cancel/timeout/unknown/simulated != work completed."""
        if context is None or not context.is_authenticated or not context.tenant_id:
            return RoleRunStatusResult(
                status="REJECTED",
                tenant_id="" if context is None else context.tenant_id,
                principal_id="" if context is None else context.principal_id,
                run_id=run_id,
                work_completed=False,
                error_code="UNAUTHENTICATED",
                reason="UNTRUSTED_OR_MISSING_CONTEXT",
            )
        if not self._available:
            return RoleRunStatusResult(
                status="UNAVAILABLE",
                tenant_id=context.tenant_id,
                principal_id=context.principal_id,
                run_id=run_id,
                work_completed=False,
                error_code="DEPENDENCY_UNAVAILABLE",
                reason="B_RUNTIME_UNAVAILABLE",
            )
        try:
            presented = self._token_factory(context.tenant_id, context.principal_id)
        except Exception:  # noqa: BLE001 -- token construction failure is unavailable
            return RoleRunStatusResult(
                status="UNAVAILABLE",
                tenant_id=context.tenant_id,
                principal_id=context.principal_id,
                run_id=run_id,
                work_completed=False,
                error_code="DEPENDENCY_UNAVAILABLE",
                reason="B_TOKEN_FACTORY_EXCEPTION",
            )
        try:
            raw = self._runtime.get_run({"run_id": run_id}, presented=presented)
        except Exception:  # noqa: BLE001 -- fail closed on B boundary
            return RoleRunStatusResult(
                status="UNAVAILABLE",
                tenant_id=context.tenant_id,
                principal_id=context.principal_id,
                run_id=run_id,
                work_completed=False,
                error_code="DEPENDENCY_UNAVAILABLE",
                reason="B_GET_RUN_EXCEPTION",
            )
        return self._interpret_run_response(context, run_id=run_id, raw=raw)

    def cancel_role_run(
        self,
        context: TrustedContext | None,
        *,
        run_id: str,
        idempotency_key: str,
    ) -> RoleRunStatusResult:
        """Cancel a B run and guarantee ``work_completed=False``."""
        if context is None or not context.is_authenticated or not context.tenant_id:
            return RoleRunStatusResult(
                status="REJECTED",
                tenant_id="" if context is None else context.tenant_id,
                principal_id="" if context is None else context.principal_id,
                run_id=run_id,
                work_completed=False,
                error_code="UNAUTHENTICATED",
                reason="UNTRUSTED_OR_MISSING_CONTEXT",
            )
        if not self._available:
            return RoleRunStatusResult(
                status="UNAVAILABLE",
                tenant_id=context.tenant_id,
                principal_id=context.principal_id,
                run_id=run_id,
                work_completed=False,
                error_code="DEPENDENCY_UNAVAILABLE",
                reason="B_RUNTIME_UNAVAILABLE",
            )
        try:
            presented = self._token_factory(context.tenant_id, context.principal_id)
        except Exception:  # noqa: BLE001 -- token construction failure is unavailable
            return RoleRunStatusResult(
                status="UNAVAILABLE",
                tenant_id=context.tenant_id,
                principal_id=context.principal_id,
                run_id=run_id,
                work_completed=False,
                error_code="DEPENDENCY_UNAVAILABLE",
                reason="B_TOKEN_FACTORY_EXCEPTION",
            )
        try:
            raw = self._runtime.cancel_run(
                {
                    "run_id": run_id,
                    "idempotency_key": _to_uuid4(
                        f"cancel:{context.tenant_id}:{idempotency_key}"
                    ),
                },
                presented=presented,
            )
        except Exception:  # noqa: BLE001 -- fail closed on B boundary
            return RoleRunStatusResult(
                status="UNAVAILABLE",
                tenant_id=context.tenant_id,
                principal_id=context.principal_id,
                run_id=run_id,
                work_completed=False,
                error_code="DEPENDENCY_UNAVAILABLE",
                reason="B_CANCEL_RUN_EXCEPTION",
            )
        return self._interpret_run_response(context, run_id=run_id, raw=raw)

    def _interpret_run_response(
        self,
        context: TrustedContext,
        *,
        run_id: str,
        raw: Any,
    ) -> RoleRunStatusResult:
        if not isinstance(raw, Mapping):
            return RoleRunStatusResult(
                status="UNAVAILABLE",
                tenant_id=context.tenant_id,
                principal_id=context.principal_id,
                run_id=run_id,
                work_completed=False,
                error_code="DEPENDENCY_UNAVAILABLE",
                reason="B_INVALID_RUN_ENVELOPE",
            )
        if raw.get("ok") is False or "error" in raw:
            err = raw.get("error")
            code = (
                err.get("code")
                if isinstance(err, Mapping)
                else "DEPENDENCY_UNAVAILABLE"
            )
            reason = err.get("reason") if isinstance(err, Mapping) else "B_RUN_ERROR"
            if code == "TIMEOUT":
                status_str = "TIMEOUT"
            elif reason == "RESULT_UNKNOWN":
                status_str = "RESULT_UNKNOWN"
            elif code in ("DEPENDENCY_UNAVAILABLE", "CAPABILITY_UNAVAILABLE"):
                status_str = "UNAVAILABLE"
            else:
                status_str = "REJECTED"
            return RoleRunStatusResult(
                status=status_str,
                tenant_id=context.tenant_id,
                principal_id=context.principal_id,
                run_id=run_id,
                work_completed=False,
                error_code=str(code) if code else "DEPENDENCY_UNAVAILABLE",
                reason=str(reason) if reason else None,
            )

        out = raw.get("output") if isinstance(raw.get("output"), Mapping) else raw
        if not isinstance(out, Mapping):
            return RoleRunStatusResult(
                status="UNAVAILABLE",
                tenant_id=context.tenant_id,
                principal_id=context.principal_id,
                run_id=run_id,
                work_completed=False,
                error_code="DEPENDENCY_UNAVAILABLE",
                reason="B_MISSING_RUN_PAYLOAD",
            )

        if out.get("status") == "NO_RECORD":
            return RoleRunStatusResult(
                status="REJECTED",
                tenant_id=context.tenant_id,
                principal_id=context.principal_id,
                run_id=run_id,
                work_completed=False,
                error_code="RESOURCE_NOT_VISIBLE",
                reason="B_RUN_NOT_FOUND",
            )

        run_obj = out.get("run") if isinstance(out.get("run"), Mapping) else out
        if not isinstance(run_obj, Mapping):
            return RoleRunStatusResult(
                status="UNAVAILABLE",
                tenant_id=context.tenant_id,
                principal_id=context.principal_id,
                run_id=run_id,
                work_completed=False,
                error_code="DEPENDENCY_UNAVAILABLE",
                reason="B_MISSING_RUN_PAYLOAD",
            )

        run_tenant = str(run_obj.get("tenant_id", context.tenant_id))
        if run_tenant != context.tenant_id:
            return RoleRunStatusResult(
                status="REJECTED",
                tenant_id=context.tenant_id,
                principal_id=context.principal_id,
                run_id=run_id,
                work_completed=False,
                error_code="RESOURCE_NOT_VISIBLE",
                reason="B_RUN_TENANT_MISMATCH",
            )

        run_state = str(
            run_obj.get(
                "run_status",
                run_obj.get("state", out.get("result_kind", "RESULT_UNKNOWN")),
            )
        )
        is_simulated = bool(
            run_obj.get("output_origin", "SIMULATED") == "SIMULATED"
            and run_obj.get("is_simulated", True)
        )
        if run_state == "CANCELLED":
            status_str = "CANCELLED"
        elif run_state in ("TIMED_OUT", "TIMEOUT"):
            status_str = "TIMEOUT"
        elif run_state == "RESULT_UNKNOWN":
            status_str = "RESULT_UNKNOWN"
        else:
            status_str = "EVALUATED"

        # J-01 invariant: B runs (especially CANCELLED / TIMED_OUT / RESULT_UNKNOWN
        # / SIMULATED_RECORDED) never constitute business work completion; C
        # owns authoritative task completion.
        return RoleRunStatusResult(
            status=status_str,
            tenant_id=run_tenant,
            principal_id=str(run_obj.get("principal_id", context.principal_id)),
            run_id=str(run_obj.get("run_id", run_id)),
            session_id=(
                str(run_obj["session_id"])
                if run_obj.get("session_id") is not None
                else None
            ),
            role_id=(
                str(run_obj["role_id"]) if run_obj.get("role_id") is not None else None
            ),
            department_id=(
                str(run_obj["department_id"])
                if run_obj.get("department_id") is not None
                else None
            ),
            run_state=run_state,
            work_completed=False,
            is_simulated=is_simulated,
        )


class CWorkflowUnitVisibleTaskProvider:
    """Bridges Module C's ``InMemoryWorkflow`` + D/G/L gates to ``CWorkflowVisibleTaskAdapter`` (J-02).

    Implements ``list_tasks(body, *, presented=None) -> dict[str, object]``
    returning C's visible task collection envelope (``result_kind="TASK_COLLECTION"``)
    for the verified tenant together with a deterministic collection
    ``snapshot_id`` and operation-backed ``authoritative_completion`` (never
    inferring completion from ``task_state == "CLOSED"`` alone).

    Note: Manual ``authoritative_completion`` overrides are strictly test-fixture
    helpers (``allow_fixture_completion_overrides=True``, ``FIXTURE_ONLY``) and
    never constitute real Module C completion proofs. In default production mode
    (``allow_fixture_completion_overrides=False``), manual overrides are
    rejected, and any ``SIMULATED_RECORDED``, ``UNKNOWN``, or unproven
    ``CLOSED`` task returns ``authoritative_completion=None``.
    """

    def __init__(
        self,
        *,
        workflow: InMemoryWorkflow,
        identity: CIdentityPort,
        gate: CModuleGatePort,
        profiles: CProfilePort,
        workflow_service: Any | None = None,
        allow_fixture_completion_overrides: bool = False,
        authoritative_completion_overrides: Mapping[tuple[str, str], bool | None]
        | None = None,
    ) -> None:
        if type(allow_fixture_completion_overrides) is not bool:
            raise ValueError("allow_fixture_completion_overrides must be a bool")
        if (
            authoritative_completion_overrides is not None
            and not allow_fixture_completion_overrides
        ):
            raise ValueError(
                "FIXTURE_COMPLETION_OVERRIDES_REQUIRE_EXPLICIT_FIXTURE_MODE"
            )
        self._workflow = workflow
        self._identity = identity
        self._gate = gate
        self._profiles = profiles
        self._workflow_service = workflow_service
        self._allow_fixture_overrides = allow_fixture_completion_overrides
        self._overrides: dict[tuple[str, str], bool | None] = (
            dict(authoritative_completion_overrides)
            if authoritative_completion_overrides is not None
            else {}
        )

    @property
    def is_fixture_override_mode(self) -> bool:
        """Return whether manual completion overrides are enabled (fixture-only)."""
        return self._allow_fixture_overrides

    def set_authoritative_completion(
        self, tenant_id: str, task_id: str, value: bool | None
    ) -> None:
        """Fixture-only helper: set explicit completion override when fixture mode is enabled."""
        if not self._allow_fixture_overrides:
            raise ValueError(
                "FIXTURE_COMPLETION_OVERRIDES_REQUIRE_EXPLICIT_FIXTURE_MODE"
            )
        if value is not None and type(value) is not bool:
            raise ValueError("authoritative_completion override must be bool or None")
        self._overrides[(tenant_id, task_id)] = value

    def set_fixture_authoritative_completion(
        self, tenant_id: str, task_id: str, value: bool | None
    ) -> None:
        """Explicitly named fixture-only completion override setter."""
        self.set_authoritative_completion(tenant_id, task_id, value)

    def list_tasks(
        self,
        body: Mapping[str, object],
        *,
        presented: dict[str, object] | None = None,
    ) -> dict[str, object]:
        if self._workflow_service is not None:
            public_list = getattr(self._workflow_service, "list_tasks", None)
            if callable(public_list):
                res = public_list(dict(body), presented=presented)
                if isinstance(res, dict):
                    return res
        verified = self._identity.verify(presented)
        if verified.status != "AUTHENTICATED" or verified.context is None:
            return {
                "ok": False,
                "error": {
                    "code": (
                        "DEPENDENCY_UNAVAILABLE"
                        if verified.status == "UNAVAILABLE"
                        else "UNAUTHENTICATED"
                    ),
                    "reason": f"D_VERIFY_{verified.status}",
                    "dependency": "D",
                    "retryable": verified.status == "UNAVAILABLE",
                },
            }
        ctx = verified.context
        enterprise_id = body.get("enterprise_id")
        if isinstance(enterprise_id, str) and enterprise_id != ctx.tenant_id:
            return {
                "ok": False,
                "error": {
                    "code": "PERMISSION_DENIED",
                    "reason": "TENANT_MISMATCH",
                    "dependency": "D",
                    "retryable": False,
                },
            }
        sw = self._gate.module_enabled("C")
        if sw is not True:
            return {
                "ok": False,
                "error": {
                    "code": "MODULE_DISABLED"
                    if sw is False
                    else "DEPENDENCY_UNAVAILABLE",
                    "reason": f"C_GATE_{sw}",
                    "dependency": "G",
                    "retryable": sw is None,
                },
            }
        prof = self._profiles.load(ctx.tenant_id)
        if prof is None or not prof.present:
            return {
                "ok": False,
                "error": {
                    "code": "CONFIG_MISSING"
                    if prof is not None
                    else "DEPENDENCY_UNAVAILABLE",
                    "reason": "L_PROFILE_MISSING_OR_UNAVAILABLE",
                    "dependency": "L",
                    "retryable": prof is None,
                },
            }
        authz = self._identity.authorize(
            tenant_id=ctx.tenant_id,
            principal_id=ctx.principal_id,
            action="c.task.read",
        )
        if authz != "ALLOW":
            return {
                "ok": False,
                "error": {
                    "code": "PERMISSION_DENIED"
                    if authz == "DENY"
                    else "DEPENDENCY_UNAVAILABLE",
                    "reason": f"AUTHZ_{authz}",
                    "dependency": "D",
                    "retryable": authz != "DENY",
                },
            }

        unit = self._workflow.unit
        tenant_tasks = [
            rec
            for _task_id, rec in sorted(unit.tasks.items())
            if rec.tenant_id == ctx.tenant_id
        ]

        all_items: list[dict[str, object]] = []
        hasher = hashlib.sha256()
        hasher.update(ctx.tenant_id.encode("utf-8"))
        for rec in tenant_tasks:
            auth_comp = self._derive_authoritative_completion(
                ctx.tenant_id, rec.task_id, rec.state
            )
            item: dict[str, object] = {
                "task_id": rec.task_id,
                "tenant_id": rec.tenant_id,
                "owner_principal_id": rec.owner_principal_id,
                "task_state": rec.state,
                "authoritative_completion": auth_comp,
            }
            all_items.append(item)
            hasher.update(
                f"/{rec.task_id}:{rec.owner_principal_id}:{rec.state}:{auth_comp}".encode()
            )

        snapshot_id = f"c-snap-sha256-{hasher.hexdigest()[:24]}"
        req_snap = body.get("snapshot_id")
        if isinstance(req_snap, str) and req_snap and req_snap != snapshot_id:
            return {
                "ok": False,
                "error": {
                    "code": "CONFLICT",
                    "reason": "SNAPSHOT_INVALIDATED",
                    "dependency": None,
                    "retryable": True,
                },
            }

        limit_raw = body.get("limit", 200)
        offset_raw = body.get("offset", 0)
        limit = limit_raw if type(limit_raw) is int and limit_raw > 0 else 200
        offset = offset_raw if type(offset_raw) is int and offset_raw >= 0 else 0
        page = all_items[offset : offset + limit]
        has_more = (offset + len(page)) < len(all_items)
        next_offset: int | None = (offset + len(page)) if has_more else None

        return {
            "ok": True,
            "trace_id": f"trace-c-list-{ctx.tenant_id}",
            "output": {
                "result_kind": "TASK_COLLECTION",
                "tenant_id": ctx.tenant_id,
                "total_tasks": len(all_items),
                "limit": limit,
                "offset": offset,
                "has_more": has_more,
                "next_offset": next_offset,
                "snapshot_id": snapshot_id,
                "tasks": page,
            },
        }

    def _derive_authoritative_completion(
        self, tenant_id: str, task_id: str, task_state: str = "OPEN"
    ) -> bool | None:
        key = (tenant_id, task_id)
        if self._allow_fixture_overrides and key in self._overrides:
            return self._overrides[key]

        unit = self._workflow.unit
        task_ops = [
            op
            for _op_id, op in sorted(unit.operations.items())
            if op.tenant_id == tenant_id and op.task_id == task_id
        ]
        if not task_ops:
            if task_state in ("OPEN", "PAUSED", "CANCELLED"):
                return False
            # Never infer completion from task_state == 'CLOSED' without operation proof
            return None
        if any(
            op.state in ("SIMULATED_RECORDED", "UNKNOWN", "PENDING", "RUNNING")
            or op.handling == "SIMULATED_RECORDED"
            for op in task_ops
        ):
            return None
        latest = task_ops[-1]
        if latest.state == "SUCCEEDED" and latest.handling != "SIMULATED_RECORDED":
            return True
        if task_state == "CLOSED":
            return None
        return False


__all__ = [
    "BAiRuntimeSessionAdapter",
    "CWorkflowUnitVisibleTaskProvider",
    "JRolePortForB",
    "RoleRunStatusResult",
    "RoleSessionResult",
]
