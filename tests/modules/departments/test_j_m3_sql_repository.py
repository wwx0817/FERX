"""J-M3-PERSIST-01: SQL repository offline contract (no DB, no create_all).

Environment label: OFFLINE_FAKE_SESSION. Statements are real SQLAlchemy
Select objects compiled against the PostgreSQL dialect; execution is done by a
tiny in-test evaluator over equality/IS predicates. Real PG is NOT_RUN.
"""

from __future__ import annotations

from typing import Any

import pytest
from sqlalchemy.dialects import postgresql
from sqlalchemy.sql.elements import BinaryExpression, BindParameter

from ferx.modules.departments import sql_repository as sr
from ferx.modules.departments.c_task_adapter import RepositoryMemberPort
from ferx.modules.departments.models import (
    AgentProfileRecord,
    Base,
    DepartmentMemberRecord,
    DepartmentRecord,
    PipelineSnapshotRecord,
    RoleRecord,
)
from ferx.modules.departments.sql_repository import (
    SqlDepartmentsRepository,
    TenantKeyConflict,
)


class FakeSession:
    def __init__(self) -> None:
        self.rows: list[Any] = []
        self.statements: list[Any] = []
        self.commits = 0
        self.flushes = 0
        self.gets = 0

    def _match(self, stmt: Any) -> list[Any]:
        entity = stmt.column_descriptions[0]["entity"]
        out = [r for r in self.rows if type(r) is entity]
        for crit in stmt._where_criteria:
            assert isinstance(crit, BinaryExpression)
            name = crit.left.key
            assert isinstance(name, str)
            right = crit.right
            val = right.value if isinstance(right, BindParameter) else True
            out = [r for r in out if getattr(r, name) == val]
        lim = stmt._limit_clause
        if lim is not None:
            out = out[: lim.value]
        return out

    def scalars(self, stmt: Any) -> list[Any]:
        self.statements.append(stmt)
        return self._match(stmt)

    def scalar(self, stmt: Any) -> int:
        self.statements.append(stmt)
        froms = stmt.get_final_froms()
        table = froms[0]
        table_name = getattr(table, "name", None)
        entity = next(
            m.class_
            for m in Base.registry.mappers
            if getattr(m.local_table, "name", None) == table_name
        )
        out = [r for r in self.rows if type(r) is entity]
        for crit in stmt._where_criteria:
            out = [r for r in out if getattr(r, crit.left.key) == crit.right.value]
        return len(out)

    def add(self, obj: object) -> None:
        self.rows.append(obj)

    def flush(self) -> None:
        self.flushes += 1

    def commit(self) -> None:  # must never be called by the repository
        self.commits += 1

    def get(self, *a: object) -> None:  # must never be called
        self.gets += 1


def dept(t: str, d: str, name: str = "n") -> DepartmentRecord:
    return DepartmentRecord(tenant_id=t, department_id=d, department_name=name, is_active=True)


def role(t: str, r: str, d: str, level: str = "STAFF") -> RoleRecord:
    return RoleRecord(
        tenant_id=t, role_id=r, department_id=d, role_name="r", permission_level=level,
        is_active=True,
    )


def member(t: str, m: str, d: str, p: str, r: str) -> DepartmentMemberRecord:
    return DepartmentMemberRecord(
        tenant_id=t, member_id=m, department_id=d, principal_id=p, display_name="x", role_id=r
    )


@pytest.fixture()
def env() -> tuple[FakeSession, SqlDepartmentsRepository]:
    s = FakeSession()
    repo = SqlDepartmentsRepository(s)
    repo.save_department(dept("t1", "d1"))
    repo.save_role(role("t1", "r1", "d1"))
    return s, repo


def _pg(stmt: Any) -> str:
    pg_factory: Any = postgresql.dialect
    return str(stmt.compile(dialect=pg_factory()))


BUILDERS = [
    sr.stmt_get_department("t", "d"),
    sr.stmt_department_by_pk("t", "d"),
    sr.stmt_list_departments("t", None),
    sr.stmt_list_departments("t", "p"),
    sr.stmt_get_role("t", "r"),
    sr.stmt_role_by_pk("t", "r"),
    sr.stmt_list_roles("t", "d"),
    sr.stmt_member_page("t", "d", 10, 0),
    sr.stmt_member_count("t", "d"),
    sr.stmt_member_snapshot("t", "d"),
    sr.stmt_member_by_pk("t", "m"),
    sr.stmt_member_natural("t", "d", "p"),
    sr.stmt_get_agent_profile("t", "r"),
    sr.stmt_agent_profile_by_pk("t", "c"),
    sr.stmt_get_pipeline_snapshot("t", "d", "p"),
    sr.stmt_pipeline_snapshot_by_pk("t", "s"),
]


@pytest.mark.parametrize("stmt", BUILDERS)
def test_every_read_statement_has_tenant_predicate(stmt: Any) -> None:
    sql = _pg(stmt)
    where = sql.split("WHERE", 1)[1]
    assert ".tenant_id = %(tenant_id_1)s" in where


def test_snapshot_is_single_ordered_bounded_statement() -> None:
    sql = _pg(sr.stmt_member_snapshot("t", "d"))
    assert sql.count("SELECT") == 1
    assert "ORDER BY j_department_members.principal_id, j_department_members.member_id" in sql
    assert "LIMIT" in sql


def test_no_create_all_or_commit_or_session_get_in_module() -> None:
    import inspect

    src = inspect.getsource(sr)
    code = src.split('"""', 2)[2]
    for bad in ("create_all", ".commit(", "session.get(", "self._s.get(", "import text"):
        assert bad not in code


def test_same_department_id_is_scoped_to_composite_tenant_pk(env: Any) -> None:
    s, repo = env
    repo.save_department(dept("t2", "d1", "other"))
    assert repo.get_department("t2", "d1").department_name == "other"
    assert repo.get_department("t1", "d1").department_name == "n"
    assert len([r for r in s.rows if isinstance(r, DepartmentRecord) and r.department_id == "d1"]) == 2
    assert s.commits == 0 and s.gets == 0


def test_same_tenant_save_is_idempotent_update(env: Any) -> None:
    s, repo = env
    repo.save_department(dept("t1", "d1", "renamed"))
    repo.save_department(dept("t1", "d1", "renamed"))
    rows = [r for r in s.rows if isinstance(r, DepartmentRecord)]
    assert len(rows) == 1 and rows[0].department_name == "renamed"


def test_reads_are_tenant_scoped(env: Any) -> None:
    _, repo = env
    assert repo.get_department("t2", "d1") is None
    assert repo.get_role("t2", "r1") is None
    assert repo.list_departments("t2") == []
    assert repo.list_roles_in_department("t2", "d1") == []


def test_role_requires_same_tenant_department(env: Any) -> None:
    _, repo = env
    with pytest.raises(TenantKeyConflict):
        repo.save_role(role("t2", "r9", "d1"))
    with pytest.raises(TenantKeyConflict):
        repo.save_role(role("t2", "r1", "d1"))


def test_role_cannot_move_department_via_save(env: Any) -> None:
    _, repo = env
    repo.save_department(dept("t1", "d2", "n2"))
    with pytest.raises(TenantKeyConflict):
        repo.save_role(role("t1", "r1", "d2"))
    assert repo.get_role("t1", "r1").department_id == "d1"


def test_member_fk_and_natural_key(env: Any) -> None:
    s, repo = env
    repo.save_department_member(member("t1", "m1", "d1", "p1", "r1"))
    repo.save_department_member(member("t1", "m1", "d1", "p1", "r1"))  # idempotent
    with pytest.raises(TenantKeyConflict):  # same principal under another member_id
        repo.save_department_member(member("t1", "m2", "d1", "p1", "r1"))
    with pytest.raises(TenantKeyConflict):  # unknown role
        repo.save_department_member(member("t1", "m3", "d1", "p3", "rX"))
    with pytest.raises(TenantKeyConflict):  # other tenant cannot borrow this tenant's department/role
        repo.save_department_member(member("t2", "m1", "d1", "p1", "r1"))
    repo.save_department(dept("t1", "d2", "n2"))
    repo.save_role(role("t1", "r2", "d2"))
    with pytest.raises(TenantKeyConflict):  # role of another department
        repo.save_department_member(member("t1", "m4", "d1", "p4", "r2"))
    with pytest.raises(TenantKeyConflict):  # move via save
        repo.save_department_member(member("t1", "m1", "d2", "p1", "r2"))
    members = [r for r in s.rows if isinstance(r, DepartmentMemberRecord)]
    assert len(members) == 1


@pytest.mark.parametrize("bad", ["", "  ", None, 5, "x" * 65])
def test_invalid_keys_rejected_before_any_write(env: Any, bad: Any) -> None:
    s, repo = env
    before = len(s.rows)
    with pytest.raises(ValueError):
        repo.save_department(dept(bad, "dz"))
    with pytest.raises(ValueError):
        repo.save_department(dept("t1", bad))
    assert len(s.rows) == before


def test_member_page_and_snapshot(env: Any) -> None:
    _, repo = env
    for i in (3, 1, 2):
        repo.save_department_member(member("t1", f"m{i}", "d1", f"p{i}", "r1"))
    rows, total = repo.list_department_members("t1", "d1", 2, 0)
    assert total == 3 and len(rows) == 2
    snap = repo.snapshot_department_members("t1", "d1")
    assert len(snap) == 3
    assert repo.snapshot_department_members("t2", "d1") == []


@pytest.mark.parametrize("limit,offset", [(0, 0), (501, 0), (True, 0), (10, -1), (10, 1.0)])
def test_member_page_bounds(env: Any, limit: Any, offset: Any) -> None:
    _, repo = env
    with pytest.raises(ValueError):
        repo.list_department_members("t1", "d1", limit, offset)


def test_snapshot_oversize_rejected(env: Any, monkeypatch: Any) -> None:
    _, repo = env
    monkeypatch.setattr(sr, "MAX_SNAPSHOT_ROWS", 1)
    for i in (1, 2, 3):
        repo.save_department_member(member("t1", f"m{i}", "d1", f"p{i}", "r1"))
    with pytest.raises(ValueError):
        repo.snapshot_department_members("t1", "d1")


def test_snapshot_feeds_member_port_content_label(env: Any) -> None:
    _, repo = env
    repo.save_department_member(member("t1", "m1", "d1", "p1", "r1"))
    repo.save_department_member(member("t1", "m2", "d1", "p2", "r1"))
    port = RepositoryMemberPort(repo)
    page = port.list_department_members("t1", "d1", None)
    assert page.items == ["p1", "p2"] and page.next_cursor is None
    assert page.source_snapshot.startswith("j-members-sha256-")
    other = RepositoryMemberPort(repo).list_department_members("t2", "d1", None)
    assert other.items == []


def test_agent_profile_and_pipeline_snapshot(env: Any) -> None:
    s, repo = env
    ap = AgentProfileRecord(
        tenant_id="t1", config_id="c1", role_id="r1", agent_name="a", mode="m",
        capabilities_json="[]", config_source_version="v1", mode_selection_rule="x",
        is_simulated=True,
    )
    repo.save_agent_profile(ap)
    assert repo.get_agent_profile("t1", "r1") is ap
    assert repo.get_agent_profile("t2", "r1") is None
    dup = AgentProfileRecord(
        tenant_id="t1", config_id="c2", role_id="r1", agent_name="a", mode="m",
        capabilities_json="[]", config_source_version="v1", mode_selection_rule="x",
        is_simulated=True,
    )
    with pytest.raises(TenantKeyConflict):
        repo.save_agent_profile(dup)
    ps = PipelineSnapshotRecord(
        tenant_id="t1", snapshot_id="s1", department_id="d1", pipeline_id="default",
        health_status="OK", active_tasks_count=1, bottlenecks_json="[]", is_simulated=True,
    )
    repo.save_pipeline_snapshot(ps)
    assert repo.get_pipeline_snapshot("t1", "d1") is ps
    assert repo.get_pipeline_snapshot("t2", "d1") is None
    again = PipelineSnapshotRecord(
        tenant_id="t1", snapshot_id="s1", department_id="d1", pipeline_id="default",
        health_status="OK", active_tasks_count=2, bottlenecks_json="[]", is_simulated=True,
    )
    with pytest.raises(TenantKeyConflict):
        repo.save_pipeline_snapshot(again)
    assert s.commits == 0


def test_composite_entity_ids_reusable_without_cross_tenant_reads(env: Any) -> None:
    s, repo = env
    repo.save_department(dept("t2", "d1", "other"))
    repo.save_role(role("t2", "r1", "d1"))
    repo.save_department_member(member("t1", "m1", "d1", "p1", "r1"))
    repo.save_department_member(member("t2", "m1", "d1", "p1", "r1"))

    for tenant in ("t1", "t2"):
        repo.save_agent_profile(AgentProfileRecord(
            tenant_id=tenant, config_id="c1", role_id="r1", agent_name=f"agent-{tenant}",
            mode="COPILOT_ASSIST", capabilities_json="[]", config_source_version="v1",
            mode_selection_rule="rule", is_simulated=True,
        ))
        repo.save_pipeline_snapshot(PipelineSnapshotRecord(
            tenant_id=tenant, snapshot_id="s1", department_id="d1", pipeline_id="default",
            health_status="HEALTHY", active_tasks_count=1, bottlenecks_json="[]",
            is_simulated=True,
        ))

    assert repo.get_role("t1", "r1").department_id == "d1"
    assert repo.get_role("t2", "r1").department_id == "d1"
    assert len(repo.list_department_members("t1", "d1", 10, 0)[0]) == 1
    assert len(repo.list_department_members("t2", "d1", 10, 0)[0]) == 1
    assert repo.get_agent_profile("t1", "r1").config_id == "c1"
    assert repo.get_agent_profile("t2", "r1").config_id == "c1"
    assert repo.get_pipeline_snapshot("t1", "d1").snapshot_id == "s1"
    assert repo.get_pipeline_snapshot("t2", "d1").snapshot_id == "s1"
    assert s.commits == 0 and s.gets == 0


# --- J-M3-DEPARTMENT-PARENT-TENANT-03 (GT 1130/03) ---------------------------


def _dept_rows(s: FakeSession) -> list[DepartmentRecord]:
    return [r for r in s.rows if isinstance(r, DepartmentRecord)]


def _child(t: str, d: str, parent: str | None, manager: str | None = None) -> DepartmentRecord:
    rec = dept(t, d, f"name-{d}")
    rec.parent_id = parent
    rec.manager_role_id = manager
    return rec


@pytest.fixture()
def two_tenants() -> tuple[FakeSession, SqlDepartmentsRepository]:
    s = FakeSession()
    repo = SqlDepartmentsRepository(s)
    repo.save_department(dept("tenant-B", "foreign-parent", "fp"))
    repo.save_role(role("tenant-B", "foreign-role", "foreign-parent"))
    repo.save_department(dept("tenant-A", "a-root", "root"))
    repo.save_role(role("tenant-A", "a-mgr", "a-root"))
    return s, repo


def test_gt_counterexample_foreign_parent_create_rejected_before_add(two_tenants: Any) -> None:
    s, repo = two_tenants
    assert repo.get_department("tenant-A", "foreign-parent") is None
    rows_before, flush_before = len(s.rows), s.flushes
    with pytest.raises(sr.DepartmentReferenceInvalid) as ei:
        repo.save_department(_child("tenant-A", "child", "foreign-parent"))
    assert ei.value.field == "parent_id" and ei.value.table == "j_departments"
    assert isinstance(ei.value, TenantKeyConflict)
    assert len(s.rows) == rows_before and s.flushes == flush_before
    assert repo.get_department("tenant-A", "child") is None
    assert s.commits == 0 and s.gets == 0


def test_missing_parent_create_rejected(two_tenants: Any) -> None:
    s, repo = two_tenants
    rows_before, flush_before = len(s.rows), s.flushes
    with pytest.raises(sr.DepartmentReferenceInvalid):
        repo.save_department(_child("tenant-A", "child", "no-such-dept"))
    assert len(s.rows) == rows_before and s.flushes == flush_before


def test_same_tenant_parent_and_top_level_positive(two_tenants: Any) -> None:
    s, repo = two_tenants
    flush_before = s.flushes
    repo.save_department(_child("tenant-A", "child", "a-root", "a-mgr"))
    repo.save_department(_child("tenant-A", "top2", None))
    got = repo.get_department("tenant-A", "child")
    assert got is not None and got.parent_id == "a-root" and got.manager_role_id == "a-mgr"
    assert repo.get_department("tenant-A", "top2").parent_id is None
    assert s.flushes == flush_before + 2
    assert [d.department_id for d in repo.list_departments("tenant-A", "a-root")] == ["child"]


def test_update_to_foreign_parent_rejected_original_values_kept(two_tenants: Any) -> None:
    s, repo = two_tenants
    repo.save_department(_child("tenant-A", "child", "a-root"))
    rows_before, flush_before = len(s.rows), s.flushes
    with pytest.raises(sr.DepartmentReferenceInvalid):
        repo.save_department(_child("tenant-A", "child", "foreign-parent"))
    stored = repo.get_department("tenant-A", "child")
    assert stored.parent_id == "a-root" and stored.department_name == "name-child"
    assert len(s.rows) == rows_before and s.flushes == flush_before


def test_mutated_loaded_instance_with_foreign_parent_rejected(two_tenants: Any) -> None:
    s, repo = two_tenants
    repo.save_department(_child("tenant-A", "child", "a-root"))
    loaded = repo.get_department("tenant-A", "child")
    loaded.parent_id = "foreign-parent"  # identity-map instance edited by caller
    flush_before = s.flushes
    with pytest.raises(sr.DepartmentReferenceInvalid):
        repo.save_department(loaded)
    assert s.flushes == flush_before


def test_self_parent_and_cycle_rejected(two_tenants: Any) -> None:
    s, repo = two_tenants
    with pytest.raises(sr.DepartmentReferenceInvalid):
        repo.save_department(_child("tenant-A", "a-root", "a-root"))
    repo.save_department(_child("tenant-A", "mid", "a-root"))
    repo.save_department(_child("tenant-A", "leaf", "mid"))
    flush_before = s.flushes
    with pytest.raises(sr.DepartmentReferenceInvalid):  # root -> leaf -> mid -> root
        repo.save_department(_child("tenant-A", "a-root", "leaf"))
    assert repo.get_department("tenant-A", "a-root").parent_id is None
    assert s.flushes == flush_before


def test_too_deep_parent_chain_rejected(two_tenants: Any, monkeypatch: Any) -> None:
    s, repo = two_tenants
    repo.save_department(_child("tenant-A", "l1", "a-root"))
    monkeypatch.setattr(sr, "MAX_DEPARTMENT_DEPTH", 2)
    rows_before = len(s.rows)
    with pytest.raises(sr.DepartmentReferenceInvalid):
        repo.save_department(_child("tenant-A", "l2", "l1"))
    assert len(s.rows) == rows_before


def test_manager_role_must_be_same_tenant(two_tenants: Any) -> None:
    s, repo = two_tenants
    rows_before, flush_before = len(s.rows), s.flushes
    with pytest.raises(sr.DepartmentReferenceInvalid) as ei:
        repo.save_department(_child("tenant-A", "child", "a-root", "foreign-role"))
    assert ei.value.field == "manager_role_id"
    with pytest.raises(sr.DepartmentReferenceInvalid):
        repo.save_department(_child("tenant-A", "child", None, "no-such-role"))
    repo.save_department(_child("tenant-A", "child", None))
    with pytest.raises(sr.DepartmentReferenceInvalid):  # update path
        repo.save_department(_child("tenant-A", "child", None, "foreign-role"))
    assert repo.get_department("tenant-A", "child").manager_role_id is None
    assert len(s.rows) == rows_before + 1 and s.flushes == flush_before + 1


@pytest.mark.parametrize("bad", ["", "  ", 5, "x" * 65])
def test_malformed_parent_or_manager_rejected_before_write(two_tenants: Any, bad: Any) -> None:
    s, repo = two_tenants
    rows_before, flush_before = len(s.rows), s.flushes
    with pytest.raises(ValueError):
        repo.save_department(_child("tenant-A", "child", bad))
    with pytest.raises(ValueError):
        repo.save_department(_child("tenant-A", "child", None, bad))
    assert len(s.rows) == rows_before and s.flushes == flush_before


def test_parent_lookups_are_tenant_scoped_statements(two_tenants: Any) -> None:
    s, repo = two_tenants
    s.statements.clear()
    with pytest.raises(sr.DepartmentReferenceInvalid):
        repo.save_department(_child("tenant-A", "child", "foreign-parent"))
    assert s.statements, "parent lookup must issue a statement"
    for stmt in s.statements:
        assert ".tenant_id = %(tenant_id_1)s" in _pg(stmt).split("WHERE", 1)[1]
    assert s.gets == 0


def test_paged_total_drift_never_reaches_member_port_denominator(env: Any) -> None:
    """DS 1430 O1: paged total is display-only; port uses the single snapshot."""
    _, repo = env
    repo.save_department_member(member("t1", "m1", "d1", "p1", "r1"))
    calls: list[str] = []

    def drifting(*a: Any, **k: Any) -> Any:
        calls.append("page")
        return ([], 999)

    repo.list_department_members = drifting
    page = RepositoryMemberPort(repo).list_department_members("t1", "d1", None)
    assert page.items == ["p1"] and calls == []
