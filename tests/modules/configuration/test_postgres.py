"""Offline SQL compilation/SessionSpy. Not actual PG, RLS, restart or migration."""

from contextlib import contextmanager
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import ForeignKeyConstraint, select
from sqlalchemy.dialects import postgresql

from ferx.modules.configuration.models import (
    ConfigModel,
    ConfigurationBase,
    VersionModel,
)
from ferx.modules.configuration.ports import CommitUnknown
from ferx.modules.configuration.postgres import PostgresRepository, PostgresUnitOfWork
from ferx.modules.configuration.types import Configuration
from tests.modules.configuration.test_application import OTHER, TENANT, Providers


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
                raise OSError("SYNTHETIC_UNCERTAIN_COMMIT")
            self.calls.append("commit")

    def execute(self, statement):
        self.statements.append(statement)

    def scalar(self, statement):
        self.statements.append(statement)

    def close(self):
        self.calls.append("close")


def compiled(statement):
    parsed = statement.compile(dialect=postgresql.dialect())
    return str(parsed), parsed.params


def test_uow_exposes_same_session_to_participants_and_binds_local_tenant():
    session = SessionSpy()
    with PostgresUnitOfWork(lambda: session).open(Providers().context) as tx:
        assert tx.repository.session is tx.participant_session is session
        assert tx.tenant_id == TENANT
        assert tx.transaction_id.version == 4
    sql, params = compiled(session.statements[0])
    assert "set_config" in sql and "ferx.tenant_id" in params.values()
    assert str(TENANT) in params.values() and True in params.values()
    assert str(TENANT) not in sql
    assert session.calls == ["begin", "commit", "close"]


def test_body_failure_rollback_commit_failure_unknown_and_nonpg_closed():
    session = SessionSpy()
    with (
        pytest.raises(RuntimeError),
        PostgresUnitOfWork(lambda: session).open(Providers().context),
    ):
        raise RuntimeError("SYNTHETIC_BODY_FAILURE")
    assert session.calls == ["begin", "rollback", "close"]
    uncertain = SessionSpy(fail_commit=True)
    with (
        pytest.raises(CommitUnknown),
        PostgresUnitOfWork(lambda: uncertain).open(Providers().context),
    ):
        pass
    assert uncertain.calls == ["begin", "close"]
    wrong = SessionSpy("sqlite")
    with (
        pytest.raises(ValueError),
        PostgresUnitOfWork(lambda: wrong).open(Providers().context),
    ):
        pass
    assert wrong.calls == ["close"] and not wrong.statements


@pytest.mark.parametrize(
    "method,args",
    [
        ("configuration", (uuid4(),)),
        ("configuration_by_key", ("A", "settings")),
        ("version", (uuid4(), uuid4())),
        ("existing_candidate", (uuid4(), "1.0", Providers().reference)),
        ("was_effective", (uuid4(), uuid4())),
        ("module_state", ("A",)),
        ("request", ("stage_configuration", uuid4())),
        ("unresolved", ("stage_configuration", "create:A:settings")),
    ],
)
def test_every_read_binds_tenant_and_unknown_blocks_all_actions(method, args):
    session = SessionSpy()
    getattr(PostgresRepository(session, TENANT), method)(*args)
    for statement in session.statements:
        sql, params = compiled(statement)
        assert "tenant_id =" in sql and TENANT in params.values()
        assert str(TENANT) not in sql
        if method == "unresolved":
            assert [
                "PENDING",
                "UNKNOWN",
            ] in params.values() and "operation =" not in sql
        if method in ("configuration", "module_state"):
            assert "FOR UPDATE" in sql


def test_cross_tenant_write_rejected_before_any_session_call():
    session = SessionSpy()
    record = Configuration(
        tenant_id=OTHER,
        config_id=uuid4(),
        module_id="A",
        config_key="settings",
        revision=1,
        next_version_no=2,
        effective_version_id=None,
    )
    with pytest.raises(ValueError, match="tenant mismatch"):
        PostgresRepository(session, TENANT).save_configuration(record)
    assert not session.statements


def test_target_lock_is_shared_across_operations_and_separate_across_tenants():
    first, second, third = SessionSpy(), SessionSpy(), SessionSpy()
    key = uuid4()
    PostgresRepository(first, TENANT).lock("stage_configuration", key, "config:example")
    PostgresRepository(second, TENANT).lock(
        "activate_configuration", key, "config:example"
    )
    PostgresRepository(third, OTHER).lock("stage_configuration", key, "config:example")
    assert compiled(first.statements[0])[1] == compiled(second.statements[0])[1]
    assert compiled(first.statements[1])[1] != compiled(second.statements[1])[1]
    assert compiled(first.statements[0])[1] != compiled(third.statements[0])[1]


def test_model_tenant_keys_pointer_same_config_and_immutable_reference_storage():
    for table in ConfigurationBase.metadata.tables.values():
        assert "tenant_id" in table.primary_key.columns
        for constraint in table.constraints:
            if isinstance(constraint, ForeignKeyConstraint):
                assert "tenant_id" in constraint.column_keys
    pointer = next(
        c
        for c in ConfigModel.__table__.constraints
        if isinstance(c, ForeignKeyConstraint)
    )
    assert pointer.column_keys == ["tenant_id", "config_id", "effective_version_id"]
    assert pointer.deferrable is True and pointer.initially == "DEFERRED"
    columns = set(VersionModel.__table__.columns.keys())
    assert "reference" in columns and "values" not in columns
    assert not hasattr(PostgresRepository, "update_version")
    assert not hasattr(PostgresRepository, "delete_request")
    sql, _ = compiled(select(VersionModel))
    assert "g_versions.reference" in sql


def test_immutable_request_read_needs_no_update_grant_and_keeps_original_key_lock():
    first, second = SessionSpy(), SessionSpy()
    key = uuid4()
    for session, target in [(first, "config:first"), (second, "config:second")]:
        repo = PostgresRepository(session, TENANT)
        repo.lock("activate_configuration", key, target)
        assert repo.request("activate_configuration", key) is None
        sql, params = compiled(session.statements[-1])
        assert "FOR UPDATE" not in sql and "FOR SHARE" not in sql
        assert TENANT in params.values() and key in params.values()
        assert "activate_configuration" in params.values() and "target =" not in sql
        assert "pg_advisory_xact_lock" in compiled(session.statements[1])[0]
    assert compiled(first.statements[1])[1] == compiled(second.statements[1])[1]
