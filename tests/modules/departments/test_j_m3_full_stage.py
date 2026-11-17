"""Module J (P1-J-M3-01): Full-stage tests for COMMON02 6-table schema and J-01..J-05.

Covers:
1. COMMON02 6-table ORM metadata, composite ``(tenant_id, ...)`` PKs & same-tenant
   FKs, ``j_agent_configs`` revision/L/D bindings & uniqueness, ``j_requests``
   128-char digest/audit/receipt & COMMITTED-only constraint, PostgreSQL DDL
   compilation, and ``SqlDepartmentsRepository`` + ``SqlConfigRequestLedger``
   one-Session atomic write.
2. J-01 real ``AiRuntimeService`` + ``BAiRuntimeSessionAdapter`` + ``JRolePortForB``
   session creation, role/department traceability, session binding resolution,
   and run cancel/timeout non-completion (``work_completed=False``).
3. J-02 real ``WorkflowService`` + ``CWorkflowUnitVisibleTaskProvider`` +
   ``CWorkflowVisibleTaskAdapter`` progress denominator, column filtering, and
   ``source_snapshot`` revision traceability.
4. J-03 same-enterprise dual-department, same-role dual-session, and dual-enterprise
   isolation.
5. J-04 6-table synthetic seed SQL, F backup manifest, and post-recovery/restart
   readback verification.
6. J-05 executable recovery/restart driver and CLI boundary controls.
"""

from __future__ import annotations

import hashlib
import io
import json
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import types
import uuid
from collections.abc import Callable, Mapping, Sequence
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import CheckConstraint, ForeignKeyConstraint
from sqlalchemy.dialects import postgresql
from sqlalchemy.engine import Dialect
from sqlalchemy.schema import CreateTable

_REPO_ROOT = Path(__file__).resolve().parents[3]
_FROZEN_BASE_COMMIT = "d491d14770b453cc9d75e087f3199c6fb6f008c5"
_CANDIDATE_REF_ROOT = _REPO_ROOT / ".control" / "m3" / "reference" / "review"
_REFERENCE_ROOT = _CANDIDATE_REF_ROOT if _CANDIDATE_REF_ROOT.is_dir() else _REPO_ROOT / "REFERENCE" / "review"
_FROZEN_TEMP_DIRS: list[tempfile.TemporaryDirectory[str]] = []


def _materialize_pinned_module(
    *,
    reference_name: str,
    package_name: str,
    expected_commit: str,
    expected_tree: str,
) -> Path:
    """Build a module tree from its pinned base plus hash-verified changed files."""
    reference_root = _REFERENCE_ROOT / reference_name
    source_card_path = reference_root / "SOURCE.json"
    if not source_card_path.is_file():
        raise RuntimeError(f"Pinned source card missing: {source_card_path}")
    source_card = json.loads(source_card_path.read_text(encoding="utf-8"))
    if (
        source_card.get("author_source_commit") != expected_commit
        or source_card.get("source_tree") != expected_tree
        or source_card.get("base_commit") != _FROZEN_BASE_COMMIT
    ):
        raise RuntimeError(f"Pinned source identity mismatch: {reference_name}")

    module_prefix = f"src/ferx/modules/{package_name}/"
    changed_files = source_card.get("changed_files")
    if not isinstance(changed_files, list):
        raise TypeError(f"Invalid changed_files in {source_card_path}")
    module_records = [
        item
        for item in changed_files
        if isinstance(item, dict)
        and isinstance(item.get("path"), str)
        and item["path"].startswith(module_prefix)
    ]
    source_root = reference_root / "source"
    expected_paths = {item["path"] for item in module_records}
    snapshot_root = source_root / module_prefix
    actual_paths = {
        path.relative_to(source_root).as_posix()
        for path in snapshot_root.rglob("*")
        if path.is_file() and path.suffix == ".py"
    }
    if not expected_paths or actual_paths != expected_paths:
        raise RuntimeError(f"Pinned module delta inventory mismatch: {reference_name}")

    temp_dir = tempfile.TemporaryDirectory(prefix=f"ferx-{package_name}-pinned-")
    archive = subprocess.run(
        ["git", "archive", "--format=tar", _FROZEN_BASE_COMMIT, module_prefix[:-1]],
        cwd=_REPO_ROOT,
        check=True,
        capture_output=True,
    ).stdout
    with tarfile.open(fileobj=io.BytesIO(archive), mode="r:") as tar:
        tar.extractall(path=temp_dir.name, filter="data")

    for item in module_records:
        relative_path = item["path"]
        source_file = source_root / relative_path
        expected_sha = item.get("sha256")
        if (
            not source_file.is_file()
            or not isinstance(expected_sha, str)
            or hashlib.sha256(source_file.read_bytes()).hexdigest() != expected_sha
        ):
            raise RuntimeError(f"Pinned module file hash mismatch: {relative_path}")
        destination = Path(temp_dir.name) / relative_path
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source_file, destination)

    _FROZEN_TEMP_DIRS.append(temp_dir)
    package_path = Path(temp_dir.name) / module_prefix.rstrip("/")
    if not package_path.is_dir():
        raise RuntimeError(f"Pinned module tree missing: {package_path}")
    return package_path


_B_FROZEN_PATH = _materialize_pinned_module(
    reference_name="B-dcbe-20261020",
    package_name="ai_runtime",
    expected_commit="dcbebf0ced9f4cc8cc16c67edac5e3e1fe889ccc",
    expected_tree="ca761cbe73c1b1a42318f1d2f6ff4ec507bc3115",
)
_C_FROZEN_PATH = _materialize_pinned_module(
    reference_name="C-fb2e-20261022",
    package_name="workflow",
    expected_commit="fb2e4923f26879887673a6ae2cdfd3e3f9cbfb9e",
    expected_tree="aa172ecb7849944be70d8be43144251437494011",
)

import ferx.modules

_MODULE_MISSING = object()
_FROZEN_IMPORT_PREFIXES = (
    "ferx.modules.ai_runtime",
    "ferx.modules.workflow",
)
_saved_frozen_modules = {
    name: module
    for name, module in sys.modules.items()
    if any(
        name == prefix or name.startswith(prefix + ".")
        for prefix in _FROZEN_IMPORT_PREFIXES
    )
}
_saved_parent_attributes = {
    name: ferx.modules.__dict__.get(name, _MODULE_MISSING)
    for name in ("ai_runtime", "workflow")
}
_adapter_module_name = "ferx.modules.departments.b_session_adapter"
_saved_adapter_module = sys.modules.pop(_adapter_module_name, _MODULE_MISSING)
for _name in _saved_frozen_modules:
    sys.modules.pop(_name, None)

_b_pkg = types.ModuleType("ferx.modules.ai_runtime")
_b_pkg.__path__ = [str(_B_FROZEN_PATH)]
sys.modules["ferx.modules.ai_runtime"] = _b_pkg
ferx.modules.__dict__["ai_runtime"] = _b_pkg

_c_pkg = types.ModuleType("ferx.modules.workflow")
_c_pkg.__path__ = [str(_C_FROZEN_PATH)]
sys.modules["ferx.modules.workflow"] = _c_pkg
ferx.modules.__dict__["workflow"] = _c_pkg

from ferx.modules.ai_runtime.memory import InMemoryAiRepository
from ferx.modules.ai_runtime.ports import (
    AuditPort as BAuditPort,
)
from ferx.modules.ai_runtime.ports import (
    EnterpriseProfile as BEnterpriseProfile,
)
from ferx.modules.ai_runtime.ports import (
    IdentityPort as BIdentityPort,
)
from ferx.modules.ai_runtime.ports import (
    ModuleGatePort as BModuleGatePort,
)
from ferx.modules.ai_runtime.ports import (
    ProfilePort as BProfilePort,
)
from ferx.modules.ai_runtime.ports import (
    TrustedContext as BTrustedContext,
)
from ferx.modules.ai_runtime.ports import (
    VerifyResult as BVerifyResult,
)
from ferx.modules.ai_runtime.service import AiRuntimeService
from ferx.modules.departments.b_session_adapter import (
    BAiRuntimeSessionAdapter,
    CWorkflowUnitVisibleTaskProvider,
    JRolePortForB,
)
from ferx.modules.departments.c_task_adapter import CWorkflowVisibleTaskAdapter
from ferx.modules.departments.config_write import (
    AgentConfigWriter,
    ConfigLedgerPort,
    ConfigRequestRow,
    ConfigureAgentRequest,
    LRevisionPort,
)
from ferx.modules.departments.driver import (
    J_SEEDED_TABLES,
    InMemoryJRecoveryAttemptLedger,
    JDriverSubprocessResult,
    JRecoveryExecutionReport,
    execute_j_recovery_driver,
    prepare_j_backup_manifest,
    render_j_synthetic_seed_sql,
    run_j_driver_cli,
    verify_j_recovery_readback,
)
from ferx.modules.departments.l_revision import LRevisionRead, LRevisionStatus
from ferx.modules.departments.models import (
    AgentProfileRecord,
    Base,
    ConfigRequestRecord,
    DepartmentMemberRecord,
    DepartmentRecord,
    RoleRecord,
)
from ferx.modules.departments.repository import (
    CApprovalProviderPort,
    DAuthProviderPort,
    FHealthProviderPort,
    GModuleSwitchPort,
    InMemoryDepartmentsRepository,
    InMemoryTransaction,
    LEnterpriseConfigPort,
)
from ferx.modules.departments.service import DepartmentsService
from ferx.modules.departments.sql_repository import (
    SqlConfigRequestLedger,
    SqlDepartmentsRepository,
)
from ferx.modules.departments.types import (
    AgentMode,
    BindingScope,
    ErrorCode,
    FieldStatus,
    GetAgentProfileRequest,
    GetDepartmentProgressRequest,
    HealthStatus,
    PermissionLevel,
    QueryStatus,
    ResolveRoleRequest,
    ServiceError,
    SessionBindingStatus,
    TrustedContext,
)
from ferx.modules.workflow.memory import InMemoryWorkflow
from ferx.modules.workflow.ports import (
    AuditPort as CAuditPort,
)
from ferx.modules.workflow.ports import (
    EnterpriseProfile as CEnterpriseProfile,
)
from ferx.modules.workflow.ports import (
    IdentityPort as CIdentityPort,
)
from ferx.modules.workflow.ports import (
    ModuleGatePort as CModuleGatePort,
)
from ferx.modules.workflow.ports import (
    ProfilePort as CProfilePort,
)
from ferx.modules.workflow.ports import (
    TrustedContext as CTrustedContext,
)
from ferx.modules.workflow.ports import (
    VerifyResult as CVerifyResult,
)
from ferx.modules.workflow.service import WorkflowService

for _prefix, _package_path in (
    ("ferx.modules.ai_runtime", _B_FROZEN_PATH),
    ("ferx.modules.workflow", _C_FROZEN_PATH),
):
    for _name, _module in tuple(sys.modules.items()):
        if _name == _prefix or _name.startswith(_prefix + "."):
            _module_file = getattr(_module, "__file__", None)
            if _module_file is not None and not Path(
                _module_file
            ).resolve().is_relative_to(_package_path.resolve()):
                raise RuntimeError(f"Frozen module escaped pinned tree: {_name}")

for _name in tuple(sys.modules):
    if any(
        _name == prefix or _name.startswith(prefix + ".")
        for prefix in _FROZEN_IMPORT_PREFIXES
    ):
        sys.modules.pop(_name, None)
sys.modules.update(_saved_frozen_modules)
for _name, _module in _saved_parent_attributes.items():
    if _module is _MODULE_MISSING:
        ferx.modules.__dict__.pop(_name, None)
    else:
        ferx.modules.__dict__[_name] = _module
sys.modules.pop(_adapter_module_name, None)
_departments_package = sys.modules.get("ferx.modules.departments")
if _departments_package is not None:
    if _saved_adapter_module is _MODULE_MISSING:
        _departments_package.__dict__.pop("b_session_adapter", None)
    else:
        sys.modules[_adapter_module_name] = _saved_adapter_module
        _departments_package.__dict__["b_session_adapter"] = _saved_adapter_module


def _extract_output_str(payload: Mapping[str, object], key: str) -> str:
    assert payload.get("ok") is True, f"Expected ok=True, got: {payload}"
    out = payload.get("output")
    assert isinstance(out, Mapping)
    val = out.get(key)
    assert isinstance(val, str)
    return val


def _u4(seed: str) -> str:
    h = uuid.uuid5(uuid.NAMESPACE_DNS, seed).hex
    return f"{h[:8]}-{h[8:12]}-4{h[13:16]}-a{h[17:20]}-{h[20:32]}"


# ---------------------------------------------------------------------------
# Test doubles for D / G / L / C / F ports
# ---------------------------------------------------------------------------


class _TestDAuth(DAuthProviderPort):
    def __init__(self, *, allow: bool = True) -> None:
        self.allow = allow

    def verify_identity(self, context: TrustedContext) -> bool:
        return context.is_authenticated and bool(context.tenant_id)

    def authorize_action(
        self,
        context: TrustedContext,
        action: str,
        resource_id: str,
    ) -> bool:
        return self.allow


class _TestGSwitch(GModuleSwitchPort):
    def __init__(self, *, enabled: bool = True, available: bool = True) -> None:
        self.enabled = enabled
        self.available = available

    def is_available(self) -> bool:
        return self.available

    def is_module_enabled(self, module_id: str) -> bool:
        return self.enabled


class _TestLConfig(LEnterpriseConfigPort):
    def __init__(self, *, configured: bool = True, available: bool = True) -> None:
        self.configured = configured
        self.available = available

    def is_available(self) -> bool:
        return self.available

    def has_required_config(self, tenant_id: str, module_id: str) -> bool:
        return self.configured


class _TestCApprovals(CApprovalProviderPort):
    def is_available(self) -> bool:
        return True

    def get_approval_tasks_count(
        self, tenant_id: str, department_id: str
    ) -> int | None:
        return 1


class _TestFHealth(FHealthProviderPort):
    def is_available(self) -> bool:
        return True

    def get_pipeline_health(
        self, tenant_id: str, department_id: str, pipeline_id: str
    ) -> tuple[HealthStatus, int | None]:
        return (HealthStatus.HEALTHY, 2)


class _TestBIdentity(BIdentityPort):
    def verify(self, presented: dict[str, object] | None) -> BVerifyResult:
        if not isinstance(presented, Mapping):
            return BVerifyResult(status="UNAUTHENTICATED")
        tok = str(presented.get("token", ""))
        parts = tok.split(":")
        if len(parts) != 3 or parts[0] != "tok":
            return BVerifyResult(status="UNAUTHENTICATED")
        return BVerifyResult(
            status="AUTHENTICATED",
            context=BTrustedContext(
                tenant_id=parts[1],
                principal_id=parts[2],
            ),
        )

    def authorize(
        self,
        *,
        tenant_id: str,
        principal_id: str,
        action: str,
    ) -> str:
        return "ALLOW"


class _TestBGate(BModuleGatePort):
    def module_enabled(self, module_id: str) -> bool | None:
        return True


class _TestBProfiles(BProfilePort):
    def load(self, tenant_id: str) -> BEnterpriseProfile | None:
        return BEnterpriseProfile(
            present=True,
            module_b_selected=True,
            mode="AGENT_PLACEHOLDER",
        )


class _TestBAudit(BAuditPort):
    def append(self, event: dict[str, str]) -> bool:
        return True


class _TestCIdentity(CIdentityPort):
    def __init__(self, *, allow_read: bool = True) -> None:
        self.allow_read = allow_read

    def verify(self, presented: dict[str, object] | None) -> CVerifyResult:
        if not isinstance(presented, Mapping):
            return CVerifyResult(status="UNAUTHENTICATED")
        tok = str(presented.get("token", ""))
        parts = tok.split(":")
        if len(parts) == 3 and parts[0] == "tok":
            return CVerifyResult(
                status="AUTHENTICATED",
                context=CTrustedContext(
                    tenant_id=parts[1],
                    principal_id=parts[2],
                ),
            )
        return CVerifyResult(status="UNAUTHENTICATED")

    def authorize(
        self,
        *,
        tenant_id: str,
        principal_id: str,
        action: str,
    ) -> str:
        if action == "c.task.read" and not self.allow_read:
            return "DENY"
        return "ALLOW"


class _TestCGate(CModuleGatePort):
    def module_enabled(self, module_id: str) -> bool | None:
        return True


class _TestCProfiles(CProfilePort):
    def load(self, tenant_id: str) -> CEnterpriseProfile | None:
        return CEnterpriseProfile(
            present=True,
            production=False,
        )


class _TestCAudit(CAuditPort):
    def append(self, event: dict[str, str]) -> bool:
        return True


# ---------------------------------------------------------------------------
# 1. COMMON02 6-table schema, composite PK/FK, and PostgreSQL DDL tests
# ---------------------------------------------------------------------------


def test_common02_six_tables_composite_pk_fk_and_pg_ddl() -> None:
    tables = Base.metadata.tables
    assert set(tables.keys()) == set(J_SEEDED_TABLES)

    expected_pks: dict[str, tuple[str, ...]] = {
        "j_departments": ("tenant_id", "department_id"),
        "j_roles": ("tenant_id", "role_id"),
        "j_department_members": ("tenant_id", "member_id"),
        "j_agent_configs": ("tenant_id", "config_id"),
        "j_pipeline_snapshots": ("tenant_id", "snapshot_id"),
        "j_requests": ("tenant_id", "operation", "idempotency_key"),
    }
    pg_factory: Callable[[], Dialect] = postgresql.dialect
    dialect = pg_factory()

    for tname, expected_pk in expected_pks.items():
        tbl = tables[tname]
        actual_pk = tuple(col.name for col in tbl.primary_key.columns)
        assert actual_pk == expected_pk, f"{tname} PK mismatch: {actual_pk}"
        tenant_col = tbl.c["tenant_id"]
        assert getattr(tenant_col.type, "length", None) == 64

        ddl = str(CreateTable(tbl).compile(dialect=dialect))
        assert f"CREATE TABLE {tname}" in ddl
        assert "PRIMARY KEY (tenant_id," in ddl

    # Verify composite same-tenant FKs on j_agent_configs
    cfg_fks = {
        tuple(fk.parent.name for fk in constraint.elements): tuple(
            fk.target_fullname for fk in constraint.elements
        )
        for constraint in tables["j_agent_configs"].foreign_key_constraints
    }
    assert cfg_fks == {
        ("tenant_id", "role_id"): ("j_roles.tenant_id", "j_roles.role_id")
    }
    for col_name in ("revision", "l_profile_id", "l_revision", "d_policy_revision"):
        assert col_name in tables["j_agent_configs"].c

    req_tbl = tables["j_requests"]
    assert getattr(req_tbl.c["payload_digest"].type, "length", None) == 128
    assert getattr(req_tbl.c["audit_ref"].type, "length", None) == 128
    assert getattr(req_tbl.c["receipt"].type, "length", None) == 128


def test_common02_orm_sql_script_proposal_and_seed_100pct_convergence() -> None:
    """Programmatically verify 100% convergence across models.py, pg-pending-j03-j04.sql,
    COMMON02-tenant-key-proposal.md, and render_j_synthetic_seed_sql.
    """
    repo_root = Path(__file__).resolve().parents[3]
    sql_path = repo_root / "docs" / "modules" / "J" / "M3" / "pg-pending-j03-j04.sql"
    prop_path = (
        repo_root / "docs" / "modules" / "J" / "M3" / "COMMON02-tenant-key-proposal.md"
    )
    sql_text = sql_path.read_text(encoding="utf-8")
    prop_text = prop_path.read_text(encoding="utf-8")

    pg_factory: Callable[[], Dialect] = postgresql.dialect
    dialect = pg_factory()

    # 1. Parse CREATE TABLE blocks in pg-pending-j03-j04.sql and compare every column,
    #    type, nullability, PK, UNIQUE, CHECK, FK, and INDEX with Base.metadata
    create_blocks = dict(
        re.findall(
            r"CREATE TABLE public\.(\w+)\s*\((.*?)\);\s*",
            sql_text,
            flags=re.DOTALL,
        )
    )
    assert set(create_blocks.keys()) == set(J_SEEDED_TABLES)

    for tname in J_SEEDED_TABLES:
        tbl = Base.metadata.tables[tname]
        block = create_blocks[tname]
        sql_cols: dict[str, tuple[str, bool]] = {}
        for raw_line in block.splitlines():
            line = raw_line.strip().rstrip(",")
            if not line or line.upper().startswith(
                ("CONSTRAINT ", "CHECK ", "FOREIGN KEY", "PRIMARY KEY", "UNIQUE ")
            ):
                continue
            m = re.match(
                r"^(\w+)\s+(VARCHAR\(\d+\)|BOOLEAN|INTEGER|TEXT|TIMESTAMP WITH TIME ZONE)\s+(NOT NULL|NULL)",
                line,
            )
            if m:
                col_name, col_type, null_kw = m.group(1), m.group(2), m.group(3)
                sql_cols[col_name] = (col_type, null_kw == "NULL")

        orm_cols: dict[str, tuple[str, bool]] = {
            col.name: (col.type.compile(dialect=dialect), bool(col.nullable))
            for col in tbl.columns
        }
        assert list(sql_cols.keys()) == list(orm_cols.keys()), (
            f"Column list/order mismatch on {tname}: SQL={list(sql_cols.keys())} vs ORM={list(orm_cols.keys())}"
        )
        assert sql_cols == orm_cols, (
            f"Column type/nullability mismatch on {tname}: SQL={sql_cols} vs ORM={orm_cols}"
        )

        # Verify all named constraints in ORM exist in pg-pending-j03-j04.sql and proposal,
        # checking both exact names and actual constraint semantics/expressions
        for constraint in tbl.constraints:
            cname = constraint.name
            if isinstance(cname, str) and cname:
                assert f"CONSTRAINT {cname}" in sql_text, (
                    f"Missing constraint {cname} in pg-pending-j03-j04.sql"
                )
                assert cname in prop_text, (
                    f"Missing constraint {cname} in COMMON02-tenant-key-proposal.md"
                )
                if isinstance(constraint, CheckConstraint):
                    raw_check_expr = str(constraint.sqltext)
                    assert raw_check_expr in sql_text, (
                        f"Check expression mismatch for {cname}: {raw_check_expr} not in SQL"
                    )
                elif isinstance(constraint, ForeignKeyConstraint):
                    local_cols = tuple(col.name for col in constraint.columns)
                    target_cols = tuple(
                        elem.column.name for elem in constraint.elements
                    )
                    target_table = constraint.referred_table.name
                    fk_pattern = re.compile(
                        rf"CONSTRAINT\s+{re.escape(cname)}\s+FOREIGN KEY\s*\({re.escape(', '.join(local_cols))}\)\s*REFERENCES\s+public\.{re.escape(target_table)}\s*\({re.escape(', '.join(target_cols))}\)",
                        re.IGNORECASE | re.DOTALL,
                    )
                    assert fk_pattern.search(sql_text) is not None, (
                        f"FK signature mismatch for {cname}: {local_cols} -> {target_table} {target_cols} not found in SQL"
                    )
                    if cname == "fk_j_dept_manager_role_same_tenant":
                        assert "DEFERRABLE INITIALLY DEFERRED" in sql_text

        # Verify all indexes in ORM exist in pg-pending-j03-j04.sql and proposal
        for idx in tbl.indexes:
            iname = idx.name
            assert isinstance(iname, str) and bool(iname)
            assert f"CREATE INDEX {iname}" in sql_text
            assert iname in prop_text

    # 2. Verify GRANT UPDATE column lists in pg-pending-j03-j04.sql only reference real ORM columns
    #    and never allow updating PKs, tenant_id, created_at, or is_simulated
    grant_updates = re.findall(
        r"GRANT UPDATE\s*\(([^)]+)\)\s*ON TABLE public\.(\w+)",
        sql_text,
        flags=re.DOTALL,
    )
    assert (
        len(grant_updates) == 4
    )  # j_departments, j_roles, j_department_members, j_agent_configs
    for cols_raw, tname in grant_updates:
        tbl = Base.metadata.tables[tname]
        pk_names = {c.name for c in tbl.primary_key.columns}
        granted_cols = [c.strip() for c in cols_raw.split(",") if c.strip()]
        for gcol in granted_cols:
            assert gcol in tbl.c, (
                f"GRANT UPDATE on {tname} references non-ORM column {gcol}"
            )
            assert gcol not in pk_names, (
                f"GRANT UPDATE on {tname} must not include PK {gcol}"
            )
            assert gcol not in ("tenant_id", "created_at", "is_simulated")

    # 3. Verify render_j_synthetic_seed_sql covers 100% of columns (and 0 missing NOT NULL columns)
    seed_sql = render_j_synthetic_seed_sql()
    assert "SET CONSTRAINTS fk_j_dept_manager_role_same_tenant DEFERRED;" in seed_sql
    inserts = re.findall(r"INSERT INTO (\w+)\s*\(([^)]+)\)", seed_sql)
    assert len(inserts) == 18  # 9 rows per tenant * 2 tenants
    missing_by_table: dict[str, list[str]] = {}
    for table_name, cols_str in inserts:
        names = [c.strip() for c in cols_str.split(",")]
        tbl = Base.metadata.tables[table_name]
        assert names == [c.name for c in tbl.columns], (
            f"Seed INSERT columns for {table_name} do not match full ORM column list"
        )
        miss = [
            x.name
            for x in tbl.columns
            if not x.nullable and x.name not in names and x.server_default is None
        ]
        if miss:
            missing_by_table[table_name] = miss
    assert missing_by_table == {}


def test_in_memory_and_config_writer_populate_revision_and_ld_bindings() -> None:
    tx = InMemoryTransaction()

    class _UnitBoundRepo(InMemoryDepartmentsRepository):
        def write_unit(self) -> object:
            return tx

    repo = _UnitBoundRepo()
    repo.save_department(
        DepartmentRecord(
            tenant_id="tenant-A",
            department_id="dept-1",
            department_name="Dept 1",
            is_active=True,
        )
    )
    repo.save_role(
        RoleRecord(
            tenant_id="tenant-A",
            role_id="role-1",
            department_id="dept-1",
            role_name="Role 1",
            is_active=True,
            permission_level=PermissionLevel.MANAGER.value,
        )
    )

    class _AllowLRev(LRevisionPort):
        def read_current(self, context: TrustedContext | None) -> LRevisionRead:
            return LRevisionRead(
                status=LRevisionStatus.CURRENT,
                profile_id="l-prof-A",
                revision=42,
            )

        def confirm_unchanged(
            self, context: TrustedContext | None, expected: LRevisionRead
        ) -> LRevisionRead:
            return expected

    class _UnitBoundLedger(ConfigLedgerPort):
        def write_unit(self) -> object:
            return tx

        def get_request(
            self, tenant_id: str, operation: str, key: str
        ) -> ConfigRequestRecord | None:
            return repo.get_config_request(tenant_id, operation, key)

        def put_request(self, row: ConfigRequestRow) -> None:
            repo.save_config_request(
                ConfigRequestRecord(
                    tenant_id=row.tenant_id,
                    operation=row.operation,
                    idempotency_key=row.idempotency_key,
                    payload_digest=row.request_digest,
                    state=row.state,
                    audit_ref=row.audit_ref,
                    receipt=row.receipt,
                )
            )

        def append_audit(self, event: dict[str, object]) -> str:
            return f"d-aud-{event.get('idempotency_key')}"

    gates = DepartmentsService(
        repository=repo,
        d_auth=_TestDAuth(),
        g_switch=_TestGSwitch(),
        l_config=_TestLConfig(),
    )
    writer = AgentConfigWriter(
        gates=gates,
        l_revision=_AllowLRev(),
        d_policy_revision=lambda _ctx: 99,
        ledger=_UnitBoundLedger(),
        transaction=lambda: tx,
    )
    ctx = TrustedContext(
        tenant_id="tenant-A",
        principal_id="admin-1",
        roles=("admin",),
        is_authenticated=True,
    )
    resp = writer.configure_agent(
        ConfigureAgentRequest(
            enterprise_id="tenant-A",
            role_id="role-1",
            config_id="cfg-role-1",
            agent_name="Manager Agent",
            mode="COPILOT_ASSIST",
            capabilities=("doc.read",),
            idempotency_key="idem-cfg-1",
        ),
        ctx,
    )
    assert resp.replayed is False
    saved = repo.get_agent_profile("tenant-A", "role-1")
    assert saved is not None
    assert saved.revision == 1
    assert saved.l_profile_id == "l-prof-A"
    assert saved.l_revision == 42
    assert saved.d_policy_revision == 99

    stored_req = repo.get_config_request("tenant-A", "j.agent.configure", "idem-cfg-1")
    assert stored_req is not None
    assert stored_req.state == "COMMITTED"
    assert len(repo.list_config_requests("tenant-A")) == 1


def test_sql_config_request_ledger_binds_same_session_and_saves_request() -> None:
    class _FakeSession:
        def __init__(self) -> None:
            self.added: list[object] = []
            self.flushed: int = 0

        def scalars(self, _stmt: object) -> list[object]:
            return []

        def scalar(self, _stmt: object) -> int | None:
            return 0

        def add(self, obj: object) -> None:
            self.added.append(obj)

        def flush(self) -> None:
            self.flushed += 1

    sess = _FakeSession()
    sql_repo = SqlDepartmentsRepository(sess)
    sql_ledger = SqlConfigRequestLedger(
        sql_repo,
        audit_sink=lambda ev: f"d-aud-{ev.get('idempotency_key')}",
    )
    assert sql_ledger.write_unit() is sess
    sql_ledger.put_request(
        ConfigRequestRow(
            tenant_id="tenant-A",
            operation="j.agent.configure",
            idempotency_key="idem-sql-1",
            request_digest="sha256:abc",
            state="COMMITTED",
            audit_ref="d-aud-idem-sql-1",
            receipt="rcpt-1",
        )
    )
    assert len(sess.added) == 1
    assert sess.flushed == 1
    rec = sess.added[0]
    assert isinstance(rec, ConfigRequestRecord)
    assert rec.tenant_id == "tenant-A"
    assert rec.operation == "j.agent.configure"
    assert rec.idempotency_key == "idem-sql-1"
    assert rec.payload_digest == "sha256:abc"
    assert rec.state == "COMMITTED"


# ---------------------------------------------------------------------------
# 2. J-01 Real B session creation, binding resolution, and cancel/timeout tests
# ---------------------------------------------------------------------------


def _build_full_j_b_c_stack(
    *, d_auth: _TestDAuth | None = None
) -> tuple[
    InMemoryDepartmentsRepository,
    DepartmentsService,
    AiRuntimeService,
    BAiRuntimeSessionAdapter,
    InMemoryWorkflow,
    WorkflowService,
    CWorkflowUnitVisibleTaskProvider,
]:
    repo = InMemoryDepartmentsRepository()
    for t_id in ("tenant-A", "tenant-B"):
        repo.save_department(
            DepartmentRecord(
                tenant_id=t_id,
                department_id="dept-eng",
                department_name="Engineering",
                manager_role_id="role-eng-lead",
                is_active=True,
                revision=1,
            )
        )
        repo.save_department(
            DepartmentRecord(
                tenant_id=t_id,
                department_id="dept-ops",
                department_name="Operations",
                manager_role_id="role-ops-lead",
                is_active=True,
                revision=1,
            )
        )
        repo.save_role(
            RoleRecord(
                tenant_id=t_id,
                role_id="role-eng-lead",
                department_id="dept-eng",
                role_name="Engineering Lead",
                is_active=True,
                permission_level=PermissionLevel.MANAGER.value,
                revision=1,
            )
        )
        repo.save_role(
            RoleRecord(
                tenant_id=t_id,
                role_id="role-ops-lead",
                department_id="dept-ops",
                role_name="Operations Lead",
                is_active=True,
                permission_level=PermissionLevel.MANAGER.value,
                revision=1,
            )
        )
        repo.save_department_member(
            DepartmentMemberRecord(
                tenant_id=t_id,
                member_id="mem-eng-1",
                department_id="dept-eng",
                principal_id="user-eng-1",
                display_name="Eng Member 1",
                role_id="role-eng-lead",
            )
        )
        repo.save_department_member(
            DepartmentMemberRecord(
                tenant_id=t_id,
                member_id="mem-ops-1",
                department_id="dept-ops",
                principal_id="user-ops-1",
                display_name="Ops Member 1",
                role_id="role-ops-lead",
            )
        )
        repo.save_agent_profile(
            AgentProfileRecord(
                tenant_id=t_id,
                config_id=f"cfg-{t_id}-role-eng-lead",
                role_id="role-eng-lead",
                agent_name="Engineering Copilot",
                mode=AgentMode.COPILOT_ASSIST.value,
                capabilities_json='["doc.read"]',
                config_source_version=f"l-prof-{t_id}@r1",
                mode_selection_rule="D_POLICY_REV_1",
                is_simulated=True,
                revision=1,
                l_profile_id=f"l-prof-{t_id}",
                l_revision=1,
                d_policy_revision=1,
            )
        )

    active_d_auth = d_auth if d_auth is not None else _TestDAuth()
    base_j = DepartmentsService(
        repository=repo,
        d_auth=active_d_auth,
        g_switch=_TestGSwitch(),
        l_config=_TestLConfig(),
        c_approval=_TestCApprovals(),
        f_health=_TestFHealth(),
    )
    role_port = JRolePortForB(base_j)
    ai_runtime = AiRuntimeService(
        InMemoryAiRepository(),
        identity=_TestBIdentity(),
        gate=_TestBGate(),
        profiles=_TestBProfiles(),
        roles=role_port,
        audit=_TestBAudit(),
    )
    b_adapter = BAiRuntimeSessionAdapter(ai_runtime)

    c_wf = InMemoryWorkflow()
    c_id = _TestCIdentity()
    c_gate = _TestCGate()
    c_prof = _TestCProfiles()
    c_svc = WorkflowService(
        c_wf,
        identity=c_id,
        gate=c_gate,
        profiles=c_prof,
        audit=_TestCAudit(),
    )
    c_provider = CWorkflowUnitVisibleTaskProvider(
        workflow=c_wf,
        identity=c_id,
        gate=c_gate,
        profiles=c_prof,
        allow_fixture_completion_overrides=True,
    )
    c_adapter = CWorkflowVisibleTaskAdapter(
        c_provider.list_tasks,
        presented_for=lambda ctx: {"token": f"tok:{ctx.tenant_id}:{ctx.principal_id}"},
    )

    full_j = DepartmentsService(
        repository=repo,
        d_auth=active_d_auth,
        g_switch=_TestGSwitch(),
        l_config=_TestLConfig(),
        b_session=b_adapter,
        c_approval=_TestCApprovals(),
        c_tasks=c_adapter,
        f_health=_TestFHealth(),
    )
    return repo, full_j, ai_runtime, b_adapter, c_wf, c_svc, c_provider


def test_j01_real_b_session_creation_binding_and_cancel_timeout_non_completion() -> (
    None
):
    _repo, j_svc, ai_runtime, b_adapter, _c_wf, _c_svc, _c_prov = (
        _build_full_j_b_c_stack()
    )
    ctx_a = TrustedContext(
        tenant_id="tenant-A",
        principal_id="user-eng-1",
        roles=("admin",),
        is_authenticated=True,
    )

    # Before B session creation, role is UNBOUND
    prof_before = j_svc.get_agent_profile(
        GetAgentProfileRequest(enterprise_id="tenant-A", role_id="role-eng-lead"),
        ctx_a,
    )
    assert prof_before.status is QueryStatus.FOUND
    assert prof_before.agent_profile is not None
    assert (
        prof_before.agent_profile.session_binding.status is SessionBindingStatus.UNBOUND
    )

    # Create role session via BAiRuntimeSessionAdapter -> AiRuntimeService -> JRolePortForB
    created = b_adapter.create_role_session(
        ctx_a,
        role_id="role-eng-lead",
        department_id="dept-eng",
        idempotency_key="idem-b-sess-1",
    )
    assert created.status == "CREATED"
    assert created.session_id is not None
    assert created.binding_scope is BindingScope.ROLE_DEDICATED
    assert created.department_id == "dept-eng"
    assert created.revision == 1
    assert created.work_completed is False

    # Idempotent replay returns REPLAYED with same session_id
    replayed = b_adapter.create_role_session(
        ctx_a,
        role_id="role-eng-lead",
        department_id="dept-eng",
        idempotency_key="idem-b-sess-1",
    )
    assert replayed.status == "REPLAYED"
    assert replayed.session_id == created.session_id
    assert replayed.work_completed is False

    # Now J's get_agent_profile reflects the live BOUND session from B
    prof_after = j_svc.get_agent_profile(
        GetAgentProfileRequest(enterprise_id="tenant-A", role_id="role-eng-lead"),
        ctx_a,
    )
    assert prof_after.agent_profile is not None
    assert prof_after.agent_profile.session_binding.status is SessionBindingStatus.BOUND
    assert prof_after.agent_profile.session_binding.session_id == created.session_id
    assert (
        prof_after.agent_profile.session_binding.binding_scope
        is BindingScope.ROLE_DEDICATED
    )

    # Role-department mismatch is rejected by B via JRolePortForB
    mismatch = b_adapter.create_role_session(
        ctx_a,
        role_id="role-eng-lead",
        department_id="dept-ops",
        idempotency_key="idem-b-sess-mismatch",
    )
    assert mismatch.status == "REJECTED"
    assert mismatch.work_completed is False

    # Start a simulated run in B and verify evaluate_role_run_status & cancel_role_run
    # never set work_completed=True
    pres_a: dict[str, object] = {"token": "tok:tenant-A:user-eng-1"}
    run_raw = ai_runtime.start_simulated_run(
        {
            "session_id": created.session_id,
            "idempotency_key": _u4("idem-b-run-1"),
            "expected_revision": 1,
            "provider_intent": "SIMULATED_ONLY",
            "execution_environment_ref": None,
            "prompt_text": "test prompt",
        },
        presented=pres_a,
    )
    run_id = _extract_output_str(run_raw, "run_id")

    eval_res = b_adapter.evaluate_role_run_status(ctx_a, run_id=run_id)
    assert eval_res.status == "EVALUATED"
    assert eval_res.run_state == "SIMULATED_RECORDED"
    assert eval_res.work_completed is False

    cancel_res = b_adapter.cancel_role_run(
        ctx_a, run_id=run_id, idempotency_key="idem-b-cancel-1"
    )
    assert cancel_res.status == "CANCELLED"
    assert cancel_res.run_state == "CANCELLED"
    assert cancel_res.work_completed is False


def test_j01_frozen_b_caller_propagation_rejections_and_isolation() -> None:
    """Verify JRolePortForB and BAiRuntimeSessionAdapter integration with frozen B:
    1. Verified caller principal_id from B context is propagated to JRolePortForB
       and checked against D auth without silent system escalation.
    2. Missing, blank, or non-string principal_id without explicit legacy caller
       fails closed (RoleResolution NO_RECORD).
    3. Unknown caller rejected by D identity verification fails closed (NO_RECORD).
    4. Action denied by D authorization (j.role.resolve denied) fails closed (NO_RECORD).
    5. Cross-tenant request (context tenant-B vs role in tenant-A) is rejected as
       RESOURCE_NOT_VISIBLE / CROSS_TENANT without cross-tenant leakage.
    """
    repo, j_svc, _ai_runtime, b_adapter, _c_wf, _c_svc, _c_prov = (
        _build_full_j_b_c_stack()
    )
    ctx_a = TrustedContext(
        tenant_id="tenant-A",
        principal_id="user-eng-1",
        roles=("admin",),
        is_authenticated=True,
    )

    # 1. Direct JRolePortForB tests
    role_port = JRolePortForB(j_svc)

    # Verified caller in same tenant succeeds
    res_ok = role_port.resolve_role_department(
        tenant_id="tenant-A",
        role_id="role-eng-lead",
        department_id="dept-eng",
        principal_id="user-eng-1",
    )
    assert res_ok.status == "FOUND"
    assert res_ok.department_id == "dept-eng"
    assert res_ok.is_active is True

    assert (
        role_port.resolve_role_department(
            tenant_id="tenant-A",
            role_id="role-eng-lead",
            department_id="dept-eng",
            principal_id=None,
        ).status
        == "NO_RECORD"
    )

    # Legacy service identity is usable only when explicitly configured.
    explicit_legacy_port = JRolePortForB(
        j_svc, service_principal_id="explicit-legacy-service"
    )
    assert (
        explicit_legacy_port.resolve_role_department(
            tenant_id="tenant-A",
            role_id="role-eng-lead",
            department_id="dept-eng",
            principal_id=None,
        ).status
        == "FOUND"
    )

    def _raising_roles_resolver(_tenant_id: str, _principal_id: str) -> tuple[str, ...]:
        raise RuntimeError("roles resolver unavailable")

    roles_failure_port = JRolePortForB(
        j_svc, caller_roles_resolver=_raising_roles_resolver
    )
    assert (
        roles_failure_port.resolve_role_department(
            tenant_id="tenant-A",
            role_id="role-eng-lead",
            department_id="dept-eng",
            principal_id="user-eng-1",
        ).status
        == "UNAVAILABLE"
    )

    # Missing / blank / non-string caller without legacy caller permission returns NO_RECORD
    strict_port = JRolePortForB(j_svc, service_principal_id=None)
    assert (
        strict_port.resolve_role_department(
            tenant_id="tenant-A",
            role_id="role-eng-lead",
            department_id="dept-eng",
            principal_id=None,
        ).status
        == "NO_RECORD"
    )
    assert (
        strict_port.resolve_role_department(
            tenant_id="tenant-A",
            role_id="role-eng-lead",
            department_id="dept-eng",
            principal_id="",
        ).status
        == "NO_RECORD"
    )
    assert (
        strict_port.resolve_role_department(
            tenant_id="tenant-A",
            role_id="role-eng-lead",
            department_id="dept-eng",
            principal_id="   ",
        ).status
        == "NO_RECORD"
    )

    # Unknown caller rejected by D identity verification -> NO_RECORD
    class _DenyIdentityDAuth(_TestDAuth):
        def verify_identity(self, context: TrustedContext) -> bool:
            return context.principal_id != "unverified-intruder"

    j_deny_id = DepartmentsService(
        repository=repo,
        d_auth=_DenyIdentityDAuth(),
        g_switch=_TestGSwitch(),
        l_config=_TestLConfig(),
    )
    port_deny_id = JRolePortForB(j_deny_id)
    assert (
        port_deny_id.resolve_role_department(
            tenant_id="tenant-A",
            role_id="role-eng-lead",
            department_id="dept-eng",
            principal_id="unverified-intruder",
        ).status
        == "NO_RECORD"
    )

    # Action denied by D authorization -> NO_RECORD
    class _DenyResolveDAuth(_TestDAuth):
        def authorize_action(
            self, context: TrustedContext, action: str, resource_id: str
        ) -> bool:
            return action != "j.role.resolve"

    j_deny_action = DepartmentsService(
        repository=repo,
        d_auth=_DenyResolveDAuth(),
        g_switch=_TestGSwitch(),
        l_config=_TestLConfig(),
    )
    port_deny_action = JRolePortForB(j_deny_action)
    assert (
        port_deny_action.resolve_role_department(
            tenant_id="tenant-A",
            role_id="role-eng-lead",
            department_id="dept-eng",
            principal_id="user-eng-1",
        ).status
        == "NO_RECORD"
    )

    # Non-existent role returns RESOURCE_NOT_VISIBLE
    res_nonexistent = role_port.resolve_role_department(
        tenant_id="tenant-B",
        role_id="role-only-in-tenant-A",
        department_id="dept-eng",
        principal_id="user-eng-1",
    )
    assert res_nonexistent.status == "RESOURCE_NOT_VISIBLE"

    # 2. End-to-end B session creation with caller propagation
    sess_created = b_adapter.create_role_session(
        ctx_a,
        role_id="role-ops-lead",
        department_id="dept-ops",
        idempotency_key="idem-caller-prop-1",
    )
    assert sess_created.status == "CREATED"
    assert sess_created.principal_id == "user-eng-1"
    assert sess_created.tenant_id == "tenant-A"

    # Unauthenticated context rejected by BAiRuntimeSessionAdapter
    unauth_ctx = TrustedContext(
        tenant_id="tenant-A",
        principal_id="user-eng-1",
        is_authenticated=False,
    )
    assert (
        b_adapter.create_role_session(
            unauth_ctx,
            role_id="role-ops-lead",
            department_id="dept-ops",
            idempotency_key="idem-unauth",
        ).status
        == "REJECTED"
    )


def test_j01_session_binding_requires_verified_principal() -> None:
    _repo, _j_svc, ai_runtime, _b_adapter, _c_wf, _c_svc, _c_prov = (
        _build_full_j_b_c_stack()
    )
    token_principals: list[str] = []

    def record_token(tenant_id: str, principal_id: str) -> dict[str, str]:
        token_principals.append(principal_id)
        return {"token": f"tok:{tenant_id}:{principal_id}"}

    adapter = BAiRuntimeSessionAdapter(ai_runtime, token_factory=record_token)
    invalid_principals: tuple[Any, ...] = (None, "", "   ", 42)
    for principal_id in invalid_principals:
        assert adapter.get_session_binding(
            "tenant-A", "role-eng-lead", principal_id=principal_id
        ) == (SessionBindingStatus.UNAVAILABLE, None, None)
    assert token_principals == []

    def failing_token(_tenant_id: str, _principal_id: str) -> dict[str, str]:
        raise RuntimeError("token context unavailable")

    failing_adapter = BAiRuntimeSessionAdapter(ai_runtime, token_factory=failing_token)
    assert failing_adapter.get_session_binding(
        "tenant-A", "role-eng-lead", principal_id="user-eng-1"
    ) == (SessionBindingStatus.UNAVAILABLE, None, None)

    valid_context = TrustedContext(
        tenant_id="tenant-A",
        principal_id="user-eng-1",
        roles=("admin",),
        is_authenticated=True,
    )
    create_failure = failing_adapter.create_role_session(
        valid_context,
        role_id="role-eng-lead",
        department_id="dept-eng",
        idempotency_key="idem-token-factory-create",
    )
    assert create_failure.status == "UNAVAILABLE"
    assert create_failure.reason == "B_TOKEN_FACTORY_EXCEPTION"
    status_failure = failing_adapter.evaluate_role_run_status(
        valid_context, run_id="run-token-factory"
    )
    assert status_failure.status == "UNAVAILABLE"
    assert status_failure.reason == "B_TOKEN_FACTORY_EXCEPTION"
    cancel_failure = failing_adapter.cancel_role_run(
        valid_context,
        run_id="run-token-factory",
        idempotency_key="idem-token-factory-cancel",
    )
    assert cancel_failure.status == "UNAVAILABLE"
    assert cancel_failure.reason == "B_TOKEN_FACTORY_EXCEPTION"


def test_j01_confirmed_legacy_two_argument_session_provider_compatibility() -> None:
    repo, _j_svc, _ai, _b_adapter, _c_wf, _c_svc, _c_prov = _build_full_j_b_c_stack()

    class _ConfirmedLegacyProvider:
        def __init__(self) -> None:
            self.calls = 0

        def is_available(self) -> bool:
            return True

        def get_session_binding(
            self, tenant_id: str, role_id: str
        ) -> tuple[SessionBindingStatus, str | None, BindingScope | None]:
            self.calls += 1
            assert (tenant_id, role_id) == ("tenant-A", "role-eng-lead")
            return (
                SessionBindingStatus.BOUND,
                "legacy-bound-session",
                BindingScope.ROLE_DEDICATED,
            )

    legacy_provider = _ConfirmedLegacyProvider()
    legacy_service = DepartmentsService(
        repository=repo,
        d_auth=_TestDAuth(),
        g_switch=_TestGSwitch(),
        l_config=_TestLConfig(),
        b_session=legacy_provider,
    )
    context = TrustedContext(
        tenant_id="tenant-A",
        principal_id="user-eng-1",
        roles=("admin",),
        is_authenticated=True,
    )
    response = legacy_service.get_agent_profile(
        GetAgentProfileRequest(enterprise_id="tenant-A", role_id="role-eng-lead"),
        context,
    )
    assert response.agent_profile is not None
    assert response.agent_profile.session_binding.status is SessionBindingStatus.BOUND
    assert response.agent_profile.session_binding.session_id == "legacy-bound-session"
    assert legacy_provider.calls == 1

    class _UnconfirmedVariadicProvider(_ConfirmedLegacyProvider):
        def get_session_binding(
            self, tenant_id: str, role_id: str, *args: object
        ) -> tuple[SessionBindingStatus, str | None, BindingScope | None]:
            self.calls += 1
            return (
                SessionBindingStatus.BOUND,
                "must-not-be-used",
                BindingScope.ROLE_DEDICATED,
            )

    variadic_provider = _UnconfirmedVariadicProvider()
    variadic_service = DepartmentsService(
        repository=repo,
        d_auth=_TestDAuth(),
        g_switch=_TestGSwitch(),
        l_config=_TestLConfig(),
        b_session=variadic_provider,
    )
    variadic_response = variadic_service.get_agent_profile(
        GetAgentProfileRequest(enterprise_id="tenant-A", role_id="role-eng-lead"),
        context,
    )
    assert variadic_response.agent_profile is not None
    assert (
        variadic_response.agent_profile.session_binding.status
        is SessionBindingStatus.UNAVAILABLE
    )
    assert variadic_provider.calls == 0


# ---------------------------------------------------------------------------
# 3. J-02 Real C progress denominator, column filtering, and source_snapshot
# ---------------------------------------------------------------------------


def test_j02_real_c_progress_denominator_column_filter_and_snapshot() -> None:
    _repo, j_svc, _ai, _b_adap, _c_wf, c_svc, c_prov = _build_full_j_b_c_stack()
    pres_a: dict[str, object] = {"token": "tok:tenant-A:user-eng-1"}

    # Create 3 tasks in C for tenant-A:
    # t1: owned by user-eng-1 (in dept-eng), authoritative_completion=True
    # t2: owned by user-eng-1 (in dept-eng), authoritative_completion=False
    # t3: owned by user-ops-1 (in dept-ops, NOT dept-eng), authoritative_completion=True
    t1_raw = c_svc.create_task(
        {"flow_key": "fixed.record-only", "idempotency_key": _u4("c-t1")},
        presented=pres_a,
    )
    t2_raw = c_svc.create_task(
        {"flow_key": "fixed.record-only", "idempotency_key": _u4("c-t2")},
        presented=pres_a,
    )
    pres_ops: dict[str, object] = {"token": "tok:tenant-A:user-ops-1"}
    t3_raw = c_svc.create_task(
        {"flow_key": "fixed.record-only", "idempotency_key": _u4("c-t3")},
        presented=pres_ops,
    )

    t1_id = _extract_output_str(t1_raw, "task_id")
    t2_id = _extract_output_str(t2_raw, "task_id")
    t3_id = _extract_output_str(t3_raw, "task_id")

    c_prov.set_authoritative_completion("tenant-A", t1_id, True)
    c_prov.set_authoritative_completion("tenant-A", t2_id, False)
    c_prov.set_authoritative_completion("tenant-A", t3_id, True)

    ctx_a = TrustedContext(
        tenant_id="tenant-A",
        principal_id="user-eng-1",
        roles=("admin",),
        is_authenticated=True,
    )
    prog = j_svc.get_department_progress(
        GetDepartmentProgressRequest(
            enterprise_id="tenant-A",
            department_id="dept-eng",
            task_state_filter=("OPEN",),
            authoritative_completion_filter=(True,),
        ),
        ctx_a,
    )
    assert prog.status is QueryStatus.FOUND
    assert prog.progress_summary is not None
    ts = prog.progress_summary.tasks_summary
    assert ts.status is FieldStatus.MEASURED
    # Unfiltered denominator for dept-eng: 2 tasks owned by user-eng-1, 1 completed
    assert ts.total_tasks == 2
    assert ts.completed_tasks == 1
    assert ts.filter_applied is True
    assert ts.filtered_total == 1
    assert ts.filtered_completed == 1
    assert ts.source_snapshot is not None
    assert "j:j-members-sha256-" in ts.source_snapshot
    assert "|c:c-snap-sha256-" in ts.source_snapshot
    assert ts.revision_kind == "NON_MONOTONIC_SNAPSHOT"


def test_j02_frozen_c_list_tasks_public_shape_drives_j_adapter() -> None:
    """Compose J's adapter with frozen C WorkflowService.list_tasks offline."""
    repo, _j_svc, _ai, _b_adap, _c_wf, c_svc, _c_prov = _build_full_j_b_c_stack()
    c_adapter = CWorkflowVisibleTaskAdapter(
        c_svc.list_tasks,
        presented_for=lambda ctx: {"token": f"tok:{ctx.tenant_id}:{ctx.principal_id}"},
    )
    j_svc = DepartmentsService(
        repository=repo,
        d_auth=_TestDAuth(),
        g_switch=_TestGSwitch(),
        l_config=_TestLConfig(),
        c_approval=_TestCApprovals(),
        c_tasks=c_adapter,
        f_health=_TestFHealth(),
    )
    presented = {"token": "tok:tenant-A:user-eng-1"}
    task = c_svc.create_task(
        {"flow_key": "fixed.record-only", "idempotency_key": _u4("frozen-c-j-1")},
        presented=presented,
    )
    assert _extract_output_str(task, "task_id")

    context = TrustedContext(
        tenant_id="tenant-A",
        principal_id="user-eng-1",
        roles=("admin",),
        is_authenticated=True,
    )
    progress = j_svc.get_department_progress(
        GetDepartmentProgressRequest(
            enterprise_id="tenant-A",
            department_id="dept-eng",
        ),
        context,
    )
    assert progress.status is QueryStatus.FOUND
    assert progress.progress_summary is not None
    summary = progress.progress_summary.tasks_summary
    assert summary.status is FieldStatus.MEASURED
    assert summary.total_tasks == 1
    assert summary.completed_tasks == 0
    assert summary.source_snapshot is not None
    assert "|c:sha256:" in summary.source_snapshot


def test_j02_production_c_provider_rejects_manual_overrides_and_unproven_tasks_yield_none() -> (
    None
):
    """Verify default production mode (allow_fixture_completion_overrides=False)
    forbids manual authoritative_completion_overrides and never fabricates completion from
    OPEN/PAUSED/CANCELLED or unproven CLOSED/SIMULATED_RECORDED tasks.
    """
    repo, _j_svc, _ai, _b_adap, c_wf, c_svc, _c_prov_fixture = _build_full_j_b_c_stack()
    c_id = _TestCIdentity()
    c_gate = _TestCGate()
    c_prof = _TestCProfiles()

    # 1. Passing authoritative_completion_overrides without allow_fixture_completion_overrides=True raises ValueError
    with pytest.raises(
        ValueError, match="FIXTURE_COMPLETION_OVERRIDES_REQUIRE_EXPLICIT_FIXTURE_MODE"
    ):
        CWorkflowUnitVisibleTaskProvider(
            workflow=c_wf,
            identity=c_id,
            gate=c_gate,
            profiles=c_prof,
            authoritative_completion_overrides={("tenant-A", "t-1"): True},
        )

    # 2. Default production provider rejects set_authoritative_completion
    prod_provider = CWorkflowUnitVisibleTaskProvider(
        workflow=c_wf,
        identity=c_id,
        gate=c_gate,
        profiles=c_prof,
    )
    assert prod_provider.is_fixture_override_mode is False
    with pytest.raises(
        ValueError, match="FIXTURE_COMPLETION_OVERRIDES_REQUIRE_EXPLICIT_FIXTURE_MODE"
    ):
        prod_provider.set_authoritative_completion("tenant-A", "t-1", True)

    # 3. Create an OPEN task in C -> in production mode authoritative_completion is False (completed_tasks=0)
    pres_a: dict[str, object] = {"token": "tok:tenant-A:user-eng-1"}
    t_open_raw = c_svc.create_task(
        {"flow_key": "fixed.record-only", "idempotency_key": _u4("c-unproven-1")},
        presented=pres_a,
    )
    t_open_id = _extract_output_str(t_open_raw, "task_id")

    prod_adapter = CWorkflowVisibleTaskAdapter(
        prod_provider.list_tasks,
        presented_for=lambda ctx: {"token": f"tok:{ctx.tenant_id}:{ctx.principal_id}"},
    )
    prod_j = DepartmentsService(
        repository=repo,
        d_auth=_TestDAuth(),
        g_switch=_TestGSwitch(),
        l_config=_TestLConfig(),
        c_approval=_TestCApprovals(),
        c_tasks=prod_adapter,
        f_health=_TestFHealth(),
    )
    ctx_a = TrustedContext(
        tenant_id="tenant-A",
        principal_id="user-eng-1",
        roles=("admin",),
        is_authenticated=True,
    )
    prog_open = prod_j.get_department_progress(
        GetDepartmentProgressRequest(
            enterprise_id="tenant-A",
            department_id="dept-eng",
        ),
        ctx_a,
    )
    assert prog_open.progress_summary is not None
    assert prog_open.progress_summary.tasks_summary.status is FieldStatus.MEASURED
    assert prog_open.progress_summary.tasks_summary.total_tasks == 1
    assert prog_open.progress_summary.tasks_summary.completed_tasks == 0

    # 4. If a task in C is marked CLOSED without an authoritative SUCCEEDED operation proof,
    #    production provider returns authoritative_completion=None -> total_tasks=1, completed_tasks=None
    c_wf.unit.tasks[t_open_id].state = "CLOSED"
    prog_unproven = prod_j.get_department_progress(
        GetDepartmentProgressRequest(
            enterprise_id="tenant-A",
            department_id="dept-eng",
        ),
        ctx_a,
    )
    assert prog_unproven.progress_summary is not None
    ts_unproven = prog_unproven.progress_summary.tasks_summary
    assert ts_unproven.status is FieldStatus.MEASURED
    assert ts_unproven.total_tasks == 1
    assert ts_unproven.completed_tasks is None


# ---------------------------------------------------------------------------
# 4. J-03 Dual-department, dual-role-session, and dual-enterprise isolation
# ---------------------------------------------------------------------------


def test_j03_dual_department_same_role_sessions_and_dual_enterprise_isolation() -> None:
    repo, j_svc, _ai, b_adapter, c_wf, c_svc, c_prov = _build_full_j_b_c_stack()
    ctx_a = TrustedContext(
        tenant_id="tenant-A",
        principal_id="user-eng-1",
        roles=("admin",),
        is_authenticated=True,
    )
    ctx_b = TrustedContext(
        tenant_id="tenant-B",
        principal_id="user-eng-1",
        roles=("admin",),
        is_authenticated=True,
    )
    ctx_ops = TrustedContext(
        tenant_id="tenant-A",
        principal_id="user-ops-1",
        roles=("admin",),
        is_authenticated=True,
    )

    # Create two sessions for one role, another role, and that role in tenant-B.
    sa_eng = b_adapter.create_role_session(
        ctx_a,
        role_id="role-eng-lead",
        department_id="dept-eng",
        idempotency_key="idem-sa-eng",
    )
    sa_eng_second = b_adapter.create_role_session(
        ctx_a,
        role_id="role-eng-lead",
        department_id="dept-eng",
        idempotency_key="idem-sa-eng-second",
    )
    sa_ops = b_adapter.create_role_session(
        ctx_a,
        role_id="role-ops-lead",
        department_id="dept-ops",
        idempotency_key="idem-sa-ops",
    )
    sb_eng = b_adapter.create_role_session(
        ctx_b,
        role_id="role-eng-lead",
        department_id="dept-eng",
        idempotency_key="idem-sb-eng",
    )
    assert (
        sa_eng.status == "CREATED"
        and sa_eng_second.status == "CREATED"
        and sa_ops.status == "CREATED"
        and sb_eng.status == "CREATED"
    )
    assert sa_eng.session_id != sa_ops.session_id
    assert sa_eng.session_id != sb_eng.session_id
    assert sa_eng.session_id != sa_eng_second.session_id
    same_role_binding = b_adapter.get_session_binding(
        "tenant-A", "role-eng-lead", principal_id=ctx_a.principal_id
    )
    assert same_role_binding == (
        SessionBindingStatus.BOUND,
        sa_eng_second.session_id,
        BindingScope.ROLE_DEDICATED,
    )

    # Create tasks in tenant-A dept-eng
    pres_a: dict[str, object] = {"token": "tok:tenant-A:user-eng-1"}
    ta_raw = c_svc.create_task(
        {"flow_key": "fixed.record-only", "idempotency_key": _u4("ta-1")},
        presented=pres_a,
    )
    c_prov.set_authoritative_completion(
        "tenant-A", _extract_output_str(ta_raw, "task_id"), True
    )
    ops_raw = c_svc.create_task(
        {"flow_key": "fixed.record-only", "idempotency_key": _u4("ta-ops-1")},
        presented={"token": "tok:tenant-A:user-ops-1"},
    )
    c_prov.set_authoritative_completion(
        "tenant-A", _extract_output_str(ops_raw, "task_id"), True
    )

    task_count_before_progress = len(c_wf.unit.tasks)
    prog_a_eng = j_svc.get_department_progress(
        GetDepartmentProgressRequest(
            enterprise_id="tenant-A", department_id="dept-eng"
        ),
        ctx_a,
    )
    prog_a_ops = j_svc.get_department_progress(
        GetDepartmentProgressRequest(
            enterprise_id="tenant-A", department_id="dept-ops"
        ),
        ctx_ops,
    )
    assert prog_a_eng.progress_summary is not None
    assert prog_a_eng.progress_summary.tasks_summary.total_tasks == 1
    assert prog_a_eng.progress_summary.tasks_summary.completed_tasks == 1
    assert prog_a_ops.progress_summary is not None
    assert prog_a_ops.progress_summary.tasks_summary.total_tasks == 1
    assert prog_a_ops.progress_summary.tasks_summary.completed_tasks == 1
    assert len(c_wf.unit.tasks) == task_count_before_progress

    # Tenant-B dept-eng has 0 tasks -> no cross-tenant leak from tenant-A
    prog_b = j_svc.get_department_progress(
        GetDepartmentProgressRequest(
            enterprise_id="tenant-B", department_id="dept-eng"
        ),
        ctx_b,
    )
    assert prog_b.progress_summary is not None
    assert prog_b.progress_summary.tasks_summary.total_tasks == 0
    assert prog_b.progress_summary.tasks_summary.completed_tasks == 0

    # Cross-tenant enterprise_id from ctx_a for tenant-B is rejected with PERMISSION_DENIED
    with pytest.raises(ServiceError) as exc_info:
        j_svc.resolve_role_department(
            ResolveRoleRequest(
                enterprise_id="tenant-B",
                role_id="role-eng-lead",
                department_id="dept-eng",
            ),
            ctx_a,
        )
    assert exc_info.value.code is ErrorCode.PERMISSION_DENIED

    # Foreign-tenant role_id queried under tenant-A is rejected with RESOURCE_NOT_VISIBLE
    repo.save_role(
        RoleRecord(
            tenant_id="tenant-B",
            role_id="role-only-in-b",
            department_id="dept-eng",
            role_name="Only B Role",
            is_active=True,
            permission_level=PermissionLevel.MANAGER.value,
            revision=1,
        )
    )
    with pytest.raises(ServiceError) as vis_info:
        j_svc.resolve_role_department(
            ResolveRoleRequest(
                enterprise_id="tenant-A",
                role_id="role-only-in-b",
                department_id="dept-eng",
            ),
            ctx_a,
        )
    assert vis_info.value.code is ErrorCode.RESOURCE_NOT_VISIBLE


# ---------------------------------------------------------------------------
# 5. J-04 Synthetic 6-table seed SQL, F backup manifest, and recovery readback
# ---------------------------------------------------------------------------


def test_j04_seed_sql_backup_manifest_and_recovery_readback() -> None:
    sql_text = render_j_synthetic_seed_sql(
        tenant_alpha="tenant-alpha", tenant_beta="tenant-beta"
    )
    for tname in J_SEEDED_TABLES:
        assert f"INSERT INTO {tname} " in sql_text
    assert "'tenant-alpha'" in sql_text
    assert "'tenant-beta'" in sql_text

    _repo, j_svc, _ai, b_adapter, _c_wf, c_svc, c_prov = _build_full_j_b_c_stack()
    ctx_a = TrustedContext(
        tenant_id="tenant-A",
        principal_id="user-eng-1",
        roles=("admin",),
        is_authenticated=True,
    )
    sess = b_adapter.create_role_session(
        ctx_a,
        role_id="role-eng-lead",
        department_id="dept-eng",
        idempotency_key="idem-j04-sess",
    )
    pres_a: dict[str, object] = {"token": "tok:tenant-A:user-eng-1"}
    t_raw = c_svc.create_task(
        {"flow_key": "fixed.record-only", "idempotency_key": _u4("idem-j04-task")},
        presented=pres_a,
    )
    c_prov.set_authoritative_completion(
        "tenant-A", _extract_output_str(t_raw, "task_id"), True
    )

    manifest = prepare_j_backup_manifest(
        ctx_a,
        j_svc,
        department_id="dept-eng",
        role_id="role-eng-lead",
        expected_l_revision=1,
        expected_d_policy_revision=1,
    )
    assert manifest.tables == J_SEEDED_TABLES
    assert manifest.agent_config_revision == 1
    assert manifest.l_revision == 1
    assert manifest.d_policy_revision == 1
    assert manifest.manifest_digest.startswith("j-manifest-sha256-")

    # Post-recovery readback positive check
    readback = verify_j_recovery_readback(
        ctx_a,
        j_svc,
        department_id="dept-eng",
        role_id="role-eng-lead",
        expected_agent_revision=1,
        expected_l_revision=1,
        expected_d_policy_revision=1,
        expected_member_set_digest=manifest.member_set_digest,
        expected_session_id=sess.session_id,
        expected_c_total_tasks=1,
    )
    assert readback.verified is True
    assert readback.status == "VERIFIED"
    assert readback.b_session_id == sess.session_id
    assert readback.c_total_tasks == 1
    assert readback.c_completed_tasks == 1

    # Negative drift checks: revision mismatch
    drift_rev = verify_j_recovery_readback(
        ctx_a,
        j_svc,
        department_id="dept-eng",
        role_id="role-eng-lead",
        expected_agent_revision=2,
    )
    assert drift_rev.verified is False
    assert drift_rev.status == "DRIFT_DETECTED"
    assert (
        drift_rev.reason is not None
        and "AGENT_CONFIG_REVISION_MISMATCH" in drift_rev.reason
    )


def test_j04_readback_on_reconstructed_offline_state() -> None:
    """Rebuild service objects from copied memory snapshots; not a real restart."""
    repo, _j_svc, ai_runtime, b_adapter, c_wf, c_svc, _c_prov = (
        _build_full_j_b_c_stack()
    )
    context = TrustedContext(
        tenant_id="tenant-A",
        principal_id="user-eng-1",
        roles=("admin",),
        is_authenticated=True,
    )
    session = b_adapter.create_role_session(
        context,
        role_id="role-eng-lead",
        department_id="dept-eng",
        idempotency_key="idem-j04-reopen-session",
    )
    assert session.status == "CREATED"
    assert session.session_id is not None
    task = c_svc.create_task(
        {"flow_key": "fixed.record-only", "idempotency_key": _u4("j04-reopen-task")},
        presented={"token": "tok:tenant-A:user-eng-1"},
    )
    assert _extract_output_str(task, "task_id")

    def c_adapter(service: WorkflowService) -> CWorkflowVisibleTaskAdapter:
        return CWorkflowVisibleTaskAdapter(
            service.list_tasks,
            presented_for=lambda ctx: {
                "token": f"tok:{ctx.tenant_id}:{ctx.principal_id}"
            },
        )

    def j_service(
        repository: InMemoryDepartmentsRepository,
        *,
        b_session: BAiRuntimeSessionAdapter | None = None,
        c_tasks: CWorkflowVisibleTaskAdapter | None = None,
    ) -> DepartmentsService:
        return DepartmentsService(
            repository=repository,
            d_auth=_TestDAuth(),
            g_switch=_TestGSwitch(),
            l_config=_TestLConfig(),
            b_session=b_session,
            c_approval=_TestCApprovals(),
            c_tasks=c_tasks,
            f_health=_TestFHealth(),
        )

    before = j_service(repo, b_session=b_adapter, c_tasks=c_adapter(c_svc))
    manifest = prepare_j_backup_manifest(
        context,
        before,
        department_id="dept-eng",
        role_id="role-eng-lead",
        expected_l_revision=1,
        expected_d_policy_revision=1,
    )

    # Treat these deep-copied objects as synthetic serialized state loaded into
    # new service/repository instances. The stores remain memory-only fixtures.
    reopened_repo = InMemoryDepartmentsRepository()
    reopened_repo.departments = deepcopy(repo.departments)
    reopened_repo.roles = deepcopy(repo.roles)
    reopened_repo.members = deepcopy(repo.members)
    reopened_repo.agent_profiles = deepcopy(repo.agent_profiles)
    reopened_repo.pipeline_snapshots = deepcopy(repo.pipeline_snapshots)
    reopened_repo.requests = deepcopy(repo.requests)

    b_role_authority = j_service(reopened_repo)
    reopened_ai_repo = InMemoryAiRepository(deepcopy(ai_runtime.repository.unit))
    reopened_ai = AiRuntimeService(
        reopened_ai_repo,
        identity=_TestBIdentity(),
        gate=_TestBGate(),
        profiles=_TestBProfiles(),
        roles=JRolePortForB(b_role_authority),
        audit=_TestBAudit(),
    )
    reopened_b_adapter = BAiRuntimeSessionAdapter(reopened_ai)

    reopened_c_wf = InMemoryWorkflow(deepcopy(c_wf.unit))
    reopened_c_svc = WorkflowService(
        reopened_c_wf,
        identity=_TestCIdentity(),
        gate=_TestCGate(),
        profiles=_TestCProfiles(),
        audit=_TestCAudit(),
    )
    reopened = j_service(
        reopened_repo,
        b_session=reopened_b_adapter,
        c_tasks=c_adapter(reopened_c_svc),
    )

    readback = verify_j_recovery_readback(
        context,
        reopened,
        department_id="dept-eng",
        role_id="role-eng-lead",
        expected_agent_revision=manifest.agent_config_revision,
        expected_l_revision=manifest.l_revision,
        expected_d_policy_revision=manifest.d_policy_revision,
        expected_member_set_digest=manifest.member_set_digest,
        expected_session_id=session.session_id,
        expected_c_total_tasks=1,
    )
    assert readback.verified is True
    assert readback.b_session_id == session.session_id
    assert readback.c_total_tasks == 1
    assert readback.c_completed_tasks == 0
    assert readback.c_source_snapshot is not None

    l_drift = verify_j_recovery_readback(
        context,
        reopened,
        department_id="dept-eng",
        role_id="role-eng-lead",
        expected_l_revision=manifest.l_revision + 1,
    )
    assert l_drift.status == "DRIFT_DETECTED"
    assert l_drift.reason is not None and "L_REVISION_MISMATCH" in l_drift.reason

    d_drift = verify_j_recovery_readback(
        context,
        reopened,
        department_id="dept-eng",
        role_id="role-eng-lead",
        expected_d_policy_revision=manifest.d_policy_revision + 1,
    )
    assert d_drift.status == "DRIFT_DETECTED"
    assert d_drift.reason is not None and "D_POLICY_REVISION_MISMATCH" in d_drift.reason


# ---------------------------------------------------------------------------
# 6. J-05 Executable recovery/restart driver and CLI boundary controls
# ---------------------------------------------------------------------------


class _CountingRunner:
    def __init__(
        self,
        *,
        returncode: int = 0,
        timed_out: bool = False,
        calls: int = 0,
    ) -> None:
        self.returncode = returncode
        self.timed_out = timed_out
        self.calls = calls

    def __call__(
        self, argv: Sequence[str], timeout_seconds: float
    ) -> JDriverSubprocessResult:
        self.calls += 1
        return JDriverSubprocessResult(
            returncode=self.returncode,
            stdout="ok",
            stderr="",
            timed_out=self.timed_out,
        )


def test_j05_driver_non_simulated_permit_preflight_replay_and_exit_codes() -> None:
    _repo, j_svc, _ai, b_adapter, _c_wf, _c_svc, _c_prov = _build_full_j_b_c_stack()
    ctx_a = TrustedContext(
        tenant_id="tenant-A",
        principal_id="user-eng-1",
        roles=("admin",),
        is_authenticated=True,
    )
    b_adapter.create_role_session(
        ctx_a,
        role_id="role-eng-lead",
        department_id="dept-eng",
        idempotency_key="idem-j05-sess",
    )
    src_sha = "69de96b22c016b90a0813d94dfa0a68fea257540"
    tree_sha = "e57e01b10be0a346d9f8124ac00753a456def5f0"

    # 1. Non-simulated mode with permit=True but no permit_verifier -> NOT_RUN, 0 callbacks
    runner_1 = _CountingRunner()
    ledger = InMemoryJRecoveryAttemptLedger()
    no_ver = execute_j_recovery_driver(
        ctx_a,
        departments_service=j_svc,
        department_id="dept-eng",
        role_id="role-eng-lead",
        idempotency_key="idem-drv-1",
        source_commit=src_sha,
        tree_hash=tree_sha,
        permit=True,
        allow_simulated=False,
        permit_verifier=None,
        runner=runner_1,
        attempt_ledger=ledger,
    )
    assert no_ver.status == "NOT_RUN"
    assert no_ver.reason == "EXTERNAL_PERMIT_VERIFIER_REQUIRED"
    assert no_ver.callback_calls == 0
    assert runner_1.calls == 0

    # 2. Foreign/invisible department preflight -> REJECTED, 0 callbacks
    runner_foreign = _CountingRunner()
    foreign_rep = execute_j_recovery_driver(
        ctx_a,
        departments_service=j_svc,
        department_id="dept-nonexistent",
        role_id="role-eng-lead",
        idempotency_key="idem-drv-foreign",
        source_commit=src_sha,
        tree_hash=tree_sha,
        allow_simulated=False,
        permit_verifier=lambda _c, _t: True,
        runner=runner_foreign,
        attempt_ledger=ledger,
    )
    assert foreign_rep.status == "REJECTED"
    assert foreign_rep.callback_calls == 0
    assert runner_foreign.calls == 0

    # 3. Positive execution with exact bool True verifier -> COMPLETED, 1 callback
    runner_ok = _CountingRunner()
    ok_rep = execute_j_recovery_driver(
        ctx_a,
        departments_service=j_svc,
        department_id="dept-eng",
        role_id="role-eng-lead",
        idempotency_key="idem-drv-ok",
        source_commit=src_sha,
        tree_hash=tree_sha,
        expected_agent_revision=1,
        expected_l_revision=1,
        expected_d_policy_revision=1,
        allow_simulated=False,
        permit_verifier=lambda _c, _t: True,
        runner=runner_ok,
        attempt_ledger=ledger,
    )
    assert ok_rep.status == "COMPLETED"
    assert ok_rep.verified is True
    assert ok_rep.callback_calls == 1
    assert runner_ok.calls == 1

    # 4. Replay of COMPLETED attempt returns detached report (callback_calls=0)
    # without mutating historical stored report (ok_rep.callback_calls remains 1)
    replay_rep = execute_j_recovery_driver(
        ctx_a,
        departments_service=j_svc,
        department_id="dept-eng",
        role_id="role-eng-lead",
        idempotency_key="idem-drv-ok",
        source_commit=src_sha,
        tree_hash=tree_sha,
        expected_agent_revision=1,
        expected_l_revision=1,
        expected_d_policy_revision=1,
        allow_simulated=False,
        permit_verifier=lambda _c, _t: True,
        runner=runner_ok,
        attempt_ledger=ledger,
    )
    assert replay_rep.status == "COMPLETED"
    assert replay_rep.attempt_replayed is True
    assert replay_rep.callback_calls == 0
    assert runner_ok.calls == 1
    assert ok_rep.callback_calls == 1
    stored_entry = ledger.get_attempt("tenant-A", "idem-drv-ok")
    assert stored_entry is not None and stored_entry.report is not None
    assert stored_entry.report.callback_calls == 1

    # 5. Timeout (124) records UNKNOWN and blocks second callback
    runner_to = _CountingRunner(returncode=124, timed_out=True)
    to_rep = execute_j_recovery_driver(
        ctx_a,
        departments_service=j_svc,
        department_id="dept-eng",
        role_id="role-eng-lead",
        idempotency_key="idem-drv-timeout",
        source_commit=src_sha,
        tree_hash=tree_sha,
        allow_simulated=False,
        permit_verifier=lambda _c, _t: True,
        runner=runner_to,
        attempt_ledger=ledger,
    )
    assert to_rep.status == "UNKNOWN"
    assert to_rep.callback_calls == 1
    assert runner_to.calls == 1

    to_retry = execute_j_recovery_driver(
        ctx_a,
        departments_service=j_svc,
        department_id="dept-eng",
        role_id="role-eng-lead",
        idempotency_key="idem-drv-timeout",
        source_commit=src_sha,
        tree_hash=tree_sha,
        allow_simulated=False,
        permit_verifier=lambda _c, _t: True,
        runner=runner_to,
        attempt_ledger=ledger,
    )
    assert to_retry.status == "UNKNOWN"
    assert to_retry.reason == "PRIOR_ATTEMPT_OUTCOME_UNKNOWN"
    assert to_retry.callback_calls == 0
    assert runner_to.calls == 1

    # 6. CLI runner test: --permit without allow_simulated and without verifier -> exit 3 (NOT_RUN)
    cli_rc_not_run, cli_payload_not_run = run_j_driver_cli(
        [
            "--tenant-id",
            "tenant-A",
            "--department-id",
            "dept-eng",
            "--role-id",
            "role-eng-lead",
            "--idempotency-key",
            "idem-cli-1",
            "--source-commit",
            src_sha,
            "--tree-hash",
            tree_sha,
            "--permit",
        ],
        departments_service=j_svc,
        permit_verifier=None,
        runner=runner_ok,
        attempt_ledger=ledger,
    )
    assert cli_rc_not_run == 3
    assert cli_payload_not_run["status"] == "NOT_RUN"

    # CLI with verifier returning True -> exit 0 (COMPLETED)
    cli_runner = _CountingRunner()
    cli_rc_ok, cli_payload_ok = run_j_driver_cli(
        [
            "--tenant-id",
            "tenant-A",
            "--department-id",
            "dept-eng",
            "--role-id",
            "role-eng-lead",
            "--idempotency-key",
            "idem-cli-2",
            "--source-commit",
            src_sha,
            "--tree-hash",
            tree_sha,
        ],
        departments_service=j_svc,
        permit_verifier=lambda _c, _t: True,
        runner=cli_runner,
        attempt_ledger=ledger,
    )
    assert cli_rc_ok == 0
    assert cli_payload_ok["status"] == "COMPLETED"
    assert cli_runner.calls == 1


def test_j05_late_d_revocation_during_runner_never_reports_verified_completion() -> (
    None
):
    d_auth = _TestDAuth()
    _repo, j_svc, _ai, b_adapter, _c_wf, _c_svc, _c_prov = _build_full_j_b_c_stack(
        d_auth=d_auth
    )
    context = TrustedContext(
        tenant_id="tenant-A",
        principal_id="user-eng-1",
        roles=("admin",),
        is_authenticated=True,
    )
    session = b_adapter.create_role_session(
        context,
        role_id="role-eng-lead",
        department_id="dept-eng",
        idempotency_key="idem-j05-late-revoke-session",
    )

    class _RevokingRunner:
        calls = 0

        def __call__(
            self, argv: Sequence[str], timeout_seconds: float
        ) -> JDriverSubprocessResult:
            self.calls += 1
            d_auth.allow = False
            return JDriverSubprocessResult(
                returncode=0,
                stdout="ok",
                stderr="",
                timed_out=False,
            )

    runner = _RevokingRunner()
    ledger = InMemoryJRecoveryAttemptLedger()
    report = execute_j_recovery_driver(
        context,
        departments_service=j_svc,
        department_id="dept-eng",
        role_id="role-eng-lead",
        idempotency_key="idem-j05-late-revoke",
        source_commit="69de96b22c016b90a0813d94dfa0a68fea257540",
        tree_hash="e57e01b10be0a346d9f8124ac00753a456def5f0",
        expected_agent_revision=1,
        expected_l_revision=1,
        expected_d_policy_revision=1,
        expected_session_id=session.session_id,
        allow_simulated=False,
        permit_verifier=lambda _commit, _tree: True,
        runner=runner,
        attempt_ledger=ledger,
    )

    assert runner.calls == 1
    assert report.returncode == 0
    assert report.verified is False
    assert report.status == "FAILED"
    assert report.readback_report is not None
    assert report.readback_report.status == "REJECTED"
    assert report.reason is not None and "POST_READBACK" in report.reason
    entry = ledger.get_attempt("tenant-A", "idem-j05-late-revoke")
    assert entry is not None and entry.state == "FAILED"
    assert entry.report is not None and entry.report.verified is False


@pytest.mark.parametrize(
    ("returncode", "expected_status"),
    [(1, "FAILED"), (2, "REJECTED"), (3, "NOT_RUN")],
)
def test_j05_terminal_failure_replay_preserves_original_attempt_history(
    returncode: int, expected_status: str
) -> None:
    _repo, j_svc, _ai, b_adapter, _c_wf, _c_svc, _c_prov = _build_full_j_b_c_stack()
    context = TrustedContext(
        tenant_id="tenant-A",
        principal_id="user-eng-1",
        roles=("admin",),
        is_authenticated=True,
    )
    session = b_adapter.create_role_session(
        context,
        role_id="role-eng-lead",
        department_id="dept-eng",
        idempotency_key="idem-j05-terminal-replay-session",
    )
    assert session.status == "CREATED"
    assert session.session_id is not None

    source_sha = "69de96b22c016b90a0813d94dfa0a68fea257540"
    tree_sha = "e57e01b10be0a346d9f8124ac00753a456def5f0"
    ledger = InMemoryJRecoveryAttemptLedger()
    runner = _CountingRunner(returncode=returncode)

    def _execute(
        *,
        key: str = "idem-j05-terminal-replay",
        request_source: str = source_sha,
        request_runner: _CountingRunner = runner,
    ) -> JRecoveryExecutionReport:
        return execute_j_recovery_driver(
            context,
            departments_service=j_svc,
            department_id="dept-eng",
            role_id="role-eng-lead",
            idempotency_key=key,
            source_commit=request_source,
            tree_hash=tree_sha,
            expected_agent_revision=1,
            expected_l_revision=1,
            expected_d_policy_revision=1,
            expected_session_id=session.session_id,
            permit_verifier=lambda _ctx, _target: True,
            runner=request_runner,
            attempt_ledger=ledger,
        )

    first = _execute()
    assert first.status == expected_status
    assert first.callback_calls == 1
    assert first.verified is False
    assert runner.calls == 1
    first_entry = ledger.get_attempt("tenant-A", "idem-j05-terminal-replay")
    assert first_entry is not None and first_entry.state == expected_status
    original_report = first_entry.report
    assert original_report is first
    assert first_entry.callback_calls == 1
    assert original_report is not None and original_report.reason == first.reason
    with pytest.raises(RuntimeError, match="ATTEMPT_NOT_RUNNING"):
        ledger.record_outcome(
            tenant_id="tenant-A",
            idempotency_key="idem-j05-terminal-replay",
            department_id="dept-eng",
            role_id="role-eng-lead",
            expected_agent_revision=1,
            state="COMPLETED",
            callback_calls=2,
            report=replace(first, status="COMPLETED", verified=True, callback_calls=2),
        )
    assert ledger.get_attempt("tenant-A", "idem-j05-terminal-replay") is first_entry
    assert first_entry.report is original_report and first_entry.callback_calls == 1

    # Even if a later runner would succeed, this idempotency key replays its
    # terminal outcome and cannot overwrite the original callback/error record.
    runner.returncode = 0
    replay = _execute()
    assert replay.status == expected_status
    assert replay.attempt_replayed is True
    assert replay.callback_calls == 0
    assert replay.returncode == first.returncode
    assert replay.error_code == first.error_code
    assert replay.reason == first.reason
    assert runner.calls == 1
    assert ledger.get_attempt("tenant-A", "idem-j05-terminal-replay") is first_entry
    assert first_entry.report is original_report
    assert first_entry.callback_calls == 1
    assert original_report is not None and original_report.callback_calls == 1

    conflict = _execute(request_source="3" * 40)
    assert conflict.status == "REJECTED"
    assert conflict.reason == "IDEMPOTENCY_KEY_PARAMETER_CONFLICT"
    assert conflict.callback_calls == 0
    assert runner.calls == 1
    assert ledger.get_attempt("tenant-A", "idem-j05-terminal-replay") is first_entry
    assert first_entry.report is original_report

    # A deliberate new execution uses a fresh idempotency key and independent row.
    new_key_runner = _CountingRunner()
    new_key_result = _execute(
        key="idem-j05-terminal-replay-new-key",
        request_runner=new_key_runner,
    )
    assert new_key_result.status == "COMPLETED"
    assert new_key_runner.calls == 1
    assert ledger.get_attempt("tenant-A", "idem-j05-terminal-replay") is first_entry
    assert first_entry.report is original_report


def test_j05_attempt_binding_rejects_replays_before_readback_and_preserves_legacy() -> (
    None
):
    _repo, j_svc, _ai, b_adapter, _c_wf, _c_svc, _c_prov = _build_full_j_b_c_stack()
    context = TrustedContext(
        tenant_id="tenant-A",
        principal_id="user-eng-1",
        roles=("admin",),
        is_authenticated=True,
    )
    session = b_adapter.create_role_session(
        context,
        role_id="role-eng-lead",
        department_id="dept-eng",
        idempotency_key="idem-j05-binding-session",
    )
    assert session.status == "CREATED"
    assert session.session_id is not None

    source_a = "1" * 40
    tree_a = "2" * 40
    source_b = "3" * 40
    tree_b = "4" * 40
    ledger = InMemoryJRecoveryAttemptLedger()
    runner = _CountingRunner()

    def _execute(
        *,
        request_context: TrustedContext = context,
        request_source: str = source_a,
        request_tree: str = tree_a,
        expected_l_revision: int | None = 1,
        expected_session_id: str | None = session.session_id,
        request_timeout: float = 5.0,
        request_ledger: InMemoryJRecoveryAttemptLedger = ledger,
    ) -> JRecoveryExecutionReport:
        return execute_j_recovery_driver(
            request_context,
            departments_service=j_svc,
            department_id="dept-eng",
            role_id="role-eng-lead",
            idempotency_key="idem-j05-source-tree-binding",
            source_commit=request_source,
            tree_hash=request_tree,
            actual_source_commit=request_source,
            actual_tree_hash=request_tree,
            expected_agent_revision=1,
            expected_l_revision=expected_l_revision,
            expected_d_policy_revision=1,
            expected_session_id=expected_session_id,
            permit_verifier=lambda _context, _target: True,
            runner=runner,
            timeout_seconds=request_timeout,
            attempt_ledger=request_ledger,
        )

    completed = _execute()
    assert completed.status == "COMPLETED"
    assert completed.callback_calls == 1
    assert runner.calls == 1

    readback_calls = 0
    real_readback = verify_j_recovery_readback

    def _count_readback(*args: Any, **kwargs: Any) -> Any:
        nonlocal readback_calls
        readback_calls += 1
        return real_readback(*args, **kwargs)

    monkeypatch = pytest.MonkeyPatch()
    monkeypatch.setattr(
        "ferx.modules.departments.driver.verify_j_recovery_readback",
        _count_readback,
    )
    try:
        variants = (
            _execute(request_source=source_b),
            _execute(request_tree=tree_b),
            _execute(request_source=source_b, request_tree=tree_b),
            _execute(
                request_context=TrustedContext(
                    tenant_id="tenant-A",
                    principal_id="user-ops-1",
                    roles=("admin",),
                    is_authenticated=True,
                )
            ),
            _execute(
                request_context=TrustedContext(
                    tenant_id="tenant-A",
                    principal_id="user-eng-1",
                    roles=("authenticated",),
                    is_authenticated=True,
                )
            ),
            _execute(expected_l_revision=2),
            _execute(expected_session_id="different-session"),
            _execute(request_timeout=6.0),
        )
        assert all(rep.status == "REJECTED" for rep in variants)
        assert all(
            rep.reason == "IDEMPOTENCY_KEY_PARAMETER_CONFLICT" for rep in variants
        )
        assert all(rep.callback_calls == 0 for rep in variants)
        assert readback_calls == 0
        assert runner.calls == 1

        replay = _execute()
        assert replay.status == "COMPLETED"
        assert replay.attempt_replayed is True
        assert replay.callback_calls == 0
        assert replay.principal_id == completed.principal_id
        assert replay.source_commit == completed.source_commit
        assert replay.tree_hash == completed.tree_hash
        assert replay.argv == completed.argv
        assert replay.readback_report == completed.readback_report
        assert readback_calls == 1
        assert runner.calls == 1

        stored = ledger.get_attempt("tenant-A", "idem-j05-source-tree-binding")
        assert stored is not None and stored.report is completed

        legacy_ledger = InMemoryJRecoveryAttemptLedger()
        old_entry = replace(stored, request_binding=None)
        legacy_ledger._entries[("tenant-A", "idem-j05-source-tree-binding")] = old_entry
        readback_calls = 0
        legacy_result = _execute(request_ledger=legacy_ledger)
        assert legacy_result.status == "UNKNOWN"
        assert legacy_result.reason == "PRIOR_ATTEMPT_BINDING_MISSING_OR_MALFORMED"
        assert readback_calls == 0
        assert runner.calls == 1
        assert (
            legacy_ledger.get_attempt("tenant-A", "idem-j05-source-tree-binding")
            is old_entry
        )
        assert old_entry.report is completed
    finally:
        monkeypatch.undo()


def test_j05_ledger_record_outcome_failure_preserves_running_and_blocks_retry() -> None:
    _repo, j_svc, _ai, _b_adapter, _c_wf, _c_svc, _c_prov = _build_full_j_b_c_stack()
    ctx_a = TrustedContext(
        tenant_id="tenant-A",
        principal_id="user-eng-1",
        roles=("admin",),
        is_authenticated=True,
    )
    src_sha = "69de96b22c016b90a0813d94dfa0a68fea257540"
    tree_sha = "e57e01b10be0a346d9f8124ac00753a456def5f0"

    class _FailingRecordLedger(InMemoryJRecoveryAttemptLedger):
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
            raise RuntimeError("disk_full")

    bad_ledger = _FailingRecordLedger()
    runner = _CountingRunner()
    rep1 = execute_j_recovery_driver(
        ctx_a,
        departments_service=j_svc,
        department_id="dept-eng",
        role_id="role-eng-lead",
        idempotency_key="idem-rec-fail",
        source_commit=src_sha,
        tree_hash=tree_sha,
        allow_simulated=False,
        permit_verifier=lambda _c, _t: True,
        runner=runner,
        attempt_ledger=bad_ledger,
    )
    assert rep1.status == "UNKNOWN"
    assert rep1.reason == "OUTCOME_RECORD_FAILED:RuntimeError"
    assert runner.calls == 1

    # Entry in ledger remains RUNNING, so retry is rejected with 0 callbacks
    entry = bad_ledger.get_attempt("tenant-A", "idem-rec-fail")
    assert entry is not None and entry.state == "RUNNING"

    rep2 = execute_j_recovery_driver(
        ctx_a,
        departments_service=j_svc,
        department_id="dept-eng",
        role_id="role-eng-lead",
        idempotency_key="idem-rec-fail",
        source_commit=src_sha,
        tree_hash=tree_sha,
        allow_simulated=False,
        permit_verifier=lambda _c, _t: True,
        runner=runner,
        attempt_ledger=bad_ledger,
    )
    assert rep2.status == "REJECTED"
    assert rep2.reason == "CONCURRENT_ATTEMPT_IN_PROGRESS"
    assert rep2.callback_calls == 0
    assert runner.calls == 1


def test_j05_driver_malformed_runner_results_boolean_exit_and_opaque_none() -> None:
    """Verify GT risk probes:
    1. boolean_exit: SimpleNamespace(returncode=False, timed_out=False) -> UNKNOWN, verified=False
    2. boolean_true: SimpleNamespace(returncode=True, timed_out=False) -> UNKNOWN, verified=False
    3. opaque_result: None -> does not raise AttributeError; returns UNKNOWN, verified=False,
       records UNKNOWN in ledger, and blocks second callback on retry.
    4. dict / int timed_out / str returncode / non-str stdout / property raising RuntimeError -> UNKNOWN.
    """
    _repo, j_svc, _ai, _b_adapter, _c_wf, _c_svc, _c_prov = _build_full_j_b_c_stack()
    ctx_a = TrustedContext(
        tenant_id="tenant-A",
        principal_id="user-eng-1",
        roles=("admin",),
        is_authenticated=True,
    )
    src_sha = "69de96b22c016b90a0813d94dfa0a68fea257540"
    tree_sha = "e57e01b10be0a346d9f8124ac00753a456def5f0"

    class _ExplodingResult:
        @property
        def returncode(self) -> int:
            raise RuntimeError("broken_returncode_property")

        timed_out: bool = False

    malformed_cases: list[tuple[str, Any]] = [
        ("bool_false_exit", SimpleNamespace(returncode=False, timed_out=False)),
        ("bool_true_exit", SimpleNamespace(returncode=True, timed_out=False)),
        ("opaque_none", None),
        ("raw_dict", {"returncode": 0, "timed_out": False}),
        ("int_timed_out", SimpleNamespace(returncode=0, timed_out=0)),
        ("str_returncode", SimpleNamespace(returncode="0", timed_out=False)),
        ("int_stdout", SimpleNamespace(returncode=0, timed_out=False, stdout=123)),
        ("exploding_prop", _ExplodingResult()),
    ]

    for case_name, bad_payload in malformed_cases:
        ledger = InMemoryJRecoveryAttemptLedger()
        calls = 0

        def _bad_runner(
            _argv: Sequence[str],
            _timeout: float,
            _payload: Any = bad_payload,
        ) -> Any:
            nonlocal calls
            calls += 1
            return _payload

        rep = execute_j_recovery_driver(
            ctx_a,
            departments_service=j_svc,
            department_id="dept-eng",
            role_id="role-eng-lead",
            idempotency_key=f"idem-{case_name}",
            source_commit=src_sha,
            tree_hash=tree_sha,
            allow_simulated=False,
            permit_verifier=lambda _c, _t: True,
            runner=_bad_runner,
            attempt_ledger=ledger,
        )
        assert rep.status == "UNKNOWN", (
            f"Case {case_name} expected UNKNOWN, got {rep.status}"
        )
        assert rep.verified is False
        assert rep.callback_calls == 1
        assert rep.returncode is None
        assert calls == 1
        assert (
            rep.reason is not None
            and "MALFORMED_RUNNER_RESULT_OUTCOME_UNKNOWN" in rep.reason
        )

        # Ledger entry is UNKNOWN and blocks any retry (0 second callback)
        entry = ledger.get_attempt("tenant-A", f"idem-{case_name}")
        assert entry is not None and entry.state == "UNKNOWN"

        retry = execute_j_recovery_driver(
            ctx_a,
            departments_service=j_svc,
            department_id="dept-eng",
            role_id="role-eng-lead",
            idempotency_key=f"idem-{case_name}",
            source_commit=src_sha,
            tree_hash=tree_sha,
            allow_simulated=False,
            permit_verifier=lambda _c, _t: True,
            runner=_bad_runner,
            attempt_ledger=ledger,
        )
        assert retry.status == "UNKNOWN"
        assert retry.reason == "PRIOR_ATTEMPT_OUTCOME_UNKNOWN"
        assert retry.callback_calls == 0
        assert calls == 1


def test_j01_session_provider_body_typeerror_is_not_retried_without_principal() -> None:
    """A provider-body TypeError is a failure, not an old-signature signal."""
    _repo, j_svc, _ai, _b_adapter, _c_wf, _c_svc, _c_prov = _build_full_j_b_c_stack()

    class _TypeErrorInsideProvider:
        def __init__(self) -> None:
            self.calls = 0
            self.received_principals: list[str | None] = []

        def is_available(self) -> bool:
            return True

        def get_session_binding(
            self,
            tenant_id: str,
            role_id: str,
            *,
            principal_id: str | None = None,
        ) -> tuple[SessionBindingStatus, str | None, BindingScope | None]:
            self.calls += 1
            self.received_principals.append(principal_id)
            raise TypeError("provider implementation bug")

    provider = _TypeErrorInsideProvider()
    j_svc.b_session = provider
    result = j_svc._resolve_session_binding(
        "tenant-A", "role-eng-lead", principal_id="user-eng-1"
    )

    assert result.status is SessionBindingStatus.UNAVAILABLE
    assert result.session_id is None
    assert provider.calls == 1
    assert provider.received_principals == ["user-eng-1"]
