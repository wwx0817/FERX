"""Offline PostgreSQL adapter boundary checks, never real PG/RLS evidence."""

from contextlib import contextmanager
from types import SimpleNamespace
from uuid import UUID

import pytest
from sqlalchemy import ForeignKeyConstraint, select
from sqlalchemy.dialects import postgresql

from ferx.modules.security.management import copy_validated
from ferx.modules.security.models import AuditModel, RequestModel, SecurityBase
from ferx.modules.security.postgres import (
    PostgresSecurityRepository,
    PostgresSecurityUnitOfWork,
)
from ferx.modules.security.repository import CommitOutcomeUnknown
from ferx.modules.security.types import SyntheticSnapshot
from tests.modules.security.test_management import principal
from tests.modules.security.test_s1_security import OTHER_TENANT, TENANT, snapshot, uid


class SessionSpy:
    def __init__(self, dialect="postgresql", fail_commit=False):
        self.dialect, self.fail_commit = dialect, fail_commit
        self.calls, self.statements = [], []

    def get_bind(self):
        return SimpleNamespace(dialect=SimpleNamespace(name=self.dialect))

    @contextmanager
    def begin(self):
        self.calls.append("begin")
        try:
            yield self
        except Exception:
            self.calls.append("rollback")
            raise
        else:
            if self.fail_commit:
                raise OSError("synthetic uncertain connection")
            self.calls.append("commit")

    def execute(self, statement):
        self.statements.append(statement)

    def scalar(self, statement):
        self.statements.append(statement)

    def scalars(self, statement):
        self.statements.append(statement)
        return SimpleNamespace(all=list)

    def close(self):
        self.calls.append("close")


def compiled(statement):
    value = statement.compile(dialect=postgresql.dialect())
    return str(value), value.params


def test_uow_binds_transaction_local_tenant_to_same_session_then_commits():
    session = SessionSpy()
    with PostgresSecurityUnitOfWork(lambda: session).open(
        SyntheticSnapshot.model_validate(snapshot()).identity
    ) as tx:
        assert tx.repository.session is session
        assert str(tx.tenant_id) == TENANT
        tx.repository.get_principal(UUID(uid(8)))
    text, parameters = compiled(session.statements[0])
    assert "set_config" in text
    assert "ferx.tenant_id" in parameters.values()
    assert TENANT in parameters.values() and True in parameters.values()
    assert TENANT not in text
    assert session.calls == ["begin", "commit", "close"]


def test_uow_body_error_rolls_back_but_commit_error_is_unknown():
    session = SessionSpy()
    with (
        pytest.raises(ValueError, match="abort"),
        PostgresSecurityUnitOfWork(lambda: session).open(
            SyntheticSnapshot.model_validate(snapshot()).identity
        ),
    ):
        raise ValueError("abort")
    assert session.calls == ["begin", "rollback", "close"]
    uncertain = SessionSpy(fail_commit=True)
    with (
        pytest.raises(CommitOutcomeUnknown),
        PostgresSecurityUnitOfWork(lambda: uncertain).open(
            SyntheticSnapshot.model_validate(snapshot()).identity
        ),
    ):
        pass
    assert uncertain.calls == ["begin", "close"]


def test_uow_rejects_other_engines_before_transaction_and_closes():
    session = SessionSpy("sqlite")
    with (
        pytest.raises(ValueError, match="PostgreSQL"),
        PostgresSecurityUnitOfWork(lambda: session).open(
            SyntheticSnapshot.model_validate(snapshot()).identity
        ),
    ):
        pass
    assert session.calls == ["close"] and session.statements == []


@pytest.mark.parametrize(
    "method,args",
    [
        ("get_request", ("revise_role_grants", UUID(uid(8)))),
        ("unresolved_target", ("revise_role_grants", "ROLE:example")),
        ("get_principal", (UUID(uid(8)),)),
        ("principal_by_ref", ("example",)),
        ("get_role", (UUID(uid(8)),)),
        ("role_by_ref", ("example",)),
        ("get_audit", (UUID(uid(8)),)),
        ("query_audits", ("principal.update", UUID(uid(8)), 51)),
        ("get_change", (UUID(uid(8)),)),
    ],
)
def test_every_read_has_bound_tenant_predicate(method, args):
    session = SessionSpy()
    repo = PostgresSecurityRepository(session, UUID(TENANT))
    getattr(repo, method)(*args)
    for statement in session.statements:
        text, params = compiled(statement)
        assert "tenant_id =" in text
        assert UUID(TENANT) in params.values() and TENANT not in text


def test_cross_tenant_write_never_reaches_session_and_limit_is_strict():
    session = SessionSpy()
    repo = PostgresSecurityRepository(session, UUID(TENANT))
    with pytest.raises(ValueError, match="tenant mismatch"):
        repo.save_principal(copy_validated(principal(), tenant_id=OTHER_TENANT))
    for limit in [True, 0, 202]:
        with pytest.raises(ValueError):
            repo.query_audits(None, None, limit)
    assert session.statements == []


def test_lock_order_and_lock_parameters_are_tenant_scoped():
    left, right = SessionSpy(), SessionSpy()
    args = ("revise_role_grants", UUID(uid(8)), "ROLE:example")
    PostgresSecurityRepository(left, UUID(TENANT)).lock_request_target(*args)
    PostgresSecurityRepository(right, UUID(OTHER_TENANT)).lock_request_target(*args)
    assert len(left.statements) == len(right.statements) == 2
    for a, b in zip(left.statements, right.statements, strict=True):
        assert "pg_advisory_xact_lock" in compiled(a)[0]
        assert compiled(a)[1] != compiled(b)[1]


def test_schema_has_composite_tenant_foreign_keys_and_request_audit_link():
    for table in SecurityBase.metadata.tables.values():
        assert "tenant_id" in table.primary_key.columns
        for constraint in table.constraints:
            if isinstance(constraint, ForeignKeyConstraint):
                assert "tenant_id" in constraint.column_keys
    foreign = [
        c
        for c in RequestModel.__table__.constraints
        if isinstance(c, ForeignKeyConstraint)
    ]
    assert any(c.column_keys == ["tenant_id", "audit_ref"] for c in foreign)
    assert AuditModel.__table__.c.occurred_at.type.timezone is True
    assert not hasattr(PostgresSecurityRepository, "delete_audit")
    assert not hasattr(PostgresSecurityRepository, "update_audit")
    text, _ = compiled(select(RequestModel))
    assert "d_security_requests.audit_ref" in text


def test_immutable_request_read_needs_no_update_grant_and_keeps_key_lock():
    first, second = SessionSpy(), SessionSpy()
    key = UUID(uid(8))
    for session, target in [(first, "ROLE:first"), (second, "ROLE:second")]:
        repo = PostgresSecurityRepository(session, UUID(TENANT))
        repo.lock_request_target("revise_role_grants", key, target)
        assert repo.get_request("revise_role_grants", key) is None
        sql, params = compiled(session.statements[-1])
        assert "FOR UPDATE" not in sql and "FOR SHARE" not in sql
        assert UUID(TENANT) in params.values() and key in params.values()
        assert "revise_role_grants" in params.values()
        assert "canonical_target =" not in sql
        assert "pg_advisory_xact_lock" in compiled(session.statements[1])[0]
    # Changing target cannot acquire a different original-key serialization lock.
    assert compiled(first.statements[1])[1] == compiled(second.statements[1])[1]
