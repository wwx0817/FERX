"""SQL-backed repository for Module J (J-03/J-04 persistence, offline contract).

Implements :class:`DepartmentsRepositoryPort` plus the member snapshot
capability on a caller-supplied SQLAlchemy ``Session``-like object.

Rules (J-M3-PERSIST-01):

* Every read and every pre-write existence check carries an explicit
  ``tenant_id`` predicate. ``session.get(pk)`` is never used: the six ORM
  tables have tenant-leading composite primary keys, and all key probes are
  tenant-scoped statement builders. The matching COMMON-02 schema remains a
  proposal (docs/modules/J/M3/COMMON02-tenant-key-proposal.md); J does not
  write migrations.
* IDs are tenant-local under those composite keys and may be reused in another
  tenant. Saves never probe another tenant's ID. Within one tenant, immutable
  natural parents (role department, member department/principal, config role)
  cannot be rewritten; a same-tenant same-key save updates mutable columns
  only (idempotent upsert).
* The repository never commits, never calls ``create_all`` and never opens
  its own connection: transaction boundaries (and audit in the same
  transaction) belong to the caller's unit of work.
* Department ``parent_id`` / ``manager_role_id`` references are checked
  tenant-scoped before any write (J-M3-DEPARTMENT-PARENT-TENANT-03): missing,
  other-tenant, self or cyclic parent and missing/other-tenant manager role
  raise :class:`DepartmentReferenceInvalid` (a ``TenantKeyConflict``) with no
  add, no attribute change and no flush.
* Unit-of-work boundary (J-M3-REFERENCE-AUTOFLUSH-04): every validation /
  existence query of a ``save_*`` runs under ``session.no_autoflush`` so a
  real SQLAlchemy ``Session`` cannot autoflush an unvalidated change (e.g. a
  caller-mutated, already-loaded instance) before it is checked. The only
  flush is the explicit one after all checks pass. Immutable key columns
  (``tenant_id`` / primary id / natural parent) of an already-persistent
  instance may not be rewritten. On any rejection the repository itself
  reverts the unvalidated in-memory column changes of the passed instance to
  their loaded (committed-state) values, or expunges it if it was only
  pending, so a later caller commit cannot carry the bad reference. This
  does not depend on future FK/GRANT (COMMON-02) nor on the caller rolling
  back.
* ``snapshot_department_members`` is a single SELECT statement so that, on
  PG under the caller's REPEATABLE READ / single statement, the full member
  set comes from one consistent snapshot (J-M3-MEMBER-SNAPSHOT-02).

Real PostgreSQL execution is NOT_RUN; see docs/modules/J/M3/pg-pending-j03-j04.sql.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager, nullcontext
from typing import Any, Protocol

from sqlalchemy import Select, func, inspect, select
from sqlalchemy.exc import NoInspectionAvailable

from ferx.modules.departments.models import (
    AgentProfileRecord,
    ConfigRequestRecord,
    DepartmentMemberRecord,
    DepartmentRecord,
    PipelineSnapshotRecord,
    RoleRecord,
)

MAX_PAGE_LIMIT = 500
MAX_SNAPSHOT_ROWS = 500_000


class TenantKeyConflict(Exception):
    """A save would overwrite a row owned by another tenant / natural parent."""

    def __init__(self, table: str, key: str) -> None:
        super().__init__(f"{table}: key conflict")
        self.table = table
        self.key = key


class DepartmentReferenceInvalid(TenantKeyConflict):
    """A department references a parent / manager role that is missing,
    owned by another tenant, or (for parent) would form a cycle."""

    def __init__(self, table: str, key: str, field: str) -> None:
        super().__init__(table, key)
        self.field = field


MAX_DEPARTMENT_DEPTH = 64

# pipeline snapshots and committed request rows are append-only: every column
# of a persistent row is immutable through this repository.
_SNAPSHOT_COLUMNS: tuple[str, ...] = tuple(
    prop.key for prop in inspect(PipelineSnapshotRecord).column_attrs
)
_REQUEST_COLUMNS: tuple[str, ...] = tuple(
    prop.key for prop in inspect(ConfigRequestRecord).column_attrs
)


class SessionLike(Protocol):
    """Minimal subset of ``sqlalchemy.orm.Session`` used by the repository."""

    def scalars(self, statement: Any) -> Any: ...

    def scalar(self, statement: Any) -> Any: ...

    def add(self, instance: object) -> None: ...

    def flush(self) -> None: ...


def _require_text(name: str, value: object, max_len: int = 64) -> str:
    if (
        not isinstance(value, str)
        or not value.strip()
        or value.strip() != value
        or len(value) > max_len
    ):
        raise ValueError(f"invalid {name}")
    return value


def _require_pos_int(name: str, value: object) -> int:
    if type(value) is not int or value < 1:
        raise ValueError(f"invalid {name}")
    return value


# --- statement builders (the offline SQL contract) -------------------------


def stmt_get_department(tenant_id: str, department_id: str) -> Select[Any]:
    return select(DepartmentRecord).where(
        DepartmentRecord.tenant_id == tenant_id,
        DepartmentRecord.department_id == department_id,
    )


def stmt_department_by_pk(tenant_id: str, department_id: str) -> Select[Any]:
    return select(DepartmentRecord).where(
        DepartmentRecord.tenant_id == tenant_id,
        DepartmentRecord.department_id == department_id
    )


def stmt_list_departments(tenant_id: str, parent_id: str | None) -> Select[Any]:
    stmt = select(DepartmentRecord).where(
        DepartmentRecord.tenant_id == tenant_id,
        DepartmentRecord.is_active.is_(True),
    )
    if parent_id is not None:
        stmt = stmt.where(DepartmentRecord.parent_id == parent_id)
    return stmt.order_by(DepartmentRecord.department_id)


def stmt_get_role(tenant_id: str, role_id: str) -> Select[Any]:
    return select(RoleRecord).where(
        RoleRecord.tenant_id == tenant_id, RoleRecord.role_id == role_id
    )


def stmt_role_by_pk(tenant_id: str, role_id: str) -> Select[Any]:
    return select(RoleRecord).where(
        RoleRecord.tenant_id == tenant_id, RoleRecord.role_id == role_id
    )


def stmt_list_roles(tenant_id: str, department_id: str) -> Select[Any]:
    return (
        select(RoleRecord)
        .where(
            RoleRecord.tenant_id == tenant_id,
            RoleRecord.department_id == department_id,
            RoleRecord.is_active.is_(True),
        )
        .order_by(RoleRecord.role_id)
    )


def stmt_member_page(
    tenant_id: str, department_id: str, limit: int, offset: int
) -> Select[Any]:
    return (
        select(DepartmentMemberRecord)
        .where(
            DepartmentMemberRecord.tenant_id == tenant_id,
            DepartmentMemberRecord.department_id == department_id,
        )
        .order_by(DepartmentMemberRecord.principal_id, DepartmentMemberRecord.member_id)
        .limit(limit)
        .offset(offset)
    )


def stmt_member_count(tenant_id: str, department_id: str) -> Select[Any]:
    return select(func.count()).select_from(DepartmentMemberRecord).where(
        DepartmentMemberRecord.tenant_id == tenant_id,
        DepartmentMemberRecord.department_id == department_id,
    )


def stmt_member_snapshot(tenant_id: str, department_id: str) -> Select[Any]:
    return (
        select(DepartmentMemberRecord)
        .where(
            DepartmentMemberRecord.tenant_id == tenant_id,
            DepartmentMemberRecord.department_id == department_id,
        )
        .order_by(DepartmentMemberRecord.principal_id, DepartmentMemberRecord.member_id)
        .limit(MAX_SNAPSHOT_ROWS + 1)
    )


def stmt_member_by_pk(tenant_id: str, member_id: str) -> Select[Any]:
    return select(DepartmentMemberRecord).where(
        DepartmentMemberRecord.tenant_id == tenant_id,
        DepartmentMemberRecord.member_id == member_id
    )


def stmt_member_natural(
    tenant_id: str, department_id: str, principal_id: str
) -> Select[Any]:
    return select(DepartmentMemberRecord).where(
        DepartmentMemberRecord.tenant_id == tenant_id,
        DepartmentMemberRecord.department_id == department_id,
        DepartmentMemberRecord.principal_id == principal_id,
    )


def stmt_get_agent_profile(tenant_id: str, role_id: str) -> Select[Any]:
    return select(AgentProfileRecord).where(
        AgentProfileRecord.tenant_id == tenant_id,
        AgentProfileRecord.role_id == role_id,
    )


def stmt_agent_profile_by_pk(tenant_id: str, config_id: str) -> Select[Any]:
    return select(AgentProfileRecord).where(
        AgentProfileRecord.tenant_id == tenant_id,
        AgentProfileRecord.config_id == config_id,
    )


def stmt_get_pipeline_snapshot(
    tenant_id: str, department_id: str, pipeline_id: str
) -> Select[Any]:
    return (
        select(PipelineSnapshotRecord)
        .where(
            PipelineSnapshotRecord.tenant_id == tenant_id,
            PipelineSnapshotRecord.department_id == department_id,
            PipelineSnapshotRecord.pipeline_id == pipeline_id,
        )
        .order_by(
            PipelineSnapshotRecord.snapshot_time.desc(),
            PipelineSnapshotRecord.snapshot_id.desc(),
        )
        .limit(1)
    )


def stmt_pipeline_snapshot_by_pk(tenant_id: str, snapshot_id: str) -> Select[Any]:
    return select(PipelineSnapshotRecord).where(
        PipelineSnapshotRecord.tenant_id == tenant_id,
        PipelineSnapshotRecord.snapshot_id == snapshot_id
    )


def stmt_get_config_request(
    tenant_id: str, operation: str, idempotency_key: str
) -> Select[Any]:
    return select(ConfigRequestRecord).where(
        ConfigRequestRecord.tenant_id == tenant_id,
        ConfigRequestRecord.operation == operation,
        ConfigRequestRecord.idempotency_key == idempotency_key,
    )


def stmt_list_config_requests(tenant_id: str) -> Select[Any]:
    return (
        select(ConfigRequestRecord)
        .where(ConfigRequestRecord.tenant_id == tenant_id)
        .order_by(
            ConfigRequestRecord.operation,
            ConfigRequestRecord.idempotency_key,
        )
    )


class SqlDepartmentsRepository:
    """Tenant-scoped SQL repository; caller owns the session/transaction."""

    def __init__(self, session: SessionLike) -> None:
        self._s = session

    def write_unit(self) -> SessionLike:
        """The exact session every ``save_*`` stages into (J-05 UoW binding)."""
        return self._s

    # -- reads --------------------------------------------------------------

    def _one(self, stmt: Select[Any]) -> Any:
        rows = list(self._s.scalars(stmt))
        if len(rows) > 1:
            raise TenantKeyConflict("query", "multiple rows")
        return rows[0] if rows else None

    def get_department(self, tenant_id: str, department_id: str) -> DepartmentRecord | None:
        return self._one(stmt_get_department(tenant_id, department_id))  # type: ignore[no-any-return]

    def list_departments(
        self, tenant_id: str, parent_id: str | None = None
    ) -> list[DepartmentRecord]:
        return list(self._s.scalars(stmt_list_departments(tenant_id, parent_id)))

    def get_role(self, tenant_id: str, role_id: str) -> RoleRecord | None:
        return self._one(stmt_get_role(tenant_id, role_id))  # type: ignore[no-any-return]

    def list_roles_in_department(
        self, tenant_id: str, department_id: str
    ) -> list[RoleRecord]:
        return list(self._s.scalars(stmt_list_roles(tenant_id, department_id)))

    def list_department_members(
        self, tenant_id: str, department_id: str, limit: int, offset: int
    ) -> tuple[list[DepartmentMemberRecord], int]:
        if type(limit) is not int or not 1 <= limit <= MAX_PAGE_LIMIT:
            raise ValueError("invalid limit")
        if type(offset) is not int or offset < 0:
            raise ValueError("invalid offset")
        # Two statements: under READ COMMITTED rows and total may drift. total is
        # display-only, never a denominator/version (use snapshot_department_members);
        # callers needing consistency run this inside one REPEATABLE READ transaction.
        rows = list(self._s.scalars(stmt_member_page(tenant_id, department_id, limit, offset)))
        total = self._s.scalar(stmt_member_count(tenant_id, department_id))
        if type(total) is not int or total < 0:
            raise ValueError("invalid member count")
        return rows, total

    def snapshot_department_members(
        self, tenant_id: str, department_id: str
    ) -> list[DepartmentMemberRecord]:
        rows = list(self._s.scalars(stmt_member_snapshot(tenant_id, department_id)))
        if len(rows) > MAX_SNAPSHOT_ROWS:
            raise ValueError("member snapshot too large")
        return rows

    def get_agent_profile(self, tenant_id: str, role_id: str) -> AgentProfileRecord | None:
        return self._one(stmt_get_agent_profile(tenant_id, role_id))  # type: ignore[no-any-return]

    def get_pipeline_snapshot(
        self, tenant_id: str, department_id: str, pipeline_id: str | None = None
    ) -> PipelineSnapshotRecord | None:
        rows = list(
            self._s.scalars(
                stmt_get_pipeline_snapshot(tenant_id, department_id, pipeline_id or "default")
            )
        )
        return rows[0] if rows else None

    def get_config_request(
        self, tenant_id: str, operation: str, idempotency_key: str
    ) -> ConfigRequestRecord | None:
        return self._one(stmt_get_config_request(tenant_id, operation, idempotency_key))  # type: ignore[no-any-return]

    def list_config_requests(self, tenant_id: str) -> list[ConfigRequestRecord]:
        return list(self._s.scalars(stmt_list_config_requests(tenant_id)))

    # -- writes (no commit) ------------------------------------------------

    @contextmanager
    def _guarded(self, record: object, key_fields: Sequence[str]) -> Iterator[None]:
        """J-M3-REFERENCE-AUTOFLUSH-04 unit-of-work guard for one save.

        Runs the body with autoflush disabled (real ``Session.no_autoflush``;
        test doubles without it get a null context), rejects rewriting an
        immutable key column of an already-persistent instance, and on any
        exception reverts / expunges the unvalidated instance before
        re-raising.
        """
        no_autoflush = getattr(self._s, "no_autoflush", None)
        ctx: Any = no_autoflush if no_autoflush is not None else nullcontext()
        with ctx:
            try:
                self._reject_key_rewrite(record, key_fields)
                yield
            except BaseException:
                self._discard_unvalidated(record)
                raise

    @staticmethod
    def _orm_state(record: object) -> Any:
        try:
            return inspect(record)
        except NoInspectionAvailable:
            return None

    def _reject_key_rewrite(self, record: object, key_fields: Sequence[str]) -> None:
        state = self._orm_state(record)
        if state is None or not (state.persistent or state.detached):
            return
        for name in key_fields:
            if state.attrs[name].history.has_changes():
                raise TenantKeyConflict(state.mapper.local_table.name, name)

    def _discard_unvalidated(self, record: object) -> None:
        state = self._orm_state(record)
        if state is None:
            return
        if state.pending:
            expunge = getattr(self._s, "expunge", None)
            if expunge is not None:
                expunge(record)
            return
        if not (state.persistent or state.detached):
            return
        expire_keys: list[str] = []
        for prop in state.mapper.column_attrs:
            hist = state.attrs[prop.key].history
            if not hist.has_changes():
                continue
            if hist.deleted:
                setattr(record, prop.key, hist.deleted[0])
            else:
                expire_keys.append(prop.key)
        if expire_keys and state.session is not None:
            state.session.expire(record, expire_keys)

    def _existing(self, stmt: Select[Any]) -> Any:
        rows = list(self._s.scalars(stmt))
        return rows[0] if rows else None

    @staticmethod
    def _copy(dst: object, src: object, fields: Sequence[str]) -> None:
        for name in fields:
            setattr(dst, name, getattr(src, name))

    def _check_department_refs(self, tid: str, did: str, record: DepartmentRecord) -> None:
        """J-M3-DEPARTMENT-PARENT-TENANT-03: validate assignable references."""
        parent_id = record.parent_id
        if parent_id is not None:
            pid = _require_text("parent_id", parent_id)
            if pid == did:
                raise DepartmentReferenceInvalid("j_departments", did, "parent_id")
            seen = {did}
            cursor: str | None = pid
            for _ in range(MAX_DEPARTMENT_DEPTH):
                if cursor is None:
                    break
                if cursor in seen:
                    raise DepartmentReferenceInvalid("j_departments", did, "parent_id")
                seen.add(cursor)
                node = self.get_department(tid, cursor)
                if node is None:
                    # missing parent, or a parent owned by another tenant
                    raise DepartmentReferenceInvalid("j_departments", did, "parent_id")
                cursor = node.parent_id
            else:
                raise DepartmentReferenceInvalid("j_departments", did, "parent_id")
        manager_role_id = record.manager_role_id
        if manager_role_id is not None:
            mrid = _require_text("manager_role_id", manager_role_id)
            if self.get_role(tid, mrid) is None:
                raise DepartmentReferenceInvalid("j_departments", did, "manager_role_id")

    def save_department(self, record: DepartmentRecord) -> None:
        with self._guarded(record, ("tenant_id", "department_id")):
            tid = _require_text("tenant_id", record.tenant_id)
            did = _require_text("department_id", record.department_id)
            _require_pos_int("revision", record.revision)
            self._check_department_refs(tid, did, record)
            cur = self._existing(stmt_department_by_pk(tid, did))
            if cur is None:
                self._s.add(record)
            elif cur is record:
                pass
            else:
                self._copy(
                    cur, record, ("department_name", "parent_id", "manager_role_id", "is_active")
                )
        self._s.flush()

    def save_role(self, record: RoleRecord) -> None:
        with self._guarded(record, ("tenant_id", "role_id", "department_id")):
            tid = _require_text("tenant_id", record.tenant_id)
            rid = _require_text("role_id", record.role_id)
            _require_text("department_id", record.department_id)
            _require_pos_int("revision", record.revision)
            if self.get_department(tid, record.department_id) is None:
                raise TenantKeyConflict("j_roles", rid)
            cur = self._existing(stmt_role_by_pk(tid, rid))
            if cur is None:
                self._s.add(record)
            elif cur is record:
                pass
            elif cur.department_id != record.department_id:
                raise TenantKeyConflict("j_roles", rid)
            else:
                self._copy(cur, record, ("role_name", "permission_level", "is_active"))
        self._s.flush()

    def save_department_member(self, record: DepartmentMemberRecord) -> None:
        with self._guarded(record, ("tenant_id", "member_id", "department_id", "principal_id")):
            tid = _require_text("tenant_id", record.tenant_id)
            mid = _require_text("member_id", record.member_id)
            did = _require_text("department_id", record.department_id)
            pid = _require_text("principal_id", record.principal_id)
            _require_text("role_id", record.role_id)
            role = self.get_role(tid, record.role_id)
            if self.get_department(tid, did) is None or role is None or role.department_id != did:
                raise TenantKeyConflict("j_department_members", mid)
            cur = self._existing(stmt_member_by_pk(tid, mid))
            natural = self._existing(stmt_member_natural(tid, did, pid))
            if natural is not None and natural.member_id != mid:
                raise TenantKeyConflict("j_department_members", mid)
            if cur is None:
                self._s.add(record)
            elif cur is record:
                pass
            elif (cur.department_id, cur.principal_id) != (did, pid):
                raise TenantKeyConflict("j_department_members", mid)
            else:
                self._copy(cur, record, ("display_name", "role_id"))
        self._s.flush()

    def save_agent_profile(self, record: AgentProfileRecord) -> None:
        with self._guarded(record, ("tenant_id", "config_id", "role_id")):
            tid = _require_text("tenant_id", record.tenant_id)
            cid = _require_text("config_id", record.config_id)
            _require_text("role_id", record.role_id)
            _require_pos_int("revision", record.revision)
            if record.is_simulated is not True:
                raise ValueError("invalid is_simulated")
            if self.get_role(tid, record.role_id) is None:
                raise TenantKeyConflict("j_agent_configs", cid)
            cur = self._existing(stmt_agent_profile_by_pk(tid, cid))
            natural = self.get_agent_profile(tid, record.role_id)
            if natural is not None and natural.config_id != cid:
                raise TenantKeyConflict("j_agent_configs", cid)
            if cur is None:
                self._s.add(record)
            elif cur is record:
                pass
            elif cur.role_id != record.role_id:
                raise TenantKeyConflict("j_agent_configs", cid)
            else:
                next_rev = (
                    record.revision
                    if record.revision > cur.revision
                    else cur.revision + 1
                )
                self._copy(
                    cur,
                    record,
                    (
                        "agent_name",
                        "mode",
                        "capabilities_json",
                        "config_source_version",
                        "mode_selection_rule",
                        "is_simulated",
                        "l_profile_id",
                        "l_revision",
                        "d_policy_revision",
                    ),
                )
                cur.revision = next_rev
                record.revision = next_rev
        self._s.flush()

    def save_pipeline_snapshot(self, record: PipelineSnapshotRecord) -> None:
        with self._guarded(record, _SNAPSHOT_COLUMNS):
            tid = _require_text("tenant_id", record.tenant_id)
            sid = _require_text("snapshot_id", record.snapshot_id)
            if self.get_department(tid, record.department_id) is None:
                raise TenantKeyConflict("j_pipeline_snapshots", sid)
            cur = self._existing(stmt_pipeline_snapshot_by_pk(tid, sid))
            if cur is None:
                self._s.add(record)
            elif cur is not record:
                # snapshots are append-only; same id is never rewritten
                raise TenantKeyConflict("j_pipeline_snapshots", sid)
        self._s.flush()

    def save_config_request(self, record: ConfigRequestRecord) -> None:
        with self._guarded(record, _REQUEST_COLUMNS):
            tid = _require_text("tenant_id", record.tenant_id)
            op = _require_text("operation", record.operation)
            key = _require_text("idempotency_key", record.idempotency_key, 128)
            _require_text("payload_digest", record.payload_digest, 128)
            _require_text("audit_ref", record.audit_ref, 128)
            _require_text("receipt", record.receipt, 128)
            if record.state != "COMMITTED":
                raise ValueError("invalid state: only COMMITTED rows may be persisted")
            cur = self._existing(stmt_get_config_request(tid, op, key))
            if cur is None:
                self._s.add(record)
            elif cur is not record:
                raise TenantKeyConflict("j_requests", key)
        self._s.flush()


class SqlConfigRequestLedger:
    """SQL-backed ``ConfigLedgerPort`` persisting ``j_requests`` in the same Session.

    Shares the exact ``SessionLike`` unit of work with ``SqlDepartmentsRepository``
    and delegates D audit persistence to an injected same-unit ``audit_sink``
    callable. Never commits or rolls back on its own.
    """

    def __init__(
        self,
        repository: SqlDepartmentsRepository,
        *,
        audit_sink: Callable[[dict[str, Any]], str],
    ) -> None:
        self._repo = repository
        self._audit_sink = audit_sink

    def write_unit(self) -> SessionLike:
        return self._repo.write_unit()

    def get_request(
        self, tenant_id: str, operation: str, key: str
    ) -> Any:
        rec = self._repo.get_config_request(tenant_id, operation, key)
        if rec is None:
            return None
        from ferx.modules.departments.config_write import ConfigRequestRow

        return ConfigRequestRow(
            tenant_id=rec.tenant_id,
            operation=rec.operation,
            idempotency_key=rec.idempotency_key,
            request_digest=rec.payload_digest,
            state=rec.state,
            audit_ref=rec.audit_ref,
            receipt=rec.receipt,
        )

    def put_request(self, row: Any) -> None:
        rec = ConfigRequestRecord(
            tenant_id=row.tenant_id,
            operation=row.operation,
            idempotency_key=row.idempotency_key,
            payload_digest=row.request_digest,
            state=row.state,
            audit_ref=row.audit_ref,
            receipt=row.receipt,
        )
        self._repo.save_config_request(rec)

    def append_audit(self, event: dict[str, Any]) -> str:
        return self._audit_sink(event)
