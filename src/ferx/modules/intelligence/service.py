"""Intelligence application service implementation for Module K."""

from __future__ import annotations

import json
import re
from datetime import UTC

_A_EVIDENCE_PREFIXES: tuple[str, ...] = ("evidence:", "lineage:")
_I_SEMANTIC_PREFIXES: tuple[str, ...] = ("metric:", "semantic:")
_INVALID_EVIDENCE_TOKENS: frozenset[str] = frozenset(
    {"EXPIRED", "CONFLICT", "INVALID", "UNKNOWN"}
)

from ferx.modules.intelligence.repository import (
    ADataLineageProviderPort,
    DAuthProviderPort,
    FHealthProviderPort,
    GModuleSwitchPort,
    IntelligenceRepositoryPort,
    ISemanticsProviderPort,
    JDepartmentProviderPort,
    LEnterpriseConfigPort,
    TransactionPort,
)
from ferx.modules.intelligence.types import (
    AnalyzeIncidentRequest,
    AnalyzeIncidentResponse,
    AssignmentStatus,
    ConfidenceLevel,
    DetectIncidentsRequest,
    DetectIncidentsResponse,
    DispatchIncidentRequest,
    DispatchIncidentResponse,
    DispatchPlan,
    DispatchRuleType,
    DispatchStatus,
    ErrorCode,
    GetIncidentOwnerRequest,
    GetIncidentOwnerResponse,
    GetIncidentSummaryRequest,
    GetIncidentSummaryResponse,
    IncidentAnalysis,
    IncidentItem,
    IncidentOwnerInfo,
    IncidentSeverity,
    IncidentState,
    IncidentSummary,
    QueryStatus,
    ServiceError,
    TrustedContext,
)
from ferx.modules.intelligence.validation import (
    validate_analyze_incident_request,
    validate_detect_incidents_request,
    validate_dispatch_incident_request,
    validate_get_incident_owner_request,
    validate_get_incident_summary_request,
)


class IntelligenceService:
    """Core domain service for Module K intelligence & incident analysis."""

    def __init__(
        self,
        repository: IntelligenceRepositoryPort | None = None,
        transaction_port: TransactionPort | None = None,
        d_auth: DAuthProviderPort | None = None,
        g_switch: GModuleSwitchPort | None = None,
        l_config: LEnterpriseConfigPort | None = None,
        j_dept: JDepartmentProviderPort | None = None,
        f_health: FHealthProviderPort | None = None,
        a_data: ADataLineageProviderPort | None = None,
        i_semantics: ISemanticsProviderPort | None = None,
    ) -> None:
        self.repository = repository
        self.transaction_port = transaction_port
        self.d_auth = d_auth
        self.g_switch = g_switch
        self.l_config = l_config
        self.j_dept = j_dept
        self.f_health = f_health
        self.a_data = a_data
        self.i_semantics = i_semantics

    def _ensure_repository(self) -> IntelligenceRepositoryPort:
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
            enabled = self.g_switch.is_module_enabled("K")
        except Exception as exc:
            raise ServiceError(
                code=ErrorCode.DEPENDENCY_UNAVAILABLE,
                reason="G_SWITCH_ERROR",
                dependency="G",
            ) from exc
        if type(enabled) is not bool or not enabled:
            raise ServiceError(
                code=ErrorCode.MODULE_DISABLED,
                reason="MODULE_K_DISABLED",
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
            has_config = self.l_config.has_required_config(tenant_id, "K")
        except Exception as exc:
            raise ServiceError(
                code=ErrorCode.DEPENDENCY_UNAVAILABLE,
                reason="L_CONFIG_ERROR",
                dependency="L",
            ) from exc
        if type(has_config) is not bool or not has_config:
            raise ServiceError(
                code=ErrorCode.CONFIG_MISSING,
                reason="CONFIG_MISSING_FOR_MODULE_K",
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

    def _verify_soft_evidence_providers(
        self,
        tenant_id: str,
        evidence_refs: list[str],
    ) -> bool:
        """Verify evidence references against soft providers A and I by prefix.

        References starting with `evidence:` or `lineage:` are routed to `a_data`;
        references starting with `metric:` or `semantic:` are routed to `i_semantics`.
        Returns False (triggering UNKNOWN fallback) if a routed reference's corresponding
        provider is missing (None), unavailable, raises an exception, or rejects the reference.
        """
        a_refs = [
            ref
            for ref in evidence_refs
            if ref.strip().lower().startswith(_A_EVIDENCE_PREFIXES)
        ]
        if a_refs:
            if self.a_data is None:
                return False
            try:
                a_avail = self.a_data.is_available()
                if type(a_avail) is not bool or not a_avail:
                    return False
                for ref in a_refs:
                    verified = self.a_data.verify_evidence_reference(tenant_id, ref)
                    if type(verified) is not bool or not verified:
                        return False
            except Exception:  # noqa: BLE001
                return False

        i_refs = [
            ref
            for ref in evidence_refs
            if ref.strip().lower().startswith(_I_SEMANTIC_PREFIXES)
        ]
        if i_refs:
            if self.i_semantics is None:
                return False
            try:
                i_avail = self.i_semantics.is_available()
                if type(i_avail) is not bool or not i_avail:
                    return False
                for ref in i_refs:
                    recognized = self.i_semantics.is_term_recognized(tenant_id, ref)
                    if type(recognized) is not bool or not recognized:
                        return False
            except Exception:  # noqa: BLE001
                return False

        return True

    def detect_incidents(
        self,
        request: DetectIncidentsRequest,
        context: TrustedContext | None,
        raw_payload: bytes | str | None = None,
    ) -> DetectIncidentsResponse:
        """Detect synthetic incident events within designated scope."""
        ctx = validate_detect_incidents_request(request, context, raw_payload)
        self._check_d_identity(ctx)
        self._check_g_module()
        self._check_l_config(ctx.tenant_id)
        repo = self._ensure_repository()
        self._check_d_authorization(ctx, "k.incident.detect", request.source_scope.value)

        # Soft dependency F health snapshot probe: F failure/unavailability never blocks detection
        if self.f_health is not None:
            try:
                if self.f_health.is_available() is True:
                    _ = self.f_health.get_system_metrics(ctx.tenant_id)
            except Exception:  # noqa: BLE001, S110
                pass

        incidents_recs = repo.list_incidents(
            ctx.tenant_id,
            request.source_scope.value,
            request.time_range,
        )
        if not incidents_recs:
            return DetectIncidentsResponse(
                status=QueryStatus.NO_RECORD,
                incidents=[],
            )

        items = []
        for i in incidents_recs:
            evidence_refs: list[str] = []
            if i.evidence_references_json:
                try:
                    loaded = json.loads(i.evidence_references_json)
                    if isinstance(loaded, list):
                        evidence_refs = [
                            x for x in loaded if isinstance(x, str) and bool(x.strip())
                        ]
                except (json.JSONDecodeError, TypeError):
                    evidence_refs = []
            items.append(
                IncidentItem(
                    incident_id=i.incident_id,
                    title=i.title,
                    severity=IncidentSeverity(i.severity),
                    source_scope=i.source_scope,
                    detected_at=i.detected_at.astimezone(UTC).isoformat(),
                    is_synthetic=True,
                    evidence_references=evidence_refs,
                )
            )
        return DetectIncidentsResponse(
            status=QueryStatus.FOUND,
            incidents=items,
        )

    def analyze_incident(
        self,
        request: AnalyzeIncidentRequest,
        context: TrustedContext | None,
        raw_payload: bytes | str | None = None,
    ) -> AnalyzeIncidentResponse:
        """Query root cause hypothesis and evidence chain analysis report."""
        ctx = validate_analyze_incident_request(request, context, raw_payload)
        self._check_d_identity(ctx)
        self._check_g_module()
        self._check_l_config(ctx.tenant_id)

        repo = self._ensure_repository()

        incident = repo.get_incident(ctx.tenant_id, request.incident_id)
        if incident is None:
            # Foreign or non-existent incident: return RESOURCE_NOT_VISIBLE to prevent enumeration
            raise ServiceError(
                code=ErrorCode.RESOURCE_NOT_VISIBLE,
                reason=None,
            )

        self._check_d_authorization(ctx, "k.incident.analyze", request.incident_id)

        report = repo.get_analysis_report(ctx.tenant_id, request.incident_id)
        if report is None:
            return AnalyzeIncidentResponse(
                status=QueryStatus.NO_RECORD,
                analysis=None,
            )

        evidence_refs: list[str] = []
        is_unknown_evidence = False
        if report.evidence_references_json:
            try:
                loaded = json.loads(report.evidence_references_json)
                if isinstance(loaded, list):
                    for item in loaded:
                        if isinstance(item, str) and bool(item.strip()):
                            evidence_refs.append(item)
                            tokens = {
                                tok
                                for tok in re.split(r"[:_\-/,;\s]+", item.strip().upper())
                                if tok
                            }
                            if tokens & _INVALID_EVIDENCE_TOKENS:
                                is_unknown_evidence = True
                        else:
                            is_unknown_evidence = True
                else:
                    evidence_refs = []
                    is_unknown_evidence = True
            except (json.JSONDecodeError, TypeError):
                evidence_refs = []
                is_unknown_evidence = True
        else:
            is_unknown_evidence = True

        if not evidence_refs or not self._verify_soft_evidence_providers(
            ctx.tenant_id, evidence_refs
        ):
            is_unknown_evidence = True

        root_cause = report.root_cause_hypothesis
        conf_level_str = report.confidence_level
        try:
            conf_level = ConfidenceLevel(conf_level_str)
        except ValueError:
            conf_level = ConfidenceLevel.UNKNOWN

        # K-M2-EVIDENCE invariant: If evidence is missing, conflicting, expired, or malformed,
        # or if hypothesis/confidence is unknown or invalid, strictly return UNKNOWN for both.
        if (
            is_unknown_evidence
            or conf_level == ConfidenceLevel.UNKNOWN
            or not isinstance(root_cause, str)
            or not root_cause.strip()
            or root_cause.strip().upper() == "UNKNOWN"
        ):
            root_cause = "UNKNOWN"
            conf_level = ConfidenceLevel.UNKNOWN

        return AnalyzeIncidentResponse(
            status=QueryStatus.FOUND,
            analysis=IncidentAnalysis(
                incident_id=report.incident_id,
                root_cause_hypothesis=root_cause,
                evidence_references=evidence_refs,
                confidence_level=conf_level,
                is_synthetic=True,
            ),
        )

    def dispatch_incident(
        self,
        request: DispatchIncidentRequest,
        context: TrustedContext | None,
        raw_payload: bytes | str | None = None,
    ) -> DispatchIncidentResponse:
        """Generate assisted dispatch recommendation plan."""
        ctx = validate_dispatch_incident_request(request, context, raw_payload)
        self._check_d_identity(ctx)
        self._check_g_module()
        self._check_l_config(ctx.tenant_id)

        repo = self._ensure_repository()

        incident = repo.get_incident(ctx.tenant_id, request.incident_id)
        if incident is None:
            raise ServiceError(
                code=ErrorCode.RESOURCE_NOT_VISIBLE,
                reason=None,
            )

        self._check_d_authorization(ctx, "k.incident.dispatch", request.incident_id)

        # K-M2-REPLAY invariant: Closed or resolved incidents never generate or replay dispatch plans
        if incident.status in ("RESOLVED", "CLOSED"):
            return DispatchIncidentResponse(
                status=QueryStatus.NO_RECORD,
                dispatch_plan=None,
            )

        plan = repo.get_dispatch_plan(ctx.tenant_id, request.incident_id)
        rule_id = plan.dispatch_rule_id if plan and plan.dispatch_rule_id else "RULE-SYNTH-FIXED-01"

        # Soft dependency J evaluation with robust error boundary
        j_connected = False
        if self.j_dept is not None:
            try:
                avail = self.j_dept.is_available()
                j_connected = type(avail) is bool and avail
            except Exception:  # noqa: BLE001
                j_connected = False

        # K-NEG-08 / K-M2-DEPENDENCY invariant: When J is disconnected or role cannot be resolved,
        # both suggested_assignee_role and target_department_id MUST be None (PENDING_RESOLUTION).
        if not j_connected or self.j_dept is None:
            return DispatchIncidentResponse(
                status=QueryStatus.FOUND,
                dispatch_plan=DispatchPlan(
                    incident_id=request.incident_id,
                    suggested_assignee_role=None,
                    target_department_id=None,
                    dispatch_status=DispatchStatus.PENDING_RESOLUTION,
                    rule_type=DispatchRuleType.SYNTHETIC_FIXED_RULE,
                    dispatch_rule_id=rule_id,
                    requires_manual_confirmation=True,
                    is_synthetic=True,
                ),
            )

        candidate_role = (
            plan.suggested_assignee_role
            if plan is not None and plan.suggested_assignee_role
            else "role-eng-lead"
        )
        try:
            role_dept = self.j_dept.resolve_role_department(ctx.tenant_id, candidate_role)
        except Exception:  # noqa: BLE001
            role_dept = None

        if (
            isinstance(role_dept, tuple)
            and len(role_dept) == 2
            and isinstance(role_dept[1], str)
            and bool(role_dept[1].strip())
        ):
            _, dept_id = role_dept
            resolved_dept = (
                request.target_department_id
                or (plan.target_department_id if plan is not None else None)
                or dept_id
            )
            return DispatchIncidentResponse(
                status=QueryStatus.FOUND,
                dispatch_plan=DispatchPlan(
                    incident_id=request.incident_id,
                    suggested_assignee_role=candidate_role,
                    target_department_id=resolved_dept,
                    dispatch_status=DispatchStatus.RESOLVED,
                    rule_type=DispatchRuleType.SYNTHETIC_FIXED_RULE,
                    dispatch_rule_id=rule_id,
                    requires_manual_confirmation=True,
                    is_synthetic=True,
                ),
            )

        return DispatchIncidentResponse(
            status=QueryStatus.FOUND,
            dispatch_plan=DispatchPlan(
                incident_id=request.incident_id,
                suggested_assignee_role=None,
                target_department_id=None,
                dispatch_status=DispatchStatus.PENDING_RESOLUTION,
                rule_type=DispatchRuleType.SYNTHETIC_FIXED_RULE,
                dispatch_rule_id=rule_id,
                requires_manual_confirmation=True,
                is_synthetic=True,
            ),
        )

    def get_incident_owner(
        self,
        request: GetIncidentOwnerRequest,
        context: TrustedContext | None,
        raw_payload: bytes | str | None = None,
    ) -> GetIncidentOwnerResponse:
        """Resolve authoritative incident owner and assignment state."""
        ctx = validate_get_incident_owner_request(request, context, raw_payload)
        self._check_d_identity(ctx)
        self._check_g_module()
        self._check_l_config(ctx.tenant_id)

        repo = self._ensure_repository()

        incident = repo.get_incident(ctx.tenant_id, request.incident_id)
        if incident is None:
            raise ServiceError(
                code=ErrorCode.RESOURCE_NOT_VISIBLE,
                reason=None,
            )

        self._check_d_authorization(ctx, "k.owner.resolve", request.incident_id)

        owner_rec = repo.get_incident_owner(ctx.tenant_id, request.incident_id)
        if (
            owner_rec is None
            or not isinstance(owner_rec.assigned_role_id, str)
            or not owner_rec.assigned_role_id.strip()
        ):
            # Legal visible incident in this enterprise, but owner has not been assigned yet:
            # Return status=FOUND, owner_info non-null with assigned_role_id=None, assignment_status=UNASSIGNED
            inc_status_str = owner_rec.status if owner_rec is not None else incident.status
            return GetIncidentOwnerResponse(
                status=QueryStatus.FOUND,
                owner_info=IncidentOwnerInfo(
                    incident_id=incident.incident_id,
                    tenant_id=ctx.tenant_id,
                    assigned_role_id=None,
                    department_id=None,
                    assignment_status=AssignmentStatus.UNASSIGNED,
                    status=IncidentState(inc_status_str),
                ),
            )

        return GetIncidentOwnerResponse(
            status=QueryStatus.FOUND,
            owner_info=IncidentOwnerInfo(
                incident_id=owner_rec.incident_id,
                tenant_id=owner_rec.tenant_id,
                assigned_role_id=owner_rec.assigned_role_id,
                department_id=owner_rec.department_id,
                assignment_status=AssignmentStatus(owner_rec.assignment_status),
                status=IncidentState(owner_rec.status),
            ),
        )

    def get_incident_summary(
        self,
        request: GetIncidentSummaryRequest,
        context: TrustedContext | None,
        raw_payload: bytes | str | None = None,
    ) -> GetIncidentSummaryResponse:
        """Aggregate macro incident metrics for management dashboard."""
        ctx = validate_get_incident_summary_request(request, context, raw_payload)
        self._check_d_identity(ctx)
        self._check_g_module()
        self._check_l_config(ctx.tenant_id)
        repo = self._ensure_repository()
        self._check_d_authorization(ctx, "k.summary.view", ctx.tenant_id)

        stats = repo.get_summary(ctx.tenant_id, request.time_range)
        if stats["total_incidents"] == 0:
            return GetIncidentSummaryResponse(
                status=QueryStatus.NO_RECORD,
                summary=None,
            )

        return GetIncidentSummaryResponse(
            status=QueryStatus.FOUND,
            summary=IncidentSummary(**stats),
        )
