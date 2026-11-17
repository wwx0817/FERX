"""Module J (M3, J-04 & J-05): Executable recovery/restart driver, F backup manifest, and 6-table seed assets.

Implements:
1. ``J_SEEDED_TABLES`` & ``render_j_synthetic_seed_sql``: deterministic 2-tenant
   synthetic SQL seed covering all 6 Module J tables (``j_departments``,
   ``j_roles``, ``j_department_members``, ``j_agent_configs``,
   ``j_pipeline_snapshots``, ``j_requests``) with composite ``(tenant_id, ...)``
   keys, ``revision``, L/D revision bindings, and ``COMMITTED`` request ledger
   rows.
2. ``prepare_j_backup_manifest``: D/G/L-gated F backup manifest preparation
   across all 6 Module J tables with ``member_set_digest`` and deterministic
   ``manifest_digest``.
3. ``verify_j_recovery_readback``: post-restart / post-recovery readback
   verification of department hierarchy, role resolution, member snapshot
   digest, agent config revision & L/D bindings, B session binding, and C task
   denominator.
4. ``execute_j_recovery_driver`` & ``run_j_driver_cli``: executable Linux
   recovery/restart & role-flow driver with:
   - Non-simulated external ``permit_verifier`` gate (caller ``permit=True`` or
     CLI ``--permit`` never self-authorizes when ``allow_simulated=False``).
   - Pre-callback D/G/L and ``DepartmentsService`` visibility preflight
     (``RESOURCE_NOT_VISIBLE`` / cross-tenant / missing role / revision drift
     rejected with 0 runner callbacks).
   - Attempt ledger (``InMemoryJRecoveryAttemptLedger``) preserving ``UNKNOWN``
     and ``RUNNING`` states with 0 secondary callbacks, and returning a
     detached copy on ``COMPLETED`` replay without mutating stored history.
   - Strict subprocess exit-code classification (0, 2, 3, 4, 124/timeout,
     signal < 0, non-zero).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import subprocess
import threading
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any, Protocol

from ferx.modules.departments.models import Base
from ferx.modules.departments.service import DepartmentsService
from ferx.modules.departments.types import (
    ErrorCode,
    FieldStatus,
    GetAgentProfileRequest,
    GetDepartmentProgressRequest,
    GetDepartmentStructureRequest,
    QueryStatus,
    ResolveRoleRequest,
    ServiceError,
    SessionBindingStatus,
    SnapshotDepartmentMembersRequest,
    TrustedContext,
)

J_SEEDED_TABLES: tuple[str, ...] = (
    "j_departments",
    "j_roles",
    "j_department_members",
    "j_agent_configs",
    "j_pipeline_snapshots",
    "j_requests",
)

J_EXECUTABLE_ASSET_ID = "ferx-j-m3-recovery-driver-v1"


def _is_valid_git_hex40(value: str) -> bool:
    if not isinstance(value, str) or len(value) != 40:
        return False
    return all(ch in "0123456789abcdef" for ch in value)


def _sql_quote(value: str) -> str:
    if not value or any(ch in value for ch in ("'", ";", "\x00", "\n", "\r", "--")):
        raise ValueError(f"Unsafe SQL identifier/literal value: {value!r}")
    return "'" + value.replace("'", "''") + "'"


def render_j_synthetic_seed_sql(
    *,
    tenant_alpha: str = "tenant-j-alpha",
    tenant_beta: str = "tenant-j-beta",
) -> str:
    """Render deterministic 2-tenant synthetic seed SQL across all 6 Module J tables.

    All rows are explicitly marked ``is_simulated = TRUE`` where applicable and
    use composite ``(tenant_id, ...)`` keys aligned with ``Base.metadata``.
    """
    if tenant_alpha == tenant_beta:
        raise ValueError("tenant_alpha and tenant_beta must be distinct")
    ta = _sql_quote(tenant_alpha)
    tb = _sql_quote(tenant_beta)

    meta_tables = set(Base.metadata.tables.keys())
    missing = set(J_SEEDED_TABLES) - meta_tables
    if missing:
        raise RuntimeError(f"Missing J ORM tables in Base.metadata: {sorted(missing)}")

    seed_ts = "'2026-10-27T00:00:00+00:00'"
    lines: list[str] = [
        "-- FERX Module J (P1-J-M3-01) Synthetic 2-Tenant 6-Table Seed SQL",
        "-- Coverage: j_departments, j_roles, j_department_members, j_agent_configs, j_pipeline_snapshots, j_requests",
        "BEGIN;",
        "SET CONSTRAINTS fk_j_dept_manager_role_same_tenant DEFERRED;",
    ]

    for idx, (t_raw, t_sql) in enumerate(
        ((tenant_alpha, ta), (tenant_beta, tb)), start=1
    ):
        dept_root = _sql_quote(f"dept-root-{idx}")
        dept_sub = _sql_quote(f"dept-ops-{idx}")
        role_mgr = _sql_quote(f"role-mgr-{idx}")
        role_staff = _sql_quote(f"role-staff-{idx}")
        member_1 = _sql_quote(f"member-{idx}-01")
        member_2 = _sql_quote(f"member-{idx}-02")
        princ_1 = _sql_quote(f"principal-{idx}-01")
        princ_2 = _sql_quote(f"principal-{idx}-02")
        cfg_id = _sql_quote(f"cfg-{t_raw}-role-mgr-{idx}")
        l_prof_raw = f"l-prof-{t_raw}"
        l_prof = _sql_quote(l_prof_raw)
        cfg_src_ver = _sql_quote(f"{l_prof_raw}@r{idx}")
        snap_id = _sql_quote(f"snap-{t_raw}-01")
        pipe_id = _sql_quote(f"pipe-ops-{idx}")
        idem_key = _sql_quote(f"idem-j-seed-{idx}-01")
        digest_hex = hashlib.sha256(f"{t_raw}:seed:{idx}".encode()).hexdigest()
        req_digest = _sql_quote(f"j-req-sha256-{digest_hex}")
        audit_ref = _sql_quote(f"d-audit-seed-{t_raw}-{idx}")
        receipt_ref = _sql_quote(f"j-cfg-rcpt-seed-{t_raw}-{idx}")

        lines.extend(
            [
                f"-- Tenant {t_raw}",
                (
                    "INSERT INTO j_departments "
                    "(tenant_id, department_id, department_name, parent_id, manager_role_id, is_active, revision, created_at, updated_at) "
                    f"VALUES ({t_sql}, {dept_root}, 'Root Department {idx}', NULL, {role_mgr}, TRUE, 1, {seed_ts}, {seed_ts});"
                ),
                (
                    "INSERT INTO j_departments "
                    "(tenant_id, department_id, department_name, parent_id, manager_role_id, is_active, revision, created_at, updated_at) "
                    f"VALUES ({t_sql}, {dept_sub}, 'Operations Department {idx}', {dept_root}, {role_mgr}, TRUE, 1, {seed_ts}, {seed_ts});"
                ),
                (
                    "INSERT INTO j_roles "
                    "(tenant_id, role_id, department_id, role_name, permission_level, is_active, revision, created_at) "
                    f"VALUES ({t_sql}, {role_mgr}, {dept_root}, 'Department Manager {idx}', 'MANAGER', TRUE, 1, {seed_ts});"
                ),
                (
                    "INSERT INTO j_roles "
                    "(tenant_id, role_id, department_id, role_name, permission_level, is_active, revision, created_at) "
                    f"VALUES ({t_sql}, {role_staff}, {dept_sub}, 'Operations Specialist {idx}', 'STAFF', TRUE, 1, {seed_ts});"
                ),
                (
                    "INSERT INTO j_department_members "
                    "(tenant_id, member_id, department_id, principal_id, display_name, role_id, created_at) "
                    f"VALUES ({t_sql}, {member_1}, {dept_root}, {princ_1}, 'Manager Principal {idx}', {role_mgr}, {seed_ts});"
                ),
                (
                    "INSERT INTO j_department_members "
                    "(tenant_id, member_id, department_id, principal_id, display_name, role_id, created_at) "
                    f"VALUES ({t_sql}, {member_2}, {dept_sub}, {princ_2}, 'Staff Principal {idx}', {role_staff}, {seed_ts});"
                ),
                (
                    "INSERT INTO j_agent_configs "
                    "(tenant_id, config_id, role_id, agent_name, mode, capabilities_json, config_source_version, mode_selection_rule, is_simulated, revision, l_profile_id, l_revision, d_policy_revision, created_at) "
                    f"VALUES ({t_sql}, {cfg_id}, {role_mgr}, 'Manager Copilot {idx}', 'COPILOT_ASSIST', '[\"doc.read\"]', {cfg_src_ver}, 'D_POLICY_REV_{idx}', TRUE, 1, {l_prof}, {idx}, {idx}, {seed_ts});"
                ),
                (
                    "INSERT INTO j_pipeline_snapshots "
                    "(tenant_id, snapshot_id, department_id, pipeline_id, health_status, active_tasks_count, bottlenecks_json, is_simulated, snapshot_time) "
                    f"VALUES ({t_sql}, {snap_id}, {dept_root}, {pipe_id}, 'HEALTHY', 2, '[]', TRUE, {seed_ts});"
                ),
                (
                    "INSERT INTO j_requests "
                    "(tenant_id, operation, idempotency_key, payload_digest, state, audit_ref, receipt, created_at) "
                    f"VALUES ({t_sql}, 'j.agent.configure', {idem_key}, {req_digest}, 'COMMITTED', {audit_ref}, {receipt_ref}, {seed_ts});"
                ),
            ]
        )

    lines.append("COMMIT;")
    return "\n".join(lines) + "\n"


@dataclass(frozen=True)
class JBackupManifest:
    """Module J backup manifest for Module F integration (J-04)."""

    asset_id: str
    tenant_id: str
    department_id: str
    role_id: str
    tables: tuple[str, ...]
    department_count: int
    member_count: int
    member_set_digest: str
    agent_config_revision: int
    l_profile_id: str | None
    l_revision: int | None
    d_policy_revision: int | None
    is_simulated: bool
    manifest_digest: str


@dataclass(frozen=True)
class JRecoveryReadbackReport:
    """Post-recovery / post-restart readback verification report (J-04 & J-05)."""

    verified: bool
    status: str  # "VERIFIED" | "DRIFT_DETECTED" | "REJECTED" | "UNAVAILABLE"
    tenant_id: str
    department_id: str
    role_id: str
    department_count: int = 0
    member_count: int = 0
    member_set_digest: str | None = None
    agent_config_revision: int | None = None
    l_profile_id: str | None = None
    l_revision: int | None = None
    d_policy_revision: int | None = None
    is_simulated: bool = True
    b_session_status: str | None = None
    b_session_id: str | None = None
    c_total_tasks: int | None = None
    c_completed_tasks: int | None = None
    c_source_snapshot: str | None = None
    error_code: str | None = None
    reason: str | None = None


def prepare_j_backup_manifest(
    context: TrustedContext | None,
    service: DepartmentsService,
    *,
    department_id: str,
    role_id: str,
    expected_l_revision: int | None = None,
    expected_d_policy_revision: int | None = None,
) -> JBackupManifest:
    """Prepare a deterministic Module J backup manifest after D/G/L and visibility checks."""
    tenant_id = "" if context is None else context.tenant_id
    dept_resp = service.get_department_structure(
        GetDepartmentStructureRequest(
            enterprise_id=tenant_id,
            parent_department_id=None,
        ),
        context,
    )
    if dept_resp.status is not QueryStatus.FOUND or not any(
        d.department_id == department_id for d in dept_resp.departments
    ):
        raise ServiceError(
            code=ErrorCode.RESOURCE_NOT_VISIBLE,
            reason="BACKUP_DEPARTMENT_NOT_VISIBLE",
            field="department_id",
        )

    role_resp = service.resolve_role_department(
        ResolveRoleRequest(
            enterprise_id=tenant_id,
            role_id=role_id,
            department_id=department_id,
        ),
        context,
    )
    if role_resp.status is not QueryStatus.FOUND or role_resp.role_info is None:
        raise ServiceError(
            code=ErrorCode.RESOURCE_NOT_VISIBLE,
            reason="BACKUP_ROLE_NOT_VISIBLE",
            field="role_id",
        )

    snap_resp = service.snapshot_department_members(
        SnapshotDepartmentMembersRequest(
            enterprise_id=tenant_id,
            department_id=department_id,
        ),
        context,
    )
    if snap_resp.status is not QueryStatus.FOUND or not snap_resp.version:
        raise ServiceError(
            code=ErrorCode.RESOURCE_NOT_VISIBLE,
            reason="BACKUP_MEMBER_SNAPSHOT_MISSING",
            field="department_id",
        )

    prof_resp = service.get_agent_profile(
        GetAgentProfileRequest(
            enterprise_id=tenant_id,
            role_id=role_id,
        ),
        context,
    )
    if prof_resp.status is not QueryStatus.FOUND or prof_resp.agent_profile is None:
        raise ServiceError(
            code=ErrorCode.RESOURCE_NOT_VISIBLE,
            reason="BACKUP_AGENT_PROFILE_MISSING",
            field="role_id",
        )

    repo = service.repository
    raw_prof = repo.get_agent_profile(tenant_id, role_id) if repo is not None else None
    cfg_rev = raw_prof.revision if raw_prof is not None else 1
    l_prof_id = raw_prof.l_profile_id if raw_prof is not None else None
    l_rev = raw_prof.l_revision if raw_prof is not None else None
    d_rev = raw_prof.d_policy_revision if raw_prof is not None else None

    if expected_l_revision is not None and l_rev != expected_l_revision:
        raise ServiceError(
            code=ErrorCode.VALIDATION_FAILED,
            reason="L_REVISION_DRIFT_AT_BACKUP",
            dependency="L",
        )
    if expected_d_policy_revision is not None and d_rev != expected_d_policy_revision:
        raise ServiceError(
            code=ErrorCode.VALIDATION_FAILED,
            reason="D_POLICY_REVISION_DRIFT_AT_BACKUP",
            dependency="D",
        )

    payload = json.dumps(
        {
            "tenant_id": tenant_id,
            "department_id": department_id,
            "role_id": role_id,
            "tables": list(J_SEEDED_TABLES),
            "department_count": len(dept_resp.departments),
            "member_count": len(snap_resp.members),
            "member_set_digest": snap_resp.version,
            "agent_config_revision": cfg_rev,
            "l_profile_id": l_prof_id,
            "l_revision": l_rev,
            "d_policy_revision": d_rev,
            "is_simulated": prof_resp.agent_profile.is_simulated,
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    digest = "j-manifest-sha256-" + hashlib.sha256(payload.encode("utf-8")).hexdigest()
    return JBackupManifest(
        asset_id=J_EXECUTABLE_ASSET_ID,
        tenant_id=tenant_id,
        department_id=department_id,
        role_id=role_id,
        tables=J_SEEDED_TABLES,
        department_count=len(dept_resp.departments),
        member_count=len(snap_resp.members),
        member_set_digest=snap_resp.version,
        agent_config_revision=cfg_rev,
        l_profile_id=l_prof_id,
        l_revision=l_rev,
        d_policy_revision=d_rev,
        is_simulated=prof_resp.agent_profile.is_simulated,
        manifest_digest=digest,
    )


def verify_j_recovery_readback(
    context: TrustedContext | None,
    service: DepartmentsService,
    *,
    department_id: str,
    role_id: str,
    expected_agent_revision: int | None = None,
    expected_l_revision: int | None = None,
    expected_d_policy_revision: int | None = None,
    expected_member_set_digest: str | None = None,
    expected_session_id: str | None = None,
    expected_c_total_tasks: int | None = None,
) -> JRecoveryReadbackReport:
    """Verify Module J post-recovery / post-restart state through public service calls."""
    tenant_id = "" if context is None else context.tenant_id
    try:
        dept_resp = service.get_department_structure(
            GetDepartmentStructureRequest(
                enterprise_id=tenant_id,
                parent_department_id=None,
            ),
            context,
        )
        role_resp = service.resolve_role_department(
            ResolveRoleRequest(
                enterprise_id=tenant_id,
                role_id=role_id,
                department_id=department_id,
            ),
            context,
        )
        snap_resp = service.snapshot_department_members(
            SnapshotDepartmentMembersRequest(
                enterprise_id=tenant_id,
                department_id=department_id,
            ),
            context,
        )
        prof_resp = service.get_agent_profile(
            GetAgentProfileRequest(
                enterprise_id=tenant_id,
                role_id=role_id,
            ),
            context,
        )
        prog_resp = service.get_department_progress(
            GetDepartmentProgressRequest(
                enterprise_id=tenant_id,
                department_id=department_id,
            ),
            context,
        )
    except ServiceError as exc:
        status_kind = (
            "UNAVAILABLE"
            if exc.code
            in (
                ErrorCode.DEPENDENCY_UNAVAILABLE,
                ErrorCode.CAPABILITY_UNAVAILABLE,
                ErrorCode.TIMEOUT,
            )
            else "REJECTED"
        )
        return JRecoveryReadbackReport(
            verified=False,
            status=status_kind,
            tenant_id=tenant_id,
            department_id=department_id,
            role_id=role_id,
            error_code=exc.code.value,
            reason=exc.reason or exc.code.value,
        )
    except Exception as exc:  # noqa: BLE001 -- fail closed on readback boundary
        return JRecoveryReadbackReport(
            verified=False,
            status="UNAVAILABLE",
            tenant_id=tenant_id,
            department_id=department_id,
            role_id=role_id,
            error_code=ErrorCode.DEPENDENCY_UNAVAILABLE.value,
            reason=f"READBACK_EXCEPTION:{type(exc).__name__}",
        )

    if dept_resp.status is not QueryStatus.FOUND or not any(
        d.department_id == department_id for d in dept_resp.departments
    ):
        return JRecoveryReadbackReport(
            verified=False,
            status="REJECTED",
            tenant_id=tenant_id,
            department_id=department_id,
            role_id=role_id,
            error_code=ErrorCode.RESOURCE_NOT_VISIBLE.value,
            reason="DEPARTMENT_NOT_FOUND_ON_READBACK",
        )

    if (
        role_resp.status is not QueryStatus.FOUND
        or role_resp.role_info is None
        or role_resp.role_info.department_id != department_id
        or not role_resp.role_info.is_active
    ):
        return JRecoveryReadbackReport(
            verified=False,
            status="REJECTED",
            tenant_id=tenant_id,
            department_id=department_id,
            role_id=role_id,
            error_code=ErrorCode.RESOURCE_NOT_VISIBLE.value,
            reason="ROLE_NOT_FOUND_OR_INACTIVE_ON_READBACK",
        )

    if (
        snap_resp.status is not QueryStatus.FOUND
        or not snap_resp.version
        or prof_resp.status is not QueryStatus.FOUND
        or prof_resp.agent_profile is None
    ):
        return JRecoveryReadbackReport(
            verified=False,
            status="REJECTED",
            tenant_id=tenant_id,
            department_id=department_id,
            role_id=role_id,
            error_code=ErrorCode.RESOURCE_NOT_VISIBLE.value,
            reason="PROFILE_OR_SNAPSHOT_MISSING_ON_READBACK",
        )

    repo = service.repository
    raw_prof = repo.get_agent_profile(tenant_id, role_id) if repo is not None else None
    cfg_rev = raw_prof.revision if raw_prof is not None else 1
    l_prof_id = raw_prof.l_profile_id if raw_prof is not None else None
    l_rev = raw_prof.l_revision if raw_prof is not None else None
    d_rev = raw_prof.d_policy_revision if raw_prof is not None else None
    is_sim = prof_resp.agent_profile.is_simulated

    b_binding = prof_resp.agent_profile.session_binding
    b_status = b_binding.status.value
    b_sess_id = b_binding.session_id

    c_total: int | None = None
    c_comp: int | None = None
    c_snap: str | None = None
    if prog_resp.progress_summary is not None:
        ts = prog_resp.progress_summary.tasks_summary
        c_total = ts.total_tasks
        c_comp = ts.completed_tasks
        c_snap = ts.source_snapshot

    if expected_agent_revision is not None and cfg_rev != expected_agent_revision:
        return JRecoveryReadbackReport(
            verified=False,
            status="DRIFT_DETECTED",
            tenant_id=tenant_id,
            department_id=department_id,
            role_id=role_id,
            department_count=len(dept_resp.departments),
            member_count=len(snap_resp.members),
            member_set_digest=snap_resp.version,
            agent_config_revision=cfg_rev,
            l_profile_id=l_prof_id,
            l_revision=l_rev,
            d_policy_revision=d_rev,
            is_simulated=is_sim,
            b_session_status=b_status,
            b_session_id=b_sess_id,
            c_total_tasks=c_total,
            c_completed_tasks=c_comp,
            c_source_snapshot=c_snap,
            error_code=ErrorCode.VALIDATION_FAILED.value,
            reason=f"AGENT_CONFIG_REVISION_MISMATCH:expected={expected_agent_revision},actual={cfg_rev}",
        )

    if expected_l_revision is not None and l_rev != expected_l_revision:
        return JRecoveryReadbackReport(
            verified=False,
            status="DRIFT_DETECTED",
            tenant_id=tenant_id,
            department_id=department_id,
            role_id=role_id,
            department_count=len(dept_resp.departments),
            member_count=len(snap_resp.members),
            member_set_digest=snap_resp.version,
            agent_config_revision=cfg_rev,
            l_profile_id=l_prof_id,
            l_revision=l_rev,
            d_policy_revision=d_rev,
            is_simulated=is_sim,
            b_session_status=b_status,
            b_session_id=b_sess_id,
            c_total_tasks=c_total,
            c_completed_tasks=c_comp,
            c_source_snapshot=c_snap,
            error_code=ErrorCode.VALIDATION_FAILED.value,
            reason=f"L_REVISION_MISMATCH:expected={expected_l_revision},actual={l_rev}",
        )

    if expected_d_policy_revision is not None and d_rev != expected_d_policy_revision:
        return JRecoveryReadbackReport(
            verified=False,
            status="DRIFT_DETECTED",
            tenant_id=tenant_id,
            department_id=department_id,
            role_id=role_id,
            department_count=len(dept_resp.departments),
            member_count=len(snap_resp.members),
            member_set_digest=snap_resp.version,
            agent_config_revision=cfg_rev,
            l_profile_id=l_prof_id,
            l_revision=l_rev,
            d_policy_revision=d_rev,
            is_simulated=is_sim,
            b_session_status=b_status,
            b_session_id=b_sess_id,
            c_total_tasks=c_total,
            c_completed_tasks=c_comp,
            c_source_snapshot=c_snap,
            error_code=ErrorCode.VALIDATION_FAILED.value,
            reason=f"D_POLICY_REVISION_MISMATCH:expected={expected_d_policy_revision},actual={d_rev}",
        )

    if (
        expected_member_set_digest is not None
        and snap_resp.version != expected_member_set_digest
    ):
        return JRecoveryReadbackReport(
            verified=False,
            status="DRIFT_DETECTED",
            tenant_id=tenant_id,
            department_id=department_id,
            role_id=role_id,
            department_count=len(dept_resp.departments),
            member_count=len(snap_resp.members),
            member_set_digest=snap_resp.version,
            agent_config_revision=cfg_rev,
            l_profile_id=l_prof_id,
            l_revision=l_rev,
            d_policy_revision=d_rev,
            is_simulated=is_sim,
            b_session_status=b_status,
            b_session_id=b_sess_id,
            c_total_tasks=c_total,
            c_completed_tasks=c_comp,
            c_source_snapshot=c_snap,
            error_code=ErrorCode.VALIDATION_FAILED.value,
            reason="MEMBER_SET_DIGEST_MISMATCH",
        )

    if expected_session_id is not None and (
        b_binding.status is not SessionBindingStatus.BOUND
        or b_sess_id != expected_session_id
    ):
        return JRecoveryReadbackReport(
            verified=False,
            status="DRIFT_DETECTED",
            tenant_id=tenant_id,
            department_id=department_id,
            role_id=role_id,
            department_count=len(dept_resp.departments),
            member_count=len(snap_resp.members),
            member_set_digest=snap_resp.version,
            agent_config_revision=cfg_rev,
            l_profile_id=l_prof_id,
            l_revision=l_rev,
            d_policy_revision=d_rev,
            is_simulated=is_sim,
            b_session_status=b_status,
            b_session_id=b_sess_id,
            c_total_tasks=c_total,
            c_completed_tasks=c_comp,
            c_source_snapshot=c_snap,
            error_code=ErrorCode.VALIDATION_FAILED.value,
            reason=f"B_SESSION_BINDING_MISMATCH:expected={expected_session_id},actual={b_sess_id}",
        )

    if expected_c_total_tasks is not None and (
        prog_resp.progress_summary is None
        or prog_resp.progress_summary.tasks_summary.status is not FieldStatus.MEASURED
        or c_total != expected_c_total_tasks
    ):
        return JRecoveryReadbackReport(
            verified=False,
            status="DRIFT_DETECTED",
            tenant_id=tenant_id,
            department_id=department_id,
            role_id=role_id,
            department_count=len(dept_resp.departments),
            member_count=len(snap_resp.members),
            member_set_digest=snap_resp.version,
            agent_config_revision=cfg_rev,
            l_profile_id=l_prof_id,
            l_revision=l_rev,
            d_policy_revision=d_rev,
            is_simulated=is_sim,
            b_session_status=b_status,
            b_session_id=b_sess_id,
            c_total_tasks=c_total,
            c_completed_tasks=c_comp,
            c_source_snapshot=c_snap,
            error_code=ErrorCode.VALIDATION_FAILED.value,
            reason=f"C_TASK_DENOMINATOR_MISMATCH:expected={expected_c_total_tasks},actual={c_total}",
        )

    return JRecoveryReadbackReport(
        verified=True,
        status="VERIFIED",
        tenant_id=tenant_id,
        department_id=department_id,
        role_id=role_id,
        department_count=len(dept_resp.departments),
        member_count=len(snap_resp.members),
        member_set_digest=snap_resp.version,
        agent_config_revision=cfg_rev,
        l_profile_id=l_prof_id,
        l_revision=l_rev,
        d_policy_revision=d_rev,
        is_simulated=is_sim,
        b_session_status=b_status,
        b_session_id=b_sess_id,
        c_total_tasks=c_total,
        c_completed_tasks=c_comp,
        c_source_snapshot=c_snap,
    )


@dataclass(frozen=True)
class JDriverSubprocessResult:
    """Result of an injected or real recovery subprocess execution."""

    returncode: int
    stdout: str = ""
    stderr: str = ""
    timed_out: bool = False


class JPermitVerifierPort(Protocol):
    """External permit verifier port for non-simulated execution."""

    def __call__(
        self,
        context: TrustedContext,
        target: Mapping[str, Any],
    ) -> bool: ...


@dataclass(frozen=True)
class JRecoveryExecutionReport:
    """Execution report for Module J's recovery/restart & role-flow driver (J-05)."""

    asset_id: str
    status: str  # "COMPLETED" | "NOT_RUN" | "REJECTED" | "FAILED" | "UNKNOWN"
    verified: bool
    is_simulated: bool
    tenant_id: str
    principal_id: str
    department_id: str
    role_id: str
    idempotency_key: str
    source_commit: str
    tree_hash: str
    expected_agent_revision: int
    argv: tuple[str, ...]
    callback_calls: int = 0
    attempt_replayed: bool = False
    returncode: int | None = None
    readback_report: JRecoveryReadbackReport | None = None
    error_code: str | None = None
    reason: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "asset_id": self.asset_id,
            "status": self.status,
            "verified": self.verified,
            "is_simulated": self.is_simulated,
            "tenant_id": self.tenant_id,
            "principal_id": self.principal_id,
            "department_id": self.department_id,
            "role_id": self.role_id,
            "idempotency_key": self.idempotency_key,
            "source_commit": self.source_commit,
            "tree_hash": self.tree_hash,
            "expected_agent_revision": self.expected_agent_revision,
            "argv": list(self.argv),
            "callback_calls": self.callback_calls,
            "attempt_replayed": self.attempt_replayed,
            "returncode": self.returncode,
            "error_code": self.error_code,
            "reason": self.reason,
        }


@dataclass(frozen=True)
class JRecoveryAttemptBinding:
    """Immutable request identity bound to one J-05 idempotency key."""

    tenant_id: str
    principal_id: str
    caller_roles: tuple[str, ...]
    is_authenticated: bool
    department_id: str
    role_id: str
    idempotency_key: str
    source_commit: str
    tree_hash: str
    actual_source_commit: str | None
    actual_tree_hash: str | None
    expected_agent_revision: int
    expected_l_revision: int | None
    expected_d_policy_revision: int | None
    expected_member_set_digest: str | None
    expected_session_id: str | None
    expected_c_total_tasks: int | None
    argv: tuple[str, ...]
    permit: bool
    allow_simulated: bool
    allow_real_subprocess: bool
    timeout_seconds: float


@dataclass(frozen=True)
class JRecoveryAttemptEntry:
    """Ledger entry tracking an execution attempt by ``(tenant_id, idempotency_key)``."""

    tenant_id: str
    idempotency_key: str
    department_id: str
    role_id: str
    expected_agent_revision: int
    state: str  # "RUNNING" | "COMPLETED" | "UNKNOWN" | "FAILED" | "REJECTED"
    callback_calls: int
    report: JRecoveryExecutionReport | None = None
    request_binding: JRecoveryAttemptBinding | None = None


class InMemoryJRecoveryAttemptLedger:
    """Thread-safe attempt ledger for J-05 recovery/restart execution."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._entries: dict[tuple[str, str], JRecoveryAttemptEntry] = {}

    def get_attempt(
        self, tenant_id: str, idempotency_key: str
    ) -> JRecoveryAttemptEntry | None:
        with self._lock:
            return self._entries.get((tenant_id, idempotency_key))

    def try_begin(
        self,
        *,
        tenant_id: str,
        idempotency_key: str,
        department_id: str,
        role_id: str,
        expected_agent_revision: int,
        request_binding: JRecoveryAttemptBinding | None = None,
    ) -> tuple[bool, JRecoveryAttemptEntry | None]:
        """Atomically reserve a new key; any prior entry is immutable here."""
        with self._lock:
            key = (tenant_id, idempotency_key)
            existing = self._entries.get(key)
            if existing is not None:
                return False, existing
            entry = JRecoveryAttemptEntry(
                tenant_id=tenant_id,
                idempotency_key=idempotency_key,
                department_id=department_id,
                role_id=role_id,
                expected_agent_revision=expected_agent_revision,
                state="RUNNING",
                callback_calls=0,
                report=None,
                request_binding=request_binding,
            )
            self._entries[key] = entry
            return True, existing

    def record_outcome(
        self,
        *,
        tenant_id: str,
        idempotency_key: str,
        department_id: str,
        role_id: str,
        expected_agent_revision: int,
        state: str,
        callback_calls: int,
        report: JRecoveryExecutionReport,
    ) -> None:
        """Transition one existing RUNNING entry to its single recorded outcome."""
        with self._lock:
            key = (tenant_id, idempotency_key)
            existing = self._entries.get(key)
            if existing is None or existing.state != "RUNNING":
                raise RuntimeError("ATTEMPT_NOT_RUNNING")
            if (
                existing.department_id != department_id
                or existing.role_id != role_id
                or existing.expected_agent_revision != expected_agent_revision
                or state
                not in ("COMPLETED", "UNKNOWN", "FAILED", "REJECTED", "NOT_RUN")
                or report.status != state
                or type(callback_calls) is not int
                or type(report.callback_calls) is not int
                or report.callback_calls != callback_calls
                or report.tenant_id != tenant_id
                or report.idempotency_key != idempotency_key
                or report.department_id != department_id
                or report.role_id != role_id
                or report.expected_agent_revision != expected_agent_revision
            ):
                raise ValueError("ATTEMPT_OUTCOME_MISMATCH")
            request_binding = getattr(existing, "request_binding", None)
            self._entries[key] = JRecoveryAttemptEntry(
                tenant_id=tenant_id,
                idempotency_key=idempotency_key,
                department_id=department_id,
                role_id=role_id,
                expected_agent_revision=expected_agent_revision,
                state=state,
                callback_calls=callback_calls,
                report=report,
                request_binding=request_binding,
            )


def _attempt_binding_state(
    entry: JRecoveryAttemptEntry,
    requested: JRecoveryAttemptBinding,
) -> str:
    """Return MATCH, CONFLICT, or MALFORMED without deriving missing history."""
    recorded = getattr(entry, "request_binding", None)
    if not isinstance(recorded, JRecoveryAttemptBinding):
        return "MALFORMED"
    if (
        recorded.tenant_id != getattr(entry, "tenant_id", None)
        or recorded.idempotency_key != getattr(entry, "idempotency_key", None)
        or recorded.department_id != getattr(entry, "department_id", None)
        or recorded.role_id != getattr(entry, "role_id", None)
        or recorded.expected_agent_revision
        != getattr(entry, "expected_agent_revision", None)
    ):
        return "MALFORMED"
    if recorded != requested:
        return "CONFLICT"
    if entry.state not in (
        "RUNNING",
        "COMPLETED",
        "UNKNOWN",
        "FAILED",
        "REJECTED",
        "NOT_RUN",
    ):
        return "MALFORMED"
    if entry.state in ("COMPLETED", "FAILED", "REJECTED", "NOT_RUN"):
        report = getattr(entry, "report", None)
        expected_verified = entry.state == "COMPLETED"
        if (
            not isinstance(report, JRecoveryExecutionReport)
            or report.status != entry.state
            or report.verified is not expected_verified
            or report.tenant_id != recorded.tenant_id
            or report.principal_id != recorded.principal_id
            or report.department_id != recorded.department_id
            or report.role_id != recorded.role_id
            or report.idempotency_key != recorded.idempotency_key
            or report.source_commit != recorded.source_commit
            or report.tree_hash != recorded.tree_hash
            or report.expected_agent_revision != recorded.expected_agent_revision
            or report.argv != recorded.argv
            or type(report.callback_calls) is not int
            or report.callback_calls != getattr(entry, "callback_calls", None)
        ):
            return "MALFORMED"
    return "MATCH"


_DEFAULT_LEDGER = InMemoryJRecoveryAttemptLedger()


def build_j_recovery_argv(
    *,
    tenant_id: str,
    department_id: str,
    role_id: str,
    idempotency_key: str,
    source_commit: str,
    tree_hash: str,
    expected_agent_revision: int,
) -> tuple[str, ...]:
    """Build canonical CLI argv for the J recovery/restart subprocess."""
    return (
        "ferx-j-recovery-driver",
        "--tenant-id",
        tenant_id,
        "--department-id",
        department_id,
        "--role-id",
        role_id,
        "--idempotency-key",
        idempotency_key,
        "--source-commit",
        source_commit,
        "--tree-hash",
        tree_hash,
        "--expected-agent-revision",
        str(expected_agent_revision),
    )


def _build_j_recovery_attempt_binding(
    context: TrustedContext,
    *,
    department_id: str,
    role_id: str,
    idempotency_key: str,
    source_commit: str,
    tree_hash: str,
    actual_source_commit: str | None,
    actual_tree_hash: str | None,
    expected_agent_revision: int,
    expected_l_revision: int | None,
    expected_d_policy_revision: int | None,
    expected_member_set_digest: str | None,
    expected_session_id: str | None,
    expected_c_total_tasks: int | None,
    argv: tuple[str, ...],
    permit: bool,
    allow_simulated: bool,
    allow_real_subprocess: bool,
    timeout_seconds: float,
) -> JRecoveryAttemptBinding:
    return JRecoveryAttemptBinding(
        tenant_id=context.tenant_id,
        principal_id=context.principal_id,
        caller_roles=context.roles,
        is_authenticated=context.is_authenticated,
        department_id=department_id,
        role_id=role_id,
        idempotency_key=idempotency_key,
        source_commit=source_commit,
        tree_hash=tree_hash,
        actual_source_commit=actual_source_commit,
        actual_tree_hash=actual_tree_hash,
        expected_agent_revision=expected_agent_revision,
        expected_l_revision=expected_l_revision,
        expected_d_policy_revision=expected_d_policy_revision,
        expected_member_set_digest=expected_member_set_digest,
        expected_session_id=expected_session_id,
        expected_c_total_tasks=expected_c_total_tasks,
        argv=argv,
        permit=permit,
        allow_simulated=allow_simulated,
        allow_real_subprocess=allow_real_subprocess,
        timeout_seconds=float(timeout_seconds),
    )


def execute_j_recovery_driver(
    context: TrustedContext | None,
    *,
    departments_service: DepartmentsService | None,
    department_id: str,
    role_id: str,
    idempotency_key: str,
    source_commit: str,
    tree_hash: str,
    expected_agent_revision: int = 1,
    expected_l_revision: int | None = None,
    expected_d_policy_revision: int | None = None,
    expected_member_set_digest: str | None = None,
    expected_session_id: str | None = None,
    expected_c_total_tasks: int | None = None,
    actual_source_commit: str | None = None,
    actual_tree_hash: str | None = None,
    permit: bool = False,
    allow_simulated: bool = False,
    permit_verifier: JPermitVerifierPort | None = None,
    runner: Callable[[Sequence[str], float], JDriverSubprocessResult] | None = None,
    allow_real_subprocess: bool = False,
    timeout_seconds: float = 5.0,
    attempt_ledger: InMemoryJRecoveryAttemptLedger | None = None,
) -> JRecoveryExecutionReport:
    """Execute Module J's recovery/restart & role-flow verification driver (J-05)."""
    tenant_id = "" if context is None else context.tenant_id
    principal_id = "" if context is None else context.principal_id
    argv = build_j_recovery_argv(
        tenant_id=tenant_id or "missing-tenant",
        department_id=department_id or "missing-dept",
        role_id=role_id or "missing-role",
        idempotency_key=idempotency_key or "missing-key",
        source_commit=source_commit or "missing-source",
        tree_hash=tree_hash or "missing-tree",
        expected_agent_revision=expected_agent_revision,
    )

    # Step 1: Validate context and basic parameters (0 callbacks)
    sim_flag = allow_simulated if type(allow_simulated) is bool else False
    if (
        context is None
        or type(context.is_authenticated) is not bool
        or not context.is_authenticated
        or not isinstance(context.tenant_id, str)
        or not context.tenant_id.strip()
        or not isinstance(context.principal_id, str)
        or not context.principal_id.strip()
        or type(context.roles) is not tuple
        or any(not isinstance(role, str) for role in context.roles)
    ):
        return JRecoveryExecutionReport(
            asset_id=J_EXECUTABLE_ASSET_ID,
            status="REJECTED",
            verified=False,
            is_simulated=sim_flag,
            tenant_id=tenant_id,
            principal_id=principal_id,
            department_id=department_id,
            role_id=role_id,
            idempotency_key=idempotency_key,
            source_commit=source_commit,
            tree_hash=tree_hash,
            expected_agent_revision=expected_agent_revision,
            argv=argv,
            callback_calls=0,
            error_code=ErrorCode.UNAUTHENTICATED.value,
            reason="UNTRUSTED_OR_MISSING_CONTEXT",
        )

    if (
        type(allow_simulated) is not bool
        or type(permit) is not bool
        or type(allow_real_subprocess) is not bool
        or not isinstance(department_id, str)
        or not department_id.strip()
        or not isinstance(role_id, str)
        or not role_id.strip()
        or not isinstance(idempotency_key, str)
        or not idempotency_key.strip()
        or type(expected_agent_revision) is not int
        or expected_agent_revision < 1
        or (
            expected_l_revision is not None
            and (type(expected_l_revision) is not int or expected_l_revision < 1)
        )
        or (
            expected_d_policy_revision is not None
            and (
                type(expected_d_policy_revision) is not int
                or expected_d_policy_revision < 0
            )
        )
        or (
            expected_c_total_tasks is not None
            and (type(expected_c_total_tasks) is not int or expected_c_total_tasks < 0)
        )
        or not isinstance(timeout_seconds, (int, float))
        or isinstance(timeout_seconds, bool)
        or not math.isfinite(timeout_seconds)
        or timeout_seconds <= 0
        or not _is_valid_git_hex40(source_commit)
        or not _is_valid_git_hex40(tree_hash)
    ):
        return JRecoveryExecutionReport(
            asset_id=J_EXECUTABLE_ASSET_ID,
            status="REJECTED",
            verified=False,
            is_simulated=sim_flag,
            tenant_id=tenant_id,
            principal_id=principal_id,
            department_id=department_id,
            role_id=role_id,
            idempotency_key=idempotency_key,
            source_commit=source_commit,
            tree_hash=tree_hash,
            expected_agent_revision=expected_agent_revision,
            argv=argv,
            callback_calls=0,
            error_code=ErrorCode.VALIDATION_FAILED.value,
            reason="INVALID_DRIVER_ARGUMENTS_OR_GIT_HASH",
        )

    if actual_source_commit is not None and actual_source_commit != source_commit:
        return JRecoveryExecutionReport(
            asset_id=J_EXECUTABLE_ASSET_ID,
            status="REJECTED",
            verified=False,
            is_simulated=allow_simulated,
            tenant_id=tenant_id,
            principal_id=principal_id,
            department_id=department_id,
            role_id=role_id,
            idempotency_key=idempotency_key,
            source_commit=source_commit,
            tree_hash=tree_hash,
            expected_agent_revision=expected_agent_revision,
            argv=argv,
            callback_calls=0,
            error_code=ErrorCode.VALIDATION_FAILED.value,
            reason="SOURCE_COMMIT_DRIFT",
        )

    if actual_tree_hash is not None and actual_tree_hash != tree_hash:
        return JRecoveryExecutionReport(
            asset_id=J_EXECUTABLE_ASSET_ID,
            status="REJECTED",
            verified=False,
            is_simulated=allow_simulated,
            tenant_id=tenant_id,
            principal_id=principal_id,
            department_id=department_id,
            role_id=role_id,
            idempotency_key=idempotency_key,
            source_commit=source_commit,
            tree_hash=tree_hash,
            expected_agent_revision=expected_agent_revision,
            argv=argv,
            callback_calls=0,
            error_code=ErrorCode.VALIDATION_FAILED.value,
            reason="TREE_HASH_DRIFT",
        )

    request_binding = _build_j_recovery_attempt_binding(
        context,
        department_id=department_id,
        role_id=role_id,
        idempotency_key=idempotency_key,
        source_commit=source_commit,
        tree_hash=tree_hash,
        actual_source_commit=actual_source_commit,
        actual_tree_hash=actual_tree_hash,
        expected_agent_revision=expected_agent_revision,
        expected_l_revision=expected_l_revision,
        expected_d_policy_revision=expected_d_policy_revision,
        expected_member_set_digest=expected_member_set_digest,
        expected_session_id=expected_session_id,
        expected_c_total_tasks=expected_c_total_tasks,
        argv=argv,
        permit=permit,
        allow_simulated=allow_simulated,
        allow_real_subprocess=allow_real_subprocess,
        timeout_seconds=float(timeout_seconds),
    )

    # Step 2: Check attempt ledger BEFORE running any callback (replay / unknown / running)
    ledger = attempt_ledger if attempt_ledger is not None else _DEFAULT_LEDGER
    try:
        existing = ledger.get_attempt(tenant_id, idempotency_key)
    except Exception as exc:  # noqa: BLE001 -- fail closed on ledger read boundary
        return JRecoveryExecutionReport(
            asset_id=J_EXECUTABLE_ASSET_ID,
            status="NOT_RUN",
            verified=False,
            is_simulated=allow_simulated,
            tenant_id=tenant_id,
            principal_id=principal_id,
            department_id=department_id,
            role_id=role_id,
            idempotency_key=idempotency_key,
            source_commit=source_commit,
            tree_hash=tree_hash,
            expected_agent_revision=expected_agent_revision,
            argv=argv,
            callback_calls=0,
            error_code=ErrorCode.DEPENDENCY_UNAVAILABLE.value,
            reason=f"LEDGER_GET_ATTEMPT_FAILED:{type(exc).__name__}",
        )
    if existing is not None:
        binding_state = _attempt_binding_state(existing, request_binding)
        if binding_state == "MALFORMED":
            return JRecoveryExecutionReport(
                asset_id=J_EXECUTABLE_ASSET_ID,
                status="UNKNOWN",
                verified=False,
                is_simulated=allow_simulated,
                tenant_id=tenant_id,
                principal_id=principal_id,
                department_id=department_id,
                role_id=role_id,
                idempotency_key=idempotency_key,
                source_commit=source_commit,
                tree_hash=tree_hash,
                expected_agent_revision=expected_agent_revision,
                argv=argv,
                callback_calls=0,
                error_code=ErrorCode.DEPENDENCY_UNAVAILABLE.value,
                reason="PRIOR_ATTEMPT_BINDING_MISSING_OR_MALFORMED",
            )
        if binding_state == "CONFLICT":
            return JRecoveryExecutionReport(
                asset_id=J_EXECUTABLE_ASSET_ID,
                status="REJECTED",
                verified=False,
                is_simulated=allow_simulated,
                tenant_id=tenant_id,
                principal_id=principal_id,
                department_id=department_id,
                role_id=role_id,
                idempotency_key=idempotency_key,
                source_commit=source_commit,
                tree_hash=tree_hash,
                expected_agent_revision=expected_agent_revision,
                argv=argv,
                callback_calls=0,
                error_code=ErrorCode.VALIDATION_FAILED.value,
                reason="IDEMPOTENCY_KEY_PARAMETER_CONFLICT",
            )
        if existing.state == "RUNNING":
            return JRecoveryExecutionReport(
                asset_id=J_EXECUTABLE_ASSET_ID,
                status="REJECTED",
                verified=False,
                is_simulated=allow_simulated,
                tenant_id=tenant_id,
                principal_id=principal_id,
                department_id=department_id,
                role_id=role_id,
                idempotency_key=idempotency_key,
                source_commit=source_commit,
                tree_hash=tree_hash,
                expected_agent_revision=expected_agent_revision,
                argv=argv,
                callback_calls=0,
                error_code=ErrorCode.RESOURCE_LIMIT_EXCEEDED.value,
                reason="CONCURRENT_ATTEMPT_IN_PROGRESS",
            )
        if existing.state == "UNKNOWN":
            return JRecoveryExecutionReport(
                asset_id=J_EXECUTABLE_ASSET_ID,
                status="UNKNOWN",
                verified=False,
                is_simulated=allow_simulated,
                tenant_id=tenant_id,
                principal_id=principal_id,
                department_id=department_id,
                role_id=role_id,
                idempotency_key=idempotency_key,
                source_commit=source_commit,
                tree_hash=tree_hash,
                expected_agent_revision=expected_agent_revision,
                argv=argv,
                callback_calls=0,
                error_code=ErrorCode.TIMEOUT.value,
                reason="PRIOR_ATTEMPT_OUTCOME_UNKNOWN",
            )
        if existing.state in ("COMPLETED", "FAILED", "REJECTED", "NOT_RUN"):
            if existing.report is None:
                return JRecoveryExecutionReport(
                    asset_id=J_EXECUTABLE_ASSET_ID,
                    status="UNKNOWN",
                    verified=False,
                    is_simulated=allow_simulated,
                    tenant_id=tenant_id,
                    principal_id=principal_id,
                    department_id=department_id,
                    role_id=role_id,
                    idempotency_key=idempotency_key,
                    source_commit=source_commit,
                    tree_hash=tree_hash,
                    expected_agent_revision=expected_agent_revision,
                    argv=argv,
                    callback_calls=0,
                    error_code=ErrorCode.DEPENDENCY_UNAVAILABLE.value,
                    reason=f"{existing.state}_ATTEMPT_REPORT_MISSING",
                )

            # Recheck caller visibility before replaying any recorded terminal report.
            if departments_service is None:
                return JRecoveryExecutionReport(
                    asset_id=J_EXECUTABLE_ASSET_ID,
                    status="NOT_RUN",
                    verified=False,
                    is_simulated=allow_simulated,
                    tenant_id=tenant_id,
                    principal_id=principal_id,
                    department_id=department_id,
                    role_id=role_id,
                    idempotency_key=idempotency_key,
                    source_commit=source_commit,
                    tree_hash=tree_hash,
                    expected_agent_revision=expected_agent_revision,
                    argv=argv,
                    callback_calls=0,
                    error_code=ErrorCode.DEPENDENCY_UNAVAILABLE.value,
                    reason="MISSING_DEPARTMENTS_SERVICE_DEPENDENCY",
                )
            re_readback = verify_j_recovery_readback(
                context,
                departments_service,
                department_id=department_id,
                role_id=role_id,
                expected_agent_revision=expected_agent_revision,
                expected_l_revision=expected_l_revision,
                expected_d_policy_revision=expected_d_policy_revision,
                expected_member_set_digest=expected_member_set_digest,
                expected_session_id=expected_session_id,
                expected_c_total_tasks=expected_c_total_tasks,
            )
            if not re_readback.verified:
                return JRecoveryExecutionReport(
                    asset_id=J_EXECUTABLE_ASSET_ID,
                    status="REJECTED"
                    if re_readback.status in ("REJECTED", "DRIFT_DETECTED")
                    else "NOT_RUN",
                    verified=False,
                    is_simulated=allow_simulated,
                    tenant_id=tenant_id,
                    principal_id=principal_id,
                    department_id=department_id,
                    role_id=role_id,
                    idempotency_key=idempotency_key,
                    source_commit=source_commit,
                    tree_hash=tree_hash,
                    expected_agent_revision=expected_agent_revision,
                    argv=argv,
                    callback_calls=0,
                    readback_report=re_readback,
                    error_code=re_readback.error_code,
                    reason=re_readback.reason,
                )
            # Return a detached copy without mutating existing.report in place
            return replace(
                existing.report,
                callback_calls=0,
                attempt_replayed=True,
            )

    # Step 3: Permit verification gate (non-simulated NEVER self-authorizes via permit=True)
    if not allow_simulated:
        if permit_verifier is None:
            return JRecoveryExecutionReport(
                asset_id=J_EXECUTABLE_ASSET_ID,
                status="NOT_RUN",
                verified=False,
                is_simulated=False,
                tenant_id=tenant_id,
                principal_id=principal_id,
                department_id=department_id,
                role_id=role_id,
                idempotency_key=idempotency_key,
                source_commit=source_commit,
                tree_hash=tree_hash,
                expected_agent_revision=expected_agent_revision,
                argv=argv,
                callback_calls=0,
                error_code=ErrorCode.CAPABILITY_UNAVAILABLE.value,
                reason="EXTERNAL_PERMIT_VERIFIER_REQUIRED",
            )
        target_payload = {
            "tenant_id": tenant_id,
            "principal_id": principal_id,
            "department_id": department_id,
            "role_id": role_id,
            "idempotency_key": idempotency_key,
            "source_commit": source_commit,
            "tree_hash": tree_hash,
            "expected_agent_revision": expected_agent_revision,
        }
        try:
            ver_res = permit_verifier(context, target_payload)
        except Exception as exc:  # noqa: BLE001 -- fail closed on verifier boundary
            return JRecoveryExecutionReport(
                asset_id=J_EXECUTABLE_ASSET_ID,
                status="NOT_RUN",
                verified=False,
                is_simulated=False,
                tenant_id=tenant_id,
                principal_id=principal_id,
                department_id=department_id,
                role_id=role_id,
                idempotency_key=idempotency_key,
                source_commit=source_commit,
                tree_hash=tree_hash,
                expected_agent_revision=expected_agent_revision,
                argv=argv,
                callback_calls=0,
                error_code=ErrorCode.CAPABILITY_UNAVAILABLE.value,
                reason=f"PERMIT_VERIFIER_ERROR:{type(exc).__name__}",
            )
        if type(ver_res) is not bool or ver_res is not True:
            return JRecoveryExecutionReport(
                asset_id=J_EXECUTABLE_ASSET_ID,
                status="NOT_RUN",
                verified=False,
                is_simulated=False,
                tenant_id=tenant_id,
                principal_id=principal_id,
                department_id=department_id,
                role_id=role_id,
                idempotency_key=idempotency_key,
                source_commit=source_commit,
                tree_hash=tree_hash,
                expected_agent_revision=expected_agent_revision,
                argv=argv,
                callback_calls=0,
                error_code=ErrorCode.PERMISSION_DENIED.value,
                reason="PERMIT_VERIFIER_DENIED",
            )
    else:
        if not permit:
            return JRecoveryExecutionReport(
                asset_id=J_EXECUTABLE_ASSET_ID,
                status="NOT_RUN",
                verified=False,
                is_simulated=True,
                tenant_id=tenant_id,
                principal_id=principal_id,
                department_id=department_id,
                role_id=role_id,
                idempotency_key=idempotency_key,
                source_commit=source_commit,
                tree_hash=tree_hash,
                expected_agent_revision=expected_agent_revision,
                argv=argv,
                callback_calls=0,
                error_code=ErrorCode.CAPABILITY_UNAVAILABLE.value,
                reason="SIMULATED_PERMIT_REQUIRED",
            )

    # Step 4: Dependency presence check BEFORE any callback
    if departments_service is None:
        return JRecoveryExecutionReport(
            asset_id=J_EXECUTABLE_ASSET_ID,
            status="NOT_RUN",
            verified=False,
            is_simulated=allow_simulated,
            tenant_id=tenant_id,
            principal_id=principal_id,
            department_id=department_id,
            role_id=role_id,
            idempotency_key=idempotency_key,
            source_commit=source_commit,
            tree_hash=tree_hash,
            expected_agent_revision=expected_agent_revision,
            argv=argv,
            callback_calls=0,
            error_code=ErrorCode.DEPENDENCY_UNAVAILABLE.value,
            reason="MISSING_DEPARTMENTS_SERVICE_DEPENDENCY",
        )

    if runner is None and not allow_real_subprocess:
        return JRecoveryExecutionReport(
            asset_id=J_EXECUTABLE_ASSET_ID,
            status="NOT_RUN",
            verified=False,
            is_simulated=allow_simulated,
            tenant_id=tenant_id,
            principal_id=principal_id,
            department_id=department_id,
            role_id=role_id,
            idempotency_key=idempotency_key,
            source_commit=source_commit,
            tree_hash=tree_hash,
            expected_agent_revision=expected_agent_revision,
            argv=argv,
            callback_calls=0,
            error_code=ErrorCode.CAPABILITY_UNAVAILABLE.value,
            reason="MISSING_RUNNER_DEPENDENCY",
        )

    # Step 5: Visibility & revision preflight BEFORE runner callback (0 callbacks on RESOURCE_NOT_VISIBLE)
    preflight = verify_j_recovery_readback(
        context,
        departments_service,
        department_id=department_id,
        role_id=role_id,
        expected_agent_revision=expected_agent_revision,
        expected_l_revision=expected_l_revision,
        expected_d_policy_revision=expected_d_policy_revision,
        expected_member_set_digest=expected_member_set_digest,
        expected_session_id=expected_session_id,
        expected_c_total_tasks=expected_c_total_tasks,
    )
    if not preflight.verified:
        preflight_status = (
            "NOT_RUN" if preflight.status == "UNAVAILABLE" else "REJECTED"
        )
        return JRecoveryExecutionReport(
            asset_id=J_EXECUTABLE_ASSET_ID,
            status=preflight_status,
            verified=False,
            is_simulated=allow_simulated,
            tenant_id=tenant_id,
            principal_id=principal_id,
            department_id=department_id,
            role_id=role_id,
            idempotency_key=idempotency_key,
            source_commit=source_commit,
            tree_hash=tree_hash,
            expected_agent_revision=expected_agent_revision,
            argv=argv,
            callback_calls=0,
            readback_report=preflight,
            error_code=preflight.error_code,
            reason=f"PREFLIGHT_{preflight.reason}",
        )

    # Step 6: Register RUNNING in attempt ledger
    try:
        begun, prior = ledger.try_begin(
            tenant_id=tenant_id,
            idempotency_key=idempotency_key,
            department_id=department_id,
            role_id=role_id,
            expected_agent_revision=expected_agent_revision,
            request_binding=request_binding,
        )
    except Exception as exc:  # noqa: BLE001 -- fail closed on ledger boundary
        return JRecoveryExecutionReport(
            asset_id=J_EXECUTABLE_ASSET_ID,
            status="NOT_RUN",
            verified=False,
            is_simulated=allow_simulated,
            tenant_id=tenant_id,
            principal_id=principal_id,
            department_id=department_id,
            role_id=role_id,
            idempotency_key=idempotency_key,
            source_commit=source_commit,
            tree_hash=tree_hash,
            expected_agent_revision=expected_agent_revision,
            argv=argv,
            callback_calls=0,
            error_code=ErrorCode.DEPENDENCY_UNAVAILABLE.value,
            reason=f"LEDGER_TRY_BEGIN_FAILED:{type(exc).__name__}",
        )

    if not begun:
        prior_binding_state = (
            _attempt_binding_state(prior, request_binding)
            if prior is not None
            else "MALFORMED"
        )
        if prior_binding_state == "MALFORMED":
            return JRecoveryExecutionReport(
                asset_id=J_EXECUTABLE_ASSET_ID,
                status="UNKNOWN",
                verified=False,
                is_simulated=allow_simulated,
                tenant_id=tenant_id,
                principal_id=principal_id,
                department_id=department_id,
                role_id=role_id,
                idempotency_key=idempotency_key,
                source_commit=source_commit,
                tree_hash=tree_hash,
                expected_agent_revision=expected_agent_revision,
                argv=argv,
                callback_calls=0,
                error_code=ErrorCode.DEPENDENCY_UNAVAILABLE.value,
                reason="PRIOR_ATTEMPT_BINDING_MISSING_OR_MALFORMED",
            )
        if prior_binding_state == "CONFLICT":
            return JRecoveryExecutionReport(
                asset_id=J_EXECUTABLE_ASSET_ID,
                status="REJECTED",
                verified=False,
                is_simulated=allow_simulated,
                tenant_id=tenant_id,
                principal_id=principal_id,
                department_id=department_id,
                role_id=role_id,
                idempotency_key=idempotency_key,
                source_commit=source_commit,
                tree_hash=tree_hash,
                expected_agent_revision=expected_agent_revision,
                argv=argv,
                callback_calls=0,
                error_code=ErrorCode.VALIDATION_FAILED.value,
                reason="IDEMPOTENCY_KEY_PARAMETER_CONFLICT",
            )
        if (
            prior is not None
            and prior.state in ("COMPLETED", "FAILED", "REJECTED", "NOT_RUN")
            and prior.report is not None
        ):
            # The preflight above rechecked current visibility. Preserve the terminal
            # callback outcome instead of allowing a same-key retry to overwrite it.
            return replace(prior.report, callback_calls=0, attempt_replayed=True)
        reason = (
            "PRIOR_ATTEMPT_OUTCOME_UNKNOWN"
            if prior is not None and prior.state == "UNKNOWN"
            else "CONCURRENT_ATTEMPT_IN_PROGRESS"
        )
        status_code = (
            "UNKNOWN" if prior is not None and prior.state == "UNKNOWN" else "REJECTED"
        )
        return JRecoveryExecutionReport(
            asset_id=J_EXECUTABLE_ASSET_ID,
            status=status_code,
            verified=False,
            is_simulated=allow_simulated,
            tenant_id=tenant_id,
            principal_id=principal_id,
            department_id=department_id,
            role_id=role_id,
            idempotency_key=idempotency_key,
            source_commit=source_commit,
            tree_hash=tree_hash,
            expected_agent_revision=expected_agent_revision,
            argv=argv,
            callback_calls=0,
            error_code=ErrorCode.RESOURCE_LIMIT_EXCEEDED.value,
            reason=reason,
        )

    # Step 7: Execute runner callback
    callback_calls = 1
    try:
        if runner is not None:
            sub_res: Any = runner(argv, timeout_seconds)
        else:
            proc = subprocess.run(
                list(argv),
                capture_output=True,
                text=True,
                timeout=timeout_seconds,
                check=False,
            )
            sub_res = JDriverSubprocessResult(
                returncode=proc.returncode,
                stdout=proc.stdout,
                stderr=proc.stderr,
                timed_out=False,
            )
    except subprocess.TimeoutExpired:
        sub_res = JDriverSubprocessResult(returncode=124, timed_out=True)
    except Exception as exc:  # noqa: BLE001 -- runner failure is UNKNOWN outcome
        rep = JRecoveryExecutionReport(
            asset_id=J_EXECUTABLE_ASSET_ID,
            status="UNKNOWN",
            verified=False,
            is_simulated=allow_simulated,
            tenant_id=tenant_id,
            principal_id=principal_id,
            department_id=department_id,
            role_id=role_id,
            idempotency_key=idempotency_key,
            source_commit=source_commit,
            tree_hash=tree_hash,
            expected_agent_revision=expected_agent_revision,
            argv=argv,
            callback_calls=callback_calls,
            error_code=ErrorCode.TIMEOUT.value,
            reason=f"RUNNER_EXCEPTION_OUTCOME_UNKNOWN:{type(exc).__name__}",
        )
        return _finalize_ledger(
            ledger=ledger,
            tenant_id=tenant_id,
            idempotency_key=idempotency_key,
            department_id=department_id,
            role_id=role_id,
            expected_agent_revision=expected_agent_revision,
            state="UNKNOWN",
            callback_calls=callback_calls,
            report=rep,
        )

    # Step 8: Validate runner result shape and classify subprocess exit code
    # Note: In Python, isinstance(False, int) is True and False == 0, so we MUST
    # check `type(rc) is int` and `type(timed_out) is bool` strictly inside try/except.
    try:
        if sub_res is None:
            raise TypeError("Runner returned None instead of JDriverSubprocessResult")
        rc = sub_res.returncode
        timed_out = sub_res.timed_out
        stdout = getattr(sub_res, "stdout", "")
        stderr = getattr(sub_res, "stderr", "")
        if (
            type(rc) is not int
            or type(timed_out) is not bool
            or not isinstance(stdout, str)
            or not isinstance(stderr, str)
        ):
            raise TypeError("Malformed runner result fields")
    except Exception as exc:  # noqa: BLE001 -- malformed runner return after callback is UNKNOWN
        rep = JRecoveryExecutionReport(
            asset_id=J_EXECUTABLE_ASSET_ID,
            status="UNKNOWN",
            verified=False,
            is_simulated=allow_simulated,
            tenant_id=tenant_id,
            principal_id=principal_id,
            department_id=department_id,
            role_id=role_id,
            idempotency_key=idempotency_key,
            source_commit=source_commit,
            tree_hash=tree_hash,
            expected_agent_revision=expected_agent_revision,
            argv=argv,
            callback_calls=callback_calls,
            returncode=None,
            error_code=ErrorCode.DEPENDENCY_UNAVAILABLE.value,
            reason=f"MALFORMED_RUNNER_RESULT_OUTCOME_UNKNOWN:{type(exc).__name__}",
        )
        return _finalize_ledger(
            ledger=ledger,
            tenant_id=tenant_id,
            idempotency_key=idempotency_key,
            department_id=department_id,
            role_id=role_id,
            expected_agent_revision=expected_agent_revision,
            state="UNKNOWN",
            callback_calls=callback_calls,
            report=rep,
        )

    if timed_out or rc == 124:
        rep = JRecoveryExecutionReport(
            asset_id=J_EXECUTABLE_ASSET_ID,
            status="UNKNOWN",
            verified=False,
            is_simulated=allow_simulated,
            tenant_id=tenant_id,
            principal_id=principal_id,
            department_id=department_id,
            role_id=role_id,
            idempotency_key=idempotency_key,
            source_commit=source_commit,
            tree_hash=tree_hash,
            expected_agent_revision=expected_agent_revision,
            argv=argv,
            callback_calls=callback_calls,
            returncode=rc,
            error_code=ErrorCode.TIMEOUT.value,
            reason="PROCESS_TIMEOUT_OUTCOME_UNKNOWN",
        )
        return _finalize_ledger(
            ledger=ledger,
            tenant_id=tenant_id,
            idempotency_key=idempotency_key,
            department_id=department_id,
            role_id=role_id,
            expected_agent_revision=expected_agent_revision,
            state="UNKNOWN",
            callback_calls=callback_calls,
            report=rep,
        )

    if rc < 0:
        rep = JRecoveryExecutionReport(
            asset_id=J_EXECUTABLE_ASSET_ID,
            status="UNKNOWN",
            verified=False,
            is_simulated=allow_simulated,
            tenant_id=tenant_id,
            principal_id=principal_id,
            department_id=department_id,
            role_id=role_id,
            idempotency_key=idempotency_key,
            source_commit=source_commit,
            tree_hash=tree_hash,
            expected_agent_revision=expected_agent_revision,
            argv=argv,
            callback_calls=callback_calls,
            returncode=rc,
            error_code=ErrorCode.DEPENDENCY_UNAVAILABLE.value,
            reason=f"PROCESS_SIGNAL_TERMINATED_OUTCOME_UNKNOWN:{rc}",
        )
        return _finalize_ledger(
            ledger=ledger,
            tenant_id=tenant_id,
            idempotency_key=idempotency_key,
            department_id=department_id,
            role_id=role_id,
            expected_agent_revision=expected_agent_revision,
            state="UNKNOWN",
            callback_calls=callback_calls,
            report=rep,
        )

    if rc != 0:
        if rc == 2:
            st, ec, rsn = (
                "REJECTED",
                ErrorCode.VALIDATION_FAILED.value,
                "PROCESS_INVALID_ARGS",
            )
        elif rc == 3:
            st, ec, rsn = (
                "NOT_RUN",
                ErrorCode.CAPABILITY_UNAVAILABLE.value,
                "PROCESS_CAPABILITY_UNAVAILABLE",
            )
        elif rc == 4:
            st, ec, rsn = (
                "REJECTED",
                ErrorCode.PERMISSION_DENIED.value,
                "PROCESS_PERMISSION_DENIED",
            )
        else:
            st, ec, rsn = (
                "FAILED",
                ErrorCode.DEPENDENCY_UNAVAILABLE.value,
                f"PROCESS_EXIT_NONZERO:{rc}",
            )
        rep = JRecoveryExecutionReport(
            asset_id=J_EXECUTABLE_ASSET_ID,
            status=st,
            verified=False,
            is_simulated=allow_simulated,
            tenant_id=tenant_id,
            principal_id=principal_id,
            department_id=department_id,
            role_id=role_id,
            idempotency_key=idempotency_key,
            source_commit=source_commit,
            tree_hash=tree_hash,
            expected_agent_revision=expected_agent_revision,
            argv=argv,
            callback_calls=callback_calls,
            returncode=rc,
            error_code=ec,
            reason=rsn,
        )
        return _finalize_ledger(
            ledger=ledger,
            tenant_id=tenant_id,
            idempotency_key=idempotency_key,
            department_id=department_id,
            role_id=role_id,
            expected_agent_revision=expected_agent_revision,
            state=st,
            callback_calls=callback_calls,
            report=rep,
        )

    # Step 9: Post-execution readback verification
    post_readback = verify_j_recovery_readback(
        context,
        departments_service,
        department_id=department_id,
        role_id=role_id,
        expected_agent_revision=expected_agent_revision,
        expected_l_revision=expected_l_revision,
        expected_d_policy_revision=expected_d_policy_revision,
        expected_member_set_digest=expected_member_set_digest,
        expected_session_id=expected_session_id,
        expected_c_total_tasks=expected_c_total_tasks,
    )
    if not post_readback.verified:
        post_state = "UNKNOWN" if post_readback.status == "UNAVAILABLE" else "FAILED"
        rep = JRecoveryExecutionReport(
            asset_id=J_EXECUTABLE_ASSET_ID,
            status=post_state,
            verified=False,
            is_simulated=allow_simulated,
            tenant_id=tenant_id,
            principal_id=principal_id,
            department_id=department_id,
            role_id=role_id,
            idempotency_key=idempotency_key,
            source_commit=source_commit,
            tree_hash=tree_hash,
            expected_agent_revision=expected_agent_revision,
            argv=argv,
            callback_calls=callback_calls,
            returncode=0,
            readback_report=post_readback,
            error_code=post_readback.error_code,
            reason=f"POST_READBACK_{post_readback.reason}",
        )
        return _finalize_ledger(
            ledger=ledger,
            tenant_id=tenant_id,
            idempotency_key=idempotency_key,
            department_id=department_id,
            role_id=role_id,
            expected_agent_revision=expected_agent_revision,
            state=post_state,
            callback_calls=callback_calls,
            report=rep,
        )

    rep = JRecoveryExecutionReport(
        asset_id=J_EXECUTABLE_ASSET_ID,
        status="COMPLETED",
        verified=True,
        is_simulated=allow_simulated or post_readback.is_simulated,
        tenant_id=tenant_id,
        principal_id=principal_id,
        department_id=department_id,
        role_id=role_id,
        idempotency_key=idempotency_key,
        source_commit=source_commit,
        tree_hash=tree_hash,
        expected_agent_revision=expected_agent_revision,
        argv=argv,
        callback_calls=callback_calls,
        returncode=0,
        readback_report=post_readback,
    )
    return _finalize_ledger(
        ledger=ledger,
        tenant_id=tenant_id,
        idempotency_key=idempotency_key,
        department_id=department_id,
        role_id=role_id,
        expected_agent_revision=expected_agent_revision,
        state="COMPLETED",
        callback_calls=callback_calls,
        report=rep,
    )


def _finalize_ledger(
    *,
    ledger: InMemoryJRecoveryAttemptLedger,
    tenant_id: str,
    idempotency_key: str,
    department_id: str,
    role_id: str,
    expected_agent_revision: int,
    state: str,
    callback_calls: int,
    report: JRecoveryExecutionReport,
) -> JRecoveryExecutionReport:
    try:
        ledger.record_outcome(
            tenant_id=tenant_id,
            idempotency_key=idempotency_key,
            department_id=department_id,
            role_id=role_id,
            expected_agent_revision=expected_agent_revision,
            state=state,
            callback_calls=callback_calls,
            report=report,
        )
    except Exception as exc:  # noqa: BLE001 -- preserve RUNNING state on ledger error
        # Leave RUNNING in ledger so subsequent attempts see CONCURRENT_ATTEMPT_IN_PROGRESS
        return replace(
            report,
            status="UNKNOWN",
            verified=False,
            error_code=ErrorCode.DEPENDENCY_UNAVAILABLE.value,
            reason=f"OUTCOME_RECORD_FAILED:{type(exc).__name__}",
        )
    return report


def run_j_driver_cli(
    argv: Sequence[str] | None = None,
    *,
    departments_service: DepartmentsService | None = None,
    permit_verifier: JPermitVerifierPort | None = None,
    runner: Callable[[Sequence[str], float], JDriverSubprocessResult] | None = None,
    attempt_ledger: InMemoryJRecoveryAttemptLedger | None = None,
) -> tuple[int, dict[str, Any]]:
    """Run the Module J recovery/restart driver CLI and return ``(exit_code, payload)``."""
    parser = argparse.ArgumentParser(prog="ferx-j-recovery-driver", add_help=False)
    parser.add_argument("--tenant-id", required=True)
    parser.add_argument("--principal-id", default="cli-operator")
    parser.add_argument("--department-id", required=True)
    parser.add_argument("--role-id", required=True)
    parser.add_argument("--idempotency-key", required=True)
    parser.add_argument("--source-commit", required=True)
    parser.add_argument("--tree-hash", required=True)
    parser.add_argument("--expected-agent-revision", type=int, default=1)
    parser.add_argument("--permit", action="store_true")
    parser.add_argument("--allow-simulated", action="store_true")

    try:
        ns = parser.parse_args(list(argv) if argv is not None else [])
    except SystemExit:
        return 2, {"status": "REJECTED", "reason": "CLI_PARSE_ERROR"}

    ctx = TrustedContext(
        tenant_id=str(ns.tenant_id),
        principal_id=str(ns.principal_id),
        roles=("admin",),
        is_authenticated=True,
    )
    rep = execute_j_recovery_driver(
        ctx,
        departments_service=departments_service,
        department_id=str(ns.department_id),
        role_id=str(ns.role_id),
        idempotency_key=str(ns.idempotency_key),
        source_commit=str(ns.source_commit),
        tree_hash=str(ns.tree_hash),
        expected_agent_revision=int(ns.expected_agent_revision),
        permit=bool(ns.permit),
        allow_simulated=bool(ns.allow_simulated),
        permit_verifier=permit_verifier,
        runner=runner,
        attempt_ledger=attempt_ledger,
    )
    exit_map = {
        "COMPLETED": 0,
        "REJECTED": 2,
        "NOT_RUN": 3,
        "FAILED": 1,
        "UNKNOWN": 124,
    }
    return exit_map.get(rep.status, 1), rep.to_dict()


__all__ = [
    "J_EXECUTABLE_ASSET_ID",
    "J_SEEDED_TABLES",
    "InMemoryJRecoveryAttemptLedger",
    "JBackupManifest",
    "JDriverSubprocessResult",
    "JPermitVerifierPort",
    "JRecoveryAttemptEntry",
    "JRecoveryExecutionReport",
    "JRecoveryReadbackReport",
    "build_j_recovery_argv",
    "execute_j_recovery_driver",
    "prepare_j_backup_manifest",
    "render_j_synthetic_seed_sql",
    "run_j_driver_cli",
    "verify_j_recovery_readback",
]
