"""Public runtime checks. Unit/SQL generation is offline; live cases are opt-in.

No SQLite or create_all. The default run does not connect or read credentials.
Live checks require coordinator VERIFY permits and an already migrated DEV.
"""

from __future__ import annotations

import base64
import hashlib
import importlib.util
import io
import json
import os
import subprocess
import sys
import zlib
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import UUID, uuid4

import pytest
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from ferx.bootstrap import p1_runtime as runtime

ROOT = Path(__file__).resolve().parents[2]
SOURCE = "1" * 40
DIGEST = "2" * 64


def task_spec() -> dict:
    return {
        "task_id": runtime.TASK_ID,
        "state": "READY",
        "owner_seat": "codex",
        "owner_epoch": 2,
        "base_commit": runtime.BASE_COMMIT,
        "execution_task_document_sha256": DIGEST,
        "approved_migration_head": runtime.HEAD,
        "requires_database": False,
        "database_scope": "NONE",
    }


def permit_record(purpose="VERIFY") -> dict:
    return {
        "schema": "FERX-PUBLIC-DEV-EXECUTION-v1",
        "publisher": "FIRST_COORDINATOR",
        "decision": "APPROVED_DEV_EXECUTION",
        "task_id": runtime.TASK_ID,
        "owner_seat": "codex",
        "owner_epoch": 2,
        "base_commit": runtime.BASE_COMMIT,
        "source_commit": SOURCE,
        "execution_task_document_sha256": DIGEST,
        "purpose": purpose,
        "environment": "DEV",
        "engine": "PostgreSQL17",
        "database": runtime.DATABASE,
        "owner_role": runtime.OWNER,
        "runtime_role": runtime.RUNTIME,
        "migration_head": runtime.HEAD,
    }


def load_test_permit(tmp_path, record=None, spec=None, purpose="VERIFY"):
    path = tmp_path / "coordinator-action.json"
    data = json.dumps(record or permit_record(purpose)).encode()
    path.write_bytes(data)
    return runtime.load_execution_permit(
        path,
        hashlib.sha256(data).hexdigest(),
        spec or task_spec(),
        SOURCE,
        purpose,
        tmp_path,
    )


def alembic_config() -> Config:
    config = Config(str(ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(ROOT / "migrations"))
    return config


def sql_upgrade(start: str, end: str = "0004_l_publish_commit") -> str:
    buf = io.StringIO()
    config = alembic_config()
    config.output_buffer = buf
    command.upgrade(config, f"{start}:{end}", sql=True)
    return buf.getvalue()


def test_actual_alembic_one_head_and_parent():
    scripts = ScriptDirectory.from_config(alembic_config())
    assert scripts.get_heads() == ["0005_common02_persistence"]
    head = scripts.get_revision("0005_common02_persistence")
    assert head.down_revision == runtime.HEAD
    assert (
        scripts.get_revision("0004_l_publish_commit").down_revision
        == "0003_b_c_l_runtime"
    )
    assert (
        scripts.get_revision("0003_b_c_l_runtime").down_revision == "0002_d_g_runtime"
    )
    assert (
        scripts.get_revision("0002_d_g_runtime").down_revision == "0001_public_baseline"
    )
    assert scripts.get_revision("0001_public_baseline").down_revision is None


@pytest.mark.parametrize("start", ["base", "0001_public_baseline"])
def test_sql_generation_has_exact_tables_constraints_rls_and_acl(start, monkeypatch):
    # Neither an offline connection URL nor database engine may be used.
    monkeypatch.delenv("FERX_DATABASE_URL", raising=False)
    monkeypatch.setattr(
        "ferx.bootstrap.p1_runtime.create_engine",
        Mock(side_effect=AssertionError("offline render attempted DB")),
    )
    sql = sql_upgrade(start)
    assert sql.count("CREATE TABLE public.d_") == 7
    assert sql.count("CREATE TABLE public.g_") == 5
    assert sql.count("CREATE TABLE public.b_") == 4
    assert sql.count("CREATE TABLE public.c_") == 5
    assert sql.count("CREATE TABLE public.l_") == 5
    assert sql.count("ENABLE ROW LEVEL SECURITY") == 26
    assert sql.count("FORCE ROW LEVEL SECURITY") == 26
    assert sql.count("CREATE POLICY") == 26
    for name, privileges in runtime.TABLE_PRIVILEGES.items():
        assert "GRANT " + ", ".join(privileges) + " ON public." + name in sql
    assert "g_requests_d_audit_same_tenant" in sql
    assert "g_activation_history_d_audit_same_tenant" in sql
    assert "DEFERRABLE INITIALLY DEFERRED" in sql
    assert sql.index("CREATE TABLE public.g_versions") < sql.index(
        "ALTER TABLE public.g_configurations ADD CONSTRAINT g_effective_same_config"
    )
    assert "SET LOCAL search_path TO pg_catalog, public, pg_temp" in sql
    assert "pg_catalog.current_setting('ferx.tenant_id', true)" in sql


def test_offline_render_does_not_require_execution_permit(monkeypatch):
    for key in ("FERX_PUBLIC_EXECUTION_PERMIT", "FERX_SOURCE_COMMIT"):
        monkeypatch.delenv(key, raising=False)
    assert "COMMIT;" in sql_upgrade("base")


def test_online_env_denies_before_engine_without_permit(tmp_path, monkeypatch):
    baseline = tmp_path / "BASELINE.json"
    baseline.write_text(
        json.dumps(
            {
                "current_task_id": runtime.TASK_ID,
                "task_records": {runtime.TASK_ID: task_spec()},
            }
        )
    )
    monkeypatch.setenv("FERX_TASK_BASELINE", str(baseline))
    monkeypatch.delenv("FERX_SOURCE_COMMIT", raising=False)
    connect = Mock(side_effect=AssertionError("unadmitted engine"))
    monkeypatch.setattr("sqlalchemy.create_engine", connect)
    with pytest.raises(runtime.RuntimeUnavailable):
        command.upgrade(alembic_config(), "head")
    connect.assert_not_called()


@pytest.mark.parametrize(
    "key,value",
    [
        ("task_id", "P1-D-M1-01"),
        ("owner_seat", "cursor"),
        ("owner_epoch", True),
        ("base_commit", "3" * 40),
        ("source_commit", "3" * 40),
        ("publisher", "codex"),
        ("decision", "PROPOSED"),
        ("environment", "PROD"),
        ("engine", "PostgreSQL16"),
        ("database", "ferx_m0_probe"),
        ("runtime_role", runtime.OWNER),
        ("owner_role", runtime.RUNTIME),
        ("migration_head", "parallel_head"),
        ("purpose", "MIGRATION"),
        ("execution_task_document_sha256", "4" * 64),
    ],
)
def test_wrong_action_binding_is_denied(tmp_path, key, value):
    record = permit_record()
    record[key] = value
    with pytest.raises(runtime.RuntimeUnavailable):
        load_test_permit(tmp_path, record=record)


def test_permit_changed_digest_denied(tmp_path):
    path = tmp_path / "permit.json"
    path.write_text(json.dumps(permit_record()))
    with pytest.raises(runtime.RuntimeUnavailable):
        runtime.load_execution_permit(
            path, "0" * 64, task_spec(), SOURCE, "VERIFY", tmp_path
        )


def test_runtime_cannot_use_offline_task(tmp_path):
    with pytest.raises(runtime.RuntimeUnavailable, match="not admitted"):
        load_test_permit(tmp_path, purpose="RUNTIME")


def test_runtime_uses_existing_real_evidence_gate(tmp_path, monkeypatch):
    gate = Mock()
    monkeypatch.setattr("scripts.ferx_sandbox.validate_database_admission", gate)
    spec = task_spec()
    spec["requires_database"] = True
    spec["database_scope"] = "DEV"
    permit = load_test_permit(tmp_path, spec=spec, purpose="RUNTIME")
    assert permit.purpose == "RUNTIME"
    gate.assert_called_once_with(spec, tmp_path, action="LIVE_RUNTIME")


def test_downgrade_requires_disposable_explicit_action(tmp_path):
    record = permit_record("MIGRATION")
    record["allow_downgrade"] = True
    with pytest.raises(runtime.RuntimeUnavailable):
        load_test_permit(tmp_path, record=record, purpose="MIGRATION")
    record["disposable"] = True
    assert load_test_permit(
        tmp_path, record=record, purpose="MIGRATION"
    ).allow_downgrade


@pytest.mark.parametrize(
    "url",
    [
        "sqlite:///dev.db",
        "postgresql+psycopg://ferx_business_owner:p@localhost:15433/ferx_business_dev",
        "postgresql+psycopg://ferx_business_runtime:p@localhost:5432/ferx_business_dev",
        "postgresql+psycopg://ferx_business_runtime:p@remote.example:15433/ferx_business_dev",
        "postgresql+psycopg://ferx_business_runtime:p@localhost:15433/production",
        "postgresql+psycopg://ferx_business_runtime:p@localhost:15433/ferx_business_dev?options=-crole=owner",
        "postgresql+psycopg://ferx_business_runtime@localhost:15433/ferx_business_dev",
    ],
)
def test_connection_scope_is_bounded(url):
    with pytest.raises(runtime.RuntimeUnavailable):
        runtime.bound_url(url, runtime.ExecutionPermit(SOURCE, "VERIFY"), owner=False)


def test_verify_permit_cannot_activate_application():
    with pytest.raises(runtime.RuntimeUnavailable):
        runtime.P1Runtime(runtime.ExecutionPermit(SOURCE, "VERIFY"), Mock(), None, None)


class DummySession:
    # Synthetic boundary spy, never SQL persistence.
    def __init__(self):
        self.calls = []
        self.active = False
        self.closed = False
        self.commit_fails = False

    def get_bind(self):
        return SimpleNamespace(dialect=SimpleNamespace(name="postgresql"))

    @contextmanager
    def begin(self):
        self.active = True
        try:
            yield
            self.calls.append("commit")
            if self.commit_fails:
                raise SQLAlchemyError("synthetic uncertain commit")
        except BaseException:
            self.calls.append("rollback")
            raise
        finally:
            self.active = False

    def execute(self, statement, values=None):
        self.calls.append((str(statement), values))
        return SimpleNamespace(scalar_one=lambda: True)

    def flush(self):
        self.calls.append("flush")

    def close(self):
        self.closed = True

    def in_transaction(self):
        return self.active


def unit_runtime(monkeypatch, session=None, identity=None, providers=None):
    monkeypatch.setattr(
        runtime,
        "verify_runtime_connection",
        lambda session: session.calls.append("role_guard"),
    )
    monkeypatch.setattr(
        runtime,
        "verify_business_schema",
        lambda session: session.calls.append("schema_guard"),
    )
    session = session or DummySession()
    ctx = runtime.AuthenticatedTenant(uuid4(), uuid4())
    verifier = identity or SimpleNamespace(verify=lambda material: ctx)
    factory = lambda s, t: SimpleNamespace(session=s, tenant_id=t)
    providers = providers or runtime.ProviderFactories(factory, factory)
    runtime_object = runtime.P1Runtime(
        runtime.ExecutionPermit(SOURCE, "RUNTIME"), lambda: session, verifier, providers
    )
    return runtime_object, session, ctx


def test_shared_transaction_binds_one_session_and_verified_tenant(monkeypatch):
    r, session, ctx = unit_runtime(monkeypatch)
    with r.transaction(object()) as tx:
        assert tx.tenant_id == ctx.tenant_id
        assert tx.security_repository.session is tx.repository.session
        tx.require_participant(session, ctx.tenant_id)
        with pytest.raises(runtime.RuntimeUnavailable):
            tx.require_participant(object(), ctx.tenant_id)
        with pytest.raises(runtime.RuntimeUnavailable):
            tx.require_participant(session, uuid4())
    tenant_calls = [
        c[1] for c in session.calls if isinstance(c, tuple) and "set_config" in c[0]
    ]
    assert tenant_calls == [{"tenant": str(ctx.tenant_id)}]
    assert session.calls.index("role_guard") < session.calls.index("schema_guard")
    assert session.calls[-1] == "commit" and session.closed
    with pytest.raises(runtime.RuntimeUnavailable):
        tx.require_participant(session, ctx.tenant_id)


def test_business_audit_failure_rolls_back_one_transaction(monkeypatch):
    r, session, _ = unit_runtime(monkeypatch)
    with pytest.raises(ValueError, match="audit"), r.transaction(object()):
        raise ValueError("synthetic audit failure")
    assert "rollback" in session.calls and "commit" not in session.calls
    assert session.closed


def test_uncertain_commit_requires_original_key_recovery(monkeypatch):
    session = DummySession()
    session.commit_fails = True
    r, _, _ = unit_runtime(monkeypatch, session=session)
    with (
        pytest.raises(runtime.CommitUncertain, match="original"),
        r.transaction(object()),
    ):
        pass
    assert session.closed


def test_wrong_repository_session_fails_before_business(monkeypatch):
    bad = runtime.ProviderFactories(
        lambda s, t: SimpleNamespace(session=object(), tenant_id=t),
        lambda s, t: SimpleNamespace(session=s, tenant_id=t),
    )
    r, session, _ = unit_runtime(monkeypatch, providers=bad)
    with pytest.raises(runtime.RuntimeUnavailable), r.transaction(object()):
        pytest.fail("business body must not run")
    assert "rollback" in session.calls


def test_missing_or_invalid_identity_does_not_open_session():
    sessions = Mock(side_effect=AssertionError("unexpected DB session"))
    factories = runtime.ProviderFactories(Mock(), Mock())
    for verifier in (
        None,
        SimpleNamespace(verify=lambda material: uuid4()),
        SimpleNamespace(
            verify=lambda material: runtime.AuthenticatedTenant(UUID(int=0), uuid4())
        ),
    ):
        r = runtime.P1Runtime(
            runtime.ExecutionPermit(SOURCE, "RUNTIME"), sessions, verifier, factories
        )
        with pytest.raises(runtime.RuntimeUnavailable), r.transaction(object()):
            pass
    sessions.assert_not_called()


def test_missing_installed_providers_fail_closed(tmp_path):
    with pytest.raises(runtime.RuntimeUnavailable, match="not installed"):
        runtime.fixed_provider_factories(tmp_path)


def test_wrong_provider_source_fails_before_import(tmp_path, monkeypatch):
    first = next(iter(runtime.FIXED_PROVIDER_FILES))
    path = tmp_path / first
    path.parent.mkdir(parents=True)
    path.write_text("different provider bytes")
    imp = Mock(side_effect=AssertionError("unexpected provider import"))
    monkeypatch.setattr(runtime.importlib, "import_module", imp)
    with pytest.raises(runtime.RuntimeUnavailable, match="differ"):
        runtime.fixed_provider_factories(tmp_path)
    imp.assert_not_called()


def test_pool_reset_clears_preexisting_session_tenant_and_role():
    cursor = Mock()
    manager = Mock()
    manager.__enter__ = Mock(return_value=cursor)
    manager.__exit__ = Mock(return_value=False)
    dbapi = SimpleNamespace(autocommit=False, rollback=Mock(), cursor=lambda: manager)
    runtime._clear_session_state(dbapi)
    dbapi.rollback.assert_called_once()
    assert dbapi.autocommit is False
    assert [c.args[0] for c in cursor.execute.call_args_list] == [
        "RESET ROLE",
        "RESET ALL",
    ]


def test_role_and_extra_append_only_privileges_are_denied():
    session = Mock()
    session.execute.return_value.scalar_one.return_value = False
    with pytest.raises(runtime.RuntimeUnavailable):
        runtime.verify_runtime_connection(session)
    session.execute.return_value.scalar_one.return_value = True
    # An over-broad grant is rejected instead of accepting table existence.
    with pytest.raises(runtime.RuntimeUnavailable, match="privileges"):
        runtime.verify_business_schema(session)


LIVE = os.environ.get("FERX_RUN_LIVE_PUBLIC_TESTS") == "1"


@pytest.fixture
def live_engine():
    # This fixture runs only when expressly invoked by an admitted operator.
    baseline = json.loads(Path(os.environ["FERX_TASK_BASELINE"]).read_text())
    spec = baseline["task_records"][baseline["current_task_id"]]
    permit = runtime.load_execution_permit(
        Path(os.environ["FERX_PUBLIC_EXECUTION_PERMIT"]),
        os.environ["FERX_PUBLIC_EXECUTION_SHA256"],
        spec,
        os.environ["FERX_SOURCE_COMMIT"],
        "VERIFY",
        Path(os.environ["FERX_EVIDENCE_ROOT"]),
    )
    engine = runtime.runtime_engine(os.environ["FERX_RUNTIME_DATABASE_URL"], permit)
    try:
        yield engine
    finally:
        engine.dispose()


@contextmanager
def tenant_connection(engine, tenant):
    with engine.begin() as connection:
        runtime.verify_runtime_connection(connection)
        connection.execute(text("SET LOCAL search_path TO pg_catalog, public, pg_temp"))
        connection.execute(
            text("SELECT pg_catalog.set_config('ferx.tenant_id', :tenant, true)"),
            {"tenant": str(tenant)},
        )
        yield connection


def insert_audit(connection, tenant, event_id, audit_ref):
    connection.execute(
        text("""
        INSERT INTO public.d_audit_events
        (tenant_id,event_id,audit_ref,action,occurred_at,payload_digest,payload)
        VALUES (:tenant,:event,:ref,'COMMON-DEV-PROBE',clock_timestamp(),:digest,'{}'::jsonb)
    """),
        {"tenant": tenant, "event": event_id, "ref": audit_ref, "digest": "0" * 64},
    )


@pytest.mark.skipif(
    not LIVE, reason="NOT_RUN: requires explicit coordinator DEV VERIFY admission"
)
def test_live_role_rls_pool_switch_and_append_only(live_engine):
    a, b = uuid4(), uuid4()
    event_a, event_b = uuid4(), uuid4()
    with tenant_connection(live_engine, a) as connection:
        insert_audit(connection, a, event_a, uuid4())
    with tenant_connection(live_engine, b) as connection:
        insert_audit(connection, b, event_b, uuid4())
        assert (
            connection.execute(
                text("SELECT count(*) FROM public.d_audit_events WHERE event_id=:id"),
                {"id": event_a},
            ).scalar_one()
            == 0
        )
    with live_engine.connect() as connection:
        assert (
            connection.execute(
                text("SELECT count(*) FROM public.d_audit_events")
            ).scalar_one()
            == 0
        )
    with (
        pytest.raises(SQLAlchemyError),
        tenant_connection(live_engine, a) as connection,
    ):
        insert_audit(connection, b, uuid4(), uuid4())
    for action in (
        "UPDATE public.d_audit_events SET action='changed'",
        "DELETE FROM public.d_audit_events",
        "TRUNCATE public.d_audit_events",
        "SET ROLE ferx_business_owner",
        "CREATE TABLE public.forbidden_common_probe (id int)",
        "CREATE TEMP TABLE forbidden_common_probe (id int)",
    ):
        with (
            pytest.raises(SQLAlchemyError),
            tenant_connection(live_engine, a) as connection,
        ):
            connection.execute(text(action))


@pytest.mark.skipif(
    not LIVE, reason="NOT_RUN: requires explicit coordinator DEV VERIFY admission"
)
def test_live_d_audit_and_g_request_rollback_together(live_engine):
    tenant, event_id, audit_ref, key = uuid4(), uuid4(), uuid4(), uuid4()
    with (
        pytest.raises(SQLAlchemyError),
        tenant_connection(live_engine, tenant) as connection,
    ):
        insert_audit(connection, tenant, event_id, audit_ref)
        connection.execute(
            text("""
            INSERT INTO public.g_requests
            (tenant_id,operation,request_key,target,payload_digest,state,receipt,audit_ref)
            VALUES (:tenant,'COMMON-DEV-PROBE',:key,'probe',:digest,'COMMITTED','{}'::jsonb,:ref)
        """),
            {"tenant": tenant, "key": key, "digest": "0" * 64, "ref": audit_ref},
        )
        # Force a late audit failure after both writes; whole transaction must roll back.
        insert_audit(connection, tenant, event_id, uuid4())
    with tenant_connection(live_engine, tenant) as connection:
        assert (
            connection.execute(
                text("SELECT count(*) FROM public.d_audit_events WHERE event_id=:id"),
                {"id": event_id},
            ).scalar_one()
            == 0
        )
        assert (
            connection.execute(
                text("SELECT count(*) FROM public.g_requests WHERE request_key=:key"),
                {"key": key},
            ).scalar_one()
            == 0
        )


@pytest.mark.skipif(
    not LIVE, reason="NOT_RUN: requires explicit coordinator DEV VERIFY admission"
)
def test_live_cross_tenant_audit_fk_and_new_engine_readback(live_engine):
    a, b, event_id, audit_ref = uuid4(), uuid4(), uuid4(), uuid4()
    with tenant_connection(live_engine, a) as connection:
        insert_audit(connection, a, event_id, audit_ref)
    with (
        pytest.raises(SQLAlchemyError),
        tenant_connection(live_engine, b) as connection,
    ):
        connection.execute(
            text("""
            INSERT INTO public.g_requests
            (tenant_id,operation,request_key,target,payload_digest,state,receipt,audit_ref)
            VALUES (:tenant,'COMMON-DEV-PROBE',:key,'probe',:digest,'COMMITTED','{}'::jsonb,:ref)
        """),
            {"tenant": b, "key": uuid4(), "digest": "0" * 64, "ref": audit_ref},
        )
    child = '\nimport hashlib,json,os,pathlib,sys\nfrom sqlalchemy import text\nfrom ferx.bootstrap import p1_runtime as r\ntry:\n b=json.loads(pathlib.Path(os.environ["FERX_TASK_BASELINE"]).read_text())\n p=r.load_execution_permit(pathlib.Path(os.environ["FERX_PUBLIC_EXECUTION_PERMIT"]),\n   os.environ["FERX_PUBLIC_EXECUTION_SHA256"],b["task_records"][b["current_task_id"]],\n   os.environ["FERX_SOURCE_COMMIT"],"VERIFY",pathlib.Path(os.environ["FERX_EVIDENCE_ROOT"]))\n e=r.runtime_engine(os.environ["FERX_RUNTIME_DATABASE_URL"],p)\n with e.begin() as c:\n  r.verify_runtime_connection(c)\n  c.execute(text("SELECT pg_catalog.set_config(\'ferx.tenant_id\',:t,true)"),\n    {"t":os.environ["FERX_VERIFY_READBACK_TENANT"]})\n  count=c.execute(text("SELECT count(*) FROM public.d_audit_events WHERE event_id=:i"),\n    {"i":os.environ["FERX_VERIFY_READBACK_EVENT"]}).scalar_one()\n print(json.dumps({"new_process_readback":count,"pid":os.getpid()}))\n e.dispose()\n sys.exit(0 if count==1 else 2)\nexcept Exception as error:\n print(json.dumps({"error_type":type(error).__name__}))\n sys.exit(3)\n'
    result = subprocess.run(
        [sys.executable, "-c", child],
        capture_output=True,
        text=True,
        check=False,
        env={
            **os.environ,
            "PYTHONPATH": str(ROOT / "src")
            + os.pathsep
            + os.environ.get("PYTHONPATH", ""),
            "FERX_VERIFY_READBACK_TENANT": str(a),
            "FERX_VERIFY_READBACK_EVENT": str(event_id),
        },
        timeout=30,
    )
    assert result.returncode == 0, "new process readback failed (no secrets printed)"
    assert json.loads(result.stdout)["new_process_readback"] == 1


def test_pool_reset_restores_autocommit_even_when_reset_fails():
    cursor = Mock()
    cursor.execute.side_effect = ValueError("synthetic reset failure")
    manager = Mock()
    manager.__enter__ = Mock(return_value=cursor)
    manager.__exit__ = Mock(return_value=False)
    dbapi = SimpleNamespace(autocommit=False, rollback=Mock(), cursor=lambda: manager)
    with pytest.raises(ValueError):
        runtime._clear_session_state(dbapi)
    assert dbapi.autocommit is False


def test_closed_participant_and_cross_tenant_binding_denied(monkeypatch):
    r, session, ctx = unit_runtime(monkeypatch)
    with r.transaction(object()) as tx, pytest.raises(runtime.RuntimeUnavailable):
        tx.require_participant(session, uuid4())
    with pytest.raises(runtime.RuntimeUnavailable):
        tx.require_participant(session, ctx.tenant_id)


def test_default_destructive_downgrade_denied():
    module_path = ROOT / "migrations/versions/0002_d_g_runtime.py"
    spec = importlib.util.spec_from_file_location("ferx_test_migration", module_path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    config = alembic_config()
    buf = io.StringIO()
    config.output_buffer = buf
    with pytest.raises(RuntimeError, match="approved disposable"):
        command.downgrade(config, "0002_d_g_runtime:0001_public_baseline", sql=True)


class CloseFailingSession(DummySession):
    # SYNTHETIC: fault injection after business/commit, never a DB proof.
    def close(self):
        self.closed = True
        self.calls.append("close")
        raise SQLAlchemyError("SYNTHETIC_PRIVATE_DRIVER_DETAIL")


def test_cleanup_error_preserves_original_audit_failure(monkeypatch):
    session = CloseFailingSession()
    r, _, _ = unit_runtime(monkeypatch, session=session)
    original = ValueError("synthetic audit failure")
    with pytest.raises(ValueError) as caught, r.transaction(object()):
        raise original
    assert caught.value is original
    assert "rollback" in session.calls and "commit" not in session.calls
    assert session.calls.count("close") == 1


def test_cleanup_error_preserves_uncertain_commit(monkeypatch):
    session = CloseFailingSession()
    session.commit_fails = True
    r, _, _ = unit_runtime(monkeypatch, session=session)
    with (
        pytest.raises(runtime.CommitUncertain, match="original"),
        r.transaction(object()),
    ):
        pass
    assert session.calls.count("commit") == 1
    assert session.calls.count("close") == 1


def test_cleanup_error_preserves_safe_database_failure(monkeypatch):
    import traceback

    session = CloseFailingSession()
    r, _, _ = unit_runtime(monkeypatch, session=session)
    with pytest.raises(runtime.RuntimeUnavailable) as caught, r.transaction(object()):
        raise SQLAlchemyError("SYNTHETIC_PRIVATE_STATEMENT_DETAIL")
    public_error = "".join(traceback.format_exception(caught.value))
    assert "database transaction failed and rolled back" in str(caught.value)
    assert "SYNTHETIC_PRIVATE_STATEMENT_DETAIL" not in public_error
    assert "SYNTHETIC_PRIVATE_DRIVER_DETAIL" not in public_error
    assert "rollback" in session.calls and "commit" not in session.calls


def test_cleanup_error_after_acknowledged_commit_preserves_commit_status(monkeypatch):
    import traceback

    session = CloseFailingSession()
    r, _, _ = unit_runtime(monkeypatch, session=session)
    with pytest.raises(runtime.RuntimeUnavailable) as caught, r.transaction(object()):
        pass
    assert caught.value.commit_confirmed is True
    assert not isinstance(caught.value, runtime.CommitUncertain)
    assert "original operation and request key" in str(caught.value)
    assert "SYNTHETIC_PRIVATE_DRIVER_DETAIL" not in "".join(
        traceback.format_exception(caught.value)
    )
    assert session.calls.count("commit") == 1
    assert "rollback" not in session.calls
    assert session.calls.count("close") == 1


# SYNTHETIC import-cache fault injection; not PostgreSQL or identity evidence.
def test_transitive_provider_import_outside_fixed_source_is_rejected(
    tmp_path, monkeypatch
):
    for relative in runtime.FIXED_PROVIDER_FILES:
        path = tmp_path / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("synthetic fixed provider")
    hashes = {
        relative: hashlib.sha256((tmp_path / relative).read_bytes()).hexdigest()
        for relative in runtime.FIXED_PROVIDER_FILES
    }
    monkeypatch.setattr(runtime, "FIXED_PROVIDER_FILES", hashes)

    def cached_module(name):
        relative = name.replace(".", "/") + ".py"
        if relative not in hashes:
            relative = name.replace(".", "/") + "/__init__.py"
        file = tmp_path / relative
        if name == "ferx.modules.configuration.models":
            file = tmp_path / "old-cache" / "models.py"
        return SimpleNamespace(
            __file__=str(file),
            PostgresSecurityRepository=Mock(),
            PostgresRepository=Mock(),
        )

    monkeypatch.setattr(runtime.importlib, "import_module", cached_module)
    with pytest.raises(runtime.RuntimeUnavailable, match="outside fixed source"):
        runtime.fixed_provider_factories(tmp_path)


@pytest.mark.skipif(
    os.environ.get("FERX_RUN_FIXED_PROVIDER_CHECKS") != "1",
    reason="requires exported exact D/G provider bytes; no DB or credentials",
)
def test_exact_current_provider_process_loads_sql_null_receipt():
    # Actual fixed Python sources in an isolated process; still no database call.
    source_root = Path(os.environ["FERX_FIXED_PROVIDER_TEST_ROOT"]).resolve()
    script = """
from pathlib import Path
from sqlalchemy.dialects.postgresql.psycopg import dialect
from ferx.bootstrap import p1_runtime as runtime
from ferx.modules.configuration.models import RequestModel
root = Path(__import__("sys").argv[1])
providers = runtime.fixed_provider_factories(root)
assert callable(providers.security) and callable(providers.configuration)
pg = dialect()
receipt_type = RequestModel.__table__.c.receipt.type.dialect_impl(pg)
processor = receipt_type.bind_processor(pg)
assert processor is not None and processor(None) is None
print("FIXED_PROVIDER_AND_SQL_NULL_PASS")
"""
    completed = subprocess.run(
        [sys.executable, "-c", script, str(source_root)],
        env={"PYTHONPATH": str(source_root), "PATH": os.environ.get("PATH", "")},
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    assert completed.stdout.strip() == "FIXED_PROVIDER_AND_SQL_NULL_PASS"


def migration0003():
    spec = importlib.util.spec_from_file_location(
        "ferx_test_0003", ROOT / "migrations/versions/0003_b_c_l_runtime.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_applied_0002_bytes_are_immutable():
    assert (
        hashlib.sha256(
            (ROOT / "migrations/versions/0002_d_g_runtime.py").read_bytes()
        ).hexdigest()
        == "3bc47d0dd37303cf62ff31f91b32d1c8eb77099b34e0aefc010ea414f7a4e1a7"
    )


def test_0003_is_only_successor_and_preserves_prior_data(monkeypatch):
    monkeypatch.setattr(
        runtime, "create_engine", Mock(side_effect=AssertionError("offline DB"))
    )
    sql = sql_upgrade("0002_d_g_runtime")
    assert sql.count("CREATE TABLE public.b_") == 4
    assert sql.count("CREATE TABLE public.c_") == 5
    assert sql.count("CREATE TABLE public.l_") == 5
    assert "CREATE TABLE public.d_" not in sql and "CREATE TABLE public.g_" not in sql
    assert "ALTER TABLE public.d_" not in sql and "ALTER TABLE public.g_" not in sql
    assert "DROP TABLE" not in sql and "TRUNCATE" not in sql
    assert "0003_b_c_l_runtime" in sql and "0002_d_g_runtime" in sql
    assert "create_all" not in sql.lower()
    assert migration0003().INPUT_SOURCES == {
        "B": "30adadc46c1b19ddfe1b8b52463ae216a50455ce",
        "C": "0b4367c429a21385dd895010540bba603d0d2f90",
        "L": "1efce7e22597281a48040c2ee28cc27cdb3f8ff3",
    }


def test_0003_json_nulls_survive_alembic_text_binding():
    sql = sql_upgrade("0002_d_g_runtime")
    for key in (
        "model_version",
        "prompt_version",
        "agent_version",
        "input_tokens",
        "output_tokens",
        "amount",
        "currency",
    ):
        assert f'"{key}":null' in sql
        assert f'"{key}"NULL' not in sql
    assert "'SIMULATED_COMMIT'" not in sql
    assert "cost JSONB NOT NULL CHECK" in sql


def test_0003_idempotency_identity_and_closed_l_publish():
    sql = sql_upgrade("0002_d_g_runtime", "0003_b_c_l_runtime")
    assert sql.count("PRIMARY KEY (tenant_id, operation, idempotency_key)") == 2
    assert "PRIMARY KEY (tenant_id, request_key)" in sql
    assert "request_key VARCHAR" not in sql
    assert "UPDATE (payload_hash" not in sql
    assert "AND state IN ('PENDING','UNKNOWN')" in sql
    assert "execution_environment_ref IS NULL" in sql
    assert "completion_text IS NULL" in sql
    assert "feedback_ref IS NULL" in sql
    assert (
        "external_request_sent BOOLEAN NOT NULL DEFAULT false CHECK (NOT external_request_sent)"
        in sql
    )


def test_0003_approval_and_current_lease_bound_to_original_operation():
    sql = sql_upgrade("0002_d_g_runtime")
    assert "c_approval_exact_binding" in sql and "c_current_lease_fence" in sql
    assert (
        "quantity, revision, bound_digest, approval_state, approval_expires_at)" in sql
    )
    assert "lease_epoch, lease_expires_at, claim_state, intent_state)" in sql
    assert "UNIQUE (tenant_id, operation_id, lease_epoch)" in sql
    assert "state <> 'SUCCEEDED' OR readback_state = 'MATCH'" in sql
    assert "state <> 'FAILED_NOT_SENT' OR (not_sent_evidence_ref IS NOT NULL" in sql
    assert (
        "approval_reusable BOOLEAN NOT NULL DEFAULT false CHECK (NOT approval_reusable)"
        in sql
    )
    assert "DEFERRABLE INITIALLY DEFERRED" in sql


def test_0003_l_text_tenant_pointer_hash_and_immutable_history():
    sql = sql_upgrade("0002_d_g_runtime")
    module = migration0003()
    assert "l_one_profile_per_tenant" in sql
    assert "UNIQUE (tenant_id, revision)" in sql
    assert (
        "REFERENCES public.l_instance_profile_revision (tenant_id, profile_id, revision, canonical_sha256)"
        in sql
    )
    for table in module.TABLE_PRIVILEGES:
        policy = next(
            s for s in module.RLS_SQL if s.startswith(f"CREATE POLICY {table}_")
        )
        assert "USING (tenant_id = NULLIF(" in policy
        assert "WITH CHECK (tenant_id = NULLIF(" in policy
        assert ("::uuid" in policy) is not table.startswith("l_")
        if table.startswith("l_") and table != "l_instance_profile":
            assert table not in module.COLUMN_UPDATES
    assert module.COLUMN_UPDATES["l_instance_profile"] == (
        "revision",
        "canonical_sha256",
    )
    assert "canonical_body->'module_selection' = jsonb_build_object(" in sql
    assert "REFERENCES public.g_versions" not in sql  # not an invented L/G bridge
    assert "REFERENCES public.d_roles" not in sql  # J's opaque B role ref


@pytest.mark.parametrize(
    "table",
    [
        "b_session",
        "b_message",
        "b_run",
        "b_idempotency",
        "c_task",
        "c_operation",
        "c_approval",
        "c_claim",
        "c_idempotency",
        "l_instance_profile_revision",
        "l_instance_profile",
        "l_instance_route",
        "l_instance_term_example",
        "l_publish_request",
    ],
)
def test_0003_exact_role_rls_and_no_table_update_delete(table):
    module = migration0003()
    assert f"ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY" in module.RLS_SQL
    assert f"ALTER TABLE public.{table} FORCE ROW LEVEL SECURITY" in module.RLS_SQL
    assert module.TABLE_PRIVILEGES[table] == runtime.TABLE_PRIVILEGES[table]
    assert (
        f"REVOKE ALL ON public.{table} FROM PUBLIC, ferx_business_runtime"
        in module.GRANTS_SQL
    )
    assert (
        f"GRANT SELECT, INSERT ON public.{table} TO ferx_business_runtime"
        in module.GRANTS_SQL
    )
    assert f"GRANT UPDATE ON public.{table}" not in "\n".join(module.GRANTS_SQL)
    assert f"GRANT DELETE ON public.{table}" not in "\n".join(module.GRANTS_SQL)


def test_0003_disposable_downgrade_only_and_reverse_dependency_order(monkeypatch):
    module = migration0003()
    calls = []
    config = SimpleNamespace(attributes={})
    monkeypatch.setattr(
        module.op, "get_context", lambda: SimpleNamespace(config=config)
    )
    monkeypatch.setattr(module.op, "execute", calls.append)
    with pytest.raises(RuntimeError, match="approved disposable"):
        module.downgrade()
    assert calls == []
    config.attributes["execution_permit"] = runtime.ExecutionPermit(
        SOURCE, "MIGRATION", True
    )
    module.downgrade()
    assert calls[0] == runtime.MIGRATION_ROLE_GUARD_SQL
    assert calls.index("DROP TABLE public.c_claim") < calls.index(
        "DROP TABLE public.c_operation"
    )
    assert calls.index("DROP TABLE public.l_instance_profile") < calls.index(
        "DROP TABLE public.l_instance_profile_revision"
    )
    assert all(
        "DROP TABLE public.d_" not in s and "DROP TABLE public.g_" not in s
        for s in calls
    )


def test_public_schema_column_grant_excess_and_missing_denied():
    # SYNTHETIC ACL/catalog fault injection; not real PostgreSQL evidence.
    class Catalog:
        def __init__(self, extra=False, missing=False):
            self.extra, self.missing = extra, missing

        def execute(self, statement, params):
            sql = str(statement)
            if "count(*)" in sql:
                assert params["expected_count"] == 26
                return SimpleNamespace(scalar_one=lambda: True)
            if "has_table_privilege" in sql:
                name = params["table"].removeprefix("public.")
                return SimpleNamespace(
                    scalar_one=lambda: (
                        params["privilege"] in runtime.TABLE_PRIVILEGES[name]
                    )
                )
            columns = set(runtime.COLUMN_UPDATES[params["name"]])
            if params["name"] == "l_instance_profile":
                if self.extra:
                    columns.add("tenant_id")
                if self.missing:
                    columns.remove("revision")
            return SimpleNamespace(all=lambda: [(c, True) for c in columns])

    runtime.verify_business_schema(Catalog())
    for catalog in (Catalog(extra=True), Catalog(missing=True)):
        with pytest.raises(
            runtime.RuntimeUnavailable, match="column update privileges"
        ):
            runtime.verify_business_schema(catalog)


def insert_0003_probe(connection, tenant):
    """SYNTHETIC fixture data in a real admitted PG transaction, always rollback."""
    ids = {
        name: uuid4()
        for name in (
            "principal",
            "audit",
            "session",
            "message",
            "run",
            "task",
            "operation",
            "approval",
            "claim",
            "intent",
            "profile",
            "b_key",
            "c_key",
        )
    }
    p = {"tenant": tenant, "digest": DIGEST, **ids}
    connection.execute(
        text("""
        INSERT INTO public.d_principals
        (tenant_id,principal_id,create_ref,kind,department_scope,revision,
         identity_revision,policy_revision,revoked)
        VALUES (:tenant,:principal,:principal_text,'USER','[]'::jsonb,1,1,1,false)
    """),
        {**p, "principal_text": str(ids["principal"])},
    )
    connection.execute(
        text("""
        INSERT INTO public.d_audit_events
        (tenant_id,event_id,audit_ref,action,occurred_at,payload_digest,payload)
        VALUES (:tenant,:audit,:audit,'FERX_VERIFY_0003',now(),:digest,'{}'::jsonb)
    """),
        p,
    )
    connection.execute(
        text("""
        INSERT INTO public.b_session
        (tenant_id,session_id,principal_id,mode_at_creation,revision,created_seq,audit_ref)
        VALUES (:tenant,:session,:principal,'AGENT_PLACEHOLDER',3,1,:audit)
    """),
        p,
    )
    connection.execute(
        text("""
        INSERT INTO public.b_message
        (tenant_id,message_id,session_id,source_label,content,trust,effect,revision_after,audit_ref)
        VALUES (:tenant,:message,:session,'USER_TEXT','SYNTHETIC','UNTRUSTED','NONE',2,:audit)
    """),
        p,
    )
    connection.execute(
        text("""
        INSERT INTO public.b_run
        (tenant_id,run_id,session_id,revision_after,run_status,output_origin,data_origin,
         model_connection,versions,usage,cost,ambiguity_status,supervisor_status,review_status,audit_ref)
        VALUES (:tenant,:run,:session,3,'SIMULATED_RECORDED','SIMULATED','SYNTHETIC','NOT_CONNECTED',
         CAST(:versions AS jsonb),CAST(:usage AS jsonb),CAST(:cost AS jsonb),
         'AMBIGUITY_UNRESOLVED','NOT_IN_P1','NOT_IN_P1',:audit)
    """),
        {
            **p,
            "versions": json.dumps(
                {
                    "model_version": None,
                    "prompt_version": None,
                    "agent_version": None,
                    "status": "NOT_CONNECTED",
                    "adapter_key": "SIMULATED_PLACEHOLDER",
                    "route_status": "NOT_IN_P1",
                }
            ),
            "usage": '{"status":"UNKNOWN","input_tokens":null,"output_tokens":null}',
            "cost": '{"status":"UNKNOWN","amount":null,"currency":null}',
        },
    )
    for table, key, operation in (
        ("b_idempotency", "b_key", "start_simulated_run"),
        ("c_idempotency", "c_key", "claim_operation"),
    ):
        connection.execute(
            text(
                f"INSERT INTO public.{table} (tenant_id,operation,idempotency_key,payload_hash,kind,output,audit_ref) "
                "VALUES (:tenant,:op,:key,:digest,'SUCCESS','{}'::jsonb,:audit)"
            ),
            {**p, "op": operation, "key": ids[key]},
        )
    connection.execute(
        text("""
        INSERT INTO public.c_task (tenant_id,task_id,owner_principal_id,flow_key,state,audit_ref)
        VALUES (:tenant,:task,:principal,'fixed.record-only','OPEN',:audit)
    """),
        p,
    )
    connection.execute(
        text("""
        INSERT INTO public.c_operation
        (tenant_id,operation_id,task_id,state,target_ref,action,param_digest,quantity,revision,
         bound_digest,origin_idempotency_key,audit_ref)
        VALUES (:tenant,:operation,:task,'AWAITING_DECISION','SYNTHETIC_TARGET','record',
            :digest,1,1,:digest,:c_key,:audit)
    """),
        p,
    )
    connection.execute(
        text("""
        INSERT INTO public.c_approval
        (tenant_id,operation_id,approval_id,target_ref,action,param_digest,quantity,revision,
         bound_digest,expires_at,state,audit_ref)
        VALUES (:tenant,:operation,:approval,'SYNTHETIC_TARGET','record',:digest,1,1,:digest,
            TIMESTAMPTZ '2099-01-01 00:00:00+00','APPROVED',:audit)
    """),
        p,
    )
    connection.execute(
        text("""
        INSERT INTO public.c_claim
        (tenant_id,operation_id,claim_proof_id,intent_id,holder_id,lease_epoch,lease_expires_at,
         state,intent_state,audit_ref)
        VALUES (:tenant,:operation,:claim,:intent,'SYNTHETIC_HOLDER',1,
            TIMESTAMPTZ '2099-01-01 00:00:00+00','CLAIMED','PERSISTED',:audit)
    """),
        p,
    )
    connection.execute(
        text("""
        UPDATE public.c_operation SET state='CLAIMED',approval_id=:approval,
        approval_state='APPROVED',approval_expires_at=TIMESTAMPTZ '2099-01-01 00:00:00+00',
        claim_proof_id=:claim,claim_state='CLAIMED',holder_id='SYNTHETIC_HOLDER',
        lease_epoch=1,lease_expires_at=TIMESTAMPTZ '2099-01-01 00:00:00+00',
        intent_id=:intent,intent_state='PERSISTED'
        WHERE tenant_id=:tenant AND operation_id=:operation
    """),
        p,
    )
    body = {
        "tenant_id": str(tenant),
        "profile_id": str(ids["profile"]),
        "revision": 1,
        "deployment_class": "SYNTHETIC_DEV",
        "data_origin": "SYNTHETIC",
        "display_name": "SYNTHETIC_SCHEMA_PROBE",
        "mode": "AGENT_PLACEHOLDER",
        "module_selection": {m: "NOT_SELECTED" for m in "ABCDEFGHIJKL"},
        "responsibility_routes": [
            {
                "route_id": "synthetic_route",
                "subject_kind": "synthetic_kind",
                "principal_ref": None,
                "post_ref": None,
                "status": "PENDING_ASSIGNMENT",
            }
        ],
        "term_examples": [
            {
                "term_id": "synthetic_term",
                "source_label": "SYNTHETIC",
                "example_text": "SYNTHETIC",
                "confirmation": "EXAMPLE_UNCONFIRMED",
                "data_origin": "SYNTHETIC",
            }
        ],
    }
    connection.execute(
        text("""
        INSERT INTO public.l_instance_profile_revision
        (tenant_id,profile_id,revision,deployment_class,data_origin,display_name,mode,
         module_a,module_b,module_c,module_d,module_e,module_f,module_g,module_h,module_i,module_j,module_k,module_l,
         effective_enablement,payload_hash,canonical_sha256,canonical_body,committed_at)
        VALUES (:tenant_text,:profile,1,'SYNTHETIC_DEV','SYNTHETIC','SYNTHETIC_SCHEMA_PROBE','AGENT_PLACEHOLDER',
         'NOT_SELECTED','NOT_SELECTED','NOT_SELECTED','NOT_SELECTED','NOT_SELECTED','NOT_SELECTED',
         'NOT_SELECTED','NOT_SELECTED','NOT_SELECTED','NOT_SELECTED','NOT_SELECTED','NOT_SELECTED',
         'NOT_EVALUATED',:digest,:digest,CAST(:body AS jsonb),now())
    """),
        {**p, "tenant_text": str(tenant), "body": json.dumps(body)},
    )
    lp = {**p, "tenant_text": str(tenant), "request_key": "  SYNTHETIC_REQUEST  "}
    connection.execute(
        text("""
        INSERT INTO public.l_instance_profile (tenant_id,profile_id,revision,canonical_sha256)
        VALUES (:tenant_text,:profile,1,:digest)
    """),
        lp,
    )
    connection.execute(
        text("""
        INSERT INTO public.l_instance_route
        (tenant_id,profile_id,revision,route_id,subject_kind,status)
        VALUES (:tenant_text,:profile,1,'synthetic_route','synthetic_kind','PENDING_ASSIGNMENT')
    """),
        lp,
    )
    connection.execute(
        text("""
        INSERT INTO public.l_instance_term_example
        (tenant_id,profile_id,revision,term_id,source_label,example_text,confirmation,data_origin)
        VALUES (:tenant_text,:profile,1,'synthetic_term','SYNTHETIC','SYNTHETIC',
            'EXAMPLE_UNCONFIRMED','SYNTHETIC')
    """),
        lp,
    )
    connection.execute(
        text("""
        INSERT INTO public.l_publish_request (tenant_id,request_key,payload_hash,state)
        VALUES (:tenant_text,:request_key,:digest,'PENDING')
    """),
        lp,
    )
    connection.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
    return p


@pytest.mark.skipif(
    not LIVE, reason="admitted coordinator PG17 VERIFY only; 0003 must be installed"
)
def test_live_0003_fourteen_tables_rls_and_rollback(live_engine):
    # Schema/privilege proof only; does not approve L publish, C approval or real identity.
    tenant, other = uuid4(), uuid4()
    with live_engine.connect() as c:
        transaction = c.begin()
        try:
            runtime.verify_runtime_connection(c)
            runtime.verify_business_schema(c)
            c.execute(
                text("SELECT set_config('ferx.tenant_id',:tenant,true)"),
                {"tenant": str(tenant)},
            )
            insert_0003_probe(c, tenant)
            for name in migration0003().TABLE_PRIVILEGES:
                assert (
                    c.execute(text(f"SELECT count(*) FROM public.{name}")).scalar_one()
                    == 1
                )
            for bound in (str(other), ""):
                c.execute(
                    text("SELECT set_config('ferx.tenant_id',:tenant,true)"),
                    {"tenant": bound},
                )
                for name in migration0003().TABLE_PRIVILEGES:
                    assert (
                        c.execute(
                            text(f"SELECT count(*) FROM public.{name}")
                        ).scalar_one()
                        == 0
                    )
        finally:
            transaction.rollback()
    with tenant_connection(live_engine, tenant) as c:
        for name in migration0003().TABLE_PRIVILEGES:
            assert (
                c.execute(text(f"SELECT count(*) FROM public.{name}")).scalar_one() == 0
            )


@pytest.mark.skipif(
    not LIVE, reason="admitted coordinator PG17 VERIFY only; 0003 must be installed"
)
def test_live_0003_constraints_and_precise_column_denials(live_engine):
    tenant = uuid4()
    with live_engine.connect() as c:
        transaction = c.begin()
        try:
            c.execute(
                text("SELECT set_config('ferx.tenant_id',:tenant,true)"),
                {"tenant": str(tenant)},
            )
            p = insert_0003_probe(c, tenant)
            # Each failed write is isolated in a savepoint, retaining original SQLSTATE.
            failures = (
                (
                    "UPDATE public.l_instance_profile SET profile_id=:different",
                    {"different": uuid4()},
                    "42501",
                ),
                (
                    "UPDATE public.b_idempotency SET payload_hash=:changed",
                    {"changed": "3" * 64},
                    "42501",
                ),
                (
                    "UPDATE public.c_operation SET lease_epoch=2 WHERE operation_id=:operation",
                    p,
                    "23503",
                ),
                (
                    "UPDATE public.c_operation SET state='SUCCEEDED' WHERE operation_id=:operation",
                    p,
                    "23514",
                ),
                (
                    (
                        "INSERT INTO public.b_message (tenant_id,message_id,session_id,source_label,content,trust,effect,revision_after,audit_ref) "
                        "VALUES (:t,:id,:session,'USER_TEXT','SYNTHETIC','UNTRUSTED','NONE',4,:audit)"
                    ),
                    {**p, "t": uuid4(), "id": uuid4()},
                    "42501",
                ),
            )
            for sql, params, state in failures:
                savepoint = c.begin_nested()
                try:
                    with pytest.raises(SQLAlchemyError) as error:
                        c.execute(text(sql), params)
                    assert error.value.orig.sqlstate == state
                finally:
                    savepoint.rollback()
        finally:
            transaction.rollback()


def admitted_spec():
    return {
        **task_spec(),
        "requires_database": True,
        "actual_dev_head": runtime.HEAD,
        "database_admission": {"path": "evidence/admission.json", "sha256": DIGEST},
    }


def admitted_record():
    return {
        "publisher": "FIRST_COORDINATOR",
        "decision": "APPROVED_RESTRICTED_DEV_ACCESS",
        "database": runtime.DATABASE,
        "runtime_role": runtime.RUNTIME,
        "owner_role": runtime.OWNER,
        "current_database_head": runtime.HEAD,
    }


def test_admitted_runtime_reuses_actual_gate(monkeypatch, tmp_path):
    gate = Mock()
    monkeypatch.setattr("scripts.ferx_sandbox.validate_database_admission", gate)
    monkeypatch.setattr(
        "scripts.ferx_sandbox.read_bound_evidence", lambda *args: admitted_record()
    )
    spec = admitted_spec()
    permit = runtime.load_admitted_runtime(spec, SOURCE, tmp_path)
    assert permit.purpose == "RUNTIME" and permit.source_commit == SOURCE
    gate.assert_called_once_with(spec, tmp_path, action="LIVE_RUNTIME")
    with pytest.raises(runtime.RuntimeUnavailable):
        runtime.bound_url(
            "postgresql+psycopg://ferx_business_owner:p@127.0.0.1:15433/ferx_business_dev",
            permit,
            owner=True,
        )


@pytest.mark.parametrize(
    "field,value",
    [
        ("owner_epoch", True),
        ("state", "FROZEN"),
        ("requires_database", 1),
        ("actual_dev_head", "0002_d_g_runtime"),
        ("approved_migration_head", "0002_d_g_runtime"),
        ("task_id", "P1-D-M1-01"),
        ("base_commit", "0" * 40),
    ],
)
def test_admitted_runtime_denies_stale_or_foreign_task(tmp_path, field, value):
    spec = admitted_spec()
    spec[field] = value
    with pytest.raises(runtime.RuntimeUnavailable):
        runtime.load_admitted_runtime(spec, SOURCE, tmp_path)


@pytest.mark.parametrize("fault", ["raw_log", "head", "role", "decision"])
def test_admitted_runtime_denies_missing_evidence(monkeypatch, tmp_path, fault):
    record = admitted_record()
    if fault != "raw_log":
        key = {
            "head": "current_database_head",
            "role": "runtime_role",
            "decision": "decision",
        }[fault]
        record[key] = "INVALID"
    gate = Mock(
        side_effect=ValueError("missing raw log") if fault == "raw_log" else None
    )
    monkeypatch.setattr("scripts.ferx_sandbox.validate_database_admission", gate)
    monkeypatch.setattr(
        "scripts.ferx_sandbox.read_bound_evidence", lambda *args: record
    )
    with pytest.raises(runtime.RuntimeUnavailable):
        runtime.load_admitted_runtime(admitted_spec(), SOURCE, tmp_path)


# These probes use actual PG and the fixed D/G repositories, with an explicitly
# synthetic identity fixture. They do not validate a maintained issuer, L realm,
# C approval, or an A/E consumer and cannot approve COMMON-M1-ASSEMBLY.
ASSEMBLY_LIVE = os.environ.get("FERX_RUN_LIVE_ASSEMBLY_TESTS") == "1"


class SyntheticAssemblyIdentity:
    def verify(self, material):
        if type(material) is not runtime.AuthenticatedTenant:
            raise runtime.RuntimeUnavailable("synthetic DEV identity required")
        return material


@pytest.fixture
def admitted_assembly():
    from sqlalchemy.orm import sessionmaker

    import ferx.modules

    source_root = Path(os.environ["FERX_FIXED_PROVIDER_ROOT"]).resolve()
    ferx.modules.__path__ = [str(source_root / "ferx/modules"), *ferx.modules.__path__]
    baseline = json.loads(Path("BASELINE.json").read_text())
    spec = baseline["task_records"][baseline["current_task_id"]]
    permit = runtime.load_admitted_runtime(
        spec,
        os.environ["FERX_SOURCE_COMMIT"],
        Path(os.environ["FERX_DEV_EVIDENCE_ROOT"]),
    )
    providers = runtime.fixed_provider_factories(source_root)
    access = json.loads(Path(os.environ["FERX_DEV_RUNTIME_ACCESS"]).read_text())
    engine = runtime.runtime_engine(access["database_url"], permit)
    app = runtime.P1Runtime(
        permit,
        sessionmaker(bind=engine, expire_on_commit=False),
        SyntheticAssemblyIdentity(),
        providers,
    )
    try:
        yield app, engine
    finally:
        engine.dispose()


def shared_probe_records(tenant, principal):
    from datetime import UTC, datetime

    from ferx.modules.configuration.types import Receipt, RequestRecord

    # Fixed providers can be loaded from separate source roots.
    # isort: split
    from ferx.modules.security.management import (
        AuditEvent,
        AuditRecord,
        canonical_digest,
    )

    event = AuditEvent(
        event_id=uuid4(),
        event_type="g.module.state.change",
        tenant_id=tenant,
        entity_id=None,
        occurred_at=datetime.now(UTC),
        schema_version="d.audit.v1-proposed",
        trace_id=uuid4(),
        correlation_id=uuid4(),
        actor_id=principal,
        action="set_module_state",
        result="RECORDED",
        payload={},
    )
    audit = AuditRecord(
        audit_ref=uuid4(),
        event=event,
        payload_digest=canonical_digest(event.model_dump(mode="json")),
    )
    key = uuid4()
    receipt = Receipt(
        request_key=key,
        operation="set_module_state",
        target="module:A",
        config_id=None,
        version_id=None,
        committed_revision=1,
        audit_ref=audit.audit_ref,
        durability="CONFIRMED",
    )
    request = RequestRecord(
        tenant_id=tenant,
        operation="set_module_state",
        request_key=key,
        target="module:A",
        payload_digest="0" * 64,
        state="COMMITTED",
        receipt=receipt,
    )
    return audit, request


@pytest.mark.skipif(
    not ASSEMBLY_LIVE, reason="NOT_RUN: exact author runtime admission required"
)
def test_live_admitted_fixed_shared_commit_and_new_process(admitted_assembly):
    app, _engine = admitted_assembly
    tenant, principal = uuid4(), uuid4()
    identity = runtime.AuthenticatedTenant(tenant, principal)
    audit, request = shared_probe_records(tenant, principal)
    with app.transaction(identity) as tx:
        tx.require_participant(tx.participant_session, tenant)
        assert (
            tx.security_repository.session
            is tx.repository.session
            is tx.participant_session
        )
        tx.security_repository.add_audit(audit)
        tx.repository.append_request(request)
    with app.transaction(identity) as tx:
        recovered = tx.repository.request(request.operation, request.request_key)
        assert recovered == request
        assert tx.security_repository.get_audit(audit.event.event_id) == audit
    with app.transaction(runtime.AuthenticatedTenant(uuid4(), uuid4())) as tx:
        assert tx.repository.request(request.operation, request.request_key) is None
        assert tx.security_repository.get_audit(audit.event.event_id) is None

    child = """
import json,os,pathlib,sys
from uuid import UUID
import ferx.modules
from sqlalchemy.orm import sessionmaker
from ferx.bootstrap import p1_runtime as r
try:
 root=pathlib.Path(os.environ['FERX_FIXED_PROVIDER_ROOT'])
 ferx.modules.__path__ = [str(root/'ferx/modules'), *ferx.modules.__path__]
 b=json.loads(pathlib.Path('BASELINE.json').read_text())
 p=r.load_admitted_runtime(b['task_records'][b['current_task_id']],
  os.environ['FERX_SOURCE_COMMIT'],pathlib.Path(os.environ['FERX_DEV_EVIDENCE_ROOT']))
 access=json.loads(pathlib.Path(os.environ['FERX_DEV_RUNTIME_ACCESS']).read_text())
 engine=r.runtime_engine(access['database_url'],p)
 class Fixture:
  def verify(self,x):return x
 app=r.P1Runtime(p,sessionmaker(bind=engine),Fixture(),r.fixed_provider_factories(root))
 identity=r.AuthenticatedTenant(UUID(os.environ['FERX_READBACK_TENANT']),UUID(os.environ['FERX_READBACK_PRINCIPAL']))
 with app.transaction(identity) as tx:
  request=tx.repository.request('set_module_state',UUID(os.environ['FERX_READBACK_KEY']))
  audit=tx.security_repository.get_audit(UUID(os.environ['FERX_READBACK_EVENT']))
  good=request is not None and audit is not None and request.receipt.audit_ref==audit.audit_ref
 engine.dispose()
 print(json.dumps({'fixed_provider_new_process_readback':good,'pid':os.getpid()}))
 sys.exit(0 if good else 2)
except Exception as error:
 print(json.dumps({'error_type':type(error).__name__}))
 sys.exit(3)
"""
    result = subprocess.run(
        [sys.executable, "-c", child],
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
        env={
            **os.environ,
            "FERX_READBACK_TENANT": str(tenant),
            "FERX_READBACK_PRINCIPAL": str(principal),
            "FERX_READBACK_KEY": str(request.request_key),
            "FERX_READBACK_EVENT": str(audit.event.event_id),
        },
    )
    assert result.returncode == 0, (
        "fixed provider child failed; credentials not printed"
    )
    assert json.loads(result.stdout)["fixed_provider_new_process_readback"] is True
    assert json.loads(result.stdout)["pid"] != os.getpid()


@pytest.mark.skipif(
    not ASSEMBLY_LIVE, reason="NOT_RUN: exact author runtime admission required"
)
def test_live_admitted_fixed_shared_late_audit_failure_rolls_back(admitted_assembly):
    app, _engine = admitted_assembly
    tenant, principal = uuid4(), uuid4()
    identity = runtime.AuthenticatedTenant(tenant, principal)
    audit, request = shared_probe_records(tenant, principal)
    with pytest.raises(runtime.RuntimeUnavailable), app.transaction(identity) as tx:
        tx.security_repository.add_audit(audit)
        tx.repository.append_request(request)
        tx.security_repository.add_audit(audit)  # late duplicate audit PK
    with app.transaction(identity) as tx:
        assert tx.security_repository.get_audit(audit.event.event_id) is None
        assert tx.repository.request(request.operation, request.request_key) is None


@pytest.mark.skipif(
    not ASSEMBLY_LIVE, reason="NOT_RUN: exact author runtime admission required"
)
def test_live_admitted_pool_poison_cleared_and_participant_fenced(admitted_assembly):
    app, engine = admitted_assembly
    poison, identity = uuid4(), runtime.AuthenticatedTenant(uuid4(), uuid4())
    with engine.connect() as connection:
        connection.execute(
            text("SELECT pg_catalog.set_config('ferx.tenant_id',:t,false)"),
            {"t": str(poison)},
        )
        connection.commit()
        pid = connection.execute(text("SELECT pg_backend_pid()")).scalar_one()
    with app.transaction(identity) as tx:
        assert (
            tx.participant_session.execute(text("SELECT pg_backend_pid()")).scalar_one()
            == pid
        )
        assert tx.participant_session.execute(
            text("SELECT current_setting('ferx.tenant_id')")
        ).scalar_one() == str(identity.tenant_id)
        with pytest.raises(runtime.RuntimeUnavailable):
            tx.require_participant(tx.participant_session, poison)
        with pytest.raises(runtime.RuntimeUnavailable):
            tx.require_participant(object(), identity.tenant_id)
    with pytest.raises(runtime.RuntimeUnavailable):
        tx.require_participant(tx.participant_session, identity.tenant_id)
    with engine.connect() as connection:
        assert connection.execute(
            text("SELECT current_setting('ferx.tenant_id',true)")
        ).scalar_one() in ("", None)


@pytest.mark.skipif(
    not ASSEMBLY_LIVE, reason="NOT_RUN: exact author runtime admission required"
)
def test_live_admitted_module_disabled_same_d_audit(admitted_assembly):
    from ferx.modules.configuration.types import ModuleState

    app, _engine = admitted_assembly
    tenant, principal = uuid4(), uuid4()
    identity = runtime.AuthenticatedTenant(tenant, principal)
    audit, request = shared_probe_records(tenant, principal)
    with app.transaction(identity) as tx:
        tx.security_repository.add_audit(audit)
        tx.repository.save_module_state(
            ModuleState(
                tenant_id=tenant,
                module_id="A",
                state="DISABLED",
                revision=1,
                manifest_version="a.manifest.v1",
            )
        )
        tx.repository.append_request(request)
    with app.transaction(identity) as tx:
        assert tx.repository.module_state("A").state == "DISABLED"
        assert (
            tx.repository.request(
                request.operation, request.request_key
            ).receipt.audit_ref
            == audit.audit_ref
        )
        assert tx.security_repository.get_audit(audit.event.event_id) == audit
    # State storage is real; an A/E consumer is deliberately not substituted.


def test_public_application_missing_authority_fails_before_engine(monkeypatch):
    engine = Mock()
    monkeypatch.setattr(runtime, "runtime_engine", engine)
    with pytest.raises(runtime.RuntimeUnavailable, match="providers required"):
        runtime.admitted_dev_applications(
            "unavailable",
            runtime.ExecutionPermit(SOURCE, "RUNTIME"),
            ROOT,
            issuer_policy=None,
            public_key=None,
            realm=None,
            revocations=None,
            permissions=None,
            catalog=None,
        )
    engine.assert_not_called()


@pytest.fixture
def admitted_applications():
    """Real fixed D/G apps + maintained RS256/PG; C/L/permissions are explicit fixtures."""
    from datetime import UTC, datetime, timedelta

    import jwt
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from pydantic import SecretStr

    import ferx.modules

    root = Path(os.environ["FERX_FIXED_PROVIDER_ROOT"]).resolve()
    ferx.modules.__path__ = [str(root / "ferx/modules"), *ferx.modules.__path__]
    modules = runtime.fixed_provider_modules(root)
    support = Path("/output/COMMON-APPLICATIONS-20261009/inputs/G/test_application.py")
    assert (
        hashlib.sha256(support.read_bytes()).hexdigest()
        == "0f0ac115f54deb9062881299837e3efd23e334f769728c826b7f792a245fc47e"
    )
    module_spec = importlib.util.spec_from_file_location(
        "fixed_g_test_support", support
    )
    fixture = importlib.util.module_from_spec(module_spec)
    module_spec.loader.exec_module(fixture)
    ports = fixture.Providers()
    g_types = modules["ferx.modules.configuration.types"]
    now = datetime.now(UTC)
    ports.context = g_types.replaced(
        ports.context,
        tenant_id=uuid4(),
        principal_id=uuid4(),
        verified_at=now - timedelta(seconds=2),
        expires_at=now + timedelta(minutes=5),
    )
    ports.snapshots = {
        k: g_types.replaced(v, tenant_id=ports.context.tenant_id)
        for k, v in ports.snapshots.items()
    }
    authorize = ports.authorize

    def current_permission_fixture(context, *args):
        ports.context = context
        return authorize(context, *args)

    ports.authorize = current_permission_fixture
    subject = "synthetic.public." + ports.context.principal_id.hex
    d_identity = modules["ferx.modules.security.identity"]
    directory = modules["ferx.modules.security.identity_directory"]
    d_models = modules["ferx.modules.security.management"]
    d_postgres = modules["ferx.modules.security.postgres"]

    class SyntheticRealmAndRevocations:
        revoked = False

        def read_binding(self, issuer, requested):
            if issuer != "ferx.synthetic.dev" or requested != subject:
                return None
            return directory.TrustedRealmBinding(
                tenant_id=ports.context.tenant_id,
                tenant_active=True,
                instance_binding_confirmed=True,
            )

        def token_revoked(self, issuer, token_ref):
            return self.revoked

    realm = SyntheticRealmAndRevocations()
    policy = d_identity.IssuerPolicy(
        policy_ref="dev.public.assembly.v1",
        issuer="ferx.synthetic.dev",
        audience="ferx.dev",
        max_lifetime_seconds=300,
        test_issuer=True,
        environment="DEV",
    )
    private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    public = (
        private.public_key()
        .public_bytes(
            serialization.Encoding.PEM,
            serialization.PublicFormat.SubjectPublicKeyInfo,
        )
        .decode()
    )
    baseline = json.loads(Path("BASELINE.json").read_text())
    spec = baseline["task_records"][baseline["current_task_id"]]
    permit = runtime.load_admitted_runtime(
        spec,
        os.environ["FERX_SOURCE_COMMIT"],
        Path(os.environ["FERX_DEV_EVIDENCE_ROOT"]),
    )
    access = json.loads(Path(os.environ["FERX_DEV_RUNTIME_ACCESS"]).read_text())
    composed = []

    def compose(**extra):
        kwargs = {
            "issuer_policy": policy,
            "public_key": SecretStr(public),
            "realm": realm,
            "revocations": realm,
            "permissions": ports,
            "catalog": ports,
            "values": ports,
        }
        kwargs.update(extra)
        result = runtime.admitted_dev_applications(
            access["database_url"],
            permit,
            root,
            **kwargs,
        )
        composed.append(result)
        return result

    ports.compose = compose
    apps = compose()
    with apps.sessions() as session, session.begin():
        session.execute(
            text("SELECT set_config('ferx.tenant_id', :tenant, true)"),
            {"tenant": str(ports.context.tenant_id)},
        )
        d_postgres.PostgresSecurityRepository(
            session, ports.context.tenant_id
        ).save_principal(
            d_models.PrincipalRecord(
                tenant_id=ports.context.tenant_id,
                principal_id=ports.context.principal_id,
                create_ref=subject,
                principal_kind="USER",
                issuer=policy.issuer,
                subject=subject,
                department_scope=[],
                role_ids=[],
                revision=1,
                identity_revision=2,
                policy_revision=3,
                revoked=False,
            )
        )
    token = jwt.encode(
        {
            "iss": policy.issuer,
            "aud": policy.audience,
            "sub": subject,
            "iat": int(now.timestamp()) - 2,
            "nbf": int(now.timestamp()) - 2,
            "exp": int(now.timestamp()) + 90,
            "jti": "synthetic." + uuid4().hex,
            "irv": 2,
        },
        private,
        algorithm="RS256",
    )
    credentials = {
        "authentication_material": token,
        "issuer_audience_policy_ref": policy.policy_ref,
    }

    def request():
        return {**fixture.stage_request(ports), **credentials}

    def runtime_request():
        return {**fixture.runtime(), **credentials}

    uow = modules["ferx.modules.configuration.postgres"].PostgresUnitOfWork(
        apps.sessions
    )
    try:
        yield apps, ports, realm, request, runtime_request, uow
    finally:
        for app in composed:
            app.engine.dispose()


@pytest.mark.skipif(
    not ASSEMBLY_LIVE,
    reason="NOT_RUN: accurate admitted application DEV invocation required",
)
def test_live_public_application_identity_mutation_audit_and_replay(
    admitted_applications,
):
    apps, ports, _, request, _, uow = admitted_applications
    raw = request()
    result = apps.configuration.stage_configuration(raw)
    assert hasattr(result, "data"), result.model_dump_json()
    receipt = result.data["receipt"]
    replay = apps.configuration.stage_configuration(raw)
    assert replay.data["replayed"] and replay.data["receipt"] == receipt
    assert result.data_kind == "SYNTHETIC" and result.runtime_authorization is False
    with uow.open(ports.context) as tx:
        config = tx.repository.configuration(UUID(receipt["config_id"]))
        assert config is not None and config.revision == 1
        audit = tx.participant_session.execute(
            text("SELECT action,payload FROM d_audit_events WHERE audit_ref=:a"),
            {"a": UUID(receipt["audit_ref"])},
        ).one()
        assert audit.action == "stage_configuration"
        assert audit.payload["actor_id"] == str(ports.context.principal_id)
        assert len(audit.payload["payload"]["parameter_digest"]) == 64
        assert tx.repository.request(
            "stage_configuration", UUID(raw["idempotency_key"])
        ).receipt.audit_ref == UUID(receipt["audit_ref"])


@pytest.mark.skipif(
    not ASSEMBLY_LIVE,
    reason="NOT_RUN: accurate admitted application DEV invocation required",
)
def test_live_public_audit_fence_rolls_back_application_writes(admitted_applications):
    apps, ports, _, request, _, uow = admitted_applications

    class WrongTenantParticipant:
        def append(self, tx, event):
            return apps.audit.append(
                tx, event.model_copy(update={"tenant_id": uuid4()})
            )

    apps.configuration._audit = WrongTenantParticipant()
    raw = request()
    assert apps.configuration.stage_configuration(raw).code == "AUDIT_UNAVAILABLE"
    with uow.open(ports.context) as tx:
        assert tx.repository.configuration_by_key("A", "settings") is None
        assert (
            tx.repository.request("stage_configuration", UUID(raw["idempotency_key"]))
            is None
        )
        assert (
            tx.participant_session.execute(
                text("SELECT count(*) FROM g_versions")
            ).scalar_one()
            == 0
        )


@pytest.mark.skipif(
    not ASSEMBLY_LIVE,
    reason="NOT_RUN: accurate admitted application DEV invocation required",
)
def test_live_public_missing_l_and_c_closed_without_writes(admitted_applications):
    apps, ports, _, request, _, uow = admitted_applications
    apps.configuration._values = None
    assert (
        apps.configuration.stage_configuration(request()).code
        == "DEPENDENCY_UNAVAILABLE"
    )
    apps.configuration._values = ports
    ports.mode, ports.reason = "REQUIRED", None
    assert apps.configuration.stage_configuration(request()).code == "APPROVAL_REQUIRED"
    with uow.open(ports.context) as tx:
        assert tx.repository.configuration_by_key("A", "settings") is None


@pytest.mark.skipif(
    not ASSEMBLY_LIVE,
    reason="NOT_RUN: accurate admitted application DEV invocation required",
)
def test_live_public_current_revocation_and_admission_close(
    admitted_applications, monkeypatch
):
    apps, _, realm, request, _, _ = admitted_applications
    realm.revoked = True
    assert (
        apps.configuration.stage_configuration(request()).code
        == "DEPENDENCY_UNAVAILABLE"
    )
    realm.revoked = False
    monkeypatch.setenv("FERX_DEV_TASK_CONTEXT", "{}")
    assert (
        apps.configuration.stage_configuration(request()).code
        == "DEPENDENCY_UNAVAILABLE"
    )


@pytest.mark.skipif(
    not ASSEMBLY_LIVE,
    reason="NOT_RUN: accurate admitted application DEV invocation required",
)
def test_live_public_off_at_actual_dispatch_boundary(admitted_applications):
    apps, _, _, _, request, _ = admitted_applications
    calls = []
    result = apps.configuration.dispatch_for_admitted_dev(
        request(),
        lambda snapshot: calls.append(snapshot),
    )
    assert result.code == "MODULE_DISABLED" and not calls


FIXED_INPUTS = bool(os.environ.get("FERX_FIXED_PROVIDER_ROOT"))
fixed_inputs = pytest.mark.skipif(
    not FIXED_INPUTS, reason="NOT_RUN: exact readonly D/G/A/L/F input required"
)


def readonly_root():
    import ferx.modules

    root = Path(os.environ["FERX_FIXED_PROVIDER_ROOT"]).resolve()
    ferx.modules.__path__ = [str(root / "ferx/modules"), *ferx.modules.__path__]
    return root


@fixed_inputs
def test_current_catalog_retains_owner_and_registers_finite_consumers():
    root = readonly_root()
    modules = runtime.fixed_provider_modules(root)
    types = modules["ferx.modules.configuration.types"]
    path = Path("/output/COMMON-APPLICATIONS-20261009/inputs/G/test_application.py")
    assert (
        hashlib.sha256(path.read_bytes()).hexdigest()
        == "0f0ac115f54deb9062881299837e3efd23e334f769728c826b7f792a245fc47e"
    )
    spec = importlib.util.spec_from_file_location("bounded_g_catalog_fixture", path)
    fixture = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(fixture)
    owner = fixture.Providers()
    connector = uuid4()
    schema = types.replaced(
        fixture.schema(), module_id="E", config_key="connector." + str(connector)
    )
    catalog = runtime.RegisteredConsumerCatalog(root, owner, {connector: schema})
    assert catalog.schema("A", "settings", "1.0") == fixture.schema()
    assert catalog.schema("L", "instance.profile", "l.instance.profile.m1-proposed")
    assert catalog.schema("L", "instance.profile", "old") is None
    assert catalog.schema("E", "connector." + str(connector), "1.0") == schema
    assert catalog.schema("E", "connector." + str(uuid4()), "1.0") is None
    assert catalog.schema("E", "connector.*", "1.0") is None
    owner.schemas[("A", "settings", "1.0")] = types.replaced(
        fixture.schema(), module_id="E"
    )
    with pytest.raises(runtime.RuntimeUnavailable, match="binding"):
        catalog.schema("A", "settings", "1.0")


@fixed_inputs
def test_readonly_a_and_l_require_exact_bytes_and_import_origins(tmp_path):
    import shutil

    root = readonly_root()
    for group in ("A", "L", "F"):
        assert runtime.fixed_readonly_modules(root, group)
    candidate = tmp_path / "inputs"
    shutil.copytree(root, candidate)
    path = candidate / "ferx/modules/instances/provider_ports.py"
    path.chmod(0o644)
    path.write_bytes(path.read_bytes() + b"\n# wrong source\n")
    with pytest.raises(runtime.RuntimeUnavailable, match="bytes differ"):
        runtime.fixed_readonly_modules(candidate, "L")
    path.write_bytes((root / "ferx/modules/instances/provider_ports.py").read_bytes())
    with pytest.raises(runtime.RuntimeUnavailable, match="outside fixed source"):
        runtime.fixed_readonly_modules(candidate, "L")


@pytest.fixture
def asset_reference_fixture():
    """Actual fixed A public service; all authority/storage fixtures are SYNTHETIC."""
    from dataclasses import replace

    root = readonly_root()
    a = runtime.fixed_readonly_modules(root, "A")["ferx.modules.data.service"]
    tenant, principal, asset = uuid4(), uuid4(), uuid4()
    context = SimpleNamespace(
        tenant_id=tenant, principal_id=principal, identity_revision=2, policy_revision=3
    )
    identity = SimpleNamespace(decision="VERIFIED", trusted_context=context)
    decision = SimpleNamespace(
        decision="ALLOW",
        runtime_authorization=True,
        tenant_id=tenant,
        principal_id=principal,
        allowed_fields=("asset_id", "revision"),
    )
    d = SimpleNamespace(
        verify_identity=Mock(return_value=identity), decide=Mock(return_value=decision)
    )
    metadata = {
        "tenant_id": str(tenant),
        "is_current": True,
        "version_id": str(uuid4()),
        "configuration_revision": 1,
        "schema_version": "l.instance.profile.m1-proposed",
        "reference": {
            "values_ref": str(uuid4()),
            "values_revision": 1,
            "payload_digest": "1" * 64,
        },
    }
    g = SimpleNamespace(
        module_state=Mock(return_value=SimpleNamespace(data={"state": "ENABLED"})),
        read=Mock(return_value=SimpleNamespace(data=metadata)),
    )
    packet = {
        "current": True,
        "tenant_id": str(tenant),
        "values": {"module_selection": {"A": "SELECTED"}},
    }
    l = SimpleNamespace(
        read=Mock(return_value=packet),
        current_reference=Mock(return_value=metadata["reference"]),
    )
    record = a.KnownAssetRecord(
        str(asset),
        str(tenant),
        str(uuid4()),
        revision=4,
        origin_reference="SECRET_BODY_MUST_NOT_ESCAPE",
    )
    service = a.DataModuleService(
        d_available=True,
        g_available=True,
        g_module_enabled=True,
        l_available=True,
        l_configured_tenants={str(tenant)},
        d_auth_decision="ALLOW",
        known_assets={str(asset): record},
    )
    owner = runtime.AssetReferencePort(
        root,
        service,
        SimpleNamespace(bind=lambda x: d),
        SimpleNamespace(bind=lambda x: g),
        l,
    )
    return (
        owner.bind({"fixture": "SYNTHETIC"}),
        tenant,
        asset,
        record,
        d,
        g,
        l,
        metadata,
        packet,
        identity,
        decision,
        replace,
    )


@fixed_inputs
def test_a_reference_observation_is_redacted_revision_bound_and_not_permission(
    asset_reference_fixture,
):
    bound, tenant, asset, _, d, _, _, _, _, _, _, _ = asset_reference_fixture
    record = bound.resolve(str(asset), tenant_id=tenant, expected_revision=4)
    assert record.asset_id == asset and record.revision == 4
    assert record.provider_source == runtime.PROVIDER_SOURCES["A"]
    assert record.runtime_authorization is False
    assert bound.current_revision(str(asset)) == "4"
    assert "SECRET_BODY" not in repr(record)
    assert d.decide.call_count == 4


@fixed_inputs
@pytest.mark.parametrize(
    "fault",
    [
        "tenant",
        "opaque_ref",
        "revision_bool",
        "revision_stale",
        "a_tenant",
        "a_revision",
        "identity",
        "permission",
        "permission_fields",
        "module",
        "profile_tenant",
        "profile_selection",
        "identity_race",
        "permission_race",
        "module_race",
        "pointer_race",
    ],
)
def test_a_reference_closes_each_boundary(asset_reference_fixture, fault):
    bound, tenant, asset, record, d, g, _l, metadata, packet, identity, decision, _ = (
        asset_reference_fixture
    )
    args = {"tenant_id": tenant, "expected_revision": 4}
    reference = str(asset)
    if fault == "tenant":
        args["tenant_id"] = uuid4()
    if fault == "opaque_ref":
        reference = "synthetic-private-asset"
    if fault == "revision_bool":
        args["expected_revision"] = True
    if fault == "revision_stale":
        args["expected_revision"] = 3
    if fault == "a_tenant":
        record.tenant_id = str(uuid4())
    if fault == "a_revision":
        record.revision = True
    if fault == "identity":
        identity.decision = "INVALID"
    if fault == "permission":
        decision.runtime_authorization = False
    if fault == "permission_fields":
        decision.allowed_fields = ()
    if fault == "module":
        g.module_state.return_value = SimpleNamespace(data={"state": "OFF"})
    if fault == "profile_tenant":
        packet["tenant_id"] = str(uuid4())
    if fault == "profile_selection":
        packet["values"]["module_selection"]["A"] = "NOT_SELECTED"
    if fault == "identity_race":
        d.verify_identity.side_effect = [
            identity,
            SimpleNamespace(decision="INVALID", trusted_context=None),
        ]
    if fault == "permission_race":
        d.decide.side_effect = [
            decision,
            SimpleNamespace(decision="DENY", runtime_authorization=False),
        ]
    if fault == "module_race":
        g.module_state.side_effect = [
            SimpleNamespace(data={"state": "ENABLED"})
        ] * 2 + [SimpleNamespace(data={"state": "OFF"})]
    if fault == "pointer_race":
        g.read.side_effect = [
            SimpleNamespace(data=metadata),
            SimpleNamespace(data={**metadata, "version_id": str(uuid4())}),
        ]
    with pytest.raises(
        runtime.RuntimeUnavailable, match="current A object reference unavailable"
    ):
        bound.resolve(reference, **args)


@pytest.mark.skipif(
    not ASSEMBLY_LIVE, reason="NOT_RUN: accurate COMMON DEV invocation required"
)
def test_live_common_composed_d_runtime_permission_and_consumer_audit(
    admitted_applications,
):
    apps, ports, realm, request, _, _uow = admitted_applications
    modules = runtime.fixed_provider_modules(readonly_root())
    dtypes = modules["ferx.modules.security.types"]
    dm = modules["ferx.modules.security.management"]
    dc = modules["ferx.modules.security.consumer_ports"]
    dp = modules["ferx.modules.security.policy_source"]
    credentials = {
        key: request()[key]
        for key in ("authentication_material", "issuer_audience_policy_ref")
    }
    context = apps.security_ports.bind(credentials).verify_identity().trusted_context
    object_id, role_id = uuid4(), uuid4()
    resource = dtypes.ResourceRef(
        object_type="integration.connector", object_id=object_id
    )
    resolved = dtypes.ResolvedResource(
        resource_ref=resource,
        owner_tenant_id=context.tenant_id,
        owner_department_id=None,
        resource_revision=1,
        visible=True,
        visible_fields=["connector_record"],
    )

    class Owner:
        def resolve(self, tenant_id, ref):
            assert tenant_id == context.tenant_id and ref == resource
            return resolved

        def resolve_reference(self, tenant_id, current, ref):
            assert tenant_id == current.tenant_id == context.tenant_id
            assert ref == "integration.connector/" + str(object_id)
            return dc.ConsumerResourceBinding(
                resource_ref=ref, resource=resource, resource_revision=1
            )

    class Vocabulary:
        def read_actions(self):
            return dp.VocabularySnapshot(
                revision=1,
                actions=[
                    {
                        "object_type": "integration.connector",
                        "action": "integration.read",
                        "effect": "READ",
                        "fields": ["connector_record"],
                    }
                ],
            )

    owner = Owner()

    class SyntheticEvidenceAuthority:
        def authorize_evidence(self, current, operation, entity_id, digest):
            return modules["ferx.modules.security.application"].EvidencePermit(
                decision="ALLOW",
                data_kind="SYNTHETIC",
                tenant_id=current.tenant_id,
                principal_id=current.principal_id,
                operation=operation,
                entity_id=entity_id,
                payload_digest=digest,
                identity_revision=current.identity_revision,
                policy_revision=current.policy_revision,
                object_binding_verified=True,
                approval_reference_verified=True,
            )

    composed = ports.compose(
        resource_owners=owner,
        vocabulary=Vocabulary(),
        consumer_resources=owner,
        evidence=SyntheticEvidenceAuthority(),
    )
    duow = modules["ferx.modules.security.postgres"].PostgresSecurityUnitOfWork(
        composed.sessions
    )
    with duow.open(context) as tx:
        tx.repository.save_role(
            dm.RoleRecord(
                tenant_id=context.tenant_id,
                role_id=role_id,
                create_ref="synthetic.common.consumer." + role_id.hex,
                revision=1,
                revoked=False,
                grants=[
                    dtypes.ExactGrant(
                        principal_id=context.principal_id,
                        vocabulary_revision=1,
                        tenant_id=context.tenant_id,
                        department_id=None,
                        resource_ref=resource,
                        action="integration.read",
                        fields=["connector_record"],
                        identity_revision=context.identity_revision,
                        policy_revision=context.policy_revision,
                        resource_revision=1,
                    )
                ],
            )
        )
        principal = tx.repository.get_principal(context.principal_id)
        tx.repository.save_principal(
            dm.copy_validated(principal, revision=2, role_ids=[role_id])
        )
    bound = composed.security_ports.bind(credentials)
    result = bound.decide(
        "integration.read",
        "integration.connector/" + str(object_id),
        ["connector_record"],
    )
    assert result.decision == "ALLOW" and result.runtime_authorization is True
    assert (
        result.authorization_scope == "RESTRICTED_DEV"
        and result.authorized_task_id == runtime.TASK_ID
    )
    audit = dm.AuditEvent(
        event_id=uuid4(),
        event_type="integration.attempt",
        tenant_id=context.tenant_id,
        entity_id=object_id,
        occurred_at=context.verified_at,
        schema_version="d.audit.v1-proposed",
        trace_id=context.trace_id,
        correlation_id=uuid4(),
        actor_id=context.principal_id,
        action="integration.read",
        result="RECORDED",
        payload={},
    )
    with pytest.raises(RuntimeError, match="late consumer failure"):  # noqa: SIM117 -- check occurs after caller rollback
        with composed.sessions() as session, session.begin():
            session.execute(
                text("SELECT set_config('ferx.tenant_id',:t,true)"),
                {"t": str(context.tenant_id)},
            )
            assert UUID(bound.append(session, audit))
            raise RuntimeError("late consumer failure")
    with duow.open(context) as tx:
        assert tx.repository.get_audit(audit.event_id) is None
        role = tx.repository.get_role(role_id)
        tx.repository.save_role(
            dm.copy_validated(role, revision=2, revoked=True, grants=[])
        )
    assert (
        bound.decide(
            "integration.read",
            "integration.connector/" + str(object_id),
            ["connector_record"],
        ).decision
        == "DENY"
    )
    realm.revoked = True
    assert bound.verify_identity().decision == "INVALID"


@pytest.mark.skipif(
    not ASSEMBLY_LIVE, reason="NOT_RUN: accurate COMMON DEV invocation required"
)
def test_live_common_injects_exact_l_values_into_current_g_ports(admitted_applications):
    _apps, ports, _, request, _, uow = admitted_applications
    root = readonly_root()
    modules = runtime.fixed_provider_modules(root)
    lroot = Path(os.environ["FERX_L_FIXED_SOURCE"])
    path = lroot / "tests/modules/instances/test_l_runtime_pg.py"
    assert (
        hashlib.sha256(path.read_bytes()).hexdigest()
        == os.environ["FERX_L_TEST_SHA256"]
    )
    spec = importlib.util.spec_from_file_location("fixed_common_l_pg_fixture", path)
    fixture = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = fixture
    spec.loader.exec_module(fixture)
    tenant, principal = ports.context.tenant_id, ports.context.principal_id
    ent = fixture.Enterprise(str(tenant), str(principal), str(principal))
    gt = modules["ferx.modules.configuration.types"]
    with uow.open(ports.context) as tx:
        tx.repository.save_module_state(
            gt.ModuleState(
                tenant_id=tenant,
                module_id="L",
                state="ENABLED",
                revision=1,
                manifest_version="l.instance.profile.m1-proposed",
            )
        )

    class SyntheticMatchingRevisions(fixture.FixturePermission):
        def decide(self, *args):
            result = super().decide(*args)
            return fixture.replace(result, identity_revision=2, policy_revision=3)

    published = fixture._publish(
        ent, fixture.draft_a(ent), permission=SyntheticMatchingRevisions()
    )
    assert published.code == "PUBLISHED" and published.real_commit
    access = json.loads(Path(os.environ["FERX_DEV_RUNTIME_ACCESS"]).read_text())
    values = runtime.fixed_l_values(root, access["database_url"])
    finputs = runtime.fixed_f_signals(root)
    composed = ports.compose(l_values=values, f_values=finputs.values)
    reference = values.current_reference(str(tenant))
    base = request()
    credentials = {
        k: base[k] for k in ("authentication_material", "issuer_audience_policy_ref")
    }
    context = composed.configuration._context(
        modules["ferx.modules.configuration.application"].Credentials.model_validate(
            credentials
        )
    )
    packet = values.read(
        context, "L", "instance.profile", "l.instance.profile.m1-proposed", reference
    )
    validated = composed.configuration.validate_configuration(
        {
            **credentials,
            "module_id": "L",
            "config_key": "instance.profile",
            "schema_version": "l.instance.profile.m1-proposed",
            "candidate": packet["values"],
            "reference": reference,
        }
    )
    assert validated.data["decision"] == "VALID", validated.model_dump_json()
    raw = {
        **credentials,
        "module_id": "L",
        "config_key": "instance.profile",
        "schema_version": "l.instance.profile.m1-proposed",
        "reference": reference,
        "validation_receipt": validated.data["validation_receipt"],
        "mode": "CREATE_CONFIG",
        "idempotency_key": str(uuid4()),
    }
    result = composed.configuration.stage_configuration(raw)
    assert hasattr(result, "data"), result.model_dump_json()
    receipt = result.data["receipt"]
    # Registration alone never upgrades L CONTRACT_ONLY to an enabled graph.
    activation = composed.configuration.activate_configuration(
        {
            **credentials,
            "module_id": "L",
            "config_key": "instance.profile",
            "config_id": receipt["config_id"],
            "version_id": receipt["version_id"],
            "expected_revision": receipt["committed_revision"],
            "idempotency_key": str(uuid4()),
        }
    )
    assert activation.code == "CAPABILITY_UNAVAILABLE"
    # Synthetic effective pointer fixture only: exercise the actual read port,
    # without claiming that the rejected activation or C approval ran.
    with uow.open(ports.context) as tx:
        config = tx.repository.configuration(UUID(receipt["config_id"]))
        tx.repository.save_configuration(
            gt.replaced(
                config, revision=2, effective_version_id=UUID(receipt["version_id"])
            )
        )
    read = composed.configuration_ports.bind(credentials).read("L", "instance.profile")
    assert read.data["reference"] == reference and read.data["values_verified"] is False
    assert read.data["tenant_id"] == str(tenant)
    snapshot = composed.configuration._values.read(
        ports.context,
        "L",
        "instance.profile",
        "l.instance.profile.m1-proposed",
        gt.ValuesRef.model_validate(reference),
    )
    assert snapshot.values["tenant_id"] == str(tenant)
    foreign = gt.replaced(ports.context, tenant_id=uuid4())
    with pytest.raises((ValueError, fixture.LValuesRefused)):
        composed.configuration._values.read(
            foreign,
            "L",
            "instance.profile",
            "l.instance.profile.m1-proposed",
            gt.ValuesRef.model_validate(reference),
        )


# This fixture tests the real admission/raw-log gate using explicitly SYNTHETIC
# evidence. It does not approve a database or claim to observe a physical head.
def migration_observation_fixture(tmp_path, head="0003_b_c_l_runtime"):
    def write(relative, value):
        path = tmp_path / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        raw = json.dumps(value, sort_keys=True).encode()
        path.write_bytes(raw)
        return {"path": relative, "sha256": hashlib.sha256(raw).hexdigest()}

    raw = tmp_path / "evidence/SYNTHETIC-observation.log"
    raw.parent.mkdir(parents=True, exist_ok=True)
    raw.write_text("SYNTHETIC gate fixture; no physical database execution\n")
    log = {
        "path": str(raw.relative_to(tmp_path)),
        "sha256": hashlib.sha256(raw.read_bytes()).hexdigest(),
    }
    spec = {**admitted_spec(), "actual_dev_head": head, "approved_migration_head": head}
    record = {
        **admitted_record(),
        "current_database_head": head,
        "task_id": spec["task_id"],
        "owner_epoch": spec["owner_epoch"],
        "base_commit": spec["base_commit"],
        "environment": "DEV",
        "engine": "PostgreSQL17",
        "created_at_utc": "2026-01-01T00:00:00+00:00",
        **{
            key: False
            for key in (
                "superuser",
                "bypassrls",
                "owns_business_tables",
                "can_set_owner",
                "createdb",
                "createrole",
            )
        },
    }
    proof = {
        "result": "PASS",
        "database": runtime.DATABASE,
        "runtime_role": runtime.RUNTIME,
        "owner_role": runtime.OWNER,
        "environment": "DEV",
        "engine": "PostgreSQL17",
        "platform": "Linux",
        "exit_code": 0,
        "task_id": spec["task_id"],
        "owner_epoch": spec["owner_epoch"],
        "base_commit": spec["base_commit"],
        "can_set_owner": False,
        "raw_logs": [log],
    }
    for key in (
        "tenant_switch_rls",
        "foreign_database_denial",
        "ddl_denial",
        "owner_role_denial",
    ):
        record[key] = write("evidence/SYNTHETIC-" + key + ".json", proof)
    spec["database_admission"] = write("evidence/SYNTHETIC-admission.json", record)
    return spec, record, write, raw


def test_migration_observation_exposes_verified_evidence_without_io(
    tmp_path, monkeypatch
):
    from dataclasses import FrozenInstanceError, asdict

    spec, record, _, _ = migration_observation_fixture(tmp_path)
    monkeypatch.setattr(
        runtime, "create_engine", Mock(side_effect=AssertionError("no SQL connection"))
    )
    view = runtime.MigrationObservationPort(lambda: spec, tmp_path).read()
    assert view.version_num == record["current_database_head"]
    assert view.verified_at_utc == record["created_at_utc"]
    assert view.evidence_sha256 == spec["database_admission"]["sha256"]
    assert view.evidence_age_seconds > 0
    assert view.observation_kind == "COORDINATOR_VERIFIED_ADMISSION"
    assert view.live_database_query is False and view.runtime_authorization is False
    assert "owner_role" not in asdict(view) and "path" not in asdict(view)
    with pytest.raises(FrozenInstanceError):
        view.version_num = "forged"


def test_migration_observation_follows_actual_protected_head_not_candidate_or_constant(
    tmp_path,
):
    spec, _, _, _ = migration_observation_fixture(tmp_path, "0004_l_publish_commit")
    spec["candidate_head"] = "0005_not_applied"
    spec["planned_successor"] = "0005_not_applied"
    assert (
        runtime.MigrationObservationPort(lambda: spec, tmp_path).read().version_num
        == "0004_l_publish_commit"
    )


@pytest.mark.parametrize(
    "fault",
    ["raw_log", "admission_bytes", "proof_bytes", "task_changed", "record_changed"],
)
def test_migration_observation_rejects_missing_or_changed_binding(tmp_path, fault):
    spec, _, _, raw = migration_observation_fixture(tmp_path)
    if fault == "raw_log":
        raw.unlink()
    elif fault == "admission_bytes":
        (tmp_path / spec["database_admission"]["path"]).write_text("{}")
    elif fault == "proof_bytes":
        (tmp_path / "evidence/SYNTHETIC-ddl_denial.json").write_text("{}")
    calls = 0

    def reader():
        nonlocal calls
        calls += 1
        if calls == 2 and fault == "task_changed":
            return {**spec, "state": "FROZEN"}
        if calls == 2 and fault == "record_changed":
            (tmp_path / spec["database_admission"]["path"]).write_text("{}")
        return spec

    with pytest.raises(runtime.RuntimeUnavailable):
        runtime.MigrationObservationPort(reader, tmp_path).read()


@pytest.mark.parametrize(
    "field,value",
    [
        ("current_database_head", "0004_l_publish_commit"),
        ("current_database_head", ["0003_b_c_l_runtime", "0004_l_publish_commit"]),
        ("publisher", "AUTHOR"),
        ("decision", "APPROVED_INTENT"),
        ("database", "other_database"),
        ("runtime_role", runtime.OWNER),
        ("task_id", "P1-F-M1-01"),
        ("owner_epoch", True),
        ("created_at_utc", "2099-01-01T00:00:00+00:00"),
        ("created_at_utc", "2026-01-01T00:00:00"),
        ("created_at_utc", "2026-01-01T00:00:00+08:00"),
        ("created_at_utc", "invalid"),
    ],
)
def test_migration_observation_rejects_rebound_false_or_unverified_records(
    tmp_path, field, value
):
    spec, record, write, _ = migration_observation_fixture(tmp_path)
    record[field] = value
    spec["database_admission"] = write("evidence/SYNTHETIC-admission.json", record)
    with pytest.raises(runtime.RuntimeUnavailable):
        runtime.MigrationObservationPort(lambda: spec, tmp_path).read()


@pytest.mark.parametrize(
    "field,value",
    [
        ("requires_database", False),
        ("requires_database", 1),
        ("state", "FROZEN"),
        ("owner_epoch", True),
        ("actual_dev_head", "0004_l_publish_commit"),
    ],
)
def test_migration_observation_rejects_unadmitted_task(tmp_path, field, value):
    spec, _, _, _ = migration_observation_fixture(tmp_path)
    spec[field] = value
    with pytest.raises(runtime.RuntimeUnavailable):
        runtime.MigrationObservationPort(lambda: spec, tmp_path).read()


def test_migration_observation_sanitizes_reader_errors(tmp_path):
    def reader():
        raise ValueError("secret connection password must not escape")

    with pytest.raises(runtime.RuntimeUnavailable) as error:
        runtime.MigrationObservationPort(reader, tmp_path).read()
    assert str(error.value) == "verified migration observation is unavailable"


@pytest.mark.skipif(
    os.environ.get("FERX_RUN_ADMISSION_OBSERVATION_TESTS") != "1",
    reason="protected installed admission observation opt-in; no SQL",
)
def test_migration_observation_reads_actual_protected_coordinator_evidence(monkeypatch):
    def reader():
        baseline = json.loads(Path("BASELINE.json").read_text())
        return baseline["task_records"][baseline["current_task_id"]]

    monkeypatch.setattr(
        runtime, "create_engine", Mock(side_effect=AssertionError("no SQL connection"))
    )
    spec = reader()
    view = runtime.MigrationObservationPort(
        reader, Path(os.environ["FERX_DEV_EVIDENCE_ROOT"])
    ).read()
    assert view.version_num == spec["actual_dev_head"]
    assert view.evidence_sha256 == spec["database_admission"]["sha256"]
    assert view.live_database_query is False and view.runtime_authorization is False


def test_migration_observation_denies_log_replacement_during_read(tmp_path):
    spec, _, _, raw = migration_observation_fixture(tmp_path)
    calls = 0

    def reader():
        nonlocal calls
        calls += 1
        if calls == 2:
            raw.write_text("replaced raw log")
        return spec

    with pytest.raises(runtime.RuntimeUnavailable):
        runtime.MigrationObservationPort(reader, tmp_path).read()


@fixed_inputs
def test_fixed_d_vocabulary_and_g_l_schema_agree_on_whole_profile_fields():
    modules = runtime.fixed_provider_modules(readonly_root())
    vocabulary = (
        modules["ferx.modules.security.consumer_ports"]
        .P1ConsumerVocabulary()
        .read_actions()
    )
    schema = modules["ferx.modules.configuration.consumer_catalog"].profile_schema()
    publish = next(
        a for a in vocabulary.actions if a.action == "l.instance_profile.publish"
    )
    read = next(a for a in vocabulary.actions if a.action == "l.instance_profile.read")
    assert publish.object_type == read.object_type == "instance_profile"
    assert publish.effect == "MUTATE" and read.effect == "READ"
    assert set(publish.fields) == set(read.fields) == set(schema.nonsecret_fields)
    assert "authentication_material" not in publish.fields
    assert runtime.PROVIDER_SOURCES["D"] == "8b4e83c823b99c07e433fdedd4c88154a6fa4e71"


def test_0004_only_changes_existing_tenant_check_and_never_grants():
    sql = sql_upgrade("0003_b_c_l_runtime", "0004_l_publish_commit")
    assert "ALTER POLICY l_publish_request_tenant" in sql
    assert "state IN ('PENDING','UNKNOWN','COMMITTED')" in sql
    assert "tenant_id = NULLIF" in sql
    assert "CREATE TABLE" not in sql and "GRANT " not in sql and "REVOKE " not in sql
    assert "0003_b_c_l_runtime" in sql and "0004_l_publish_commit" in sql
    for name, expected in [
        (
            "0002_d_g_runtime.py",
            "3bc47d0dd37303cf62ff31f91b32d1c8eb77099b34e0aefc010ea414f7a4e1a7",
        ),
        (
            "0003_b_c_l_runtime.py",
            "6abed506136e3b09de9096335a46607249934b454a62656f8c89592e5b0bbffe",
        ),
    ]:
        assert (
            hashlib.sha256(
                (ROOT / "migrations/versions" / name).read_bytes()
            ).hexdigest()
            == expected
        )


@pytest.mark.parametrize("actual", ["0003_b_c_l_runtime", "0004_l_publish_commit"])
def test_runtime_head_is_protected_actual_and_not_candidate(
    monkeypatch, tmp_path, actual
):
    spec = admitted_spec()
    spec.update(approved_migration_head="0004_l_publish_commit", actual_dev_head=actual)
    record = admitted_record()
    record["current_database_head"] = actual
    gate = Mock()
    monkeypatch.setattr("scripts.ferx_sandbox.validate_database_admission", gate)
    monkeypatch.setattr(
        "scripts.ferx_sandbox.read_bound_evidence", lambda *args: record
    )
    runtime.load_admitted_runtime(spec, SOURCE, tmp_path)
    gate.assert_called_once()
    record["current_database_head"] = (
        "0004_l_publish_commit" if actual.startswith("0003") else "0003_b_c_l_runtime"
    )
    with pytest.raises(runtime.RuntimeUnavailable):
        runtime.load_admitted_runtime(spec, SOURCE, tmp_path)


@fixed_inputs
def test_current_root_pins_new_l_bridge_and_injects_exact_f_schema():
    root = readonly_root()
    l = runtime.fixed_readonly_modules(root, "L")
    cls = l["ferx.modules.instances.consumer_bridge"].GSwitchedRuntimePublishStore
    assert cls.__module__ == "ferx.modules.instances.consumer_bridge"
    owner = l["ferx.modules.instances.d_owner_resource"].LProfilePolicyResource
    assert owner.__module__ == "ferx.modules.instances.d_owner_resource"
    assert (
        "ferx/modules/instances/consumer_bridge.py" in runtime.FIXED_READONLY_FILES["L"]
    )
    modules = runtime.fixed_provider_modules(root)
    types = modules["ferx.modules.configuration.types"]
    owner = SimpleNamespace(
        registry=lambda: types.Registry(
            registry_version="synthetic.test",
            modules=(
                modules["ferx.modules.configuration.consumer_catalog"]
                .ConsumerCatalog()
                .registry()
                .modules[0],
            ),
        ),
        schema=lambda *args: None,
    )
    f_schema = types.Schema(
        module_id="F",
        config_key="ops.signals",
        schema_version="f.ops.signals.m1-proposed",
        contract_version="0.1.0-proposed",
        validator_version="g.schema.subset.v1-proposed",
        nonsecret_fields=("signal",),
        document={
            "type": "object",
            "additionalProperties": False,
            "required": ["signal"],
            "properties": {"signal": {"type": "string", "maxLength": 32}},
        },
    )
    catalog = runtime.RegisteredConsumerCatalog(
        root, owner, configuration_schemas=(f_schema,)
    )
    assert catalog.schema("F", "ops.signals", f_schema.schema_version) == f_schema
    assert catalog.schema("F", "ops.other", f_schema.schema_version) is None


@pytest.mark.skipif(
    not LIVE, reason="NOT_RUN: exact coordinator 0004 VERIFY after actual DEV upgrade"
)
def test_live_0004_committed_insert_retains_tenant_binding_and_append_only(live_engine):
    # Schema proof with SYNTHETIC data; not a trusted C approval or L publish.
    tenant, other = uuid4(), uuid4()
    key = "SYNTHETIC_0004_" + str(uuid4())
    insert = text(
        "INSERT INTO public.l_publish_request "
        "(tenant_id,request_key,payload_hash,state,profile_id,revision,canonical_sha256) "
        "VALUES (:t,:key,:digest,'COMMITTED',:profile,:revision,:canonical)"
    )
    with live_engine.connect() as c:
        transaction = c.begin()
        try:
            runtime.verify_runtime_connection(c)
            runtime.verify_business_schema(c)
            c.execute(
                text("SELECT set_config('ferx.tenant_id',:t,true)"), {"t": str(tenant)}
            )
            p = insert_0003_probe(c, tenant)
            bound = {
                "t": str(tenant),
                "key": key,
                "digest": DIGEST,
                "profile": p["profile"],
                "revision": 1,
                "canonical": DIGEST,
            }
            c.execute(insert, bound)
            assert c.execute(
                text(
                    "SELECT state,payload_hash,profile_id,revision,canonical_sha256 "
                    "FROM public.l_publish_request WHERE request_key=:key"
                ),
                bound,
            ).one() == ("COMMITTED", DIGEST, p["profile"], 1, DIGEST)
            failures = (
                (insert, {**bound, "digest": "3" * 64}, "23505"),
                (
                    insert,
                    {**bound, "key": key + "-target", "profile": uuid4()},
                    "23503",
                ),
                (insert, {**bound, "key": key + "-revision", "revision": 2}, "23503"),
                (
                    insert,
                    {**bound, "key": key + "-digest", "canonical": "3" * 64},
                    "23503",
                ),
                (insert, {**bound, "key": key + "-tenant", "t": str(other)}, "42501"),
                (
                    text("UPDATE public.l_publish_request SET payload_hash=:digest"),
                    bound,
                    "42501",
                ),
                (text("DELETE FROM public.l_publish_request"), {}, "42501"),
                (text("SELECT version_num FROM public.alembic_version"), {}, "42501"),
            )
            for sql, params, state in failures:
                savepoint = c.begin_nested()
                try:
                    with pytest.raises(SQLAlchemyError) as error:
                        c.execute(sql, params)
                    assert error.value.orig.sqlstate == state
                finally:
                    savepoint.rollback()
            for context in (str(other), ""):
                c.execute(
                    text("SELECT set_config('ferx.tenant_id',:t,true)"), {"t": context}
                )
                assert (
                    c.execute(
                        text(
                            "SELECT count(*) FROM public.l_publish_request WHERE request_key=:key"
                        ),
                        {"key": key},
                    ).scalar_one()
                    == 0
                )
        finally:
            transaction.rollback()
    with tenant_connection(live_engine, tenant) as c:
        assert (
            c.execute(
                text(
                    "SELECT count(*) FROM public.l_publish_request WHERE request_key=:key"
                ),
                {"key": key},
            ).scalar_one()
            == 0
        )


@fixed_inputs
def test_fixed_f_owner_factory_binds_exact_schema_reference_and_imports(tmp_path):
    import shutil

    root = readonly_root()
    inputs = runtime.fixed_f_signals(root)
    types = runtime.fixed_provider_modules(root)["ferx.modules.configuration.types"]
    context = SimpleNamespace(tenant_id=uuid4())
    packet = inputs.values.read(
        context, "F", "ops.signals", inputs.schema.schema_version, inputs.reference
    )
    assert packet["values"]["data_origin"] == "SYNTHETIC"
    assert types.digest(packet["values"]) == inputs.reference.payload_digest
    assert inputs.schema.nonsecret_fields == tuple(sorted(packet["values"]))
    candidate = tmp_path / "f-input"
    shutil.copytree(root, candidate)
    path = candidate / "ferx/modules/ops/signals_config.py"
    path.chmod(0o644)
    path.write_bytes(path.read_bytes() + b"\n# altered owner\n")
    with pytest.raises(runtime.RuntimeUnavailable, match="bytes differ"):
        runtime.fixed_f_signals(candidate)
    path.write_bytes((root / "ferx/modules/ops/signals_config.py").read_bytes())
    with pytest.raises(runtime.RuntimeUnavailable, match="outside fixed source"):
        runtime.fixed_f_signals(candidate)


@pytest.mark.skipif(
    not ASSEMBLY_LIVE, reason="NOT_RUN: accurate COMMON DEV invocation required"
)
def test_live_common_fixed_f_schema_values_and_candidate_are_bound(
    admitted_applications,
):
    _apps, ports, _, request, _, _uow = admitted_applications
    root = readonly_root()
    inputs = runtime.fixed_f_signals(root)
    composed = ports.compose(f_values=inputs.values)
    modules = runtime.fixed_provider_modules(root)
    types = modules["ferx.modules.configuration.types"]
    credentials = {
        k: request()[k]
        for k in ("authentication_material", "issuer_audience_policy_ref")
    }
    packet = inputs.values.read(
        ports.context,
        "F",
        "ops.signals",
        inputs.schema.schema_version,
        inputs.reference,
    )
    validation = composed.configuration.validate_configuration(
        {
            **credentials,
            "module_id": "F",
            "config_key": "ops.signals",
            "schema_version": inputs.schema.schema_version,
            "candidate": packet["values"],
            "reference": inputs.reference.model_dump(mode="json"),
        }
    )
    assert validation.data["decision"] == "VALID", validation.model_dump_json()
    assert validation.data["validation_scope"] == "BOUND_F_SNAPSHOT"
    raw = {
        **credentials,
        "module_id": "F",
        "config_key": "ops.signals",
        "schema_version": inputs.schema.schema_version,
        "reference": inputs.reference.model_dump(mode="json"),
        "validation_receipt": validation.data["validation_receipt"],
        "mode": "CREATE_CONFIG",
        "idempotency_key": str(uuid4()),
    }
    staged = composed.configuration.stage_configuration(raw)
    assert hasattr(staged, "data"), staged.model_dump_json()
    replay = composed.configuration.stage_configuration(raw)
    assert replay.data["receipt"] == staged.data["receipt"]
    # A candidate is not an effective configuration or a module enable.
    assert (
        composed.configuration_ports.bind(credentials).read("F", "ops.signals").code
        == "CONFIG_MISSING"
    )
    assert (
        composed.configuration_ports.bind(credentials).module_state("F").data["state"]
        == "DISABLED"
    )
    # Owner routing preserves the separately installed A port and closes L.
    a = ports.snapshots[ports.reference.values_ref]
    snapshot = composed.configuration._values.read(
        ports.context, "A", "settings", "1.0", ports.reference
    )
    assert snapshot == a
    with pytest.raises(LookupError, match="fixed L"):
        composed.configuration._values.read(
            ports.context,
            "L",
            "instance.profile",
            "l.instance.profile.m1-proposed",
            inputs.reference,
        )
    with pytest.raises(LookupError, match="fixed F"):
        composed.configuration._values.read(
            ports.context,
            "F",
            "ops.other",
            inputs.schema.schema_version,
            inputs.reference,
        )
    with pytest.raises(runtime.RuntimeUnavailable, match="fixed F"):
        ports.compose(f_values=SimpleNamespace(read=inputs.values.read))
    forged = types.replaced(inputs.schema, schema_version="f.unregistered")
    with pytest.raises(runtime.RuntimeUnavailable, match="F schema"):
        ports.compose(f_values=inputs.values, configuration_schemas=(forged,))


@pytest.fixture
def l_committed_inputs(admitted_applications):
    """Actual D/G/L ports; synthetic DEV realm, exact grants and C evidence."""
    _apps, ports, realm, request, _, uow = admitted_applications
    root = readonly_root()
    modules = runtime.fixed_provider_modules(root)
    access = json.loads(Path(os.environ["FERX_DEV_RUNTIME_ACCESS"]).read_text())
    values = runtime.fixed_l_values(root, access["database_url"])
    dm = modules["ferx.modules.security.management"]
    dt = modules["ferx.modules.security.types"]
    dc = modules["ferx.modules.security.consumer_ports"]
    fields = dc.L_PROFILE_FIELDS
    resource = dt.ResourceRef(
        object_type="instance_profile", object_id=ports.context.tenant_id
    )

    class SyntheticAuditAuthority:
        def authorize_evidence(self, context, operation, entity_id, digest):
            return modules["ferx.modules.security.application"].EvidencePermit(
                decision="ALLOW",
                data_kind="SYNTHETIC",
                tenant_id=context.tenant_id,
                principal_id=context.principal_id,
                operation=operation,
                entity_id=entity_id,
                payload_digest=digest,
                identity_revision=context.identity_revision,
                policy_revision=context.policy_revision,
                object_binding_verified=True,
                approval_reference_verified=True,
            )

    credentials = {
        key: request()[key]
        for key in ("authentication_material", "issuer_audience_policy_ref")
    }
    metadata = runtime.GAndLPolicyMetadata(
        root,
        _apps.sessions,
        _apps.configuration._catalog,
        (
            *ports.schemas.values(),
            modules["ferx.modules.configuration.consumer_catalog"].profile_schema(),
        ),
        values,
        revision=1,
    )
    apps = ports.compose(
        resource_owners=metadata,
        vocabulary=metadata,
        consumer_resources=metadata,
        evidence=SyntheticAuditAuthority(),
        l_values=values,
        permissions=None,
        g_permission_credentials=credentials,
    )
    credentials = {
        key: request()[key]
        for key in ("authentication_material", "issuer_audience_policy_ref")
    }
    context = apps.security_ports.bind(credentials).verify_identity().trusted_context
    duow = modules["ferx.modules.security.postgres"].PostgresSecurityUnitOfWork(
        apps.sessions
    )
    with duow.open(context) as tx:
        role_id = uuid4()
        tx.repository.save_role(
            dm.RoleRecord(
                tenant_id=context.tenant_id,
                role_id=role_id,
                create_ref="synthetic.common.l." + role_id.hex,
                revision=1,
                revoked=False,
                grants=[
                    dt.ExactGrant(
                        principal_id=context.principal_id,
                        vocabulary_revision=1,
                        tenant_id=context.tenant_id,
                        department_id=None,
                        resource_ref=resource,
                        action=action,
                        fields=list(fields),
                        identity_revision=context.identity_revision,
                        policy_revision=context.policy_revision,
                        resource_revision=1,
                    )
                    for action in (
                        "l.instance_profile.publish",
                        "l.instance_profile.read",
                    )
                ]
                + [
                    dt.ExactGrant(
                        principal_id=context.principal_id,
                        vocabulary_revision=1,
                        tenant_id=context.tenant_id,
                        department_id=None,
                        resource_ref=dt.ResourceRef(
                            object_type="g.module.l",
                            object_id=context.tenant_id,
                        ),
                        action="g.get_module_state",
                        fields=["module_state"],
                        identity_revision=context.identity_revision,
                        policy_revision=context.policy_revision,
                        resource_revision=1,
                    )
                ],
            )
        )
        principal = tx.repository.get_principal(context.principal_id)
        tx.repository.save_principal(
            dm.copy_validated(principal, revision=2, role_ids=[role_id])
        )
    gt = modules["ferx.modules.configuration.types"]
    with uow.open(ports.context) as tx:
        tx.repository.save_module_state(
            gt.ModuleState(
                tenant_id=context.tenant_id,
                module_id="L",
                state="ENABLED",
                revision=1,
                manifest_version="l.instance.profile.m1-proposed",
            )
        )
    path = (
        Path(os.environ["FERX_L_FIXED_SOURCE"])
        / "tests/modules/instances/test_l_runtime_pg.py"
    )
    assert (
        hashlib.sha256(path.read_bytes()).hexdigest()
        == os.environ["FERX_L_TEST_SHA256"]
    )
    spec = importlib.util.spec_from_file_location("fixed_common_l_commit_fixture", path)
    fixture = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = fixture
    spec.loader.exec_module(fixture)
    enterprise = fixture.Enterprise(
        str(context.tenant_id), str(context.principal_id), str(context.principal_id)
    )
    baseline = json.loads(Path("BASELINE.json").read_text())
    task = baseline["task_records"][baseline["current_task_id"]]
    evidence = Path(os.environ["FERX_DEV_EVIDENCE_ROOT"])
    permit = runtime.load_admitted_runtime(
        task, os.environ["FERX_SOURCE_COMMIT"], evidence
    )
    inputs = runtime.admitted_l_publish_inputs(
        root, apps, credentials, permit, lambda: task, evidence
    )
    return SimpleNamespace(
        inputs=inputs,
        fixture=fixture,
        enterprise=enterprise,
        apps=apps,
        values=values,
        task=task,
        permit=permit,
        evidence=evidence,
        root=root,
        context=context,
        realm=realm,
        uow=uow,
        duow=duow,
        role_id=role_id,
        modules=modules,
        credentials=credentials,
    )


def publish_bound_l(bound, key, *, approval=True, audit=None):
    f = bound.fixture
    return f.publish_profile_runtime(
        bound.inputs.trusted_context,
        f.draft_a(bound.enterprise),
        store=bound.inputs.store,
        permission=bound.inputs.permission,
        approval=f.FixtureApproval() if approval else None,
        request_key=key,
        create=True,
        expected_revision=None,
        approval_proof=f.PROOF,
        audit=audit or bound.inputs.audit,
    )


@pytest.mark.skipif(
    not ASSEMBLY_LIVE, reason="NOT_RUN: exact COMMON 0004 runtime required"
)
def test_live_common_l_committed_actual_d_g_audit_replay_and_new_process(
    l_committed_inputs,
):
    b = l_committed_inputs
    assert b.task["actual_dev_head"] == "0004_l_publish_commit"
    assert b.inputs.store.commit_model == b.fixture.COMMIT_MODEL_0004
    key = "SYNTHETIC-COMMON-L-" + uuid4().hex
    result = publish_bound_l(b, key)
    assert result.code == "PUBLISHED" and result.real_commit, result
    assert result.permission_source == "SYNTHETIC_D_CURRENT_PERMISSION"
    assert result.audit_ref is not None
    replay = publish_bound_l(b, key)
    assert replay.replayed and replay.real_commit is False
    assert replay.profile == result.profile
    conflict = b.fixture.publish_profile_runtime(
        b.inputs.trusted_context,
        b.fixture.draft_b(b.enterprise),
        store=b.inputs.store,
        permission=b.inputs.permission,
        approval=b.fixture.FixtureApproval(),
        request_key=key,
        create=True,
        expected_revision=None,
        approval_proof=b.fixture.PROOF,
        audit=b.inputs.audit,
    )
    assert conflict.code == "IDEMPOTENCY_CONFLICT" and not conflict.real_commit
    with b.apps.sessions() as session, session.begin():
        session.execute(
            text("SELECT set_config('ferx.tenant_id',:t,true)"),
            {"t": str(b.context.tenant_id)},
        )
        row = session.execute(
            text(
                "SELECT state,profile_id,revision,canonical_sha256 FROM l_publish_request WHERE request_key=:key"
            ),
            {"key": key},
        ).one()
        assert row[0] == "COMMITTED"
        assert str(row[1]) == result.profile.profile_id
        assert row[2] == result.profile.revision == 1
        assert (
            row[3]
            == b.values.current_reference(str(b.context.tenant_id))["payload_digest"]
        )
        event = session.execute(
            text("SELECT payload FROM d_audit_events WHERE audit_ref=:ref"),
            {"ref": UUID(result.audit_ref)},
        ).scalar_one()
        assert event["action"] == "l.instance_profile.publish"
        assert event["actor_id"] == str(b.context.principal_id)
        assert event["tenant_id"] == str(b.context.tenant_id)
        assert not any(field.startswith("_") for field in event)
        assert session.scalar(text("SELECT count(*) FROM d_audit_events")) == 1
        session.execute(
            text("SELECT set_config('ferx.tenant_id',:t,true)"), {"t": str(uuid4())}
        )
        assert (
            session.scalar(
                text("SELECT count(*) FROM l_publish_request WHERE request_key=:key"),
                {"key": key},
            )
            == 0
        )
    # Separate process/connection proves persisted source-owned values and exact
    # request/audit linkage, not process caches or trusted C approval.
    child = """
import json,os,sys
from pathlib import Path
import ferx.modules
from ferx.bootstrap import p1_runtime as r
from sqlalchemy import text
try:
 root=Path(os.environ["FERX_FIXED_PROVIDER_ROOT"])
 ferx.modules.__path__=[str(root/"ferx/modules"),*ferx.modules.__path__]
 baseline=json.loads(Path("BASELINE.json").read_text())
 task=baseline["task_records"][baseline["current_task_id"]]
 permit=r.load_admitted_runtime(task,os.environ["FERX_SOURCE_COMMIT"],Path(os.environ["FERX_DEV_EVIDENCE_ROOT"]))
 access=json.loads(Path(os.environ["FERX_DEV_RUNTIME_ACCESS"]).read_text())
 values=r.fixed_l_values(root,access["database_url"])
 reference=values.current_reference(os.environ["FERX_L_READ_TENANT"])
 engine=r.runtime_engine(access["database_url"],permit)
 with engine.connect() as c,c.begin():
  r.verify_runtime_connection(c)
  c.execute(text("SELECT set_config('ferx.tenant_id',:t,true)"),{"t":os.environ["FERX_L_READ_TENANT"]})
  row=c.execute(text("SELECT state,profile_id,revision,canonical_sha256 FROM l_publish_request WHERE request_key=:k"),{"k":os.environ["FERX_L_READ_KEY"]}).one()
  event=c.execute(text("SELECT payload FROM d_audit_events WHERE audit_ref=:ref"),{"ref":os.environ["FERX_L_READ_AUDIT"]}).scalar_one()
  good=(row[0]=="COMMITTED" and str(row[1])==reference["values_ref"] and row[2]==reference["values_revision"] and row[3]==reference["payload_digest"] and event["tenant_id"]==os.environ["FERX_L_READ_TENANT"])
 engine.dispose()
 print(json.dumps({"committed_L_D_new_process":good,"pid":os.getpid()}))
 sys.exit(0 if good else 2)
except Exception as error:
 print(json.dumps({"error_type":type(error).__name__}))
 sys.exit(3)
"""
    child_env = {
        **os.environ,
        "PYTHONPATH": os.environ["FERX_FIXED_PROVIDER_TEST_ROOT"] + ":/workspace",
        "FERX_L_READ_TENANT": str(b.context.tenant_id),
        "FERX_L_READ_KEY": key,
        "FERX_L_READ_AUDIT": result.audit_ref,
    }
    completed = subprocess.run(
        [sys.executable, "-c", child],
        env=child_env,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert completed.returncode == 0, (
        "L new-process read failed; credentials not printed"
    )
    output = json.loads(completed.stdout)
    assert output["committed_L_D_new_process"] and output["pid"] != os.getpid()


@pytest.mark.skipif(
    not ASSEMBLY_LIVE, reason="NOT_RUN: exact COMMON 0004 runtime required"
)
def test_live_common_l_committed_late_d_audit_failure_rolls_back(l_committed_inputs):
    b = l_committed_inputs
    from psycopg import Error

    class LateAuditFailure:
        called = False

        def append(self, cursor, event):
            b.inputs.audit.append(cursor, event)
            self.called = True
            raise Error("synthetic late audit failure")

    failure = LateAuditFailure()
    result = publish_bound_l(b, "SYNTHETIC-ROLLBACK-" + uuid4().hex, audit=failure)
    assert failure.called and result.code == "STORE_REJECTED"
    assert result.real_commit is False and result.audit_ref is None
    with b.apps.sessions() as session, session.begin():
        session.execute(
            text("SELECT set_config('ferx.tenant_id',:t,true)"),
            {"t": str(b.context.tenant_id)},
        )
        for table in (
            "l_instance_profile",
            "l_instance_profile_revision",
            "l_publish_request",
            "d_audit_events",
        ):
            assert session.scalar(text("SELECT count(*) FROM " + table)) == 0
    assert b.values.current_reference(str(b.context.tenant_id)) is None


@pytest.mark.skipif(
    not ASSEMBLY_LIVE, reason="NOT_RUN: exact COMMON 0004 runtime required"
)
def test_live_common_l_committed_missing_c_g_off_revocation_and_admission_closed(
    l_committed_inputs,
):
    b = l_committed_inputs
    assert (
        publish_bound_l(b, "missing-c-" + uuid4().hex, approval=False).code
        == "DEPENDENCY_UNAVAILABLE"
    )
    gt = b.modules["ferx.modules.configuration.types"]
    with b.uow.open(
        b.apps.configuration._context(
            b.modules["ferx.modules.configuration.types"].Credentials.model_validate(
                b.credentials
            )
        )
    ) as tx:
        tx.repository.save_module_state(
            gt.ModuleState(
                tenant_id=b.context.tenant_id,
                module_id="L",
                state="DISABLED",
                revision=2,
                manifest_version="l.instance.profile.m1-proposed",
            )
        )
    assert publish_bound_l(b, "g-off-" + uuid4().hex).code == "MODULE_DISABLED"
    with b.uow.open(
        b.apps.configuration._context(
            b.modules["ferx.modules.configuration.types"].Credentials.model_validate(
                b.credentials
            )
        )
    ) as tx:
        tx.repository.save_module_state(
            gt.ModuleState(
                tenant_id=b.context.tenant_id,
                module_id="L",
                state="ENABLED",
                revision=3,
                manifest_version="l.instance.profile.m1-proposed",
            )
        )
    with b.duow.open(b.context) as tx:
        role = tx.repository.get_role(b.role_id)
        tx.repository.save_role(
            b.modules["ferx.modules.security.management"].copy_validated(
                role,
                revision=2,
                revoked=True,
                grants=[],
            )
        )
    assert (
        publish_bound_l(b, "revoked-grant-" + uuid4().hex).code == "PERMISSION_DENIED"
    )
    b.realm.revoked = True
    assert publish_bound_l(b, "revoked-" + uuid4().hex).code == "PERMISSION_DENIED"
    with pytest.raises(runtime.RuntimeUnavailable, match="current D identity"):
        runtime.admitted_l_publish_inputs(
            b.root, b.apps, b.credentials, b.permit, lambda: b.task, b.evidence
        )
    b.realm.revoked = False
    for field, value in (
        ("actual_dev_head", "0003_b_c_l_runtime"),
        ("state", "FROZEN"),
    ):
        changed = {**b.task, field: value}
        with pytest.raises(runtime.RuntimeUnavailable, match="0004 L write admission"):
            runtime.admitted_l_publish_inputs(
                b.root,
                b.apps,
                b.credentials,
                b.permit,
                lambda changed=changed: changed,
                b.evidence,
            )
    # Protected record changed after construction: the existing L store cannot
    # connect under cached admission either.
    b.task["state"] = "FROZEN"
    assert (
        b.inputs.store.load(
            str(b.context.tenant_id),
            str(b.context.principal_id),
            b.fixture.PermissionDecision(
                "ALLOW",
                str(b.context.tenant_id),
                str(b.context.principal_id),
                "l.instance_profile.read",
                2,
                3,
                "SYNTHETIC_D_CURRENT_PERMISSION",
            ),
        ).code
        == "DEPENDENCY_UNAVAILABLE"
    )
    assert b.values.current_reference(str(b.context.tenant_id)) is None


def prepare_actual_c_for_l(b, quantity=1):
    from datetime import UTC, datetime, timedelta

    l = runtime.fixed_readonly_modules(b.root, "L")[
        "ferx.modules.instances.runtime_publish"
    ]
    gateway = runtime.fixed_c_record_gateway(b.root, b.apps.engine.url, b.permit)
    now = datetime.now(UTC)
    tenant, principal = b.context.tenant_id, b.context.principal_id
    profile, operation, approval, claim = (uuid4() for _ in range(4))
    target = l.publish_target_ref(str(tenant), str(profile), 1)
    draft = b.fixture.draft_a(b.enterprise)
    digest = l._payload_hash(str(tenant), True, None, draft)
    issued = gateway.issue_record_approval(
        tenant_id=tenant,
        task_id=uuid4(),
        operation_id=operation,
        approval_id=approval,
        owner_principal_id=principal,
        expires_at=now + timedelta(minutes=5),
        idempotency_key=uuid4(),
        target_ref=target,
        param_digest=digest,
        quantity=quantity,
        revision=1,
        principal_id=principal,
    )
    assert issued.bound_digest != digest
    receipt = gateway.claim(
        tenant_id=tenant,
        operation_id=operation,
        approval_id=approval,
        claim_id=claim,
        intent_id=uuid4(),
        holder_id="synthetic.common.c-l",
        lease_epoch=1,
        lease_expires_at=now + timedelta(minutes=2),
        now=now,
        expected_revision=1,
    )
    proof = l.ClaimProof(
        str(operation), str(claim), receipt.holder_id, receipt.lease_epoch
    )
    adapter = runtime.CRecordOnlyLApproval(b.root, gateway)
    return gateway, adapter, proof, profile, draft, operation


@pytest.mark.skipif(
    not ASSEMBLY_LIVE, reason="NOT_RUN: exact COMMON 0004 runtime required"
)
@pytest.mark.parametrize("mode", ["success", "late_audit_failure", "wrong_quantity"])
def test_live_common_exact_c_record_approval_and_l_d_same_transaction(
    l_committed_inputs, mode
):
    """Actual C issuance/claim/consume + D/G/L, all synthetic DEV evidence."""
    from psycopg import Error

    b = l_committed_inputs
    gateway, approval, proof, profile, draft, operation = prepare_actual_c_for_l(
        b, quantity=2 if mode == "wrong_quantity" else 1
    )
    before = gateway.read_cycle(tenant_id=b.context.tenant_id, operation_id=operation)
    assert before.claim_state == "CLAIMED"

    class LateAuditFailure:
        def append(self, cursor, event):
            b.inputs.audit.append(cursor, event)
            raise Error("synthetic late C-L-D audit failure")

    result = b.fixture.publish_profile_runtime(
        b.inputs.trusted_context,
        draft,
        store=b.inputs.store,
        permission=b.inputs.permission,
        approval=approval,
        request_key="actual-c-" + uuid4().hex,
        create=True,
        expected_revision=None,
        approval_proof=proof,
        profile_id_factory=lambda: str(profile),
        audit=LateAuditFailure() if mode == "late_audit_failure" else b.inputs.audit,
    )
    after = gateway.read_cycle(tenant_id=b.context.tenant_id, operation_id=operation)
    if mode == "success":
        assert (
            result.code == "PUBLISHED"
            and result.real_commit
            and result.c_approval_consumed
        )
        assert after.claim_state == after.approval_state == "CONSUMED"
        assert after.state == "SIMULATED_RECORDED"
        assert b.values.current_reference(str(b.context.tenant_id))[
            "values_ref"
        ] == str(profile)
    else:
        assert result.code == (
            "STORE_REJECTED" if mode == "late_audit_failure" else "APPROVAL_REJECTED"
        )
        assert not result.real_commit
        assert after == before
        assert b.values.current_reference(str(b.context.tenant_id)) is None
    # C approval/request bookkeeping has no outward transport. L never updates
    # C rows itself; C consumption and D audit join the original L cursor.


@pytest.mark.skipif(
    not ASSEMBLY_LIVE,
    reason="NOT_RUN: accurate COMMON DEV invocation required",
)
def test_live_common_g_current_d_permission_is_separate_from_l_permission(
    l_committed_inputs,
):
    b = l_committed_inputs
    g = b.modules["ferx.modules.configuration.permission_adapter"]
    assert type(b.apps.configuration._permissions) is g.DPermissionAdapter
    port = b.apps.configuration_ports.bind(b.credentials)
    assert port.module_state("L").data["state"] == "ENABLED"
    with b.duow.open(b.context) as tx:
        role = tx.repository.get_role(b.role_id)
        tx.repository.save_role(
            b.modules["ferx.modules.security.management"].copy_validated(
                role,
                revision=2,
                grants=[
                    b.modules["ferx.modules.security.management"].copy_validated(
                        grant,
                        policy_revision=b.context.policy_revision + 1,
                    )
                    for grant in role.grants
                    if grant.action != "g.get_module_state"
                ],
            )
        )
    # D invalidates policy revision when the linked role is updated.
    b.inputs = runtime.admitted_l_publish_inputs(
        b.root,
        b.apps,
        b.credentials,
        b.permit,
        lambda: b.task,
        b.evidence,
    )
    # L's current D publish grant remains intact, but it cannot imply G read access.
    assert (
        b.apps.security_ports.bind(b.credentials)
        .decide(
            "l.instance_profile.publish",
            "l.instance_profile:" + str(b.context.tenant_id),
            b.modules["ferx.modules.security.consumer_ports"].L_PROFILE_FIELDS,
        )
        .runtime_authorization
        is True
    )
    assert port.module_state("L").code == "PERMISSION_DENIED"
    key = "missing-g-grant-" + uuid4().hex
    assert publish_bound_l(b, key).code == "DEPENDENCY_UNAVAILABLE"
    with tenant_connection(b.apps.engine, b.context.tenant_id) as connection:
        assert (
            connection.execute(
                text("SELECT count(*) FROM l_publish_request WHERE request_key=:key"),
                {"key": key},
            ).scalar_one()
            == 0
        )


@pytest.mark.skipif(
    not ASSEMBLY_LIVE,
    reason="NOT_RUN: accurate COMMON DEV invocation required",
)
def test_live_common_two_g_permission_sources_are_rejected(admitted_applications):
    _apps, ports, _, request, _, _ = admitted_applications
    credentials = {
        key: request()[key]
        for key in ("authentication_material", "issuer_audience_policy_ref")
    }
    with pytest.raises(runtime.RuntimeUnavailable, match="one explicit G permission"):
        ports.compose(g_permission_credentials=credentials)


@pytest.mark.skipif(
    not ASSEMBLY_LIVE, reason="NOT_RUN: exact COMMON 0004 runtime required"
)
@pytest.mark.parametrize("commit_landed", [True, False])
def test_live_common_l_public_original_key_recovery_with_actual_c_d_g(
    l_committed_inputs, commit_landed
):
    """Real restricted PG/C/D/G/L; only COMMIT transport loss is synthetic."""
    from contextlib import contextmanager

    from psycopg import OperationalError

    b = l_committed_inputs
    gateway, approval, proof, profile, draft, operation = prepare_actual_c_for_l(b)
    before = gateway.read_cycle(tenant_id=b.context.tenant_id, operation_id=operation)
    key = "actual-c-l-lost-ack-" + uuid4().hex
    committed = runtime.fixed_readonly_modules(b.root, "L")[
        "ferx.modules.instances.commit_0004"
    ]
    bridge = runtime.fixed_readonly_modules(b.root, "L")[
        "ferx.modules.instances.consumer_bridge"
    ]
    normal_connect = b.inputs.store._connect
    calls = 0

    class LostAck:
        def __init__(self, connection):
            self.connection = connection

        def cursor(self):
            return self.connection.cursor()

        def close(self):
            self.connection.close()

        @contextmanager
        def transaction(self):
            if commit_landed:
                with self.connection.transaction():
                    yield
                raise OperationalError("synthetic COMMIT acknowledgement loss")
            with self.connection.transaction():
                yield
                raise OperationalError("synthetic pre-COMMIT transport loss")

    def connect(value):
        nonlocal calls
        calls += 1
        connection = normal_connect(value)
        return LostAck(connection) if calls == 1 else connection

    lossy = committed.committed_store(
        b.inputs.store._url,
        bridge.GModuleState(
            b.apps.configuration_ports.bind(b.credentials), str(b.context.tenant_id)
        ),
        g_switched=True,
        connector=connect,
    )

    def publish(store):
        return b.fixture.publish_profile_runtime(
            b.inputs.trusted_context,
            draft,
            store=store,
            permission=b.inputs.permission,
            approval=approval,
            request_key=key,
            create=True,
            expected_revision=None,
            approval_proof=proof,
            profile_id_factory=lambda: str(profile),
            audit=b.inputs.audit,
        )

    lost = publish(lossy)
    assert (lost.code, lost.detail) == ("OUTCOME_UNKNOWN", "COMMIT_ACK_LOST")
    assert lost.request_key == key
    outcome = b.inputs.request_outcome(key)
    assert outcome.code == ("COMMITTED" if commit_landed else "UNKNOWN"), outcome.code
    if commit_landed:
        assert (outcome.profile_id, outcome.revision) == (str(profile), 1)
        assert (
            outcome.canonical_sha256
            == b.values.current_reference(str(b.context.tenant_id))["payload_digest"]
        )
    else:
        assert outcome.profile is None and outcome.revision is None
    retry = publish(b.inputs.store)
    if commit_landed:
        assert retry.code == "PUBLISHED" and retry.replayed and not retry.real_commit
        assert retry.canonical_sha256 == outcome.canonical_sha256
    else:
        assert (retry.code, retry.detail) == (
            "OUTCOME_UNKNOWN",
            "REQUEST_KEY_RECORDED_UNKNOWN",
        )
    after = gateway.read_cycle(tenant_id=b.context.tenant_id, operation_id=operation)
    if commit_landed:
        assert after.claim_state == after.approval_state == "CONSUMED"
        assert after.state == "SIMULATED_RECORDED"
    else:
        assert after == before
    with tenant_connection(b.apps.engine, b.context.tenant_id) as connection:
        assert connection.execute(
            text("SELECT state FROM l_publish_request WHERE request_key=:key"),
            {"key": key},
        ).scalar_one() == ("COMMITTED" if commit_landed else "UNKNOWN")
        assert connection.scalar(
            text("SELECT count(*) FROM l_instance_profile_revision")
        ) == (1 if commit_landed else 0)
        # C issues/claims append their own original audits. Count only L
        # publish evidence; a recovery read/replay must never append it again.
        assert connection.scalar(
            text(
                "SELECT count(*) FROM d_audit_events WHERE action='l.instance_profile.publish'"
            )
        ) == (1 if commit_landed else 0)
    # Reading ABSENT or UNKNOWN cannot create a second request/approval/audit.
    assert b.inputs.request_outcome("unseen-" + uuid4().hex).code == "ABSENT"


@pytest.mark.skipif(
    not ASSEMBLY_LIVE, reason="NOT_RUN: exact COMMON 0004 runtime required"
)
def test_live_common_l_original_key_read_rechecks_identity_g_and_admission(
    l_committed_inputs,
):
    b = l_committed_inputs
    key = "guarded-original-key-" + uuid4().hex
    assert b.inputs.request_outcome(key).code == "ABSENT"
    b.realm.revoked = True
    assert b.inputs.request_outcome(key).code == "UNAUTHENTICATED"
    b.realm.revoked = False
    gt = b.modules["ferx.modules.configuration.types"]
    g_context = b.apps.configuration._identity.verify(
        gt.Credentials.model_validate(b.credentials)
    )
    with b.uow.open(g_context) as tx:
        tx.repository.save_module_state(
            gt.ModuleState(
                tenant_id=b.context.tenant_id,
                module_id="L",
                state="DISABLED",
                revision=2,
                manifest_version="l.instance.profile.m1-proposed",
            )
        )
    assert b.inputs.request_outcome(key).code == "MODULE_DISABLED"
    b.task["state"] = "FROZEN"
    with pytest.raises(runtime.RuntimeUnavailable, match="0004 L write admission"):
        b.inputs.request_outcome(key)
    with tenant_connection(b.apps.engine, b.context.tenant_id) as connection:
        for table in ("l_publish_request", "d_audit_events"):
            assert connection.scalar(text("SELECT count(*) FROM " + table)) == 0


@pytest.fixture
def m2_runtime_registration(tmp_path, monkeypatch):
    """Synthetic signed files exercise the real gate; no engine or PG is used."""
    from scripts import ferx_sandbox as sandbox

    root = tmp_path / "project"
    control = root / ".control"
    workspace = root / "workspaces/m2/codex"
    workspace.mkdir(parents=True)
    for area in ("m2/scope", "reviews", "evidence", "docs/tasks"):
        (root / area if area.startswith("docs") else control / area).mkdir(parents=True)
    document = root / "docs/tasks/public-m2.md"
    document.write_bytes(b"Frozen synthetic M2 runtime task\n")
    monkeypatch.setattr(sandbox, "ROOT", root)
    monkeypatch.setattr(sandbox, "CONTROL", control)

    def store(path, record, digest_key="sha256"):
        raw = json.dumps(record, sort_keys=True).encode()
        (control / path).write_bytes(raw)
        return {"path": path, digest_key: hashlib.sha256(raw).hexdigest()}

    approvals = {}
    for key in ("P1-M1-BASELINE", "P1-COMMON-M2-02"):
        record = {
            "decision": "APPROVED",
            "task_id": key,
            "milestone": "M1" if key == "P1-M1-BASELINE" else "M2",
            "source_commit": SOURCE,
            "actual_main_commit": SOURCE,
            "main_check": {"exit_code": 0},
            "support_installed": True,
        }
        approvals[key] = {
            **store("reviews/" + key + ".json", record, "record_sha256"),
            "source_commit": SOURCE,
        }
    pins = {}
    # Copy raw applied bytes, including the terminal newline, into the fixture.
    for relative in sandbox.M2_MIGRATION_PATHS:
        raw = (ROOT / relative).read_bytes()
        target = workspace / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(raw)
        pins[relative] = hashlib.sha256(raw).hexdigest()
    # public_runtime_immutable_files uses ROOT/workspaces only for task execution;
    # runtime scope validation checks the pin declarations without touching DB.
    spec = {
        "task_id": "P1-COMMON-M2-01",
        "phase": "P1",
        "module": "COMMON",
        "milestone": "M2",
        "task_kind": "PUBLIC_RUNTIME",
        "state": "READY",
        "author_id": "codex-dev",
        "role_id": "codex-dev",
        "owner_seat": "codex",
        "owner_epoch": 3,
        "base_commit": SOURCE,
        "task_branch": "codex/p1-m2/common-runtime",
        "workspace": str(workspace),
        "admission_source_commit": SOURCE,
        "runtime_source_commit": SOURCE,
        "allowed_paths": [
            "src/ferx/bootstrap/p1_runtime.py",
            "tests/common/test_p1_runtime.py",
            "docs/public/m2.md",
        ],
        "requires_database": True,
        "database_scope": "DEV_PUBLIC_RUNTIME",
        "execution_task_document": "docs/tasks/public-m2.md",
        "execution_task_document_sha256": hashlib.sha256(
            document.read_bytes()
        ).hexdigest(),
        "required_behavior_cases": ["COMMON-M2-RUNTIME"],
        "prerequisite_approvals": approvals,
        "immutable_files": pins,
        "m2_gate_ready": True,
        "approved_migration_head": runtime.HEAD,
        "actual_dev_head": runtime.HEAD,
    }
    seal = {key: spec[key] for key in sandbox.M2_BINDING_FIELDS}
    seal.update(
        schema="FERX-P1-M2-TASK-ADMISSION-v1",
        publisher="gpt-coordinator",
        decision="APPROVED_TASK_SCOPE",
    )
    spec["m2_admission"] = store("m2/scope/public.json", seal)
    identity = {
        key: spec[key]
        for key in (
            "task_id",
            "owner_epoch",
            "base_commit",
            "author_id",
            "role_id",
            "task_branch",
            "execution_task_document_sha256",
            "runtime_source_commit",
        )
    }
    admission = {
        **admitted_record(),
        **identity,
        "environment": "DEV",
        "engine": "PostgreSQL17",
        "superuser": False,
        "bypassrls": False,
        "owns_business_tables": False,
        "can_set_owner": False,
        "createdb": False,
        "createrole": False,
    }
    raw_log = control / "evidence/synthetic-probe.log"
    raw_log.write_bytes(b"SYNTHETIC UNIT FIXTURE: no database execution\n")
    proofs = {}
    for key in (
        "tenant_switch_rls",
        "foreign_database_denial",
        "ddl_denial",
        "owner_role_denial",
    ):
        proof = {
            **identity,
            "result": "PASS",
            "database": runtime.DATABASE,
            "runtime_role": runtime.RUNTIME,
            "owner_role": runtime.OWNER,
            "environment": "DEV",
            "engine": "PostgreSQL17",
            "platform": "Linux",
            "exit_code": 0,
            "can_set_owner": False,
            "raw_logs": [
                {
                    "path": "evidence/synthetic-probe.log",
                    "sha256": hashlib.sha256(raw_log.read_bytes()).hexdigest(),
                }
            ],
        }
        proofs[key] = proof
        admission[key] = store("evidence/" + key + ".json", proof)
    spec["database_admission"] = store("evidence/admission.json", admission)
    return spec, control, store, admission, proofs, document


def test_m2_public_runtime_uses_exact_registration_without_legacy_constants(
    m2_runtime_registration, monkeypatch
):
    spec, control, _, _, _, _ = m2_runtime_registration
    engine = Mock(side_effect=AssertionError("synthetic gate must not connect"))
    monkeypatch.setattr(runtime, "create_engine", engine)
    permit = runtime.load_admitted_runtime(spec, SOURCE, control)
    assert permit.source_commit == SOURCE and permit.purpose == "RUNTIME"
    record = {
        **permit_record("RUNTIME"),
        **runtime.public_task_binding(spec, SOURCE, control),
    }
    path = control / "evidence/action.json"
    raw = json.dumps(record).encode()
    path.write_bytes(raw)
    assert (
        runtime.load_execution_permit(
            path, hashlib.sha256(raw).hexdigest(), spec, SOURCE, "RUNTIME", control
        )
        == permit
    )
    engine.assert_not_called()


@pytest.mark.parametrize(
    "field,value",
    [
        ("task_id", "P1-COMMON-M1-01"),
        ("task_id", "P1-COMMON-M2-02"),
        ("milestone", "M3"),
        ("phase", "P2"),
        ("task_kind", "TOOL_BOOTSTRAP"),
        ("owner_seat", "cursor"),
        ("owner_epoch", 2),
        ("owner_epoch", True),
        ("author_id", "cursor-dev"),
        ("role_id", "gpt-coordinator"),
        ("base_commit", "4" * 40),
        ("task_branch", "codex/p1-m2/other"),
        ("admission_source_commit", "4" * 40),
        ("runtime_source_commit", "4" * 40),
        ("execution_task_document_sha256", "4" * 64),
        ("state", "FROZEN"),
        ("m2_gate_ready", False),
        ("requires_database", 1),
        ("allowed_paths", ["src/ferx/modules/security"]),
    ],
)
def test_m2_public_runtime_rejects_stale_task_binding(
    m2_runtime_registration, field, value
):
    spec, control, _, _, _, _ = m2_runtime_registration
    spec[field] = value
    with pytest.raises(runtime.RuntimeUnavailable):
        runtime.load_admitted_runtime(spec, SOURCE, control)


@pytest.mark.parametrize(
    "fault",
    [
        "old_database",
        "old_action",
        "old_proof",
        "source_proof",
        "proof_epoch_bool",
        "changed_log",
        "changed_t01",
        "missing_scope",
    ],
)
def test_m2_public_runtime_cannot_reuse_old_or_changed_authority(
    m2_runtime_registration, fault
):
    spec, control, store, admission, proofs, document = m2_runtime_registration
    if fault == "old_database":
        admission.update(
            task_id=runtime.TASK_ID, owner_epoch=2, base_commit=runtime.BASE_COMMIT
        )
        spec["database_admission"] = store("evidence/admission.json", admission)
    elif fault == "old_action":
        raw = json.dumps(permit_record("RUNTIME")).encode()
        path = control / "evidence/old-action.json"
        path.write_bytes(raw)
        with pytest.raises(runtime.RuntimeUnavailable):
            runtime.load_execution_permit(
                path, hashlib.sha256(raw).hexdigest(), spec, SOURCE, "RUNTIME", control
            )
        return
    elif fault in {"old_proof", "source_proof", "proof_epoch_bool"}:
        proof = proofs["ddl_denial"]
        if fault == "old_proof":
            proof.update(task_id=runtime.TASK_ID, owner_epoch=2)
        elif fault == "source_proof":
            proof["runtime_source_commit"] = "4" * 40
        else:
            # Boolean equality must not be treated as an integer epoch match.
            proof["owner_epoch"] = True
        admission["ddl_denial"] = store("evidence/ddl_denial.json", proof)
        spec["database_admission"] = store("evidence/admission.json", admission)
    elif fault == "changed_log":
        (control / "evidence/synthetic-probe.log").write_bytes(b"changed\n")
    elif fault == "changed_t01":
        document.write_bytes(b"changed\n")
    else:
        spec.pop("m2_admission")
    with pytest.raises(runtime.RuntimeUnavailable):
        runtime.load_admitted_runtime(spec, SOURCE, control)


@pytest.mark.parametrize(
    "field,value",
    [
        ("phase", "P2"),
        ("milestone", "M3"),
        ("owner_epoch", 0),
        ("task_branch", "main"),
        ("allowed_paths", ["tests/common"]),
        ("task_kind", "MODULE"),
    ],
)
def test_m2_runtime_rejects_invalid_registration_even_with_matching_scope_bytes(
    m2_runtime_registration, field, value
):
    from scripts import ferx_sandbox as sandbox

    spec, control, store, _, _, _ = m2_runtime_registration
    spec[field] = value
    seal = {key: spec[key] for key in sandbox.M2_BINDING_FIELDS}
    seal.update(
        schema="FERX-P1-M2-TASK-ADMISSION-v1",
        publisher="gpt-coordinator",
        decision="APPROVED_TASK_SCOPE",
    )
    spec["m2_admission"] = store("m2/scope/public.json", seal)
    with pytest.raises(runtime.RuntimeUnavailable):
        runtime.load_admitted_runtime(spec, SOURCE, control)


def test_m2_runtime_projection_keeps_signed_host_workspace_name(
    m2_runtime_registration,
):
    from scripts import ferx_sandbox as sandbox

    spec, control, store, _, _, _ = m2_runtime_registration
    # /workspace inside the launcher does not contain the host checkout path.
    spec["workspace"] = "/protected-host/ferx/workspaces/m2/codex"
    seal = {key: spec[key] for key in sandbox.M2_BINDING_FIELDS}
    seal.update(
        schema="FERX-P1-M2-TASK-ADMISSION-v1",
        publisher="gpt-coordinator",
        decision="APPROVED_TASK_SCOPE",
    )
    spec["m2_admission"] = store("m2/scope/public.json", seal)
    assert runtime.load_admitted_runtime(spec, SOURCE, control).purpose == "RUNTIME"


# COMMON M2: synthetic control/session fixtures below do not grant real PG access.
def m2_current_fixture(registration, monkeypatch):
    spec, control, _, _, _, _ = registration
    context = {
        **runtime.public_task_binding(spec, SOURCE, control),
        "source_commit": SOURCE,
    }
    monkeypatch.setenv("FERX_DEV_TASK_CONTEXT", json.dumps(context))
    current = runtime.M2RuntimeBinding(
        runtime.ExecutionPermit(SOURCE, "RUNTIME"), lambda: spec, control
    )
    return spec, context, current


def m2_transaction_fixture(registration, monkeypatch):
    spec, context, current = m2_current_fixture(registration, monkeypatch)
    r, session, identity = unit_runtime(monkeypatch)
    owner = SimpleNamespace(
        verify=lambda material: identity,
        verify_in_transaction=lambda material, participant: identity,
    )
    r._identity = owner
    r._current = current
    return r, session, identity, owner, spec, context


@pytest.mark.parametrize(
    "field,value",
    [
        ("task_id", "P1-COMMON-M1-01"),
        ("owner_epoch", True),
        ("owner_epoch", 2),
        ("base_commit", "9" * 40),
        ("source_commit", "9" * 40),
        ("task_branch", "codex/foreign"),
        ("author_id", "cursor-dev"),
        ("role_id", "gpt-coordinator"),
        ("execution_task_document_sha256", "9" * 64),
    ],
)
def test_common_m2_context_change_closes_current_binding(
    m2_runtime_registration, monkeypatch, field, value
):
    _, context, current = m2_current_fixture(m2_runtime_registration, monkeypatch)
    context[field] = value
    monkeypatch.setenv("FERX_DEV_TASK_CONTEXT", json.dumps(context))
    with pytest.raises(runtime.RuntimeUnavailable, match="current M2"):
        current.require_current()


def test_common_m2_missing_context_and_offline_task_do_not_activate(
    m2_runtime_registration, monkeypatch
):
    spec, _, current = m2_current_fixture(m2_runtime_registration, monkeypatch)
    monkeypatch.delenv("FERX_DEV_TASK_CONTEXT")
    with pytest.raises(runtime.RuntimeUnavailable):
        current.require_current()
    monkeypatch.setenv("FERX_DEV_TASK_CONTEXT", "{}")
    spec["requires_database"] = False
    with pytest.raises(runtime.RuntimeUnavailable):
        current.require_current()
    with pytest.raises(runtime.RuntimeUnavailable):
        runtime.M2RuntimeBinding(
            runtime.ExecutionPermit(SOURCE, "VERIFY"), lambda: spec, Path(".")
        )


def test_common_m2_current_revoke_after_body_rolls_back(
    m2_runtime_registration, monkeypatch
):
    r, session, _, _, spec, _ = m2_transaction_fixture(
        m2_runtime_registration, monkeypatch
    )
    with pytest.raises(runtime.RuntimeUnavailable), r.transaction(object()):
        session.calls.append("synthetic_entity_and_audit")
        spec["state"] = "FROZEN"
    assert "rollback" in session.calls and "commit" not in session.calls
    assert session.closed


@pytest.mark.parametrize("phase", ["before_body", "after_body"])
def test_common_m2_same_session_identity_change_rolls_back(
    m2_runtime_registration, monkeypatch, phase
):
    r, session, identity, owner, _, _ = m2_transaction_fixture(
        m2_runtime_registration, monkeypatch
    )
    calls = []

    def verify(material, participant):
        assert participant is session and participant.in_transaction()
        calls.append(participant)
        return (
            runtime.AuthenticatedTenant(uuid4(), identity.principal_id)
            if len(calls) == (1 if phase == "before_body" else 2)
            else identity
        )

    owner.verify_in_transaction = verify
    with (
        pytest.raises(runtime.RuntimeUnavailable, match="identity changed"),
        r.transaction(object()),
    ):
        if phase == "before_body":
            pytest.fail("tenant mismatch must close before business")
        session.calls.append("synthetic_business_write")
    assert "rollback" in session.calls and "commit" not in session.calls


def test_common_m2_requires_owning_connection_identity_capability(
    m2_runtime_registration, monkeypatch
):
    r, session, identity, _, _, _ = m2_transaction_fixture(
        m2_runtime_registration, monkeypatch
    )
    r._identity = SimpleNamespace(verify=lambda material: identity)
    with pytest.raises(runtime.RuntimeUnavailable), r.transaction(object()):
        pytest.fail("missing transactional identity must not fall back")
    assert "rollback" in session.calls


def test_common_m2_d_only_does_not_fabricate_missing_g(
    m2_runtime_registration, monkeypatch
):
    r, session, identity, _, _, _ = m2_transaction_fixture(
        m2_runtime_registration, monkeypatch
    )
    r._providers = runtime.ProviderFactories(
        lambda participant, tenant: SimpleNamespace(
            session=participant, tenant_id=tenant
        )
    )
    with r.transaction(object()) as transaction:
        assert transaction.repository is None
        transaction.require_participant(session, identity.tenant_id)
    assert "commit" in session.calls


def test_common_m2_two_tenants_are_taken_only_from_identity(
    m2_runtime_registration, monkeypatch
):
    _, _, current = m2_current_fixture(m2_runtime_registration, monkeypatch)
    first = runtime.AuthenticatedTenant(uuid4(), uuid4())
    second = runtime.AuthenticatedTenant(uuid4(), uuid4())
    session_list = []
    active = [first]

    def sessions():
        session = DummySession()
        session_list.append(session)
        return session

    owner = SimpleNamespace(
        verify=lambda material: active[0],
        verify_in_transaction=lambda material, session: active[0],
    )
    factory = lambda s, t: SimpleNamespace(session=s, tenant_id=t)
    monkeypatch.setattr(runtime, "verify_runtime_connection", lambda s: None)
    monkeypatch.setattr(runtime, "verify_business_schema", lambda s: None)
    r = runtime.P1Runtime(
        runtime.ExecutionPermit(SOURCE, "RUNTIME"),
        sessions,
        owner,
        runtime.ProviderFactories(factory, factory),
        current=current,
    )
    for identity in (first, second):
        active[0] = identity
        with r.transaction({"tenant_id": str(uuid4())}) as tx:
            assert tx.tenant_id == identity.tenant_id
    assert len(session_list) == 2
    for session, identity in zip(session_list, (first, second), strict=True):
        tenant = [
            call[1]["tenant"]
            for call in session.calls
            if isinstance(call, tuple) and "set_config" in call[0]
        ]
        assert tenant == [str(identity.tenant_id)]
        assert session.closed


def test_common_m2_late_audit_failure_remains_atomic(
    m2_runtime_registration, monkeypatch
):
    r, session, _, _, _, _ = m2_transaction_fixture(
        m2_runtime_registration, monkeypatch
    )
    with pytest.raises(ValueError, match="audit"), r.transaction(object()):
        session.calls.append("synthetic_entity")
        raise ValueError("synthetic late audit failure")
    assert "rollback" in session.calls and "commit" not in session.calls


def test_common_m2_unknown_original_key_read_never_resends(
    m2_runtime_registration, monkeypatch
):
    r, session, _, _, _, _ = m2_transaction_fixture(
        m2_runtime_registration, monkeypatch
    )
    key = uuid4()
    reader = Mock(return_value="UNKNOWN")
    assert r.original_outcome(object(), key, reader) == "UNKNOWN"
    reader.assert_called_once()
    assert reader.call_args.args[1] == key
    assert session.closed


def test_common_m2_recovered_receipt_hidden_after_current_revoke(
    m2_runtime_registration, monkeypatch
):
    r, session, _, _, spec, _ = m2_transaction_fixture(
        m2_runtime_registration, monkeypatch
    )

    def read(transaction, key):
        spec["state"] = "FROZEN"
        return "ORIGINAL_PRIVATE_RECEIPT"

    with pytest.raises(runtime.RuntimeUnavailable):
        r.original_outcome(object(), uuid4(), read)
    assert "rollback" in session.calls and "commit" not in session.calls


@pytest.mark.parametrize("key", [None, True, "old-key", UUID(int=0)])
def test_common_m2_invalid_recovery_key_opens_no_session(
    m2_runtime_registration, monkeypatch, key
):
    r, _, _, _, _, _ = m2_transaction_fixture(m2_runtime_registration, monkeypatch)
    r._sessions = Mock(side_effect=AssertionError("no session"))
    with pytest.raises(runtime.RuntimeUnavailable):
        r.original_outcome(object(), key, Mock())
    r._sessions.assert_not_called()


def test_common_m2_commit_ack_loss_keeps_original_key_semantics(
    m2_runtime_registration, monkeypatch
):
    r, session, _, _, _, _ = m2_transaction_fixture(
        m2_runtime_registration, monkeypatch
    )
    session.commit_fails = True
    with pytest.raises(runtime.CommitUncertain, match="original operation"):
        r.original_outcome(object(), uuid4(), Mock(return_value="RECORDED"))
    assert session.closed


def test_common_m2_actual_d_package_load_is_offline_and_exact():
    modules = runtime.fixed_m2_modules(ROOT / "src", "D")
    assert modules["ferx.modules.security.identity"].__file__
    assert (
        runtime.M2_PROVIDER_SOURCES["D"] == "95023c99b94441ef9853deb1d31663ef188ce423"
    )


def test_common_m2_changed_package_denied_before_import(tmp_path, monkeypatch):
    pins = runtime.M2_FIXED_PROVIDER_FILES["D"]
    for relative in pins:
        target = tmp_path / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes((ROOT / "src" / relative).read_bytes())
    target = tmp_path / "ferx/modules/security/dev.py"
    target.write_bytes(target.read_bytes() + b"\n# synthetic mutation\n")
    importer = Mock(side_effect=AssertionError("wrong bytes must not import"))
    monkeypatch.setattr(runtime.importlib, "import_module", importer)
    with pytest.raises(runtime.RuntimeUnavailable, match="bytes differ"):
        runtime.fixed_m2_modules(tmp_path, "D")
    importer.assert_not_called()


@pytest.mark.parametrize("group", ["C", "G", "F"])
def test_common_m2_missing_package_is_not_implicitly_installed(group, tmp_path):
    # A source label is no installation; independent of later peer merges.
    with pytest.raises(runtime.RuntimeUnavailable):
        runtime.fixed_m2_modules(tmp_path / "src", group)


def test_common_m2_identity_owner_receives_owning_session(
    m2_runtime_registration, monkeypatch
):
    # Exact installed D class; synthetic response/admission only, no D JWT/PG claim.
    _, _, current = m2_current_fixture(m2_runtime_registration, monkeypatch)
    module = runtime.fixed_m2_modules(ROOT / "src", "D")[
        "ferx.modules.security.identity"
    ]
    application = module.IdentityApplication()
    application._admission = Mock()
    context = runtime.AuthenticatedTenant(uuid4(), uuid4())
    verify = Mock(
        return_value=SimpleNamespace(decision="VERIFIED", trusted_context=context)
    )
    monkeypatch.setattr(application, "verify_identity", verify)
    verifier = runtime.M2IdentityVerifier(application, ROOT / "src", current)
    material, session = object(), DummySession()
    assert verifier.verify(material) == context
    assert verifier.verify_in_transaction(material, session) == context
    assert verify.call_args_list[0].kwargs == {"session": None}
    assert verify.call_args_list[1].kwargs == {"session": session}


def test_common_m2_wrong_identity_owner_closes_before_engine(
    m2_runtime_registration, monkeypatch
):
    spec, control, _, _, _, _ = m2_runtime_registration
    m2_current_fixture(m2_runtime_registration, monkeypatch)
    engine = Mock(side_effect=AssertionError("must not create engine"))
    monkeypatch.setattr(runtime, "runtime_engine", engine)
    with pytest.raises(runtime.RuntimeUnavailable, match="actual admitted D"):
        runtime.P1Runtime.from_m2_url(
            "postgresql+psycopg://invalid/",
            runtime.ExecutionPermit(SOURCE, "RUNTIME"),
            SimpleNamespace(_admission=True),
            ROOT / "src",
            lambda: spec,
            control,
        )
    engine.assert_not_called()


def test_common_m2_peer_identity_failure_does_not_expose_material(
    m2_runtime_registration, monkeypatch
):
    _, _, current = m2_current_fixture(m2_runtime_registration, monkeypatch)
    module = runtime.fixed_m2_modules(ROOT / "src", "D")[
        "ferx.modules.security.identity"
    ]
    application = module.IdentityApplication()
    application._admission = Mock()
    monkeypatch.setattr(
        application, "verify_identity", Mock(side_effect=ValueError("private-token"))
    )
    verifier = runtime.M2IdentityVerifier(application, ROOT / "src", current)
    with pytest.raises(runtime.RuntimeUnavailable) as error:
        verifier.verify(object())
    assert str(error.value) == "current D identity is unavailable"
    assert error.value.__cause__ is None


COMMON_M2_LIVE = os.environ.get("FERX_RUN_COMMON_M2_DEV_TESTS") == "1"


@pytest.fixture
def common_m2_live():
    # Only a newly captured COMMON-M2 RUNTIME tuple can activate this fixture.
    # No M1 VERIFY permit or previous D runtime is accepted.
    path = Path(os.environ["FERX_TASK_BASELINE"])

    def read():
        baseline = json.loads(path.read_bytes())
        if baseline.get("current_task_id") != "P1-COMMON-M2-01":
            raise runtime.RuntimeUnavailable("COMMON M2 current task required")
        return dict(baseline["per_task_records"]["P1-COMMON-M2-01"])

    evidence = Path(os.environ["FERX_EVIDENCE_ROOT"])
    permit = runtime.load_admitted_runtime(
        read(), os.environ["FERX_SOURCE_COMMIT"], evidence
    )
    current = runtime.M2RuntimeBinding(permit, read, evidence)
    engine = runtime.runtime_engine(os.environ["FERX_RUNTIME_DATABASE_URL"], permit)
    try:
        yield SimpleNamespace(
            engine=engine,
            permit=permit,
            current=current,
            read=read,
            evidence=evidence,
        )
    finally:
        engine.dispose()


def common_m2_pg_runtime(live, identity, current=None):
    # Synthetic maintained identity. Only actual PG role, RLS, pool and rollback
    # are tested here; real D JWT/current-principal consumption remains separate.
    def verify_in_transaction(material, session):
        tenant = session.scalar(
            text("SELECT pg_catalog.current_setting('ferx.tenant_id', true)")
        )
        assert tenant == str(identity.tenant_id)
        assert session.in_transaction()
        return identity

    owner = SimpleNamespace(
        verify=lambda material: identity, verify_in_transaction=verify_in_transaction
    )
    repository = lambda s, t: SimpleNamespace(session=s, tenant_id=t)
    return runtime.P1Runtime(
        live.permit,
        runtime.sessionmaker(bind=live.engine, expire_on_commit=False),
        owner,
        runtime.ProviderFactories(repository),
        current=current or live.current,
    )


@pytest.mark.skipif(
    not COMMON_M2_LIVE, reason="NOT_RUN: exact new COMMON-M2 restricted DEV admission"
)
def test_common_m2_pg_role_rls_pool_identity_and_unset(common_m2_live):
    live = common_m2_live
    a, b = (runtime.AuthenticatedTenant(uuid4(), uuid4()) for _ in range(2))
    event, reference = uuid4(), uuid4()
    first = common_m2_pg_runtime(live, a)
    with first.transaction({"tenant_id": str(b.tenant_id)}) as transaction:
        session = transaction.participant_session
        assert transaction.tenant_id == a.tenant_id
        assert transaction.repository is None
        insert_audit(session, a.tenant_id, event, reference)
    with common_m2_pg_runtime(live, b).transaction(object()) as transaction:
        assert (
            transaction.participant_session.scalar(
                text(
                    "SELECT count(*) FROM public.d_audit_events WHERE event_id=:event"
                ),
                {"event": event},
            )
            == 0
        )
    with first.transaction(object()) as transaction:
        assert (
            transaction.participant_session.scalar(
                text(
                    "SELECT count(*) FROM public.d_audit_events WHERE event_id=:event"
                ),
                {"event": event},
            )
            == 1
        )
    with live.engine.connect() as connection:
        runtime.verify_runtime_connection(connection)
        assert connection.scalar(
            text("SELECT pg_catalog.current_setting('ferx.tenant_id',true)")
        ) in (None, "")
        assert (
            connection.scalar(
                text(
                    "SELECT count(*) FROM public.d_audit_events WHERE event_id=:event"
                ),
                {"event": event},
            )
            == 0
        )


@pytest.mark.skipif(
    not COMMON_M2_LIVE, reason="NOT_RUN: exact new COMMON-M2 restricted DEV admission"
)
def test_common_m2_pg_late_audit_failure_rolls_back(common_m2_live):
    live = common_m2_live
    identity = runtime.AuthenticatedTenant(uuid4(), uuid4())
    event, reference = uuid4(), uuid4()
    r = common_m2_pg_runtime(live, identity)
    with (
        pytest.raises(runtime.RuntimeUnavailable),
        r.transaction(object()) as transaction,
    ):
        insert_audit(
            transaction.participant_session, identity.tenant_id, event, reference
        )
        insert_audit(
            transaction.participant_session, identity.tenant_id, event, reference
        )
    with tenant_connection(live.engine, identity.tenant_id) as connection:
        assert (
            connection.scalar(
                text(
                    "SELECT count(*) FROM public.d_audit_events WHERE event_id=:event"
                ),
                {"event": event},
            )
            == 0
        )


@pytest.mark.skipif(
    not COMMON_M2_LIVE, reason="NOT_RUN: exact new COMMON-M2 restricted DEV admission"
)
def test_common_m2_pg_late_current_revoke_rolls_back(common_m2_live):
    live = common_m2_live
    # Revoke an in-memory view after the body, without changing protected control.
    spec = live.read()
    current = runtime.M2RuntimeBinding(live.permit, lambda: spec, live.evidence)
    identity = runtime.AuthenticatedTenant(uuid4(), uuid4())
    event, reference = uuid4(), uuid4()
    r = common_m2_pg_runtime(live, identity, current)
    with (
        pytest.raises(runtime.RuntimeUnavailable),
        r.transaction(object()) as transaction,
    ):
        insert_audit(
            transaction.participant_session, identity.tenant_id, event, reference
        )
        spec["state"] = "FROZEN"
    with tenant_connection(live.engine, identity.tenant_id) as connection:
        assert (
            connection.scalar(
                text(
                    "SELECT count(*) FROM public.d_audit_events WHERE event_id=:event"
                ),
                {"event": event},
            )
            == 0
        )


@pytest.mark.skipif(
    not COMMON_M2_LIVE, reason="NOT_RUN: exact new COMMON-M2 restricted DEV admission"
)
def test_common_m2_pg_original_key_unknown_then_original_receipt(common_m2_live):
    live = common_m2_live
    identity = runtime.AuthenticatedTenant(uuid4(), uuid4())
    event, key = uuid4(), uuid4()
    r = common_m2_pg_runtime(live, identity)
    calls = []

    def original_read(transaction, original_key):
        calls.append(original_key)
        result = transaction.participant_session.scalar(
            text("SELECT event_id FROM public.d_audit_events WHERE audit_ref=:key"),
            {"key": original_key},
        )
        return "UNKNOWN" if result is None else result

    assert r.original_outcome(object(), key, original_read) == "UNKNOWN"
    with r.transaction(object()) as transaction:
        insert_audit(transaction.participant_session, identity.tenant_id, event, key)
    assert r.original_outcome(object(), key, original_read) == event
    assert calls == [key, key]
    with tenant_connection(live.engine, identity.tenant_id) as connection:
        assert (
            connection.scalar(
                text("SELECT count(*) FROM public.d_audit_events WHERE audit_ref=:key"),
                {"key": key},
            )
            == 1
        )


def test_common_m2_revoke_during_flush_rolls_back(m2_runtime_registration, monkeypatch):
    r, session, _, _, spec, _ = m2_transaction_fixture(
        m2_runtime_registration, monkeypatch
    )
    original = session.flush

    def flush():
        original()
        spec["state"] = "FROZEN"

    session.flush = flush
    with pytest.raises(runtime.RuntimeUnavailable), r.transaction(object()):
        session.calls.append("synthetic_entity")
    assert "rollback" in session.calls and "commit" not in session.calls


# Synthetic C approval records and gateways below never issue an actual approval.
def m2_c_approved_fixture(registration, monkeypatch):
    spec, control, store, _, _, _ = registration
    record = {
        "task_id": "P1-C-M2-01",
        "phase": "P1",
        "milestone": "M2",
        "module": "C",
        "decision": "APPROVED",
        "source_commit": runtime.M2_PROVIDER_SOURCES["C"],
        "actual_main_commit": SOURCE,
        "main_check": {"exit_code": 0},
    }
    spec["prerequisite_approvals"]["P1-C-M2-01"] = {
        **store("reviews/C.json", record, "record_sha256"),
        "source_commit": record["source_commit"],
    }
    from scripts import ferx_sandbox as sandbox

    seal = {key: spec[key] for key in sandbox.M2_BINDING_FIELDS}
    seal.update(
        schema="FERX-P1-M2-TASK-ADMISSION-v1",
        publisher="gpt-coordinator",
        decision="APPROVED_TASK_SCOPE",
    )
    spec["m2_admission"] = store("m2/scope/public.json", seal)
    _, _, current = m2_current_fixture(registration, monkeypatch)
    return current, record, spec, store, control


@pytest.mark.parametrize(
    "fault",
    [
        "missing",
        "wrong_source",
        "unapproved",
        "M1",
        "wrong_module",
        "bad_install",
        "bytes_changed",
    ],
)
def test_common_m2_c_approval_requires_current_exact_protected_install(
    m2_runtime_registration, monkeypatch, fault
):
    current, record, spec, store, control = m2_c_approved_fixture(
        m2_runtime_registration, monkeypatch
    )
    current.require_c_approval()
    if fault == "missing":
        spec["prerequisite_approvals"].pop("P1-C-M2-01")
    elif fault == "bytes_changed":
        (control / "reviews/C.json").write_text("{}")
    else:
        if fault == "wrong_source":
            record["source_commit"] = "9" * 40
        elif fault == "unapproved":
            record["decision"] = "RETURN_FOR_REPAIR"
        elif fault == "M1":
            record["milestone"] = "M1"
        elif fault == "wrong_module":
            record["module"] = "L"
        else:
            record["main_check"]["exit_code"] = 1
        spec["prerequisite_approvals"]["P1-C-M2-01"] = {
            **store("reviews/C.json", record, "record_sha256"),
            "source_commit": record["source_commit"],
        }
    with pytest.raises(runtime.RuntimeUnavailable, match="approved C"):
        current.require_c_approval()


def test_common_m2_c_approval_replacement_during_read_rejected(
    m2_runtime_registration, monkeypatch
):
    from scripts import ferx_sandbox as sandbox

    current, _, spec, _, _ = m2_c_approved_fixture(m2_runtime_registration, monkeypatch)
    original = sandbox.read_bound_record
    reads = []

    def replace_after_read(*args, **kwargs):
        result = original(*args, **kwargs)
        if len(args) > 2 and args[2] == "reviews" and result.get("module") == "C":
            reads.append(result)
            spec["prerequisite_approvals"].pop("P1-C-M2-01", None)
        return result

    monkeypatch.setattr(sandbox, "read_bound_record", replace_after_read)
    with pytest.raises(runtime.RuntimeUnavailable):
        current.require_c_approval()
    assert reads


@pytest.mark.parametrize("provider_state", ["missing", "mismatched"])
def test_common_m2_c_factory_missing_provider_fails_before_constructor(
    m2_runtime_registration, monkeypatch, tmp_path, provider_state
):
    current, _, _, _, _ = m2_c_approved_fixture(m2_runtime_registration, monkeypatch)
    # Explicit bad deployment input: independent of which approved C bytes are
    # installed in the author tree or the exact integration candidate.
    root = tmp_path / "provider-src"
    root.mkdir()
    if provider_state == "mismatched":
        for relative in runtime.M2_FIXED_PROVIDER_FILES["C"]:
            path = root / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"explicit mismatched provider fixture")
    bound = Mock()
    monkeypatch.setattr(runtime, "bound_url", bound)
    reason = (
        "fixed provider is not installed"
        if provider_state == "missing"
        else "fixed provider bytes differ"
    )
    with pytest.raises(runtime.RuntimeUnavailable, match=reason):
        runtime.fixed_c_record_gateway(
            root,
            "unused-secret",
            runtime.ExecutionPermit(SOURCE, "RUNTIME"),
            current=current,
        )
    bound.assert_not_called()


def test_common_m2_c_factory_needs_same_runtime_permit(
    m2_runtime_registration, monkeypatch
):
    current, _, _, _, _ = m2_c_approved_fixture(m2_runtime_registration, monkeypatch)
    providers = Mock()
    monkeypatch.setattr(runtime, "fixed_m2_modules", providers)
    for permit in (
        runtime.ExecutionPermit("9" * 40, "RUNTIME"),
        runtime.ExecutionPermit(SOURCE, "VERIFY"),
    ):
        with pytest.raises(runtime.RuntimeUnavailable):
            runtime.fixed_c_record_gateway(
                ROOT / "src", "unused-secret", permit, current=current
            )
    providers.assert_not_called()


def synthetic_m2_c_adapter(registration, monkeypatch):
    current, _record, spec, _store, _control = m2_c_approved_fixture(
        registration, monkeypatch
    )

    class Gateway:
        def __init__(self):
            self.consume_in_transaction = Mock(return_value="SIMULATED_RECORDED")

    class Proof:
        operation_id = str(uuid4())
        claim_proof_id = str(uuid4())
        holder_id = "synthetic-owner-holder"
        lease_epoch = 3

    gateway = Gateway()
    fence = SimpleNamespace(verify_in_transaction=Mock(return_value=True))
    digest = Mock(return_value="c" * 64)
    c = {
        "ferx.modules.workflow.gateway": SimpleNamespace(RecordOnlyGateway=Gateway),
        "ferx.modules.workflow.rules": SimpleNamespace(binding_digest=digest),
    }
    l = {
        "ferx.modules.instances.runtime_publish": SimpleNamespace(
            ClaimProof=Proof, PgCApprovalFence=lambda: fence
        )
    }
    selected = []

    def m2_modules(root, group):
        selected.append(group)
        return c

    def m1_modules(root, group):
        assert group == "L"  # M2 C never uses the M1 C pins or a G caller.
        return l

    monkeypatch.setattr(runtime, "fixed_m2_modules", m2_modules)
    monkeypatch.setattr(runtime, "fixed_readonly_modules", m1_modules)
    adapter = runtime.CRecordOnlyLApproval(ROOT / "src", gateway, current=current)
    return SimpleNamespace(
        adapter=adapter,
        gateway=gateway,
        proof=Proof(),
        fence=fence,
        digest=digest,
        current=current,
        spec=spec,
        selected=selected,
    )


@pytest.mark.parametrize(
    "fault", ["none", "peer_error", "late_revoke", "missing_C_after_fence"]
)
def test_common_m2_c_existing_claim_uses_original_cursor_and_rolls_back_refusal(
    m2_runtime_registration, monkeypatch, fault
):
    from psycopg import Error

    b = synthetic_m2_c_adapter(m2_runtime_registration, monkeypatch)
    tenant, profile = str(uuid4()), str(uuid4())
    cursor = object()

    def consume(*args, **kwargs):
        if fault == "peer_error":
            raise ValueError("do-not-expose-peer-secret")
        if fault == "late_revoke":
            b.spec["state"] = "FROZEN"
        return "SIMULATED_RECORDED"

    b.gateway.consume_in_transaction.side_effect = consume
    if fault == "missing_C_after_fence":

        def fence(*args):
            b.spec["prerequisite_approvals"].pop("P1-C-M2-01")
            return True

        b.fence.verify_in_transaction.side_effect = fence
    call = lambda: b.adapter.verify_in_transaction(
        cursor, tenant, b.proof, f"l.instance_profile:{tenant}:{profile}:2", "a" * 64
    )
    if fault == "none":
        assert call() is True
    else:
        with pytest.raises(
            Error, match="current C transaction consumption refused"
        ) as caught:
            call()
        assert "do-not-expose" not in str(caught.value)
    assert b.selected == ["C"]
    if fault == "missing_C_after_fence":
        b.gateway.consume_in_transaction.assert_not_called()
    else:
        args, kwargs = b.gateway.consume_in_transaction.call_args
        assert args == (cursor,)
        assert kwargs == {
            "tenant_id": tenant,
            "operation_id": b.proof.operation_id,
            "claim_proof_id": b.proof.claim_proof_id,
            "holder_id": b.proof.holder_id,
            "lease_epoch": 3,
            "target_ref": f"l.instance_profile:{tenant}:{profile}:2",
            "bound_digest": "c" * 64,
        }


def test_common_m2_c_wrong_tenant_never_consumes_owner_claim(
    m2_runtime_registration, monkeypatch
):
    b = synthetic_m2_c_adapter(m2_runtime_registration, monkeypatch)
    assert (
        b.adapter.verify_in_transaction(
            object(),
            str(uuid4()),
            b.proof,
            f"l.instance_profile:{uuid4()}:{uuid4()}:1",
            "a" * 64,
        )
        is False
    )
    b.fence.verify_in_transaction.assert_not_called()
    b.gateway.consume_in_transaction.assert_not_called()


def test_common_m1_c_factory_keeps_legacy_selection(monkeypatch):
    gateway = Mock(return_value=object())
    providers = Mock(
        return_value={
            "ferx.modules.workflow.gateway": SimpleNamespace(RecordOnlyGateway=gateway)
        }
    )
    monkeypatch.setattr(runtime, "fixed_readonly_modules", providers)
    monkeypatch.setattr(runtime, "fixed_m2_modules", Mock(side_effect=AssertionError))
    url = Mock()
    url.render_as_string.return_value = "synthetic-restricted-url"
    monkeypatch.setattr(runtime, "bound_url", Mock(return_value=url))
    result = runtime.fixed_c_record_gateway(
        ROOT / "src", "synthetic", runtime.ExecutionPermit(SOURCE, "RUNTIME")
    )
    providers.assert_called_once_with(ROOT / "src", "C")
    gateway.assert_called_once_with("synthetic-restricted-url")
    assert result is gateway.return_value


COMMON_M2_C_LIVE = os.environ.get("FERX_RUN_COMMON_M2_C_DEV_TESTS") == "1"


@pytest.mark.skipif(
    not COMMON_M2_C_LIVE,
    reason="NOT_RUN: new exact COMMON source with approved C bytes and C fixture scope",
)
@pytest.mark.parametrize(
    "mode", ["success", "late_audit_failure", "late_current_revoke"]
)
def test_common_m2_pg_c_owned_claim_same_transaction(common_m2_live, mode):
    """C public synthetic issuance/claim, then actual shared C consume/audit rollback.

    This opt-in explicitly requests new C-owned fixture writes. It never treats
    installation as an enterprise approval and has no G/F/L publish or JWT claim.
    """
    from datetime import UTC, datetime, timedelta

    live = common_m2_live
    spec = live.read()
    current = runtime.M2RuntimeBinding(live.permit, lambda: spec, live.evidence)
    current.require_c_approval()
    gateway = runtime.fixed_c_record_gateway(
        ROOT / "src", live.engine.url, live.permit, current=current
    )
    l = runtime.fixed_readonly_modules(ROOT / "src", "L")[
        "ferx.modules.instances.runtime_publish"
    ]
    adapter = runtime.CRecordOnlyLApproval(ROOT / "src", gateway, current=current)
    identity = runtime.AuthenticatedTenant(uuid4(), uuid4())
    operation, approval, claim, profile, event, audit_ref = (uuid4() for _ in range(6))
    target = f"l.instance_profile:{identity.tenant_id}:{profile}:1"
    parameter_digest = hashlib.sha256(operation.bytes).hexdigest()
    now = datetime.now(UTC)
    d = runtime.fixed_m2_modules(ROOT / "src", "D")
    r = common_m2_pg_runtime(live, identity, current)
    # Explicit synthetic D fixture through its public repository. C refuses an
    # absent owner; C is never asked to insert a principal or invent authority.
    principal = d["ferx.modules.security.management"].PrincipalRecord(
        tenant_id=identity.tenant_id,
        principal_id=identity.principal_id,
        create_ref="synthetic.common_m2." + identity.principal_id.hex,
        principal_kind="USER",
        revision=1,
        identity_revision=1,
        policy_revision=1,
        revoked=False,
    )
    with r.transaction(object()) as tx:
        d["ferx.modules.security.postgres"].PostgresSecurityRepository(
            tx.participant_session, tx.tenant_id
        ).save_principal(principal)
    issued = gateway.issue_record_approval(
        tenant_id=identity.tenant_id,
        task_id=uuid4(),
        operation_id=operation,
        approval_id=approval,
        owner_principal_id=identity.principal_id,
        expires_at=now + timedelta(minutes=5),
        idempotency_key=uuid4(),
        target_ref=target,
        param_digest=parameter_digest,
        quantity=1,
        revision=1,
        principal_id=identity.principal_id,
    )
    claimed = gateway.claim(
        tenant_id=identity.tenant_id,
        operation_id=operation,
        approval_id=approval,
        claim_id=claim,
        intent_id=uuid4(),
        holder_id="synthetic.common-m2-c",
        lease_epoch=1,
        lease_expires_at=now + timedelta(minutes=2),
        now=now,
        expected_revision=1,
    )
    proof = l.ClaimProof(
        str(operation), str(claim), claimed.holder_id, claimed.lease_epoch
    )
    assert issued.bound_digest != parameter_digest
    before = gateway.read_cycle(tenant_id=identity.tenant_id, operation_id=operation)
    assert before is not None and before.claim_state == "CLAIMED"

    def consume_and_audit():
        with r.transaction(object()) as tx:
            connection = (
                tx.participant_session.connection().connection.driver_connection
            )
            with connection.cursor() as cursor:
                assert adapter.verify_in_transaction(
                    cursor, str(tx.tenant_id), proof, target, parameter_digest
                )
            insert_audit(tx.participant_session, identity.tenant_id, event, audit_ref)
            if mode == "late_audit_failure":
                insert_audit(
                    tx.participant_session, identity.tenant_id, event, audit_ref
                )
            if mode == "late_current_revoke":
                spec["state"] = "FROZEN"

    if mode == "success":
        consume_and_audit()
    else:
        with pytest.raises(runtime.RuntimeUnavailable):
            consume_and_audit()
    after = gateway.read_cycle(tenant_id=identity.tenant_id, operation_id=operation)
    if mode == "success":
        assert after.state == "SIMULATED_RECORDED"
        assert after.claim_state == after.approval_state == "CONSUMED"
        # Same operation cannot consume again through this fence.
        with (
            r.transaction(object()) as tx,
            tx.participant_session.connection().connection.driver_connection.cursor() as cursor,
        ):
            assert not adapter.verify_in_transaction(
                cursor, str(tx.tenant_id), proof, target, parameter_digest
            )
    else:
        assert after == before
    assert gateway.read_cycle(tenant_id=uuid4(), operation_id=operation) is None
    with tenant_connection(live.engine, identity.tenant_id) as connection:
        assert connection.scalar(
            text("SELECT count(*) FROM public.d_audit_events WHERE event_id=:event"),
            {"event": event},
        ) == (1 if mode == "success" else 0)


def test_common_m2_g_owning_session_checked_at_all_commit_boundaries(
    m2_runtime_registration, monkeypatch
):
    r, session, _, _, _, _ = m2_transaction_fixture(
        m2_runtime_registration, monkeypatch
    )
    seen = []

    def verify(participant):
        assert participant is session and participant.in_transaction()
        seen.append(participant)

    r._configuration_admission = SimpleNamespace(verify_session=verify)
    with r.transaction(object()):
        assert len(seen) == 1
    assert seen == [session, session, session]
    assert "commit" in session.calls


@pytest.mark.parametrize("phase", ["before_body", "after_body", "after_flush"])
def test_common_m2_g_late_admission_refusal_rolls_back(
    m2_runtime_registration, monkeypatch, phase
):
    r, session, _, _, _, _ = m2_transaction_fixture(
        m2_runtime_registration, monkeypatch
    )
    seen = []

    def verify(participant):
        assert participant is session
        seen.append(participant)
        if len(seen) == {"before_body": 1, "after_body": 2, "after_flush": 3}[phase]:
            raise ValueError("do-not-expose-peer-G-detail")

    r._configuration_admission = SimpleNamespace(verify_session=verify)
    with (
        pytest.raises(
            runtime.RuntimeUnavailable, match="current G owning connection"
        ) as caught,
        r.transaction(object()),
    ):
        assert phase != "before_body"
        session.calls.append("synthetic_G_change_and_D_audit")
    assert "do-not-expose" not in str(caught.value)
    assert "rollback" in session.calls and "commit" not in session.calls
    assert session.closed


COMMON_M2_G_LIVE = os.environ.get("FERX_RUN_COMMON_M2_G_DEV_TESTS") == "1"


@pytest.mark.skipif(
    not COMMON_M2_G_LIVE,
    reason="NOT_RUN: new COMMON candidate with exact G02 4ca5400 bytes and G fixture scope",
)
@pytest.mark.parametrize(
    "mode", ["success", "late_audit_failure", "late_current_revoke"]
)
def test_common_m2_pg_g_owning_session_and_atomic_state(common_m2_live, mode):
    """Actual G public repository/admission and D audit; synthetic identity only."""
    live = common_m2_live
    g = runtime.fixed_m2_modules(ROOT / "src", "G")
    d = runtime.fixed_m2_modules(ROOT / "src", "D")
    spec = live.read()
    current = runtime.M2RuntimeBinding(live.permit, lambda: spec, live.evidence)
    admission = g["ferx.modules.configuration.dev"].DevRuntimeAdmission()
    identity = runtime.AuthenticatedTenant(uuid4(), uuid4())

    def assemble(who):
        r = common_m2_pg_runtime(
            live, who, current if who == identity else live.current
        )
        r._providers = runtime.ProviderFactories(
            d["ferx.modules.security.postgres"].PostgresSecurityRepository,
            g["ferx.modules.configuration.postgres"].PostgresRepository,
        )
        r._configuration_admission = admission
        return r

    event, audit_ref = uuid4(), uuid4()
    record = g["ferx.modules.configuration.types"].ModuleState(
        tenant_id=identity.tenant_id,
        module_id="F",
        state="DISABLED",
        revision=1,
        manifest_version="synthetic.common.m2",
    )

    def change():
        with assemble(identity).transaction(object()) as tx:
            assert tx.repository.session is tx.participant_session
            tx.repository.save_module_state(record)
            insert_audit(tx.participant_session, identity.tenant_id, event, audit_ref)
            if mode == "late_audit_failure":
                insert_audit(
                    tx.participant_session, identity.tenant_id, event, audit_ref
                )
            if mode == "late_current_revoke":
                spec["state"] = "FROZEN"

    if mode == "success":
        change()
    else:
        with pytest.raises(runtime.RuntimeUnavailable):
            change()
    # Fresh original protected admission after the synthetic local revocation.
    r = common_m2_pg_runtime(live, identity)
    r._providers = runtime.ProviderFactories(
        d["ferx.modules.security.postgres"].PostgresSecurityRepository,
        g["ferx.modules.configuration.postgres"].PostgresRepository,
    )
    r._configuration_admission = admission
    with r.transaction(object()) as tx:
        found = tx.repository.module_state("F")
        assert (found is not None) == (mode == "success")
        if found is not None:
            assert found.state == "DISABLED" and found.revision == 1
        assert tx.participant_session.scalar(
            text("SELECT count(*) FROM public.d_audit_events WHERE event_id=:event"),
            {"event": event},
        ) == (1 if mode == "success" else 0)
    second = runtime.AuthenticatedTenant(uuid4(), uuid4())
    with assemble(second).transaction(object()) as tx:
        assert tx.repository.module_state("F") is None


# This L assembly fixture uses explicit synthetic public-shaped server ports.
# It tests composition/refusal only; it neither grants DEV access nor executes SQL.
def synthetic_common_m2_l_inputs(registration, monkeypatch):
    spec, _, current = m2_current_fixture(registration, monkeypatch)
    tenant, principal = uuid4(), uuid4()
    context = SimpleNamespace(
        tenant_id=tenant,
        principal_id=principal,
        identity_revision=1,
        policy_revision=1,
    )
    state = SimpleNamespace(
        context=context,
        verified=True,
        allowed=True,
        g_enabled=True,
        task="P1-COMMON-M2-01",
        read_hook=lambda: None,
        read_calls=[],
        connect_calls=[],
        last_connection=None,
    )
    l = runtime.fixed_readonly_modules((ROOT / "src"), "L")
    bridge = l["ferx.modules.instances.consumer_bridge"]
    committed = l["ferx.modules.instances.commit_0004"]

    class BoundD:
        def verify_identity(self):
            return SimpleNamespace(
                decision="VERIFIED" if state.verified else "UNAVAILABLE",
                trusted_context=state.context if state.verified else None,
            )

        def decide(self, action, resource, fields, **kwargs):
            return SimpleNamespace(
                decision="ALLOW" if state.allowed else "DENY",
                action=action,
                resource_ref=resource,
                tenant_id=kwargs["tenant_id"],
                principal_id=kwargs["principal_id"],
                runtime_authorization=True,
                authorization_scope="RESTRICTED_DEV",
                authorized_task_id=state.task,
                source=bridge.D_DECISION_SOURCE,
                identity_revision=1,
                policy_revision=1,
                allowed_fields=fields,
            )

    class DPorts:
        def bind(self, credentials):
            return BoundD()

    class BoundG:
        def module_state(self, module_id):
            assert module_id == "L"
            return SimpleNamespace(
                data={
                    "registration_state": "REGISTERED",
                    "state": "ENABLED" if state.g_enabled else "DISABLED",
                },
                runtime_authorization=False,
            )

    class GPorts:
        def bind(self, credentials):
            return BoundG()

    modules = {
        "ferx.modules.security.consumer_ports": SimpleNamespace(ConsumerPorts=DPorts),
        "ferx.modules.configuration.consumer_ports": SimpleNamespace(
            ConfigurationVersionPort=GPorts
        ),
    }

    def providers(root, binding):
        assert root == (ROOT / "src")
        if binding is not None:
            binding.require_current()
        return modules

    monkeypatch.setattr(runtime, "_application_provider_modules", providers)

    def owner_read(trusted, key, **kwargs):
        state.read_calls.append((trusted, key, kwargs))
        state.read_hook()
        return SimpleNamespace(code="UNKNOWN", request_key=key)

    monkeypatch.setattr(committed, "request_outcome", owner_read)
    apps = runtime.AdmittedDevApplications(
        None,
        None,
        None,
        None,
        lambda: None,
        SimpleNamespace(
            url="postgresql+psycopg://ferx_business_runtime:synthetic@127.0.0.1:15433/ferx_business_dev"
        ),
        DPorts(),
        GPorts(),
        runtime_current=current,
    )

    def compose(**extra):
        return runtime.admitted_l_publish_inputs(
            (ROOT / "src"),
            extra.get("apps", apps),
            object(),
            extra.get("permit", current._permit),
            extra.get("reader", current._reader),
            extra.get("root", current._root),
            current=extra.get("current", current),
        )

    return SimpleNamespace(
        spec=spec,
        current=current,
        apps=apps,
        state=state,
        context=context,
        compose=compose,
        l=l,
    )


def test_common_m2_l_exact_current_task_original_uuid_unknown_no_resend(
    m2_runtime_registration, monkeypatch
):
    b = synthetic_common_m2_l_inputs(m2_runtime_registration, monkeypatch)
    inputs = b.compose()
    assert inputs.permission._task == "P1-COMMON-M2-01"
    key = uuid4()
    result = inputs.request_outcome(key)
    assert result.code == "UNKNOWN"
    assert result.request_key == str(key)
    assert len(b.state.read_calls) == 1
    assert b.state.read_calls[0][1] == str(key)
    assert b.state.connect_calls == []


@pytest.mark.parametrize("key", ["", "foreign-key", None, 1, UUID(int=0)])
def test_common_m2_l_non_original_uuid_opens_no_owner_read(
    m2_runtime_registration, monkeypatch, key
):
    b = synthetic_common_m2_l_inputs(m2_runtime_registration, monkeypatch)
    inputs = b.compose()
    with pytest.raises(runtime.RuntimeUnavailable, match="original UUID"):
        inputs.request_outcome(key)
    assert b.state.read_calls == []


@pytest.mark.parametrize(
    "fault",
    [
        "current",
        "identity",
        "tenant",
        "principal",
        "identity_revision",
        "policy_revision",
        "permission",
        "M1_permission",
        "G_OFF",
    ],
)
def test_common_m2_l_late_readback_changes_hide_original_receipt(
    m2_runtime_registration, monkeypatch, fault
):
    b = synthetic_common_m2_l_inputs(m2_runtime_registration, monkeypatch)
    inputs = b.compose()

    def change():
        if fault == "current":
            b.spec["state"] = "FROZEN"
        elif fault == "identity":
            b.state.verified = False
        elif fault in {"tenant", "principal", "identity_revision", "policy_revision"}:
            values = dict(vars(b.context))
            field = {"tenant": "tenant_id", "principal": "principal_id"}.get(
                fault, fault
            )
            values[field] = uuid4() if fault in {"tenant", "principal"} else 2
            b.state.context = SimpleNamespace(**values)
        elif fault == "permission":
            b.state.allowed = False
        elif fault == "M1_permission":
            b.state.task = runtime.TASK_ID
        else:
            b.state.g_enabled = False

    b.state.read_hook = change
    with pytest.raises(runtime.RuntimeUnavailable):
        inputs.request_outcome(uuid4())
    assert len(b.state.read_calls) == 1  # a refusal cannot become a second send/read


@pytest.mark.parametrize(
    "fault", ["foreign_apps", "different_permit", "reader", "root"]
)
def test_common_m2_l_rejects_mixed_runtime_binding_before_ports(
    m2_runtime_registration, monkeypatch, fault, tmp_path
):
    b = synthetic_common_m2_l_inputs(m2_runtime_registration, monkeypatch)
    extra = {}
    if fault == "foreign_apps":
        extra["apps"] = runtime.AdmittedDevApplications(
            None,
            None,
            None,
            None,
            lambda: None,
            b.apps.engine,
            b.apps.security_ports,
            b.apps.configuration_ports,
        )
    elif fault == "different_permit":
        extra["permit"] = runtime.ExecutionPermit("9" * 40, "RUNTIME")
    elif fault == "reader":
        extra["reader"] = lambda: b.spec
    else:
        extra["root"] = tmp_path / "foreign-control"
    with pytest.raises(runtime.RuntimeUnavailable, match="L applications differ"):
        b.compose(**extra)
    assert b.state.read_calls == []


def test_common_m2_l_connect_revoke_after_role_probe_closes_connection(
    m2_runtime_registration, monkeypatch
):
    b = synthetic_common_m2_l_inputs(m2_runtime_registration, monkeypatch)
    owner = b.l["ferx.modules.instances.runtime_publish"]
    store_owner = b.l["ferx.modules.instances.runtime_store"]

    class Connection:
        closed = False

        @contextmanager
        def transaction(self):
            yield self

        @contextmanager
        def cursor(self):
            yield self

        def execute(self, sql):
            assert "current_database()" in sql

        def fetchone(self):
            b.spec["state"] = "FROZEN"
            return runtime.DATABASE, runtime.RUNTIME, runtime.RUNTIME, 17

        def close(self):
            self.closed = True

    connection = Connection()
    monkeypatch.setattr(owner, "_default_connect", lambda value: connection)
    monkeypatch.setattr(runtime, "_clear_session_state", lambda value: None)
    inputs = b.compose()
    with pytest.raises(store_owner.StoreUnreadable):
        inputs.store._connect(inputs.store._url)
    assert connection.closed


def test_common_m1_l_omitted_current_retains_legacy_key_and_task(
    m2_runtime_registration, monkeypatch
):
    b = synthetic_common_m2_l_inputs(m2_runtime_registration, monkeypatch)
    monkeypatch.setenv(
        "FERX_DEV_TASK_CONTEXT",
        json.dumps(
            {
                "task_id": runtime.TASK_ID,
                "base_commit": runtime.BASE_COMMIT,
                "source_commit": SOURCE,
            }
        ),
    )
    legacy = {"actual_dev_head": runtime.HEAD}
    monkeypatch.setattr(
        runtime, "load_admitted_runtime", lambda *args: b.current._permit
    )
    inputs = runtime.admitted_l_publish_inputs(
        (ROOT / "src"),
        b.apps,
        object(),
        b.current._permit,
        lambda: legacy,
        b.current._root,
    )
    assert inputs.permission._task == runtime.TASK_ID
    result = inputs.request_outcome("legacy-original-key")
    assert result.request_key == "legacy-original-key"
    assert len(b.state.read_calls) == 1


def test_common_m2_provider_selection_cannot_fall_back_to_m1(
    m2_runtime_registration, monkeypatch
):
    spec, _, current = m2_current_fixture(m2_runtime_registration, monkeypatch)
    calls = []

    def fixed(root, group):
        calls.append(group)
        if group == "G":
            spec["state"] = "FROZEN"
        return {group: group}

    monkeypatch.setattr(runtime, "fixed_m2_modules", fixed)
    monkeypatch.setattr(
        runtime, "fixed_provider_modules", lambda root: pytest.fail("M1 fallback")
    )
    with pytest.raises(runtime.RuntimeUnavailable):
        runtime._application_provider_modules((ROOT / "src"), current)
    assert calls == ["D", "G"]


def test_common_m2_application_current_binding_mismatch_opens_no_engine(
    m2_runtime_registration, monkeypatch
):
    _, _, current = m2_current_fixture(m2_runtime_registration, monkeypatch)
    monkeypatch.setattr(
        runtime, "runtime_engine", lambda *args: pytest.fail("engine opened")
    )
    with pytest.raises(runtime.RuntimeUnavailable, match="binding differs"):
        runtime.admitted_dev_applications(
            "synthetic",
            runtime.ExecutionPermit("9" * 40, "RUNTIME"),
            (ROOT / "src"),
            issuer_policy=object(),
            public_key=object(),
            realm=object(),
            revocations=object(),
            permissions=object(),
            catalog=object(),
            current=current,
        )


def test_common_m2_l_peer_identity_error_is_sanitized(
    m2_runtime_registration, monkeypatch
):
    b = synthetic_common_m2_l_inputs(m2_runtime_registration, monkeypatch)
    inputs = b.compose()

    def peer_error():
        raise ValueError("synthetic-private-token-must-not-leak")

    monkeypatch.setattr(inputs.permission._bound, "verify_identity", peer_error)
    with pytest.raises(runtime.RuntimeUnavailable) as caught:
        inputs.request_outcome(uuid4())
    assert "synthetic-private-token" not in str(caught.value)
    assert caught.value.__cause__ is None
    assert b.state.read_calls == []


@pytest.mark.parametrize("method", ["read_actions", "resolve_reference", "resolve"])
def test_common_m2_l_owner_metadata_late_current_revoke_is_hidden(
    m2_runtime_registration, monkeypatch, method
):
    spec, _, current = m2_current_fixture(m2_runtime_registration, monkeypatch)
    owner = runtime.GAndLPolicyMetadata.__new__(runtime.GAndLPolicyMetadata)
    owner._current = current

    def changed(*args):
        spec["state"] = "FROZEN"
        return {"revision": 1, "actions": []}

    owner._l = SimpleNamespace(resolve=changed, resolve_reference=changed)
    owner._g_vocabulary = SimpleNamespace(read_actions=changed)
    owner._d_vocabulary = SimpleNamespace(
        read_actions=lambda: SimpleNamespace(revision=1, actions=[])
    )
    owner._snapshot = SimpleNamespace(model_validate=lambda value: value)
    args = {
        "read_actions": (),
        "resolve_reference": (uuid4(), object(), "l.instance_profile:synthetic"),
        "resolve": (uuid4(), SimpleNamespace(object_type="instance_profile")),
    }
    with pytest.raises(runtime.RuntimeUnavailable):
        getattr(owner, method)(*args[method])


# New physical probes are inert until GPT captures this exact source/candidate
# and explicitly enables this flag. Synthetic issuer/realm/revocation callbacks
# are server fixtures; D decisions, owning repositories and G/L reads stay real.
COMMON_M2_APPLICATIONS_LIVE = (
    COMMON_M2_LIVE and os.environ.get("FERX_RUN_COMMON_M2_APPLICATION_DEV_TESTS") == "1"
)


class SyntheticM2LPublishAuditAuthority:
    """Explicit, one-publish DEV server grant, never an enterprise authority.

    D owns identity verification and append. This fixture only supplies its public
    EvidenceAuthority callback, scoped to an exact validated L audit event and the
    caller cursor. No grant is inferred from a request flag or a past ALLOW.
    """

    def __init__(self, modules, current):
        self.modules, self.current = modules, current
        self.revoked = False
        self.revoke_after_first_check = False
        self.checks = []
        self.active = None
        self.used = False

    def bind(self, apps, credentials, context):
        self.identity, self.credentials, self.context = (
            apps.identity,
            dict(credentials),
            context,
        )

    def _permit(self, context, operation, entity_id, digest, allowed=False):
        return self.modules["ferx.modules.security.application"].EvidencePermit(
            decision="ALLOW" if allowed else "DENY",
            data_kind="SYNTHETIC",
            tenant_id=context.tenant_id,
            principal_id=context.principal_id,
            operation=operation,
            entity_id=entity_id,
            payload_digest=digest,
            identity_revision=context.identity_revision,
            policy_revision=context.policy_revision,
            object_binding_verified=allowed,
            approval_reference_verified=allowed,
        )

    def authorize_evidence(self, context, operation, entity_id, digest):
        # No out-of-transaction capability, including query/change permissions.
        return self._permit(context, operation, entity_id, digest)

    def authorize_evidence_in_transaction(
        self, transaction, context, operation, entity_id, digest
    ):
        self.current.require_current()
        allowed = (
            not self.revoked
            and operation == "append_audit"
            and self.active is not None
            and self.active == (transaction, entity_id, digest)
            and all(
                getattr(context, field) == getattr(self.context, field)
                for field in (
                    "tenant_id",
                    "principal_id",
                    "identity_revision",
                    "policy_revision",
                )
            )
        )
        if allowed:
            # Public D JWT/realm/revocation/principal recheck on the L cursor.
            verified = self.identity.verify_identity(
                self.credentials, cursor=transaction
            )
            allowed = verified.decision == "VERIFIED" and all(
                getattr(verified.trusted_context, field) == getattr(context, field)
                for field in (
                    "tenant_id",
                    "principal_id",
                    "identity_revision",
                    "policy_revision",
                    "department_scope",
                )
            )
        self.current.require_current()
        self.checks.append((id(transaction), allowed))
        if allowed and self.revoke_after_first_check:
            self.revoked = True
        return self._permit(context, operation, entity_id, digest, allowed)

    def for_publish(self, appender, profile_id, parameter_digest):
        def append(cursor, event):
            self.current.require_current()
            public = {k: v for k, v in event.items() if not k.startswith("_")}
            model = self.modules["ferx.modules.security.management"].AuditEvent
            parsed = model.model_validate(public)
            if (
                self.used
                or self.active is not None
                or parsed.tenant_id != self.context.tenant_id
                or parsed.actor_id != self.context.principal_id
                or parsed.entity_id != profile_id
                or parsed.event_type != "l.instance_profile.published"
                or parsed.action != "l.instance_profile.publish"
                or parsed.result != "CREATED"
                or parsed.payload.parameter_digest != parameter_digest
            ):
                raise RuntimeError("synthetic one-publish audit scope differs")
            self.used = True
            canonical = self.modules[
                "ferx.modules.security.management"
            ].canonical_digest(parsed.model_dump(mode="json"))
            self.active = (cursor, profile_id, canonical)
            try:
                return appender.append(cursor, event)
            finally:
                self.active = None

        return SimpleNamespace(available=appender.available, append=append)


@pytest.fixture
def common_m2_public_applications(common_m2_live):
    from datetime import UTC, datetime

    import jwt
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from pydantic import SecretStr

    live = common_m2_live
    root = ROOT / "src"
    modules = {
        **runtime.fixed_m2_modules(root, "D"),
        **runtime.fixed_m2_modules(root, "G"),
    }
    spec = json.loads(json.dumps(live.read()))
    read = lambda: spec
    current = runtime.M2RuntimeBinding(live.permit, read, live.evidence)
    identity = modules["ferx.modules.security.identity"]
    directory = modules["ferx.modules.security.identity_directory"]
    dm = modules["ferx.modules.security.management"]
    dt = modules["ferx.modules.security.types"]
    dp = modules["ferx.modules.security.postgres"]
    gp = modules["ferx.modules.configuration.postgres"]
    gt = modules["ferx.modules.configuration.types"]
    catalog = modules["ferx.modules.configuration.consumer_catalog"].ConsumerCatalog()
    realms = {}
    composed = []

    class SyntheticServerRealm:
        revoked = False

        def read_binding(self, issuer, subject):
            if issuer != "ferx.synthetic.common.m2":
                return None
            tenant = realms.get(subject)
            if tenant is None:
                return None
            return directory.TrustedRealmBinding(
                tenant_id=tenant, tenant_active=True, instance_binding_confirmed=True
            )

        def token_revoked(self, issuer, token_ref):
            return self.revoked

    realm = SyntheticServerRealm()
    policy = identity.IssuerPolicy(
        policy_ref="synthetic.common.m2.public.v1",
        issuer="ferx.synthetic.common.m2",
        audience="ferx.synthetic.common.m2",
        max_lifetime_seconds=300,
        test_issuer=True,
        environment="DEV",
    )
    private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    public = SecretStr(
        private.public_key()
        .public_bytes(
            serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
        )
        .decode()
    )
    url = os.environ["FERX_RUNTIME_DATABASE_URL"]
    values = runtime.fixed_l_values(root, url)

    def compose(credentials, **extra):
        app = runtime.admitted_dev_applications(
            url,
            live.permit,
            root,
            issuer_policy=policy,
            public_key=public,
            realm=realm,
            revocations=realm,
            permissions=None,
            catalog=catalog,
            l_values=values,
            g_permission_credentials=credentials,
            current=current,
            **extra,
        )
        composed.append(app)
        return app

    def tenant_app(*, include_f=False, include_l_publish=False):
        tenant, principal = uuid4(), uuid4()
        subject = "synthetic.common.m2." + principal.hex
        realms[subject] = tenant
        now = datetime.now(UTC)
        token = jwt.encode(
            {
                "iss": policy.issuer,
                "aud": policy.audience,
                "sub": subject,
                "iat": int(now.timestamp()) - 2,
                "nbf": int(now.timestamp()) - 2,
                "exp": int(now.timestamp()) + 120,
                "jti": uuid4().hex,
                "irv": 2,
            },
            private,
            algorithm="RS256",
        )
        credentials = {
            "authentication_material": token,
            "issuer_audience_policy_ref": policy.policy_ref,
        }
        initial = compose(credentials)
        # Explicit fixture writes through D's public repository; no private C/L
        # ledger writes, enterprise approvals or synthetic ALLOW decisions.
        with initial.sessions() as session, session.begin():
            session.execute(
                text("SELECT set_config('ferx.tenant_id', :tenant, true)"),
                {"tenant": str(tenant)},
            )
            dp.PostgresSecurityRepository(session, tenant).save_principal(
                dm.PrincipalRecord(
                    tenant_id=tenant,
                    principal_id=principal,
                    create_ref=subject,
                    principal_kind="USER",
                    issuer=policy.issuer,
                    subject=subject,
                    department_scope=[],
                    role_ids=[],
                    revision=1,
                    identity_revision=2,
                    policy_revision=3,
                    revoked=False,
                )
            )
        metadata = runtime.GAndLPolicyMetadata(
            root,
            initial.sessions,
            initial.configuration._catalog,
            (),
            values,
            revision=1,
            current=current,
        )
        audit_authority = (
            SyntheticM2LPublishAuditAuthority(modules, current)
            if include_l_publish
            else None
        )
        app = compose(
            credentials,
            resource_owners=metadata,
            vocabulary=metadata,
            consumer_resources=metadata,
            evidence=audit_authority,
        )
        verified = app.security_ports.bind(credentials).verify_identity()
        assert verified.decision == "VERIFIED"
        context = verified.trusted_context
        assert context.tenant_id == tenant and context.principal_id == principal
        if audit_authority is not None:
            audit_authority.bind(app, credentials, context)
        duow = dp.PostgresSecurityUnitOfWork(app.sessions)
        role_id = uuid4()
        fields = modules["ferx.modules.security.consumer_ports"].L_PROFILE_FIELDS
        with duow.open(context) as tx:
            tx.repository.save_role(
                dm.RoleRecord(
                    tenant_id=tenant,
                    role_id=role_id,
                    create_ref="synthetic.common.m2.read." + role_id.hex,
                    revision=1,
                    revoked=False,
                    grants=[
                        dt.ExactGrant(
                            principal_id=principal,
                            vocabulary_revision=1,
                            tenant_id=tenant,
                            department_id=None,
                            resource_ref=dt.ResourceRef(
                                object_type=kind, object_id=tenant
                            ),
                            action=action,
                            fields=list(allowed),
                            identity_revision=2,
                            policy_revision=3,
                            resource_revision=1,
                        )
                        for kind, action, allowed in (
                            ("instance_profile", "l.instance_profile.read", fields),
                            *(
                                (
                                    (
                                        "instance_profile",
                                        "l.instance_profile.publish",
                                        fields,
                                    ),
                                )
                                if include_l_publish
                                else ()
                            ),
                            ("g.module.l", "g.get_module_state", ("module_state",)),
                            *(
                                (
                                    (
                                        "g.module.f",
                                        "g.get_module_state",
                                        ("module_state",),
                                    ),
                                )
                                if include_f
                                else ()
                            ),
                        )
                    ],
                )
            )
            record = tx.repository.get_principal(principal)
            tx.repository.save_principal(
                dm.copy_validated(record, revision=2, role_ids=[role_id])
            )
        # G owns its context model. Reverify the credential pair through its
        # public D identity adapter instead of passing a different D model to G.
        g_context = (
            modules["ferx.modules.configuration.identity_adapter"]
            .DIdentityAdapter(app.identity)
            .verify(gt.Credentials.model_validate(credentials))
        )
        assert g_context.tenant_id == context.tenant_id
        assert g_context.principal_id == context.principal_id
        assert g_context.identity_revision == context.identity_revision
        assert g_context.policy_revision == context.policy_revision
        guow = gp.PostgresUnitOfWork(app.sessions)
        with guow.open(g_context) as tx:
            for module_id in ("L", "F") if include_f else ("L",):
                tx.repository.save_module_state(
                    gt.ModuleState(
                        tenant_id=tenant,
                        module_id=module_id,
                        state="DISABLED" if module_id == "F" else "ENABLED",
                        revision=1,
                        manifest_version=(
                            "0.1.0"
                            if module_id == "F"
                            else "l.instance.profile.m1-proposed"
                        ),
                    )
                )
        inputs = runtime.admitted_l_publish_inputs(
            root, app, credentials, live.permit, read, live.evidence, current=current
        )
        return SimpleNamespace(
            apps=app,
            context=context,
            inputs=inputs,
            duow=duow,
            guow=guow,
            g_context=g_context,
            role_id=role_id,
            credentials=credentials,
            audit_authority=audit_authority,
        )

    try:
        yield SimpleNamespace(
            make_tenant=tenant_app,
            spec=spec,
            current=current,
            realm=realm,
            modules=modules,
            root=root,
        )
    finally:
        for app in reversed(composed):
            app.engine.dispose()


@pytest.mark.skipif(
    not COMMON_M2_APPLICATIONS_LIVE,
    reason="NOT_RUN: exact COMMON-M2 public D/G application and L read admission",
)
@pytest.mark.parametrize(
    "mode", ["absent", "late_current", "late_identity", "late_policy", "late_g_off"]
)
def test_common_m2_pg_public_l_original_key_read(
    common_m2_public_applications, monkeypatch, mode
):
    """Real D JWT/PG policy + G/L owner reads, synthetic server trust inputs."""
    bound = common_m2_public_applications
    tenant = bound.make_tenant()
    key = uuid4()
    owner = runtime.fixed_readonly_modules(bound.root, "L")[
        "ferx.modules.instances.commit_0004"
    ]
    original = owner.request_outcome
    calls = []

    def read_then_change(*args, **kwargs):
        result = original(*args, **kwargs)
        calls.append((args[1], result.code))
        assert result.code == "ABSENT"
        if mode == "late_current":
            bound.spec["state"] = "FROZEN"
        elif mode == "late_identity":
            bound.realm.revoked = True
        elif mode == "late_policy":
            dm = bound.modules["ferx.modules.security.management"]
            with tenant.duow.open(tenant.context) as tx:
                role = tx.repository.get_role(tenant.role_id)
                tx.repository.save_role(
                    dm.copy_validated(role, revision=role.revision + 1, revoked=True)
                )
        elif mode == "late_g_off":
            gt = bound.modules["ferx.modules.configuration.types"]
            with tenant.guow.open(tenant.g_context) as tx:
                state = tx.repository.module_state("L")
                tx.repository.save_module_state(
                    gt.replaced(state, state="DISABLED", revision=state.revision + 1)
                )
        return result

    # One explicit late-response fault boundary, after the real owner read.
    # It never supplies an owner result or modifies expected safety behavior.
    monkeypatch.setattr(owner, "request_outcome", read_then_change)
    if mode == "absent":
        result = tenant.inputs.request_outcome(key)
        assert result.code == "ABSENT" and result.request_key == str(key)
    else:
        with pytest.raises(runtime.RuntimeUnavailable):
            tenant.inputs.request_outcome(key)
    assert calls == [(str(key), "ABSENT")]  # exactly one original-key owner read
    bound.spec["state"] = "READY"
    bound.realm.revoked = False
    with tenant.apps.sessions() as session, session.begin():
        session.execute(
            text("SELECT set_config('ferx.tenant_id', :tenant, true)"),
            {"tenant": str(tenant.context.tenant_id)},
        )
        assert (
            session.scalar(
                text(
                    "SELECT count(*) FROM public.l_publish_request WHERE request_key=:key"
                ),
                {"key": str(key)},
            )
            == 0
        )  # recovery never publishes or resends
        assert session.scalar(text("SELECT current_user")) == runtime.RUNTIME


@pytest.mark.skipif(
    not COMMON_M2_APPLICATIONS_LIVE,
    reason="NOT_RUN: exact COMMON-M2 public D/G application and L read admission",
)
def test_common_m2_pg_public_applications_two_tenants(common_m2_public_applications):
    bound = common_m2_public_applications
    first, second = bound.make_tenant(), bound.make_tenant()
    for tenant, foreign in ((first, second), (second, first)):
        assert tenant.apps.runtime_current is bound.current
        assert tenant.inputs.request_outcome(uuid4()).code == "ABSENT"
        with tenant.apps.sessions() as session, session.begin():
            session.execute(
                text("SELECT set_config('ferx.tenant_id', :tenant, true)"),
                {"tenant": str(tenant.context.tenant_id)},
            )
            assert session.scalar(text("SELECT current_user")) == runtime.RUNTIME
            repository = bound.modules[
                "ferx.modules.security.postgres"
            ].PostgresSecurityRepository(session, tenant.context.tenant_id)
            assert repository.get_principal(tenant.context.principal_id) is not None
            assert repository.get_principal(foreign.context.principal_id) is None


# Offline preparation: exact readonly F964 public code, explicit synthetic D/C/G
# callbacks, protected temporary observation records; no SQL or actual restore.
def synthetic_common_m2_f_inputs(registration, monkeypatch):
    m2_c_approved_fixture(registration, monkeypatch)
    b = synthetic_common_m2_l_inputs(registration, monkeypatch)
    expected_f = runtime.M2_FIXED_PROVIDER_FILES["F"]["ferx/modules/ops/service.py"]
    path = ROOT / "src/ferx/modules/ops/service.py"
    if hashlib.sha256(path.read_bytes()).hexdigest() != expected_f:
        # The author base has old F; the exact runtime candidate must contain
        # F964. Both lanes require identical bytes, never an older substitute.
        path = (
            ROOT
            / "DELIVERY/P1-COMMON-M2-01-F964-REFERENCE"
            / "exact-source/src/ferx/modules/ops/service.py"
        )
    assert hashlib.sha256(path.read_bytes()).hexdigest() == expected_f
    name = "readonly_common_f_964_public_preparation"
    spec = importlib.util.spec_from_file_location(name, path)
    owner = importlib.util.module_from_spec(spec)
    sys.modules[name] = owner
    spec.loader.exec_module(owner)
    from ferx.modules.configuration import types as gt

    providers = runtime._application_provider_modules

    def modules(root, current):
        result = dict(providers(root, current))
        result["ferx.modules.configuration.types"] = gt
        return result

    monkeypatch.setattr(runtime, "_application_provider_modules", modules)
    monkeypatch.setattr(
        runtime,
        "fixed_m2_modules",
        lambda root, group: (
            {"ferx.modules.ops.service": owner}
            if group == "F"
            else pytest.fail("unexpected fixed module selection")
        ),
    )
    operation, key, profile = uuid4(), uuid4(), str(uuid4())
    state = b.state
    state.c_state, state.f_state = "CONSUMED", "DISABLED"
    state.c_calls, state.g_calls = [], []
    state.c_hook, state.g_hook = lambda: None, lambda: None
    state.changed_receipt = False

    class C:
        def read_cycle(self, *, tenant_id, operation_id):
            state.c_calls.append((tenant_id, operation_id))
            state.c_hook()
            return SimpleNamespace(
                operation_id=operation_id,
                approval_state=state.c_state,
                claim_state="CONSUMED",
                lease_epoch=1,
                lease_expires_at=None,
            )

    monkeypatch.setattr(runtime, "fixed_c_record_gateway", lambda *a, **kw: C())
    bg = b.apps.configuration_ports.bind(object())
    original_g = type(bg).module_state

    def g_read(self, module_id):
        if module_id == "F":
            state.g_calls.append(module_id)
            state.g_hook()
            return SimpleNamespace(
                operation="get_module_state",
                data={
                    "module_id": "F",
                    "tenant_id": str(b.context.tenant_id),
                    "state": state.f_state,
                    "registration_state": "REGISTERED",
                },
            )
        return original_g(self, module_id)

    monkeypatch.setattr(type(bg), "module_state", g_read)
    committed = b.l["ferx.modules.instances.commit_0004"]

    def owner_read(trusted, original, **kwargs):
        state.read_calls.append((trusted, original, kwargs))
        state.read_hook()
        digest = (
            "b" * 64
            if state.changed_receipt and len(state.read_calls) > 1
            else "a" * 64
        )
        return committed.RequestOutcome(
            "COMMITTED", None, original, profile, 1, digest, None
        )

    monkeypatch.setattr(committed, "request_outcome", owner_read)
    source = owner.PhysicalEndpoint(
        "source", "source-volume", "source-endpoint", "dev", False
    )
    target = owner.PhysicalEndpoint(
        "target", "target-volume", "target-endpoint", "dev", False
    )
    digest = "a" * 64
    store = registration[2]

    def publish(record_fault=None, child_fault=None):
        fields = (
            "instance_id",
            "volume_id",
            "endpoint_id",
            "database_name",
            "original_dev",
        )
        record = {
            "schema": runtime.RESTORED_TARGET_SCHEMA,
            "publisher": "FIRST_COORDINATOR",
            "decision": "OBSERVED_POST_RESTORE_TARGET",
            "task_id": b.spec["task_id"],
            "owner_epoch": b.spec["owner_epoch"],
            "base_commit": b.spec["base_commit"],
            "source_commit": b.current._permit.source_commit,
            "execution_task_document_sha256": b.spec["execution_task_document_sha256"],
            "source_endpoint": {k: getattr(source, k) for k in fields},
            "target_endpoint": {k: getattr(target, k) for k in fields},
            "manifest_sha256": digest,
            "scope_kind": "ENTERPRISE",
            "tenant_id": str(b.context.tenant_id),
            "operation_id": str(operation),
            "module_id": "F",
            "original_request_key": str(key),
            "restore_performed": True,
        }
        refs = {}
        for asset in runtime.RESTORED_TARGET_ASSETS:
            child = {
                **record,
                "owner": asset,
                "result": "PASS",
                "actual_role": runtime.RUNTIME,
                "actual_head": runtime.HEAD,
            }
            if child_fault is not None and asset == "D":
                child_fault(child)
            refs[asset] = store("evidence/f-target-" + asset + ".json", child)
        record["asset_readbacks"] = refs
        if record_fault is not None:
            record_fault(record)
        b.spec["restored_target_observation"] = store(
            "evidence/f-restored.json", record
        )
        return record

    credentials = {
        "authentication_material": "synthetic.offline.fixture",
        "issuer_audience_policy_ref": "synthetic.fixture",
    }

    def compose(**kw):
        return runtime.admitted_f_restore_inputs(
            ROOT / "src",
            kw.get("apps", b.apps),
            kw.get("credentials", credentials),
            kw.get("permit", b.current._permit),
            kw.get("reader", b.current._reader),
            kw.get("root", b.current._root),
            operation_id=kw.get("operation", operation),
            original_key=kw.get("key", key),
            current=kw.get("current", b.current),
        )

    return SimpleNamespace(
        b=b,
        state=state,
        owner=owner,
        source=source,
        target=target,
        digest=digest,
        publish=publish,
        compose=compose,
        operation=operation,
        key=key,
        inspect=lambda inputs, **extra: inputs.inspect(
            source=extra.get("source", source),
            target=extra.get("target", target),
            manifest_digest=digest,
            expected_digest=extra.get("expected", digest),
        ),
    )


def test_common_m2_f_missing_target_observation_is_not_restore(
    m2_runtime_registration, monkeypatch
):
    f = synthetic_common_m2_f_inputs(m2_runtime_registration, monkeypatch)
    result = f.inspect(f.compose())
    assert result.code == "POST_RESTORE_REREAD_NOT_RUN"
    assert f.state.c_calls == f.state.g_calls == f.state.read_calls == []
    assert (
        not result.restore_performed and not result.backup_written and not result.resend
    )


def test_common_m2_f_real_public_code_reads_bound_owners_and_key(
    m2_runtime_registration, monkeypatch
):
    f = synthetic_common_m2_f_inputs(m2_runtime_registration, monkeypatch)
    f.publish()
    result = f.inspect(f.compose())
    assert result.code == "POST_RESTORE_AUTHORITY_REREAD"
    assert result.consumer_bound and not result.restore_performed and not result.resend
    assert len(f.state.c_calls) == len(f.state.g_calls) == 4
    assert len(f.state.read_calls) == 2
    assert all(call[1] == str(f.key) for call in f.state.read_calls)
    assert all(call == (f.b.context.tenant_id, f.operation) for call in f.state.c_calls)


@pytest.mark.parametrize(
    "fault",
    [
        "current",
        "identity",
        "identity_revision",
        "policy_revision",
        "C_revoked",
        "G_enabled",
        "receipt_changed",
        "target_proof_removed",
    ],
)
def test_common_m2_f_late_change_does_not_release_observation(
    m2_runtime_registration, monkeypatch, fault
):
    f = synthetic_common_m2_f_inputs(m2_runtime_registration, monkeypatch)
    f.publish()
    inputs = f.compose()

    def change():
        if fault == "current":
            f.b.spec["state"] = "FROZEN"
        elif fault == "identity":
            f.state.verified = False
        elif fault in {"identity_revision", "policy_revision"}:
            values = dict(vars(f.b.context))
            values[fault] += 1
            f.state.context = SimpleNamespace(**values)
        elif fault == "C_revoked":
            f.state.c_state = "REVOKED"
        elif fault == "G_enabled":
            f.state.f_state = "ENABLED"
        elif fault == "receipt_changed":
            f.state.changed_receipt = True
        else:
            f.b.spec.pop("restored_target_observation", None)

    f.state.read_hook = change
    if fault in {"C_revoked", "G_enabled", "receipt_changed"}:
        result = f.inspect(inputs)
        assert result.code != "POST_RESTORE_AUTHORITY_REREAD"
        assert result.consumer_bound is False
        assert result.restore_performed is False
    else:
        with pytest.raises(runtime.RuntimeUnavailable):
            f.inspect(inputs)


@pytest.mark.parametrize(
    "fault",
    [
        "publisher",
        "source",
        "tenant",
        "operation",
        "key",
        "restore_int",
        "asset_missing",
        "child_role",
        "child_head",
        "child_tenant",
        "child_fail",
        "checksum",
    ],
)
def test_common_m2_f_target_operator_evidence_is_exact_and_protected(
    m2_runtime_registration, monkeypatch, fault
):
    f = synthetic_common_m2_f_inputs(m2_runtime_registration, monkeypatch)

    def record_change(record):
        changes = {
            "publisher": ("publisher", "author"),
            "source": ("source_commit", "e" * 40),
            "tenant": ("tenant_id", str(uuid4())),
            "operation": ("operation_id", str(uuid4())),
            "key": ("original_request_key", str(uuid4())),
            "restore_int": ("restore_performed", 1),
        }
        if fault in changes:
            k, v = changes[fault]
            record[k] = v
        if fault == "asset_missing":
            record["asset_readbacks"].pop("AUDIT")

    def child_change(child):
        if fault == "child_role":
            child["actual_role"] = runtime.OWNER
        elif fault == "child_head":
            child["actual_head"] = "0003_b_c_l_runtime"
        elif fault == "child_tenant":
            child["tenant_id"] = str(uuid4())
        elif fault == "child_fail":
            child["result"] = "NOT_RUN"

    f.publish(record_change, child_change)
    if fault == "checksum":
        (f.b.current._root / "evidence/f-target-D.json").write_text("{}")
    with pytest.raises(runtime.RuntimeUnavailable, match="target observation"):
        f.inspect(f.compose())
    assert f.state.c_calls == f.state.g_calls == f.state.read_calls == []


@pytest.mark.parametrize(
    "fault",
    ["zero_key", "zero_operation", "reader", "root", "permit", "apps", "credentials"],
)
def test_common_m2_f_factory_does_not_mix_bindings(
    m2_runtime_registration, monkeypatch, fault
):
    f = synthetic_common_m2_f_inputs(m2_runtime_registration, monkeypatch)
    change = {
        "zero_key": {"key": UUID(int=0)},
        "zero_operation": {"operation": UUID(int=0)},
        "reader": {"reader": lambda: f.b.spec},
        "root": {"root": Path("/unrelated")},
        "permit": {"permit": runtime.ExecutionPermit(SOURCE, "VERIFY")},
        "apps": {
            "apps": runtime.AdmittedDevApplications(
                None, None, None, None, lambda: None, None, None, None
            )
        },
        "credentials": {
            "credentials": {
                "authentication_material": "secret-should-not-leak",
                "issuer_audience_policy_ref": 1,
            }
        },
    }
    with pytest.raises(runtime.RuntimeUnavailable) as error:
        f.compose(**change[fault])
    assert "secret-should-not-leak" not in str(error.value)
    assert f.state.c_calls == f.state.g_calls == f.state.read_calls == []


@pytest.mark.parametrize(
    "fault",
    [
        "shared_instance",
        "shared_volume",
        "shared_endpoint",
        "original_dev",
        "wrong_expected_digest",
        "changed_target",
        "wrong_proof_area",
    ],
)
def test_common_m2_f_target_cannot_borrow_other_physical_observation(
    m2_runtime_registration, monkeypatch, fault
):
    f = synthetic_common_m2_f_inputs(m2_runtime_registration, monkeypatch)
    f.publish()
    extra = {}
    if fault in {
        "shared_instance",
        "shared_volume",
        "shared_endpoint",
        "original_dev",
        "changed_target",
    }:
        values = {
            "instance_id": f.target.instance_id,
            "volume_id": f.target.volume_id,
            "endpoint_id": f.target.endpoint_id,
            "database_name": f.target.database_name,
            "original_dev": f.target.original_dev,
        }
        field = {
            "shared_instance": "instance_id",
            "shared_volume": "volume_id",
            "shared_endpoint": "endpoint_id",
            "original_dev": "original_dev",
            "changed_target": "instance_id",
        }[fault]
        values[field] = (
            True
            if fault == "original_dev"
            else (
                "foreign-target"
                if fault == "changed_target"
                else getattr(f.source, field)
            )
        )
        extra["target"] = f.owner.PhysicalEndpoint(**values)
    elif fault == "wrong_expected_digest":
        extra["expected"] = "b" * 64
    else:
        ref = dict(f.b.spec["restored_target_observation"])
        f.b.spec["restored_target_observation"] = {
            **ref,
            "path": "reviews/author-forged-observation.json",
        }
    with pytest.raises(runtime.RuntimeUnavailable):
        f.inspect(f.compose(), **extra)
    assert f.state.c_calls == f.state.g_calls == f.state.read_calls == []


@pytest.mark.parametrize("port", ["C", "G", "L"])
def test_common_m2_f_owner_read_failure_hides_peer_material(
    m2_runtime_registration, monkeypatch, port
):
    f = synthetic_common_m2_f_inputs(m2_runtime_registration, monkeypatch)
    f.publish()
    inputs = f.compose()

    def fail():
        raise RuntimeError("synthetic-secret-must-not-escape")

    setattr(f.state, {"C": "c_hook", "G": "g_hook", "L": "read_hook"}[port], fail)
    with pytest.raises(runtime.RuntimeUnavailable) as error:
        f.inspect(inputs)
    assert "synthetic-secret-must-not-escape" not in str(error.value)
    if port in {"C", "G"}:
        assert f.state.read_calls == []  # no L read after failed authority
    setattr(
        f.state, {"C": "c_hook", "G": "g_hook", "L": "read_hook"}[port], lambda: None
    )
    result = f.inspect(inputs)  # a later inspection gets its own failure state
    assert result.code == "POST_RESTORE_AUTHORITY_REREAD"
    assert not result.restore_performed and not result.resend


# New restricted candidate-only probes: real D/G application and C/F selectors,
# explicit synthetic issuer, no target observation and no restore/owner action.
COMMON_M2_F_LIVE = (
    COMMON_M2_APPLICATIONS_LIVE
    and os.environ.get("FERX_RUN_COMMON_M2_F_DEV_TESTS") == "1"
)


@pytest.mark.skipif(
    not COMMON_M2_F_LIVE,
    reason="NOT_RUN: exact COMMON/Fcc candidate and explicit missing-target scope",
)
@pytest.mark.parametrize(
    "mode", ["missing_target", "late_current_revoke", "late_token_revoke"]
)
def test_common_m2_pg_f_bound_missing_target(common_m2_public_applications, mode):
    bound = common_m2_public_applications
    assert "restored_target_observation" not in bound.spec
    tenant = bound.make_tenant()
    owner = runtime.fixed_m2_modules(bound.root, "F")["ferx.modules.ops.service"]
    inputs = runtime.admitted_f_restore_inputs(
        bound.root,
        tenant.apps,
        tenant.credentials,
        bound.current._permit,
        bound.current._reader,
        bound.current._root,
        operation_id=uuid4(),
        original_key=uuid4(),
        current=bound.current,
    )
    if mode == "late_current_revoke":
        bound.spec["state"] = "FROZEN"
    elif mode == "late_token_revoke":
        bound.realm.revoked = True

    def inspect():
        return inputs.inspect(
            source=owner.PhysicalEndpoint(
                "synthetic-source",
                "synthetic-volume-a",
                "synthetic-endpoint-a",
                "dev",
                False,
            ),
            target=owner.PhysicalEndpoint(
                "synthetic-target",
                "synthetic-volume-b",
                "synthetic-endpoint-b",
                "dev",
                False,
            ),
            manifest_digest="a" * 64,
            expected_digest="a" * 64,
        )

    if mode == "missing_target":
        result = inspect()
        assert result.code == "POST_RESTORE_REREAD_NOT_RUN"
        assert not result.consumer_bound
        assert (
            not result.restore_performed
            and not result.backup_written
            and not result.resend
        )
    else:
        with pytest.raises(runtime.RuntimeUnavailable):
            inspect()


def test_common_m2_f_preflight_without_target_reads_current_owned_ports(
    m2_runtime_registration, monkeypatch
):
    f = synthetic_common_m2_f_inputs(m2_runtime_registration, monkeypatch)
    inputs = f.compose()
    result = inputs.preflight(manifest_digest=f.digest)
    assert result.tenant_id == f.b.context.tenant_id
    assert result.operation_id == f.operation and result.original_key == f.key
    assert result.runtime_source == f.b.current._permit.source_commit
    assert result.authority.approval_state == "CONSUMED"
    assert result.authority.config_state == "OFF"
    assert result.consumer.bound is True
    assert (
        not result.backup_written and not result.restore_performed and not result.resend
    )
    assert len(f.state.c_calls) == len(f.state.g_calls) == 4
    assert len(f.state.read_calls) == 2
    assert all(call[1] == str(f.key) for call in f.state.read_calls)
    calls = (len(f.state.c_calls), len(f.state.g_calls), len(f.state.read_calls))
    # A preflight result never bypasses the separate real-target postcheck.
    assert f.inspect(inputs).code == "POST_RESTORE_REREAD_NOT_RUN"
    assert calls == (
        len(f.state.c_calls),
        len(f.state.g_calls),
        len(f.state.read_calls),
    )


def test_common_m2_f_preflight_does_not_require_or_accept_target_proof(
    m2_runtime_registration, monkeypatch
):
    f = synthetic_common_m2_f_inputs(m2_runtime_registration, monkeypatch)
    f.b.spec["restored_target_observation"] = {"path": "not-a-target", "sha256": "bad"}
    result = f.compose().preflight(manifest_digest=f.digest)
    assert result.consumer.bound and not result.restore_performed
    with pytest.raises(runtime.RuntimeUnavailable):
        f.inspect(f.compose())


@pytest.mark.parametrize("code", ["UNKNOWN", "PENDING", "ABSENT", "PERMISSION_DENIED"])
def test_common_m2_f_preflight_uncommitted_original_is_not_a_consumer(
    m2_runtime_registration, monkeypatch, code
):
    from dataclasses import replace

    f = synthetic_common_m2_f_inputs(m2_runtime_registration, monkeypatch)
    owner = f.b.l["ferx.modules.instances.commit_0004"]
    read = owner.request_outcome
    monkeypatch.setattr(
        owner, "request_outcome", lambda *a, **kw: replace(read(*a, **kw), code=code)
    )
    result = f.compose().preflight(manifest_digest=f.digest)
    assert result.consumer.bound is False
    assert not result.restore_performed and not result.resend
    assert all(call[1] == str(f.key) for call in f.state.read_calls)


@pytest.mark.parametrize("fault", ["C_revoked", "G_enabled", "C_changes_between_reads"])
def test_common_m2_f_preflight_current_refusal_does_not_read_l(
    m2_runtime_registration, monkeypatch, fault
):
    f = synthetic_common_m2_f_inputs(m2_runtime_registration, monkeypatch)
    if fault == "C_revoked":
        f.state.c_state = "REVOKED"
    elif fault == "G_enabled":
        f.state.f_state = "ENABLED"
    else:

        def change():
            if len(f.state.c_calls) == 2:
                f.state.c_state = "REVOKED"

        f.state.c_hook = change
    result = f.compose().preflight(manifest_digest=f.digest)
    assert result.authority.code in {
        "NO_CURRENT_AUTHORITY",
        "QUIESCENCE_REQUIRED",
        "AUTHORITY_UNKNOWN",
    }
    assert result.consumer is None and f.state.read_calls == []
    assert not result.restore_performed and not result.resend


@pytest.mark.parametrize(
    "fault",
    [
        "current",
        "identity",
        "identity_revision",
        "policy_revision",
        "C_revoked",
        "G_enabled",
    ],
)
def test_common_m2_f_preflight_late_change_hides_all_results(
    m2_runtime_registration, monkeypatch, fault
):
    f = synthetic_common_m2_f_inputs(m2_runtime_registration, monkeypatch)
    inputs = f.compose()

    def change():
        if fault == "current":
            f.b.spec["state"] = "FROZEN"
        elif fault == "identity":
            f.state.verified = False
        elif fault in {"identity_revision", "policy_revision"}:
            values = dict(vars(f.b.context))
            values[fault] += 1
            f.state.context = SimpleNamespace(**values)
        elif fault == "C_revoked":
            f.state.c_state = "REVOKED"
        else:
            f.state.f_state = "ENABLED"

    f.state.read_hook = change
    with pytest.raises(runtime.RuntimeUnavailable):
        inputs.preflight(manifest_digest=f.digest)


@pytest.mark.parametrize("port", ["C", "G", "L"])
def test_common_m2_f_preflight_owner_error_is_sanitized(
    m2_runtime_registration, monkeypatch, port
):
    f = synthetic_common_m2_f_inputs(m2_runtime_registration, monkeypatch)

    def fail():
        raise RuntimeError("synthetic-private-preflight-secret")

    setattr(f.state, {"C": "c_hook", "G": "g_hook", "L": "read_hook"}[port], fail)
    with pytest.raises(runtime.RuntimeUnavailable) as error:
        f.compose().preflight(manifest_digest=f.digest)
    assert "synthetic-private-preflight-secret" not in str(error.value)
    if port in {"C", "G"}:
        assert f.state.read_calls == []


@pytest.mark.parametrize(
    "kwargs",
    [
        {"manifest_digest": None},
        {"manifest_digest": ""},
        {"manifest_digest": "A" * 64},
        {"manifest_digest": "a" * 63},
        {"manifest_digest": "a" * 64, "scope_kind": "TENANT"},
    ],
)
def test_common_m2_f_preflight_invalid_scope_or_manifest_is_refused(
    m2_runtime_registration, monkeypatch, kwargs
):
    f = synthetic_common_m2_f_inputs(m2_runtime_registration, monkeypatch)
    with pytest.raises(runtime.RuntimeUnavailable):
        f.compose().preflight(**kwargs)
    assert f.state.c_calls == f.state.g_calls == f.state.read_calls == []


def test_common_m2_f_preflight_original_receipt_change_is_not_bound(
    m2_runtime_registration, monkeypatch
):
    f = synthetic_common_m2_f_inputs(m2_runtime_registration, monkeypatch)
    f.state.changed_receipt = True
    result = f.compose().preflight(manifest_digest=f.digest)
    assert result.consumer.bound is False
    assert not result.restore_performed and not result.resend


@pytest.mark.skipif(
    not COMMON_M2_F_LIVE
    or os.environ.get("FERX_RUN_COMMON_M2_F_PREFLIGHT_DEV_TESTS") != "1",
    reason="NOT_RUN: exact new source with explicit current C/G/L preflight fixture grant",
)
@pytest.mark.parametrize(
    "mode",
    [
        "quiet_absent",
        "late_g_enable",
        "late_token_revoke",
        "inner_conflicting_operation",
        "inner_null_operation",
    ],
)
def test_common_m2_pg_f_preflight_public_owners(
    common_m2_public_applications, monkeypatch, mode
):
    """Real public owner reads; synthetic DEV C record fixture, no L publish/restore."""
    from datetime import UTC, datetime, timedelta

    bound = common_m2_public_applications
    assert "restored_target_observation" not in bound.spec
    tenant = bound.make_tenant(include_f=True)
    gateway = runtime.fixed_c_record_gateway(
        bound.root, tenant.apps.engine.url, bound.current._permit, current=bound.current
    )
    operation, key, approval, claim, profile = (uuid4() for _ in range(5))
    target = f"l.instance_profile:{tenant.context.tenant_id}:{profile}:1"
    digest = hashlib.sha256(operation.bytes).hexdigest()
    now = datetime.now(UTC)
    gateway.issue_record_approval(
        tenant_id=tenant.context.tenant_id,
        task_id=uuid4(),
        operation_id=operation,
        approval_id=approval,
        owner_principal_id=tenant.context.principal_id,
        expires_at=now + timedelta(minutes=5),
        idempotency_key=uuid4(),
        target_ref=target,
        param_digest=digest,
        quantity=1,
        revision=1,
        principal_id=tenant.context.principal_id,
    )
    claimed = gateway.claim(
        tenant_id=tenant.context.tenant_id,
        operation_id=operation,
        approval_id=approval,
        claim_id=claim,
        intent_id=uuid4(),
        holder_id="synthetic.common-m2-f-preflight",
        lease_epoch=1,
        lease_expires_at=now + timedelta(minutes=2),
        now=now,
        expected_revision=1,
    )
    modules_l = runtime.fixed_readonly_modules(bound.root, "L")
    proof = modules_l["ferx.modules.instances.runtime_publish"].ClaimProof(
        str(operation), str(claim), claimed.holder_id, claimed.lease_epoch
    )
    adapter = runtime.CRecordOnlyLApproval(bound.root, gateway, current=bound.current)
    with tenant.apps.sessions() as session, session.begin():
        session.execute(
            text("SELECT set_config('ferx.tenant_id', :tenant, true)"),
            {"tenant": str(tenant.context.tenant_id)},
        )
        connection = session.connection().connection.driver_connection
        with connection.cursor() as cursor:
            assert adapter.verify_in_transaction(
                cursor, str(tenant.context.tenant_id), proof, target, digest
            )
        insert_audit(session, tenant.context.tenant_id, uuid4(), uuid4())
    assert (
        gateway.read_cycle(
            tenant_id=tenant.context.tenant_id, operation_id=operation
        ).approval_state
        == "CONSUMED"
    )

    inputs = runtime.admitted_f_restore_inputs(
        bound.root,
        tenant.apps,
        tenant.credentials,
        bound.current._permit,
        bound.current._reader,
        bound.current._root,
        operation_id=operation,
        original_key=key,
        current=bound.current,
    )
    committed = modules_l["ferx.modules.instances.commit_0004"]
    original_read = committed.request_outcome
    reads = []

    def read_then_change(*args, **kwargs):
        result = original_read(*args, **kwargs)
        reads.append(result.code)
        if mode == "late_g_enable":
            gt = bound.modules["ferx.modules.configuration.types"]
            with tenant.guow.open(tenant.g_context) as tx:
                state = tx.repository.module_state("F")
                tx.repository.save_module_state(
                    gt.replaced(state, state="ENABLED", revision=state.revision + 1)
                )
        elif mode == "late_token_revoke":
            bound.realm.revoked = True
        return result

    monkeypatch.setattr(committed, "request_outcome", read_then_change)
    if mode in {"inner_conflicting_operation", "inner_null_operation"}:
        # Explicit fault injection after the actual G public read; no extra
        # SQL or false approval. The malformed observation must not read L.
        gt = bound.modules["ferx.modules.configuration.types"]
        g_type = type(tenant.apps.configuration_ports.bind(tenant.credentials))
        original_g_read = g_type.module_state

        def malformed_g_read(self, module_id):
            result = original_g_read(self, module_id)
            if module_id != "F":
                return result
            assert isinstance(result, gt.Result)
            data = dict(result.data)
            data["operation"] = (
                "describe_modules" if mode == "inner_conflicting_operation" else None
            )
            return result.model_copy(update={"data": data})

        monkeypatch.setattr(g_type, "module_state", malformed_g_read)
        result = inputs.preflight(manifest_digest=digest)
        assert result.authority.code == "AUTHORITY_UNKNOWN"
        assert result.consumer is None and reads == []
        assert (
            not result.restore_performed
            and not result.backup_written
            and not result.resend
        )
        return
    if mode == "quiet_absent":
        result = inputs.preflight(manifest_digest=digest)
        assert result.authority.approval_state == "CONSUMED"
        assert result.authority.config_state == "OFF"
        assert result.consumer.bound is False  # the original L key is actually ABSENT
        assert result.tenant_id == tenant.context.tenant_id
        assert result.operation_id == operation and result.original_key == key
        assert (
            not result.restore_performed
            and not result.backup_written
            and not result.resend
        )
        assert reads == ["ABSENT", "ABSENT"]
        # Non-secret exact tuple for the operator, only after this granted run.
        # It is a synthetic DEV fixture, not an enterprise/target approval.
        output = Path("/output")
        (output / f"F-preflight-current-{key}.json").write_text(
            json.dumps(
                {
                    "kind": "SYNTHETIC_PUBLIC_API_DEV",
                    "runtime_candidate": bound.current._permit.source_commit,
                    "tenant_id": str(result.tenant_id),
                    "operation_id": str(result.operation_id),
                    "original_request_key": str(result.original_key),
                    "manifest_digest": digest,
                    "C": "CONSUMED",
                    "G_F": "DISABLED",
                    "L": "ABSENT",
                    "restore_performed": False,
                    "resend": False,
                    "not_enterprise_or_target_authorization": True,
                },
                sort_keys=True,
            )
            + "\n"
        )
    else:
        with pytest.raises(runtime.RuntimeUnavailable):
            inputs.preflight(manifest_digest=digest)
        assert reads and all(code == "ABSENT" for code in reads)


@pytest.mark.parametrize(
    "fault",
    [
        "actual_idless_reply",
        "foreign_tenant",
        "wrong_module",
        "unregistered",
        "error_data",
        "wrong_operation",
        "inner_conflicting_operation",
        "inner_null_operation",
        "inner_agreeing_operation",
    ],
)
def test_common_m2_f_preflight_uses_owned_g_result_contract(
    m2_runtime_registration, monkeypatch, fault
):
    from ferx.modules.configuration import types as gt

    f = synthetic_common_m2_f_inputs(m2_runtime_registration, monkeypatch)
    bound = f.b.apps.configuration_ports.bind(object())
    original = type(bound).module_state
    payload = {
        "current_revision": 1,
        "current_module_state": "DISABLED",
        "registration_state": "REGISTERED",
        "state": "DISABLED",
        "module_state_revision": 1,
        "capability_state": "CONTRACT_ONLY",
        "request_outcome": None,
    }
    if fault == "foreign_tenant":
        payload["tenant_id"] = str(uuid4())
    elif fault == "wrong_module":
        payload["module_id"] = "L"
    elif fault == "unregistered":
        payload["registration_state"] = "UNREGISTERED"
    elif fault == "inner_conflicting_operation":
        payload["operation"] = "describe_modules"
    elif fault == "inner_null_operation":
        payload["operation"] = None
    elif fault == "inner_agreeing_operation":
        payload["operation"] = "get_module_state"

    def read(self, module_id):
        if module_id != "F":
            return original(self, module_id)
        if fault == "error_data":
            return SimpleNamespace(operation="get_module_state", data=None)
        if fault == "wrong_operation":
            return SimpleNamespace(operation="wrong", data=payload)
        # The actual public Result type and exact get_module_state body shape
        # from approved G omit module_id and tenant_id; the bound call owns them.
        return gt.Result.model_validate(
            {"operation": "get_module_state", "data": payload}
        )

    monkeypatch.setattr(type(bound), "module_state", read)
    result = f.compose().preflight(manifest_digest=f.digest)
    if fault in {"actual_idless_reply", "inner_agreeing_operation"}:
        assert result.authority.config_state == "OFF" and result.consumer.bound
    else:
        assert result.consumer is None and f.state.read_calls == []
        assert result.authority.code == "AUTHORITY_UNKNOWN"
    assert not result.restore_performed and not result.resend


# A separate, inert grant: old22 explicitly forbid L publication. These new
# cases need a freshly captured source and an explicit L public publish scope.
COMMON_M2_F_L_COMMITTED_LIVE = (
    COMMON_M2_F_LIVE
    and os.environ.get("FERX_RUN_COMMON_M2_F_L_COMMITTED_DEV_TESTS") == "1"
)


def common_m2_l_public_payload(tenant_id):
    """Construct only the public L profile body and its documented C digest."""
    owner = runtime.fixed_readonly_modules(ROOT / "src", "L")
    service = owner["ferx.modules.instances.service"]
    publish = owner["ferx.modules.instances.runtime_publish"]
    profile = {
        "tenant_id": str(tenant_id),
        "profile_id": None,
        "revision": None,
        "deployment_class": "SYNTHETIC_DEV",
        "data_origin": "SYNTHETIC",
        "display_name": "synthetic-common-m2-f-consumer",
        "mode": "AGENT_PLACEHOLDER",
        "module_selection": {
            module: "SELECTED" if module in "ACDEFGJL" else "NOT_SELECTED"
            for module in service.MODULES
        },
        "responsibility_routes": [
            {
                "route_id": "instance_admin",
                "subject_kind": "instance_profile",
                "principal_ref": None,
                "post_ref": None,
                "status": "PENDING_ASSIGNMENT",
            }
        ],
        "term_examples": [
            {
                "term_id": "common_m2_f_sample",
                "source_label": "synthetic-label",
                "example_text": "synthetic-current-consumer",
                "confirmation": "EXAMPLE_UNCONFIRMED",
                "data_origin": "SYNTHETIC",
            }
        ],
    }
    parsed, error = service.parse_profile(profile)
    assert error is None and parsed is not None
    digest = publish.canonical_digest(
        {
            "tenant_id": str(tenant_id),
            "create": True,
            "expected_revision": None,
            "profile": profile,
        }
    )
    return profile, digest


def test_common_m2_l_public_payload_matches_publish_boundary():
    """The public L publisher, not a private hash helper, checks our C input."""
    modules = runtime.fixed_readonly_modules(ROOT / "src", "L")
    publish = modules["ferx.modules.instances.runtime_publish"]
    service = modules["ferx.modules.instances.service"]
    tenant, principal, operation, claim = (uuid4() for _ in range(4))
    body, digest = common_m2_l_public_payload(tenant)
    calls = []

    class OfflineD:
        def available(self):
            return True

        def decide(self, tenant_id, principal_id, action, resource):
            assert resource == f"l.instance_profile:{tenant}"
            return publish.PermissionDecision(
                "ALLOW",
                tenant_id,
                principal_id,
                action,
                2,
                3,
                "SYNTHETIC_OFFLINE_D_CONTRACT_ONLY",
            )

    marker = object()

    class OfflineStore:
        def publish(self, **kwargs):
            calls.append(kwargs)
            return marker

    result = publish.publish_profile_runtime(
        service.TrustedContext(str(tenant), str(principal)),
        body,
        store=OfflineStore(),
        permission=OfflineD(),
        approval=SimpleNamespace(available=lambda: True),
        request_key=str(uuid4()),
        create=True,
        expected_revision=None,
        approval_proof=publish.ClaimProof(str(operation), str(claim), "synthetic", 1),
    )
    assert result is marker and len(calls) == 1
    assert calls[0]["digest"] == digest
    assert calls[0]["draft"].tenant_id == str(tenant)


@pytest.mark.skipif(
    not COMMON_M2_F_L_COMMITTED_LIVE,
    reason="NOT_RUN: exact new source and explicit C-D-G-L public publish grant",
)
@pytest.mark.parametrize(
    "mode",
    [
        "committed",
        "other_key",
        "foreign_tenant",
        "late_permission_revoke",
        "late_g_enable",
        "late_audit_revoke",
    ],
)
def test_common_m2_pg_f_original_committed_consumer(
    common_m2_public_applications, monkeypatch, mode
):
    """One public L publish consumes the same C claim; preflight only rereads."""
    from datetime import UTC, datetime, timedelta

    b = common_m2_public_applications
    tenant = b.make_tenant(include_f=True, include_l_publish=True)
    modules = runtime.fixed_readonly_modules(b.root, "L")
    publish = modules["ferx.modules.instances.runtime_publish"]
    committed = modules["ferx.modules.instances.commit_0004"]
    profile_id, operation, approval_id, claim_id, key = (uuid4() for _ in range(5))
    body, payload_digest = common_m2_l_public_payload(tenant.context.tenant_id)
    target = publish.publish_target_ref(
        str(tenant.context.tenant_id), str(profile_id), 1
    )
    gateway = runtime.fixed_c_record_gateway(
        b.root,
        tenant.apps.engine.url,
        b.current._permit,
        current=b.current,
    )
    now = datetime.now(UTC)
    gateway.issue_record_approval(
        tenant_id=tenant.context.tenant_id,
        task_id=uuid4(),
        operation_id=operation,
        approval_id=approval_id,
        owner_principal_id=tenant.context.principal_id,
        expires_at=now + timedelta(minutes=5),
        idempotency_key=uuid4(),
        target_ref=target,
        param_digest=payload_digest,
        quantity=1,
        revision=1,
        principal_id=tenant.context.principal_id,
    )
    claim = gateway.claim(
        tenant_id=tenant.context.tenant_id,
        operation_id=operation,
        approval_id=approval_id,
        claim_id=claim_id,
        intent_id=uuid4(),
        holder_id="synthetic.common.m2.f-l-committed",
        lease_epoch=1,
        lease_expires_at=now + timedelta(minutes=2),
        now=now,
        expected_revision=1,
    )
    proof = publish.ClaimProof(
        str(operation), str(claim_id), claim.holder_id, claim.lease_epoch
    )
    calls = []
    audit = tenant.audit_authority.for_publish(
        tenant.inputs.audit, profile_id, payload_digest
    )
    tenant.audit_authority.revoke_after_first_check = mode == "late_audit_revoke"

    def publish_once(**kwargs):
        calls.append(kwargs["request_key"])
        return publish.publish_profile_runtime(
            tenant.inputs.trusted_context,
            body,
            store=tenant.inputs.store,
            permission=tenant.inputs.permission,
            approval=runtime.CRecordOnlyLApproval(b.root, gateway, current=b.current),
            audit=audit,
            approval_proof=proof,
            create=True,
            expected_revision=None,
            profile_id_factory=lambda: str(profile_id),
            **kwargs,
        )

    written = publish_once(request_key=str(key))
    if mode == "late_audit_revoke":
        assert written.code == "STORE_REJECTED" and not written.real_commit
        assert [allowed for _, allowed in tenant.audit_authority.checks] == [
            True,
            False,
        ]
        assert len({cursor for cursor, _ in tenant.audit_authority.checks}) == 1
        cycle = gateway.read_cycle(
            tenant_id=tenant.context.tenant_id, operation_id=operation
        )
        assert cycle.claim_state == "CLAIMED" and cycle.approval_state != "CONSUMED"
        assert tenant.inputs.request_outcome(key).code == "ABSENT"
        with tenant.duow.open(tenant.context) as tx:
            assert not tx.repository.query_audits(
                "l.instance_profile.publish", None, 20
            )
        assert calls == [str(key)]
        return
    assert [allowed for _, allowed in tenant.audit_authority.checks] == [True, True]
    assert len({cursor for cursor, _ in tenant.audit_authority.checks}) == 1
    assert written.code == "PUBLISHED" and written.real_commit
    assert written.c_approval_consumed and written.audit_ref
    cycle = gateway.read_cycle(
        tenant_id=tenant.context.tenant_id, operation_id=operation
    )
    assert cycle.approval_state == cycle.claim_state == "CONSUMED"
    receipt = tenant.inputs.request_outcome(key)
    assert receipt.code == "COMMITTED" and receipt.request_key == str(key)
    assert receipt.profile_id == str(profile_id) and receipt.revision == 1
    assert receipt.canonical_sha256 == written.canonical_sha256

    # Even with the original UUID, another credential-bound tenant sees ABSENT.
    other = b.make_tenant(include_f=True)
    other_receipt = other.inputs.request_outcome(key)
    assert other_receipt.code == "ABSENT" and other_receipt.profile_id is None
    selected = other if mode == "foreign_tenant" else tenant
    requested_key = uuid4() if mode == "other_key" else key
    inputs = runtime.admitted_f_restore_inputs(
        b.root,
        selected.apps,
        selected.credentials,
        b.current._permit,
        b.current._reader,
        b.current._root,
        operation_id=operation,
        original_key=requested_key,
        current=b.current,
    )
    original_read = committed.request_outcome
    observed = []

    def read_then_change(*args, **kwargs):
        result = original_read(*args, **kwargs)
        observed.append((args[1], result.code, result.profile_id))
        if mode == "late_permission_revoke" and len(observed) == 1:
            dm = b.modules["ferx.modules.security.management"]
            with tenant.duow.open(tenant.context) as tx:
                role = tx.repository.get_role(tenant.role_id)
                tx.repository.save_role(
                    dm.copy_validated(
                        role,
                        revision=role.revision + 1,
                        revoked=True,
                    )
                )
        elif mode == "late_g_enable" and len(observed) == 1:
            gt = b.modules["ferx.modules.configuration.types"]
            with tenant.guow.open(tenant.g_context) as tx:
                state = tx.repository.module_state("F")
                tx.repository.save_module_state(
                    gt.replaced(
                        state,
                        state="ENABLED",
                        revision=state.revision + 1,
                    )
                )
        return result

    monkeypatch.setattr(committed, "request_outcome", read_then_change)
    manifest_digest = hashlib.sha256(
        ("SYNTHETIC_DEV_PLAN_ONLY:" + str(key)).encode()
    ).hexdigest()
    if mode.startswith("late_"):
        with pytest.raises(runtime.RuntimeUnavailable):
            inputs.preflight(manifest_digest=manifest_digest)
        assert observed and observed[0] == (str(key), "COMMITTED", str(profile_id))
    else:
        result = inputs.preflight(manifest_digest=manifest_digest)
        bound = getattr(result.consumer, "bound", False)
        assert bound is (mode == "committed")
        assert (
            not result.restore_performed
            and not result.backup_written
            and not result.resend
        )
        if mode == "committed":
            assert result.tenant_id == tenant.context.tenant_id
            assert result.operation_id == operation and result.original_key == key
            assert observed == [(str(key), "COMMITTED", str(profile_id))] * 2
            Path("/output", f"F-current-committed-{key}.json").write_text(
                json.dumps(
                    {
                        "kind": "SYNTHETIC_PUBLIC_API_DEV",
                        "runtime_candidate": b.current._permit.source_commit,
                        "tenant_id": str(result.tenant_id),
                        "operation_id": str(operation),
                        "original_request_key": str(key),
                        "profile_id": str(profile_id),
                        "revision": receipt.revision,
                        "canonical_sha256": receipt.canonical_sha256,
                        "payload_digest": payload_digest,
                        "L": "COMMITTED",
                        "C": "CONSUMED",
                        "G_F": "DISABLED",
                        "consumer_bound": True,
                        "D_audit_ref": written.audit_ref,
                        "manifest_digest": manifest_digest,
                        "not_enterprise_or_target_authorization": True,
                        "restore_performed": False,
                        "resend": False,
                    },
                    sort_keys=True,
                )
                + "\n"
            )
        elif mode == "other_key":
            assert observed == [(str(requested_key), "ABSENT", None)] * 2
        else:
            assert not observed  # foreign C operation cannot release an L consumer
    assert calls == [str(key)]  # preflight never publishes/replays under any key


@pytest.mark.parametrize(
    "mode",
    [
        "normal",
        "outside_transaction",
        "wrong_operation",
        "wrong_entity",
        "wrong_digest",
        "wrong_actor",
        "late_identity",
        "late_audit_revoke",
        "late_current",
    ],
)
def test_common_m2_synthetic_audit_grant_is_bounded(mode):
    """Public callback contract only; real cursor/JWT/repository proof is opt-in."""
    from datetime import UTC, datetime, timedelta

    from ferx.modules.security import application, management, types

    tenant, actor, profile = (uuid4() for _ in range(3))
    now = datetime.now(UTC)
    context = types.IdentityContext(
        trace_id=uuid4(),
        tenant_id=tenant,
        principal_id=actor,
        principal_kind="USER",
        department_scope=[],
        verified_at=now,
        expires_at=now + timedelta(minutes=1),
        identity_revision=2,
        policy_revision=3,
        revoked=False,
    )
    current = Mock()
    identity = Mock()
    identity.verify_identity.return_value = SimpleNamespace(
        decision="VERIFIED", trusted_context=context
    )
    authority = SyntheticM2LPublishAuditAuthority(
        {
            "ferx.modules.security.application": application,
            "ferx.modules.security.management": management,
        },
        current,
    )
    authority.bind(SimpleNamespace(identity=identity), {"fixture": "OFFLINE"}, context)
    cursor = object()
    seen = []
    authority.revoke_after_first_check = mode == "late_audit_revoke"

    def append(transaction, event):
        digest = management.canonical_digest(
            management.AuditEvent.model_validate(
                {k: v for k, v in event.items() if not k.startswith("_")}
            ).model_dump(mode="json")
        )
        # Both checks mimic D's public callback dispatch, without physical claims.
        for i in range(2):
            ctx, operation, entity, value = context, "append_audit", profile, digest
            if mode == "wrong_actor":
                ctx = context.model_copy(update={"principal_id": uuid4()})
            if mode == "wrong_operation":
                operation = "query_audit"
            if mode == "wrong_entity":
                entity = uuid4()
            if mode == "wrong_digest":
                value = "f" * 64
            if mode == "late_identity" and i:
                identity.verify_identity.return_value = SimpleNamespace(
                    decision="INVALID", trusted_context=None
                )
            if mode == "late_current" and i:
                current.require_current.side_effect = runtime.RuntimeUnavailable(
                    "revoked"
                )
            callback = (
                authority.authorize_evidence
                if mode == "outside_transaction"
                else lambda *args: authority.authorize_evidence_in_transaction(
                    transaction, *args
                )
            )
            permit = callback(ctx, operation, entity, value)
            seen.append(permit.decision)
            if permit.decision != "ALLOW":
                raise RuntimeError("D audit authority refused")
        return "OFFLINE_APPEND_RECEIPT"

    l = runtime.fixed_readonly_modules(ROOT / "src", "L")
    event = l["ferx.modules.instances.runtime_publish"].audit_event(
        str(tenant), str(actor), str(profile), "CREATED", DIGEST, None, DIGEST
    )
    appender = SimpleNamespace(available=lambda: True, append=append)
    guarded = authority.for_publish(appender, profile, DIGEST)
    if mode == "normal":
        assert guarded.append(cursor, event) == "OFFLINE_APPEND_RECEIPT"
        assert seen == ["ALLOW", "ALLOW"]
        assert identity.verify_identity.call_count == 2
        assert all(
            call.kwargs["cursor"] is cursor
            for call in identity.verify_identity.call_args_list
        )
        with pytest.raises(RuntimeError, match="scope differs"):
            guarded.append(cursor, event)
    else:
        with pytest.raises((RuntimeError, runtime.RuntimeUnavailable)):
            guarded.append(cursor, event)
    assert authority.active is None


# COMMON03 pin maintenance: byte selection only; no live permission or L install.
# Exact previous/current L service bytes for byte-gate tests only. The sealed
# fixture travels with this tracked test file; no DELIVERY checkout is required.
# Current product: f6cb621; 8eb651d changes only L test inputs (12 products equal).
_COMMON03_L_SERVICE_INPUTS_ZLIB_B64 = (
    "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"
    "NR8c7e6TdgQekvoQOtu5//99lYq8"
)


def _common03_l_service_input(variant):
    inputs = json.loads(
        zlib.decompress(base64.b64decode(_COMMON03_L_SERVICE_INPUTS_ZLIB_B64))
    )
    data = inputs[variant].encode()
    expected = {
        "previous": "6b19b1612dec4671d008eeb8c891012026bfccd0c6851e64f8b3ef2c6b46f5a1",
        "current": "ca29dc52e80d21b038e91d674757570cf81d04149cd3bbb8c5fafb677c2a0a47",
    }
    assert hashlib.sha256(data).hexdigest() == expected[variant]
    return data


@pytest.mark.parametrize("mode", ["missing", "previous", "tampered"])
def test_common_m2_03_l_pin_rejects_unavailable_bytes_before_import(
    tmp_path, monkeypatch, mode
):
    pins = runtime.FIXED_READONLY_FILES["L"]
    service = "ferx/modules/instances/service.py"
    for relative in pins:
        if relative == service and mode == "missing":
            continue
        target = tmp_path / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        payload = (
            _common03_l_service_input("previous")
            if relative == service
            else (ROOT / "src" / relative).read_bytes()
        )
        target.write_bytes(payload)
    if mode == "tampered":
        (tmp_path / service).write_bytes(b"# wrong L product bytes\n")
    # "previous" selects the recorded pre-repair bytes even in a joint candidate.
    if mode == "previous":
        assert (
            hashlib.sha256((tmp_path / service).read_bytes()).hexdigest()
            != pins[service]
        )
    imp = Mock(side_effect=AssertionError("must reject before provider import"))
    monkeypatch.setattr(runtime.importlib, "import_module", imp)
    with pytest.raises(runtime.RuntimeUnavailable, match="not installed|bytes differ"):
        runtime.fixed_readonly_modules(tmp_path, "L")
    imp.assert_not_called()


@pytest.mark.parametrize("outside", [False, True])
def test_common_m2_03_l_pin_exact_bytes_keep_import_origin_gate(
    tmp_path, monkeypatch, outside
):
    service = "ferx/modules/instances/service.py"
    # Sealed exact bytes, validated before use; they are never executed.
    expected = "ca29dc52e80d21b038e91d674757570cf81d04149cd3bbb8c5fafb677c2a0a47"
    assert runtime.PROVIDER_SOURCES["L"] == "f6cb621f0624846d9712a8518bec53a40f2f0611"
    assert runtime.FIXED_READONLY_FILES["L"][service] == expected
    data = _common03_l_service_input("current")
    assert hashlib.sha256(data).hexdigest() == expected
    pins = runtime.FIXED_READONLY_FILES["L"]
    for relative, digest in pins.items():
        target = tmp_path / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        payload = (
            data if relative == service else (ROOT / "src" / relative).read_bytes()
        )
        assert hashlib.sha256(payload).hexdigest() == digest
        target.write_bytes(payload)

    def selected_module(name):
        relative = name.replace(".", "/") + ".py"
        if relative not in pins:
            relative = name.replace(".", "/") + "/__init__.py"
        root = ROOT / "src" if outside else tmp_path
        # Unit fixture exercises byte/import-origin gates, not L public behavior.
        return SimpleNamespace(__file__=str(root / relative))

    monkeypatch.setattr(runtime.importlib, "import_module", selected_module)
    if outside:
        with pytest.raises(runtime.RuntimeUnavailable, match="outside fixed source"):
            runtime.fixed_readonly_modules(tmp_path, "L")
    else:
        modules = runtime.fixed_readonly_modules(tmp_path, "L")
        assert "ferx.modules.instances.service" in modules


# G02 4ca5400 pin maintenance: the measured G input binding only. REFERENCE
# stays a readonly input, is never installed here and is no approval.
_COMMON03_G_SOURCE = "4ca5400c9c724b9849a04c0d1019525644558a65"
_COMMON03_G_DEV = "ferx/modules/configuration/dev.py"
_COMMON03_G_DEV_SHA256 = (
    "dd3a13c6c33ca3fa523b9a67d39f8fbd66924286426a1e894eec9a70f98154bc"
)
# G02 changes dev.py only; the installed G01 product bytes stay rejected.
_COMMON03_G_DEV_PREVIOUS_SHA256 = (
    "f5953a1e64445bb247a5ea6c9d2e930cdfd74131163e38c8330bab779bd0d3dd"
)
_COMMON03_G_PINS = {
    "ferx/modules/configuration/README.md": "94c441f60943a71837f5105de991de9d90b4d81987cfdffae731d172de46a592",
    "ferx/modules/configuration/__init__.py": "5c4915f72ceb16e7dc83cd6e5d7c2650c229bcae811c7c41094087c7f2c14176",
    "ferx/modules/configuration/application.py": "004e212260ab309c73e992902ae67a6582884cb3774936ea571bd0af832f520b",
    "ferx/modules/configuration/consumer_catalog.py": "8c4b11d79e45bb5c73fe0443b57f0f6f4d4d97393b051d4dde4ff82786f42721",
    "ferx/modules/configuration/consumer_ports.py": "710374aa35d2cf72f143ca1c19a55b2d0cf14e84a0c0cd20821e179f694f5621",
    "ferx/modules/configuration/dev.py": "dd3a13c6c33ca3fa523b9a67d39f8fbd66924286426a1e894eec9a70f98154bc",
    "ferx/modules/configuration/identity_adapter.py": "c68b7e4d6718250bc14b87a05437e472e76ba0d13453112636e47212996a117e",
    "ferx/modules/configuration/manifest.json": "220a68c37abfc5464401a72c426d2b4a5bafa6af80c591ae8a50d4ec0bf02f62",
    "ferx/modules/configuration/models.py": "eca1cb8c2dedbfb7280d51913cda8ea40dd8255c3718245c4a800bb324687d2e",
    "ferx/modules/configuration/permission_adapter.py": "5d397bb75ef6077b99108beff19a8614bc7e237e1f4a64bb6914e1b26b3c0162",
    "ferx/modules/configuration/ports.py": "f9ea19936ed09b52e4f1b067a525d281388319ff264361a18ddaee8d7ed32d20",
    "ferx/modules/configuration/postgres.py": "c42a8e3ae8c26ce54ad0bdc23776d7bb701fb9d51ab1cbc046033082aa51a0aa",
    "ferx/modules/configuration/requests.py": "898274faa257796cc13441cf31166d4016b25c37b878da76c9f759684dfe9836",
    "ferx/modules/configuration/types.py": "efaa1bbf390f04d2731b2f0f5e6b65544771bde2322ce9d3fdc2b3ae5cbc6fa1",
    "ferx/modules/configuration/validation.py": "f431bcff828ea9839590c12238652add4dd6e8d398d34050637227235524197c",
    "ferx/modules/configuration/values_adapter.py": "0a6af3b1585933dd5695c57439fa5b9b4032e062577c8b85546032b7b7e93ec4",
}
_COMMON03_G_DEV_ZLIB_B64 = (
    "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"
)


def _common03_g_dev_input():
    """Exact G02 dev.py bytes sealed here; no peer checkout is required."""
    data = zlib.decompress(base64.b64decode(_COMMON03_G_DEV_ZLIB_B64))
    assert hashlib.sha256(data).hexdigest() == _COMMON03_G_DEV_SHA256
    return data


def test_common_m2_03_g_pin_binds_measured_g02_source_and_dev_bytes():
    assert runtime.M2_PROVIDER_SOURCES["G"] == _COMMON03_G_SOURCE
    assert runtime.M2_FIXED_PROVIDER_FILES["G"] == _COMMON03_G_PINS
    assert len(_COMMON03_G_PINS) == 16
    data = _common03_g_dev_input()
    assert len(data) == 12922
    digest = hashlib.sha256(data).hexdigest()
    assert digest == _COMMON03_G_PINS[_COMMON03_G_DEV] == _COMMON03_G_DEV_SHA256
    assert digest != _COMMON03_G_DEV_PREVIOUS_SHA256


@pytest.mark.parametrize("mode", ["missing", "tampered"])
def test_common_m2_03_g_pin_rejects_unavailable_bytes_before_import(
    tmp_path, monkeypatch, mode
):
    pins = runtime.M2_FIXED_PROVIDER_FILES["G"]
    for relative in pins:
        if relative == _COMMON03_G_DEV and mode == "missing":
            continue
        target = tmp_path / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        payload = (
            _common03_g_dev_input()
            if relative == _COMMON03_G_DEV
            else (ROOT / "src" / relative).read_bytes()
        )
        target.write_bytes(payload)
    if mode == "tampered":
        (tmp_path / _COMMON03_G_DEV).write_bytes(b"# wrong G product bytes\n")
    imp = Mock(side_effect=AssertionError("must reject before provider import"))
    monkeypatch.setattr(runtime.importlib, "import_module", imp)
    with pytest.raises(runtime.RuntimeUnavailable, match="not installed|bytes differ"):
        runtime.fixed_m2_modules(tmp_path, "G")
    imp.assert_not_called()


@pytest.mark.parametrize("outside", [False, True])
def test_common_m2_03_g_pin_exact_bytes_keep_import_origin_gate(
    tmp_path, monkeypatch, outside
):
    pins = runtime.M2_FIXED_PROVIDER_FILES["G"]
    data = _common03_g_dev_input()
    for relative, digest in pins.items():
        target = tmp_path / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        payload = (
            data
            if relative == _COMMON03_G_DEV
            else (ROOT / "src" / relative).read_bytes()
        )
        assert hashlib.sha256(payload).hexdigest() == digest
        target.write_bytes(payload)

    def selected_module(name):
        relative = name.replace(".", "/") + ".py"
        if relative not in pins:
            relative = name.replace(".", "/") + "/__init__.py"
        root = ROOT / "src" if outside else tmp_path
        # Unit fixture exercises byte/import-origin gates, not G behavior.
        return SimpleNamespace(__file__=str(root / relative))

    monkeypatch.setattr(runtime.importlib, "import_module", selected_module)
    if outside:
        with pytest.raises(runtime.RuntimeUnavailable, match="outside fixed source"):
            runtime.fixed_m2_modules(tmp_path, "G")
    else:
        modules = runtime.fixed_m2_modules(tmp_path, "G")
        assert "ferx.modules.configuration.dev" in modules
