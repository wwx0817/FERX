"""Prepared D-M2 real PG checks: opt-in and a fresh exact M2 runtime gate required."""

import copy
import os
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from types import SimpleNamespace
from uuid import UUID, uuid4

import psycopg
import pytest
from sqlalchemy import create_engine, select, text
from sqlalchemy import event as sqlalchemy_event
from sqlalchemy.orm import Session, sessionmaker

from ferx.modules.security.consumer_ports import ConsumerPorts
from ferx.modules.security.dev import DevRuntimeAdmission
from ferx.modules.security.management import copy_validated
from ferx.modules.security.models import PrincipalModel
from ferx.modules.security.postgres import PostgresSecurityUnitOfWork
from ferx.modules.security.repository import CommitOutcomeUnknown
from ferx.modules.security.types import SecurityFailure
from tests.modules.security import test_consumer_ports as consumers
from tests.modules.security import test_real_dev as inherited

real_db = inherited.real_db
pg_app = inherited.pg_app
signed_identity = inherited.signed_identity
admitted_app = inherited.admitted_app
pytestmark = pytest.mark.skipif(
    os.environ.get("FERX_RUN_D_M2_REAL_DEV") != "1"
    or os.environ.get("FERX_TASK_ID") != "P1-D-M2-01",
    reason="NOT_RUN: exact new D-M2 runtime/PG admission required; offline implementation does not grant it",
)


def test_d_m2_two_real_connections_cas_one_commit_and_one_conflict(pg_app):
    app, _, _, _, create, engine, _, _ = pg_app
    created = app.revise_security_principal(create())
    request = create()
    request["intent"] = {
        "mutation": "PATCH",
        "target_id": str(created.resource_id),
        "expected_revision": 1,
        "idempotency_key": str(uuid4()),
    }
    request["patch"] = {"department_scope": []}
    other = copy.deepcopy(request)
    other["intent"]["idempotency_key"] = str(uuid4())
    parallel_engine = create_engine(engine.url, pool_size=2, max_overflow=0)
    sessions = sessionmaker(parallel_engine, expire_on_commit=False)
    admission = DevRuntimeAdmission()
    uow = PostgresSecurityUnitOfWork(sessions, admission=admission)
    barrier, pids = threading.Barrier(2), []

    @contextmanager
    def both_connected(context):
        with uow.open(context) as tx:
            tx.repository.session.execute(text("SET LOCAL statement_timeout = '8s'"))
            pids.append(
                tx.repository.session.execute(
                    text("SELECT pg_backend_pid()")
                ).scalar_one()
            )
            barrier.wait(timeout=5)
            yield tx

    app._uow = SimpleNamespace(open=both_connected)
    try:
        with ThreadPoolExecutor(max_workers=2) as executor:
            results = list(
                executor.map(app.revise_security_principal, [request, other])
            )
        assert len(set(pids)) == 2
        successes = [x for x in results if not isinstance(x, SecurityFailure)]
        failures = [x for x in results if isinstance(x, SecurityFailure)]
        assert len(successes) == len(failures) == 1
        assert successes[0].revision == 2 and failures[0].code == "REVISION_CONFLICT"
    finally:
        parallel_engine.dispose()


def test_d_m2_actual_commit_ack_loss_uses_durable_original_ledger(pg_app):
    app, _, _, context, create, _, _, uow = pg_app
    once = [True]

    @contextmanager
    def lose_response_after_real_commit(identity):
        with uow.open(identity) as tx:
            yield tx
        if once[0]:
            once[0] = False
            raise CommitOutcomeUnknown("synthetic lost ACK after actual commit")

    app._uow = SimpleNamespace(open=lose_response_after_real_commit)
    request = create()
    unknown = app.revise_security_principal(request)
    assert unknown.status == "UNKNOWN" and unknown.resource_id is None
    recovered = app.revise_security_principal(request)
    assert recovered.status == "CREATED" and recovered.replayed
    from uuid import UUID

    with uow.open(context) as tx:
        ledger = tx.repository.get_request(
            request["operation"], UUID(request["intent"]["idempotency_key"])
        )
        assert ledger.receipt.resource_id == recovered.resource_id
        assert ledger.receipt.audit_ref == recovered.audit_ref


def test_d_m2_real_transaction_wait_observes_committed_revocation(pg_app):
    app, _, _, context, create, engine, _, uow = pg_app
    request = create()
    created = app.revise_security_principal(request)
    assert created.status == "CREATED"
    revoker_engine = create_engine(engine.url, pool_size=1, max_overflow=0)
    revoker = PostgresSecurityUnitOfWork(
        sessionmaker(revoker_engine, expire_on_commit=False),
        admission=DevRuntimeAdmission(),
    )

    @contextmanager
    def revoked_before_execution(identity):
        with revoker.open(identity) as tx:
            actor = tx.repository.get_principal(identity.principal_id)
            tx.repository.save_principal(
                copy_validated(actor, revision=actor.revision + 1, revoked=True)
            )
        with uow.open(identity) as tx:
            yield tx

    app._uow = SimpleNamespace(open=revoked_before_execution)
    try:
        result = app.revise_security_principal(request)
        assert isinstance(result, SecurityFailure) and result.code == "IDENTITY_INVALID"
        with uow.open(context) as tx:
            assert tx.repository.get_principal(created.resource_id).revision == 1
    finally:
        revoker_engine.dispose()


@contextmanager
def _owning_pg_transaction(engine, tenant_id, backend):
    """Own one physical connection and always roll back this synthetic caller."""
    if backend == "session":
        with Session(engine) as session, session.begin():
            session.execute(
                text("SELECT set_config('ferx.tenant_id',:tenant,true)"),
                {"tenant": str(tenant_id)},
            )
            try:
                yield session
            finally:
                session.rollback()
    else:
        with engine.connect() as connection:
            driver = connection.connection.driver_connection
            assert isinstance(driver, psycopg.Connection)
            with driver.cursor() as cursor:
                cursor.execute(
                    "SELECT set_config('ferx.tenant_id',%s,true)", (str(tenant_id),)
                )
                try:
                    yield cursor
                finally:
                    driver.rollback()


def _current_credentials(create):
    request = create()
    return {
        name: request[name]
        for name in ("authentication_material", "issuer_audience_policy_ref")
    }


@pytest.mark.parametrize("backend", ["session", "cursor"])
def test_d_m2_real_owned_connection_identity_sees_uncommitted_revocation(
    admitted_app, backend
):
    """Real JWT/PG row: no second checkout, and an ORM cache cannot revive identity."""
    _, identity, _, _, _, context, create, uow, engine = admitted_app
    credentials = _current_credentials(create)
    checkouts = []

    def checkout(connection, *_):
        checkouts.append(id(connection))

    sqlalchemy_event.listen(engine, "checkout", checkout)
    try:
        with _owning_pg_transaction(engine, context.tenant_id, backend) as transaction:
            cache = None
            if backend == "session":
                cache = transaction.scalar(
                    select(PrincipalModel).where(
                        PrincipalModel.tenant_id == context.tenant_id,
                        PrincipalModel.principal_id == context.principal_id,
                    )
                )
                assert cache is not None and cache.revoked is False
            keyword = {backend: transaction}
            before = identity.verify_identity(credentials, **keyword)
            assert before.decision == "VERIFIED"
            assert before.trusted_context.principal_id == context.principal_id
            if backend == "session":
                transaction.execute(
                    text(
                        "UPDATE d_principals SET revoked=true "
                        "WHERE tenant_id=:tenant AND principal_id=:principal"
                    ),
                    {
                        "tenant": context.tenant_id,
                        "principal": context.principal_id,
                    },
                )
                assert cache.revoked is False  # raw SQL leaves the held ORM row stale
            else:
                transaction.execute(
                    "UPDATE d_principals SET revoked=true "
                    "WHERE tenant_id=%s AND principal_id=%s",
                    (context.tenant_id, context.principal_id),
                )
            after = identity.verify_identity(credentials, **keyword)
            assert after.decision == "INVALID" and after.trusted_context is None
            assert len(checkouts) == 1
        with uow.open(context) as tx:
            assert tx.repository.get_principal(context.principal_id).revoked is False
    finally:
        sqlalchemy_event.remove(engine, "checkout", checkout)


@pytest.mark.parametrize("backend", ["session", "cursor"])
def test_d_m2_real_signed_consumer_audit_and_caller_entity_roll_back_together(
    admitted_app, backend
):
    """The actual D audit port uses its caller transaction and never commits it."""
    app, _, _, _, _, context, create, uow, engine = admitted_app
    credentials = _current_credentials(create)
    bound = ConsumerPorts(app).bind(credentials)
    role_id = uuid4()
    audit = consumers.event(context).model_copy(update={"entity_id": role_id})
    checkouts = []

    def checkout(connection, *_):
        checkouts.append(id(connection))

    sqlalchemy_event.listen(engine, "checkout", checkout)
    try:
        with (
            pytest.raises(RuntimeError, match="synthetic late caller failure"),
            _owning_pg_transaction(engine, context.tenant_id, backend) as transaction,
        ):
            create_ref = "synthetic.owned.audit." + role_id.hex
            if backend == "session":
                transaction.execute(
                    text(
                        "INSERT INTO d_roles(tenant_id,role_id,create_ref,revision,revoked) "
                        "VALUES(:tenant,:role,:ref,1,false)"
                    ),
                    {
                        "tenant": context.tenant_id,
                        "role": role_id,
                        "ref": create_ref,
                    },
                )
            else:
                transaction.execute(
                    "INSERT INTO d_roles(tenant_id,role_id,create_ref,revision,revoked) "
                    "VALUES(%s,%s,%s,1,false)",
                    (context.tenant_id, role_id, create_ref),
                )
            reference = bound.append(transaction, audit)
            assert UUID(reference)
            assert bound.append(transaction, audit) == reference
            assert len(checkouts) == 1
            raise RuntimeError("synthetic late caller failure")
        with uow.open(context) as tx:
            assert tx.repository.get_role(role_id) is None
            assert tx.repository.get_audit(audit.event_id) is None
    finally:
        sqlalchemy_event.remove(engine, "checkout", checkout)
