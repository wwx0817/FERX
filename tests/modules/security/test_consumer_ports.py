"""Public consumer boundaries; authority fixtures remain SYNTHETIC."""

import os
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text

from ferx.modules.security.consumer_ports import ConsumerPorts, ConsumerResourceBinding
from ferx.modules.security.management import AuditEvent, AuditPayload
from ferx.modules.security.types import SyntheticSnapshot
from tests.modules.security import test_management as management_tests
from tests.modules.security import test_real_dev as real_tests
from tests.modules.security.test_management import credentials
from tests.modules.security.test_s1_security import snapshot

system = management_tests.system
pg_app = real_tests.pg_app
real_db = real_tests.real_db
signed_identity = real_tests.signed_identity
admitted_app = real_tests.admitted_app


class Resources:
    wrong = False
    revision = 4

    def resolve_reference(self, tenant_id, context, resource_ref):
        assert tenant_id == context.tenant_id
        return ConsumerResourceBinding(
            resource_ref="other" if self.wrong else resource_ref,
            resource=snapshot()["resource"]["resource_ref"],
            resource_revision=self.revision,
        )


class Policies:
    def read_snapshot(self, context, reference):
        data = snapshot()
        data["identity"] = context
        return SyntheticSnapshot.model_validate(data)


def test_consumer_identity_decision_reverification_and_exact_scope(system):
    app, providers, _, _ = system
    app._policies = Policies()
    resources = Resources()
    bound = ConsumerPorts(app, resources).bind(credentials())
    assert bound.verify_identity().decision == "VERIFIED"
    result = bound.decide("asset.read", "a.asset/exact", ["name"])
    assert result.decision == "ALLOW" and result.allowed_fields == ("name",)
    assert result.runtime_authorization is False
    assert "SYNTHETIC_SECRET_MARKER" not in result.model_dump_json()
    assert (
        bound.decide("asset.read", "a.asset/exact", ["restricted"]).decision == "DENY"
    )
    assert (
        bound.decide(
            "asset.read", "a.asset/exact", ["name"], tenant_id=uuid4()
        ).decision
        == "DENY"
    )
    assert (
        bound.decide(
            "asset.read", "a.asset/exact", ["name"], expected_resource_revision=True
        ).decision
        == "DENY"
    )
    resources.wrong = True
    assert (
        bound.decide("asset.read", "a.asset/exact", ["name"]).decision == "UNAVAILABLE"
    )
    resources.wrong = False
    resources.revision = 5
    assert bound.decide("asset.read", "a.asset/exact", ["name"]).decision == "DENY"
    resources.revision = 4
    providers.revoked = True
    assert bound.verify_identity().decision == "INVALID"
    assert (
        bound.decide("asset.read", "a.asset/exact", ["name"]).decision == "UNAVAILABLE"
    )


def test_missing_owner_and_identity_are_closed(system):
    app, _, _, _ = system
    assert (
        ConsumerPorts(app)
        .bind(credentials())
        .decide("asset.read", "a.asset/exact", ["name"])
        .decision
        == "UNAVAILABLE"
    )
    with pytest.raises(ValueError):
        ConsumerPorts(app).bind({"tenant_id": str(uuid4()), "verified": True})


def event(ctx):
    return AuditEvent(
        event_id=uuid4(),
        event_type="integration.attempt",
        tenant_id=ctx.tenant_id,
        entity_id=uuid4(),
        occurred_at=ctx.verified_at,
        schema_version="d.audit.v1-proposed",
        trace_id=ctx.trace_id,
        correlation_id=uuid4(),
        actor_id=ctx.principal_id,
        action="integration.write",
        result="RECORDED",
        payload=AuditPayload(parameter_digest="a" * 64),
    )


real = pytest.mark.skipif(
    os.environ.get("FERX_RUN_D_REAL_DEV") != "1",
    reason="explicit restricted DEV required",
)


@real
def test_consumer_session_audit_is_same_transaction_replay_and_rollback(pg_app):
    app, _, _, ctx, _, _, sessions, uow = pg_app
    bound = ConsumerPorts(app).bind(credentials())
    e = event(ctx)
    with pytest.raises(RuntimeError, match="late failure"):  # noqa: SIM117 -- rollback precedes assertion context
        with sessions() as session, session.begin():
            session.execute(
                text("SELECT set_config('ferx.tenant_id',:t,true)"),
                {"t": str(ctx.tenant_id)},
            )
            reference = bound.append(session, e)
            assert bound.append(session, e) == reference
            with pytest.raises(ValueError, match="idempotency"):
                bound.append(session, e.model_copy(update={"result": "UNKNOWN"}))
            raise RuntimeError("late failure")
    with uow.open(ctx) as tx:
        assert tx.repository.get_audit(e.event_id) is None
    with sessions() as session, session.begin():
        session.execute(
            text("SELECT set_config('ferx.tenant_id',:t,true)"),
            {"t": str(ctx.tenant_id)},
        )
        reference = bound.append(session, e)
    with uow.open(ctx) as tx:
        assert str(tx.repository.get_audit(e.event_id).audit_ref) == reference
    with sessions() as session, pytest.raises(ValueError, match="active"):
        bound.append(session, event(ctx))
    with sessions() as session, session.begin():
        session.execute(
            text("SELECT set_config('ferx.tenant_id',:t,true)"), {"t": str(uuid4())}
        )
        with pytest.raises(ValueError, match="tenant"):
            bound.append(session, event(ctx))


@real
def test_consumer_psycopg_audit_preserves_caller_transaction(pg_app):
    app, providers, _, ctx, _, _, sessions, uow = pg_app
    bound = ConsumerPorts(app).bind(credentials())
    e = event(ctx)
    engine = sessions.kw["bind"]
    raw = engine.raw_connection()
    try:
        conn = raw.driver_connection
        with conn.cursor() as cursor:
            cursor.execute(
                "SELECT set_config('ferx.tenant_id',%s,true)", (str(ctx.tenant_id),)
            )
            reference = bound.append(cursor, e)
            assert UUID(reference)
            assert bound.append(cursor, e) == reference
        conn.rollback()
        with conn.cursor() as cursor:
            cursor.execute(
                "SELECT set_config('ferx.tenant_id',%s,true)", (str(ctx.tenant_id),)
            )
            cursor.execute(
                "SELECT count(*) FROM d_audit_events WHERE event_id=%s", (e.event_id,)
            )
            assert cursor.fetchone() == (0,)
        conn.rollback()
        with conn.cursor() as cursor:
            cursor.execute(
                "SELECT set_config('ferx.tenant_id',%s,true)", (str(ctx.tenant_id),)
            )
            reference = bound.append(cursor, e)
        conn.commit()
        providers.revoked = True
        with conn.cursor() as cursor:
            cursor.execute(
                "SELECT set_config('ferx.tenant_id',%s,true)", (str(ctx.tenant_id),)
            )
            with pytest.raises(ValueError, match="identity"):
                bound.append(cursor, event(ctx))
        conn.rollback()
    finally:
        raw.close()
    with uow.open(ctx) as tx:
        assert str(tx.repository.get_audit(e.event_id).audit_ref) == reference


@real
def test_consumer_real_signed_pg_identity_and_same_transaction_audit(admitted_app):
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session

    app, _, _, _, providers, ctx, create, uow, engine = admitted_app
    request = create()
    bound = ConsumerPorts(app).bind(
        {
            key: request[key]
            for key in ("authentication_material", "issuer_audience_policy_ref")
        }
    )
    assert bound.verify_identity().trusted_context.principal_id == ctx.principal_id
    e = event(ctx)
    # The caller has its own connection; D directory verification does not borrow
    # that uncommitted connection or commit the caller's transaction.
    caller_engine = create_engine(engine.url)
    try:
        with pytest.raises(RuntimeError, match="late caller failure"):  # noqa: SIM117
            with Session(caller_engine) as session, session.begin():
                session.execute(
                    text("SELECT set_config('ferx.tenant_id',:t,true)"),
                    {"t": str(ctx.tenant_id)},
                )
                reference = bound.append(session, e)
                assert UUID(reference)
                raise RuntimeError("late caller failure")
        with uow.open(ctx) as tx:
            assert tx.repository.get_audit(e.event_id) is None
        providers.revoked = True
        assert bound.verify_identity().decision == "INVALID"
    finally:
        caller_engine.dispose()


@real
def test_exact_admitted_dev_runtime_permission_and_tenant_resource_resolution(
    admitted_app,
):
    from ferx.modules.security.management import RoleRecord, copy_validated
    from ferx.modules.security.policy_source import (
        RepositoryPolicySource,
        VocabularySnapshot,
    )
    from ferx.modules.security.types import ExactGrant, ResolvedResource, ResourceRef

    app, _, admission, _, _, ctx, create, uow, _ = admitted_app
    object_id, role_id = uuid4(), uuid4()
    resource = ResourceRef(object_type="integration.connector", object_id=object_id)
    resolved = ResolvedResource(
        resource_ref=resource,
        owner_tenant_id=ctx.tenant_id,
        owner_department_id=None,
        resource_revision=1,
        visible=True,
        visible_fields=["connector_record"],
    )

    class OwningResource:
        def resolve(self, tenant_id, reference):
            assert tenant_id == ctx.tenant_id and reference == resource
            return resolved

        def resolve_reference(self, tenant_id, context, reference):
            assert tenant_id == ctx.tenant_id == context.tenant_id
            assert reference == "integration.connector/" + str(object_id)
            return ConsumerResourceBinding(
                resource_ref=reference, resource=resource, resource_revision=1
            )

    class Vocabulary:
        def read_actions(self):
            return VocabularySnapshot(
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

    owner = OwningResource()
    with uow.open(ctx) as tx:
        tx.repository.save_role(
            RoleRecord(
                tenant_id=ctx.tenant_id,
                role_id=role_id,
                create_ref="synthetic.consumer." + role_id.hex,
                revision=1,
                revoked=False,
                grants=[
                    ExactGrant(
                        principal_id=ctx.principal_id,
                        vocabulary_revision=1,
                        tenant_id=ctx.tenant_id,
                        department_id=None,
                        resource_ref=resource,
                        action="integration.read",
                        fields=["connector_record"],
                        identity_revision=ctx.identity_revision,
                        policy_revision=ctx.policy_revision,
                        resource_revision=1,
                    )
                ],
            )
        )
        old = tx.repository.get_principal(ctx.principal_id)
        tx.repository.save_principal(
            copy_validated(old, revision=2, role_ids=[role_id])
        )
    app._policies = RepositoryPolicySource.for_admitted_dev(
        admission, uow, owner, Vocabulary()
    )
    request = create()
    bound = ConsumerPorts(app, owner).bind(
        {
            k: request[k]
            for k in ("authentication_material", "issuer_audience_policy_ref")
        }
    )
    result = bound.decide(
        "integration.read",
        "integration.connector/" + str(object_id),
        ["connector_record"],
    )
    assert result.decision == "ALLOW", result
    assert (
        result.runtime_authorization is True
        and result.authorization_scope == "RESTRICTED_DEV"
    )
    expected_task = os.environ.get("FERX_TASK_ID")
    assert expected_task in {"P1-D-M1-01", "P1-D-M2-01"}
    assert result.authorized_task_id == expected_task
    with uow.open(ctx) as tx:
        role = tx.repository.get_role(role_id)
        tx.repository.save_role(
            copy_validated(role, revision=2, revoked=True, grants=[])
        )
    denied = bound.decide(
        "integration.read",
        "integration.connector/" + str(object_id),
        ["connector_record"],
    )
    assert denied.decision == "DENY" and denied.runtime_authorization is False
