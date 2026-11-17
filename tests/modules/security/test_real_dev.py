"""Real restricted DEV DB/signature tests with synthetic data only.

The database and RS256 library are real. Management/C/L authority remains an
explicit test double; these tests do not admit a production identity or approve
the full D/L/C assembly. Never create schema or connect as owner.
"""

import copy
import importlib.metadata
import json
import os
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from pydantic import SecretStr
from sqlalchemy import create_engine, func, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import sessionmaker

from ferx.modules.security.application import SecurityApplication
from ferx.modules.security.identity import (
    IdentityApplication,
    IssuerPolicy,
    JWTVerifierAdapter,
)
from ferx.modules.security.management import copy_validated
from ferx.modules.security.models import PrincipalModel
from ferx.modules.security.postgres import PostgresSecurityUnitOfWork
from ferx.modules.security.types import IdentityContext, SecurityFailure
from tests.modules.security.test_identity import Providers
from tests.modules.security.test_identity import service as identity_service
from tests.modules.security.test_management import Authority, principal

pytestmark = pytest.mark.skipif(
    os.environ.get("FERX_RUN_D_REAL_DEV") != "1",
    reason="NOT_RUN: explicit admitted D DEV test invocation required",
)


@pytest.fixture
def real_db():
    task = os.environ.get("FERX_TASK_ID")
    assert task in {"P1-D-M1-01", "P1-D-M2-01"}
    baseline = json.loads(Path("BASELINE.json").read_text())
    records = (
        baseline["per_task_records"]
        if task == "P1-D-M2-01"
        else baseline["task_records"]
    )
    spec = records[task]
    assert baseline.get("current_task_id", task) == spec["task_id"]
    assert spec["requires_database"] is True and type(spec["owner_epoch"]) is int
    assert spec["owner_epoch"] == (3 if task == "P1-D-M2-01" else 2)
    from ferx.modules.security.dev import DevRuntimeAdmission

    DevRuntimeAdmission()
    assert spec["actual_dev_head"] == "0004_l_publish_commit"
    access = json.loads(
        Path("/output/DEV_RUNTIME_ACCESS/runtime-access.json").read_text()
    )
    assert (
        access["owner_seat"] == "codex" and access["owner_epoch"] == spec["owner_epoch"]
    )
    assert access["ddl_and_owner_access"] is False
    assert access["environment"] == "SYNTHETIC_DEV_ONLY"
    engine = create_engine(access["database_url"], pool_size=1, max_overflow=0)
    try:
        with engine.connect() as conn:
            assert conn.execute(
                text("SELECT current_user,current_database()")
            ).one() == ("ferx_business_runtime", "ferx_business_dev")
            assert conn.execute(
                text(
                    "SELECT rolsuper,rolbypassrls FROM pg_roles WHERE rolname=current_user"
                )
            ).one() == (False, False)
        sessions = sessionmaker(engine, expire_on_commit=False)
        yield engine, sessions, PostgresSecurityUnitOfWork(sessions)
    finally:
        engine.dispose()


def context(tenant, actor):
    now = datetime.now(UTC)
    return IdentityContext(
        trace_id=uuid4(),
        tenant_id=tenant,
        principal_id=actor,
        principal_kind="USER",
        department_scope=principal().department_scope,
        verified_at=now,
        expires_at=now + timedelta(minutes=10),
        identity_revision=2,
        policy_revision=3,
        revoked=False,
    )


@pytest.fixture
def pg_app(real_db):
    engine, sessions, uow = real_db
    tenant, actor = uuid4(), uuid4()
    ctx = context(tenant, actor)
    record = copy_validated(
        principal(),
        tenant_id=tenant,
        principal_id=actor,
        create_ref="synthetic.manager." + actor.hex,
        subject="synthetic." + actor.hex,
    )
    with uow.open(ctx) as tx:
        tx.repository.save_principal(record)
    providers = Providers()
    providers.binding.update(
        tenant_id=str(tenant), principal_id=str(actor), subject=record.subject
    )
    providers.claims.update(subject=record.subject, claimed_tenant_id=str(tenant))
    # Fixed clock and synthetic management permission: not real C/L admission.
    authority = Authority()
    if os.environ.get("FERX_TASK_ID") == "P1-D-M2-01":
        authority.authorize_management_in_transaction = lambda _tx, *args: (
            authority.authorize_management(*args)
        )
        authority.authorize_evidence_in_transaction = lambda _tx, *args: (
            authority.authorize_evidence(*args)
        )
    app = SecurityApplication.for_dev_tests(
        environment="DEV",
        purpose="UNIT_TESTS",
        identity=identity_service(providers),
        clock=lambda: providers.claims["issued_at"] + timedelta(seconds=60),
        management=authority,
        evidence=authority,
        uow=uow,
    )

    def create(key=None, ref=None):
        return {
            "authentication_material": "SYNTHETIC_SECRET_MARKER",
            "issuer_audience_policy_ref": "dev.fixture.v1",
            "operation": "revise_security_principal",
            "intent": {
                "mutation": "CREATE",
                "idempotency_key": str(key or uuid4()),
                "create_ref": ref or "synthetic.created." + uuid4().hex,
            },
            "change_ref": "change.fixture.v1",
            "patch": {
                "principal_kind": "USER",
                "department_scope": [str(x) for x in ctx.department_scope],
                "role_ids": [],
            },
        }

    return app, providers, authority, ctx, create, engine, sessions, uow


def test_real_pg_same_key_conflict_revision_revoke_and_audit(pg_app):
    app, _providers, _authority, ctx, create, _, _, uow = pg_app
    req = create()
    receipt = app.revise_security_principal(req)
    assert receipt.status == "CREATED", receipt.model_dump_json()
    replay = app.revise_security_principal(req)
    assert (
        replay.replayed
        and replay.resource_id == receipt.resource_id
        and replay.audit_ref == receipt.audit_ref
    )
    changed = copy.deepcopy(req)
    changed["patch"]["department_scope"] = []
    assert app.revise_security_principal(changed).code == "IDEMPOTENCY_CONFLICT"
    patch = {
        **{
            x: req[x]
            for x in [
                "authentication_material",
                "issuer_audience_policy_ref",
                "operation",
                "change_ref",
            ]
        },
        "intent": {
            "mutation": "PATCH",
            "idempotency_key": str(uuid4()),
            "target_id": str(receipt.resource_id),
            "expected_revision": 1,
        },
        "patch": {"department_scope": []},
    }
    updated = app.revise_security_principal(patch)
    assert updated.status == "UPDATED" and updated.revision == 2
    assert app.revise_security_principal(patch).replayed
    stale = copy.deepcopy(patch)
    stale["intent"]["idempotency_key"] = str(uuid4())
    assert app.revise_security_principal(stale).code == "REVISION_CONFLICT"
    with uow.open(ctx) as tx:
        audits = tx.repository.query_audits("revise_security_principal", None, 201)
        assert len(audits) == 2
        assert (
            tx.repository.get_request(
                req["operation"], UUID(req["intent"]["idempotency_key"])
            ).receipt.audit_ref
            == receipt.audit_ref
        )
    # An actual repository revocation prevents replay even if a test authority allows.
    with uow.open(ctx) as tx:
        current = tx.repository.get_principal(ctx.principal_id)
        tx.repository.save_principal(copy_validated(current, revision=2, revoked=True))
    assert app.revise_security_principal(req).code == "IDENTITY_INVALID"


def test_real_pg_pool_rls_cross_tenant_and_unset(real_db):
    engine, _, uow = real_db
    a, b, actor = uuid4(), uuid4(), uuid4()
    first = context(a, actor)
    second = context(b, uuid4())
    key = uuid4()
    record = copy_validated(
        principal(),
        tenant_id=a,
        principal_id=key,
        create_ref="synthetic.rls." + key.hex,
    )
    with uow.open(first) as tx:
        tx.repository.save_principal(record)
    with uow.open(second) as tx:
        assert (
            tx.repository.session.scalar(
                select(PrincipalModel).where(PrincipalModel.principal_id == key)
            )
            is None
        )
        with pytest.raises(DBAPIError) as err:
            tx.repository.session.execute(
                text(
                    "INSERT INTO d_roles(tenant_id,role_id,create_ref,revision,revoked) VALUES(:t,:r,:c,1,false)"
                ),
                {"t": a, "r": uuid4(), "c": "synthetic.cross"},
            )
        assert getattr(err.value.orig, "sqlstate", None) == "42501"
        # PostgreSQL aborts the failed transaction; rollback occurs on exit.
        tx.repository.session.rollback()
    with engine.connect() as conn:
        assert (
            conn.scalar(
                select(PrincipalModel.principal_id).where(
                    PrincipalModel.principal_id == key
                )
            )
            is None
        )
        assert conn.scalar(select(func.current_setting("ferx.tenant_id", True))) in (
            None,
            "",
        )
    with uow.open(first) as tx:
        assert tx.repository.get_principal(key).principal_id == key


def test_real_pg_audit_failure_rolls_back_entity_request_and_event(pg_app):
    app, _, _, ctx, create, _, _sessions, uow = pg_app
    req = create()
    original = open_uow = uow.open

    # Real PG rejects an actual cross-tenant audit insert after the entity write.
    class FailingAuditUow:
        from contextlib import contextmanager

        @contextmanager
        def open(self, identity):
            with original(identity) as tx:
                tx.repository.add_audit = lambda record: tx.repository.session.execute(
                    text(
                        "INSERT INTO d_audit_events(tenant_id,event_id,audit_ref,action,occurred_at,payload_digest,payload) VALUES(:t,:e,:a,'synthetic.audit_failure',now(),:d,'{}'::jsonb)"
                    ),
                    {"t": uuid4(), "e": uuid4(), "a": uuid4(), "d": "0" * 64},
                )
                yield tx

    app._uow = FailingAuditUow()
    result = app.revise_security_principal(req)
    assert isinstance(result, SecurityFailure) and result.code == "AUDIT_UNAVAILABLE"
    with open_uow(ctx) as tx:
        assert tx.repository.principal_by_ref(req["intent"]["create_ref"]) is None
        assert (
            tx.repository.get_request(
                req["operation"], UUID(req["intent"]["idempotency_key"])
            )
            is None
        )
        assert (
            list(tx.repository.query_audits("revise_security_principal", None, 201))
            == []
        )


def test_real_pg_new_python_process_reads_original_request_and_audit(pg_app):
    app, _, _, ctx, create, _, _, _ = pg_app
    req = create()
    receipt = app.revise_security_principal(req)
    assert receipt.status == "CREATED"
    # Only synthetic identifiers cross process argv. URL remains private/local.
    worker = """
import json,sys
from pathlib import Path
from uuid import UUID
from sqlalchemy import create_engine,select,func
from sqlalchemy.orm import Session
from ferx.modules.security.postgres import PostgresSecurityRepository
from datetime import UTC
engine=create_engine(json.loads(Path('/output/DEV_RUNTIME_ACCESS/runtime-access.json').read_text())['database_url'])
with Session(engine) as session,session.begin():
 session.execute(select(func.set_config('ferx.tenant_id',sys.argv[1],True)))
 repo=PostgresSecurityRepository(session,UUID(sys.argv[1]))
 record=repo.get_request('revise_security_principal',UUID(sys.argv[2]))
 assert str(record.receipt.resource_id)==sys.argv[3]
 assert repo.principal_by_ref(sys.argv[4]).revision==1
 assert any(x.audit_ref==record.receipt.audit_ref for x in repo.query_audits('revise_security_principal',None,201))
print('REAL_PG_NEW_PROCESS_READBACK_PASS')
"""
    env = dict(os.environ)
    env["PYTHONPATH"] = str(Path("src").resolve())
    run = subprocess.run(
        [
            sys.executable,
            "-c",
            worker,
            str(ctx.tenant_id),
            req["intent"]["idempotency_key"],
            str(receipt.resource_id),
            req["intent"]["create_ref"],
        ],
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )
    assert run.returncode == 0, "New process readback failed; credentials suppressed"
    assert run.stdout.strip() == "REAL_PG_NEW_PROCESS_READBACK_PASS"


@pytest.fixture
def signed_identity():
    jwt = pytest.importorskip("jwt")
    serialization = pytest.importorskip("cryptography.hazmat.primitives.serialization")
    rsa = pytest.importorskip("cryptography.hazmat.primitives.asymmetric.rsa")
    assert importlib.metadata.version("PyJWT") == "2.15.1"
    assert importlib.metadata.version("cryptography") == "50.0.2"
    private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    key = private.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )
    public = (
        private.public_key()
        .public_bytes(
            serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
        )
        .decode()
    )
    now = datetime.now(UTC)
    policy = IssuerPolicy(
        policy_ref="dev.signature.fixture.v1",
        issuer="ferx.synthetic.dev",
        audience="ferx.dev",
        max_lifetime_seconds=300,
        test_issuer=True,
        environment="DEV",
    )
    providers = Providers()
    providers.binding.update(issuer=policy.issuer, subject="synthetic.signature")
    claims = {
        "iss": policy.issuer,
        "aud": policy.audience,
        "sub": "synthetic.signature",
        "iat": int(now.timestamp()) - 2,
        "nbf": int(now.timestamp()) - 2,
        "exp": int(now.timestamp()) + 90,
        "jti": "synthetic." + uuid4().hex,
        "irv": 2,
    }
    app = IdentityApplication.for_dev_tests(
        purpose="UNIT_TESTS",
        policy=policy,
        verifier=JWTVerifierAdapter(jwt.decode, SecretStr(public), test_issuer=True),
        directory=providers,
        clock=lambda: datetime.now(UTC),
    )

    def request(data=None, signing=key, algorithm="RS256"):
        token = jwt.encode(data or claims, signing, algorithm=algorithm)
        return {
            "authentication_material": token,
            "issuer_audience_policy_ref": policy.policy_ref,
        }

    return app, providers, claims, request, jwt, key, policy


def test_real_rs256_library_verifies_and_observes_current_revocation(signed_identity):
    app, providers, _, request, *_ = signed_identity
    req = request()
    result = app.verify_identity(req)
    assert result.decision == "VERIFIED" and result.runtime_authorization is False
    assert req["authentication_material"] not in result.model_dump_json()
    providers.revoked = True
    assert app.verify_identity(req).decision == "INVALID"


@pytest.mark.parametrize(
    "fault",
    [
        "issuer",
        "audience",
        "expired",
        "future_iat",
        "future_nbf",
        "missing_jti",
        "missing_irv",
        "bool_irv",
        "float_iat",
        "wrong_key",
        "hs256",
        "none",
        "tampered",
    ],
)
def test_real_signature_claim_and_algorithm_denials(signed_identity, fault):
    app, _, claims, request, _jwt, _key, _policy = signed_identity
    data = dict(claims)
    if fault == "issuer":
        data["iss"] = "untrusted"
    elif fault == "audience":
        data["aud"] = "other"
    elif fault == "expired":
        data["exp"] = int(datetime.now(UTC).timestamp()) - 10
    elif fault == "future_iat":
        data["iat"] = int(datetime.now(UTC).timestamp()) + 100
    elif fault == "future_nbf":
        data["nbf"] = int(datetime.now(UTC).timestamp()) + 100
    elif fault == "missing_jti":
        data.pop("jti")
    elif fault == "missing_irv":
        data.pop("irv")
    elif fault == "bool_irv":
        data["irv"] = True
    elif fault == "float_iat":
        data["iat"] = float(data["iat"])
    if fault == "wrong_key":
        from cryptography.hazmat.primitives.asymmetric import rsa

        req = request(
            signing=rsa.generate_private_key(public_exponent=65537, key_size=2048)
        )
    elif fault == "hs256":
        req = request(signing="SYNTHETIC_TEST_ONLY_" * 4, algorithm="HS256")
    elif fault == "none":
        req = request(signing=None, algorithm="none")
    else:
        req = request(data)
    if fault == "tampered":
        parts = req["authentication_material"].split(".")
        parts[2] = ("A" if parts[2][0] != "A" else "B") + parts[2][1:]
        req["authentication_material"] = ".".join(parts)
    result = app.verify_identity(req)
    assert (
        result.decision in {"INVALID", "UNAVAILABLE"} and result.trusted_context is None
    )
    assert req["authentication_material"] not in result.model_dump_json()


def test_real_signed_identity_reads_pg_directory_and_current_revoke(
    real_db, signed_identity
):
    from ferx.modules.security.identity_directory import (
        PostgresIdentityDirectory,
        TrustedRealmBinding,
    )

    _, sessions, uow = real_db
    app, providers, claims, request, jwt, _key, policy = signed_identity
    tenant, actor = uuid4(), uuid4()
    ctx = context(tenant, actor)
    subject = "synthetic.directory." + actor.hex
    claims["sub"] = subject
    record = copy_validated(
        principal(),
        tenant_id=tenant,
        principal_id=actor,
        create_ref=subject,
        issuer=policy.issuer,
        subject=subject,
    )
    with uow.open(ctx) as tx:
        tx.repository.save_principal(record)

    class SyntheticRealm:
        binding = TrustedRealmBinding(
            tenant_id=tenant, tenant_active=True, instance_binding_confirmed=True
        )

        def read_binding(self, issuer, requested_subject):
            assert issuer == policy.issuer
            return self.binding

    realm = SyntheticRealm()
    directory = PostgresIdentityDirectory(sessions, realm, providers)
    identity = IdentityApplication.for_dev_tests(
        purpose="UNIT_TESTS",
        policy=policy,
        verifier=JWTVerifierAdapter(jwt.decode, app._verifier._key, test_issuer=True),
        directory=directory,
        clock=lambda: datetime.now(UTC),
    )
    req = request()
    verified = identity.verify_identity(req)
    assert verified.decision == "VERIFIED"
    assert verified.trusted_context.tenant_id == tenant
    assert verified.trusted_context.principal_id == actor
    realm.binding = TrustedRealmBinding(
        tenant_id=uuid4(), tenant_active=True, instance_binding_confirmed=True
    )
    assert identity.verify_identity(req).decision == "INVALID"
    realm.binding = TrustedRealmBinding(
        tenant_id=tenant, tenant_active=True, instance_binding_confirmed=True
    )
    with uow.open(ctx) as tx:
        current = tx.repository.get_principal(actor)
        tx.repository.save_principal(copy_validated(current, revision=2, revoked=True))
    assert identity.verify_identity(req).decision == "INVALID"
    directory._realms = None
    assert identity.verify_identity(req).decision == "UNAVAILABLE"


def test_current_directory_revocation_missing_and_nonbool_closed(real_db):
    from ferx.modules.security.identity_directory import PostgresIdentityDirectory

    _, sessions, _ = real_db
    directory = PostgresIdentityDirectory(sessions, None, None)
    with pytest.raises(ValueError, match="realm"):
        directory.lookup_subject("synthetic", "synthetic")
    with pytest.raises(ValueError, match="revocation"):
        directory.token_revoked("synthetic", "synthetic")

    class BadRevocations:
        def token_revoked(self, issuer, token_ref):
            return "False"

    directory._revocations = BadRevocations()
    with pytest.raises(ValueError, match="bool"):
        directory.token_revoked("synthetic", "synthetic")


def test_real_pg_current_grants_allow_then_actual_role_revoke_denies(pg_app):
    from ferx.modules.security.management import RoleRecord
    from ferx.modules.security.policy_source import (
        RepositoryPolicySource,
        VocabularySnapshot,
    )
    from ferx.modules.security.types import ExactGrant, ResolvedResource
    from tests.modules.security.test_s1_security import request as rule_request
    from tests.modules.security.test_s1_security import snapshot

    app, providers, _, ctx, _, _, _, uow = pg_app
    data = snapshot()
    role = uuid4()
    grant = ExactGrant.model_validate(
        {
            **data["grants"][0],
            "tenant_id": ctx.tenant_id,
            "principal_id": ctx.principal_id,
        }
    )
    with uow.open(ctx) as tx:
        tx.repository.save_role(
            RoleRecord(
                tenant_id=ctx.tenant_id,
                role_id=role,
                create_ref="synthetic.role." + role.hex,
                revision=1,
                revoked=False,
                grants=[grant],
            )
        )
        p = tx.repository.get_principal(ctx.principal_id)
        tx.repository.save_principal(copy_validated(p, revision=2, role_ids=[role]))

    class SyntheticResourceOwner:
        def resolve(self, tenant_id, reference):
            return ResolvedResource.model_validate(
                {**data["resource"], "owner_tenant_id": ctx.tenant_id}
            )

    class SyntheticVocabulary:
        def read_actions(self):
            return VocabularySnapshot.model_validate(
                {"revision": 1, "actions": data["actions"]}
            )

    app._policies = RepositoryPolicySource(
        uow, SyntheticResourceOwner(), SyntheticVocabulary()
    )
    req = {
        "authentication_material": "SYNTHETIC_SECRET_MARKER",
        "issuer_audience_policy_ref": "dev.fixture.v1",
        "authorization": {**rule_request(), "principal_ref": str(ctx.principal_id)},
    }
    result = app.authorize_action(req)
    assert result.decision == "ALLOW" and result.allowed_fields == ("name",)
    changed = copy.deepcopy(req)
    changed["authorization"]["requested_fields"] = ["restricted"]
    assert app.authorize_action(changed).error.code == "PERMISSION_DENIED"
    with uow.open(ctx) as tx:
        current = tx.repository.get_role(role)
        tx.repository.save_role(
            copy_validated(current, revision=2, revoked=True, grants=[])
        )
    providers.binding["policy_revision"] = 4
    assert app.authorize_action(req).error.code == "PERMISSION_DENIED"


@pytest.fixture
def admitted_app(real_db, signed_identity):
    """Real library/PG/admission; realm and management ports remain synthetic."""
    from ferx.modules.security.dev import DevRuntimeAdmission
    from ferx.modules.security.identity_directory import (
        PostgresIdentityDirectory,
        TrustedRealmBinding,
    )

    engine, sessions, uow = real_db
    old_identity, providers, claims, request, _, _, policy = signed_identity
    tenant, actor = uuid4(), uuid4()
    ctx = context(tenant, actor)
    subject = "synthetic.admitted." + actor.hex
    claims["sub"] = subject
    with uow.open(ctx) as tx:
        tx.repository.save_principal(
            copy_validated(
                principal(),
                tenant_id=tenant,
                principal_id=actor,
                create_ref=subject,
                issuer=policy.issuer,
                subject=subject,
            )
        )

    class SyntheticRealm:
        def read_binding(self, issuer, requested_subject):
            if issuer != policy.issuer or requested_subject != subject:
                return None
            return TrustedRealmBinding(
                tenant_id=tenant,
                tenant_active=True,
                instance_binding_confirmed=True,
            )

    directory = PostgresIdentityDirectory(sessions, SyntheticRealm(), providers)
    admission = DevRuntimeAdmission()
    identity = IdentityApplication.for_admitted_dev(
        admission=admission,
        policy=policy,
        public_key=old_identity._verifier._key,
        directory=directory,
    )
    authority = Authority()
    if os.environ.get("FERX_TASK_ID") == "P1-D-M2-01":
        authority.authorize_management_in_transaction = lambda _tx, *args: (
            authority.authorize_management(*args)
        )
        authority.authorize_evidence_in_transaction = lambda _tx, *args: (
            authority.authorize_evidence(*args)
        )
    app = SecurityApplication.for_admitted_dev(
        admission=admission,
        identity=identity,
        uow=uow,
        management=authority,
        evidence=authority,
    )

    def create():
        return {
            **request(),
            "operation": "revise_security_principal",
            "intent": {
                "mutation": "CREATE",
                "idempotency_key": str(uuid4()),
                "create_ref": "synthetic.admitted.created." + uuid4().hex,
            },
            "change_ref": "change.fixture.v1",
            "patch": {
                "principal_kind": "USER",
                "department_scope": [str(x) for x in ctx.department_scope],
                "role_ids": [],
            },
        }

    return (
        app,
        identity,
        admission,
        identity._directory,
        providers,
        ctx,
        create,
        uow,
        engine,
    )


def test_admitted_signed_pg_application_commits_and_replays(admitted_app):
    app, _, _, _, providers, ctx, create, uow, _ = admitted_app
    req = create()
    receipt = app.revise_security_principal(req)
    assert receipt.status == "CREATED", receipt.model_dump_json()
    assert receipt.runtime_authorization is False
    replay = app.revise_security_principal(req)
    assert replay.replayed and replay.audit_ref == receipt.audit_ref
    changed = copy.deepcopy(req)
    changed["patch"]["department_scope"] = []
    assert app.revise_security_principal(changed).code == "IDEMPOTENCY_CONFLICT"
    with uow.open(ctx) as tx:
        record = tx.repository.get_request(
            req["operation"], UUID(req["intent"]["idempotency_key"])
        )
        assert record.receipt.audit_ref == receipt.audit_ref
        assert (
            tx.repository.get_audit(
                tx.repository.query_audits(req["operation"], None, 20)[0].event.event_id
            ).audit_ref
            == receipt.audit_ref
        )
    providers.revoked = True
    assert app.revise_security_principal(req).code == "IDENTITY_INVALID"


def test_admitted_identity_missing_realm_and_bad_signature_do_not_write(admitted_app):
    app, _, _, directory, _, ctx, create, uow, _ = admitted_app
    req = create()
    parts = req["authentication_material"].split(".")
    parts[2] = ("A" if parts[2][0] != "A" else "B") + parts[2][1:]
    req["authentication_material"] = ".".join(parts)
    assert isinstance(app.revise_security_principal(req), SecurityFailure)
    missing = create()
    directory._realms = None
    assert app.revise_security_principal(missing).code == "DEPENDENCY_UNAVAILABLE"
    with uow.open(ctx) as tx:
        for raw in [req, missing]:
            assert tx.repository.principal_by_ref(raw["intent"]["create_ref"]) is None
            assert (
                tx.repository.get_request(
                    raw["operation"], UUID(raw["intent"]["idempotency_key"])
                )
                is None
            )
        assert not tx.repository.query_audits(req["operation"], None, 20)


def test_admitted_identity_rechecks_context_before_decode(admitted_app, monkeypatch):
    app, identity, _, _, _, _, create, _, _ = admitted_app
    req = create()

    class ForbiddenVerifier:
        def verify(self, *args):
            pytest.fail("Changed admission must reject before JWT/PG lookup")

    identity._verifier = ForbiddenVerifier()
    monkeypatch.setenv("FERX_DEV_TASK_CONTEXT", "{}")
    assert app.revise_security_principal(req).code == "DEPENDENCY_UNAVAILABLE"


def test_admitted_factory_missing_management_stays_unavailable(admitted_app):
    _, identity, admission, _, _, _, create, uow, _ = admitted_app
    app = SecurityApplication.for_admitted_dev(
        admission=admission,
        identity=identity,
        uow=uow,
    )
    assert app.revise_security_principal(create()).code == "DEPENDENCY_UNAVAILABLE"
