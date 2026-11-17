"""Actual restricted G PostgreSQL; synthetic values/providers, no C/L completion.

No D private model/SQL imports, owner, DDL, schema bootstrap or create_all.
Repository fixture writes are not approval to activate a business module.
"""

import hashlib
import json
import os
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from sqlalchemy import create_engine, func, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import sessionmaker

from ferx.modules.configuration.application import ConfigurationApplication
from ferx.modules.configuration.models import ConfigModel, VersionModel
from ferx.modules.configuration.postgres import PostgresUnitOfWork
from ferx.modules.configuration.types import (
    Configuration,
    ParticipantEvidence,
    RequestRecord,
    ValuesRef,
    Version,
    replaced,
)
from tests.modules.configuration.test_application import (
    Providers,
    runtime,
    stage_request,
)

pytestmark = pytest.mark.skipif(
    os.environ.get("FERX_RUN_G_REAL_DEV") != "1",
    reason="NOT_RUN: explicit admitted G DEV invocation required",
)


@pytest.fixture
def pg():
    task_id = os.environ.get("FERX_TASK_ID")
    assert task_id in ("P1-G-M1-01", "P1-G-M2-01")
    baseline = json.loads(Path("BASELINE.json").read_text())
    tasks_dict = baseline.get("task_records") or baseline.get("per_task_records", {})
    spec = tasks_dict[task_id]
    assert (
        baseline["current_task_id"] == spec["task_id"]
        and spec["requires_database"] is True
    )
    from ferx.modules.configuration.dev import DevRuntimeAdmission

    DevRuntimeAdmission()
    assert spec["actual_dev_head"] in ("0003_b_c_l_runtime", "0004_l_publish_commit")
    access = json.loads(
        Path("/output/DEV_RUNTIME_ACCESS/runtime-access.json").read_text()
    )
    expected_seat = "antigravity" if task_id == "P1-G-M2-01" else "codex"
    assert access["owner_seat"] == expected_seat and access["owner_epoch"] == 2
    assert access.get("task_id", task_id) == task_id
    assert (
        access["ddl_and_owner_access"] is False
        and access["environment"] == "SYNTHETIC_DEV_ONLY"
    )
    engine = create_engine(access["database_url"], pool_size=5, max_overflow=5)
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
        p = Providers()
        now = datetime.now(UTC)
        p.context = replaced(
            p.context,
            tenant_id=uuid4(),
            principal_id=uuid4(),
            verified_at=now - timedelta(seconds=2),
            expires_at=now + timedelta(minutes=5),
        )
        p.snapshots = {
            k: replaced(v, tenant_id=p.context.tenant_id)
            for k, v in p.snapshots.items()
        }
        yield engine, sessions, PostgresUnitOfWork(sessions), p
    finally:
        engine.dispose()


def seed_repository(uow, p):
    cfg = Configuration(
        tenant_id=p.context.tenant_id,
        config_id=uuid4(),
        module_id="A",
        config_key="synthetic." + uuid4().hex,
        revision=1,
        next_version_no=2,
        effective_version_id=None,
    )
    version = Version(
        tenant_id=cfg.tenant_id,
        config_id=cfg.config_id,
        version_id=uuid4(),
        version_no=1,
        schema_version="1.0",
        validator_version="g.schema.subset.v1-proposed",
        reference=p.reference,
        parent_version_id=None,
        rollback_from=None,
    )
    with uow.open(p.context) as tx:
        tx.repository.save_configuration(cfg)
        tx.repository.append_version(version)
        cfg = replaced(cfg, revision=2, effective_version_id=version.version_id)
        tx.repository.save_configuration(cfg)
    return cfg, version


def test_real_g_config_version_pointer_persists_in_new_process(pg):
    _engine, _sessions, uow, p = pg
    cfg, version = seed_repository(uow, p)
    with uow.open(p.context) as tx:
        got = tx.repository.configuration(cfg.config_id)
        assert got.revision == 2 and got.effective_version_id == version.version_id
        assert tx.repository.version(cfg.config_id, version.version_id) == version
    worker = """
import json,sys
from pathlib import Path
from uuid import UUID
from sqlalchemy import create_engine,select,func
from sqlalchemy.orm import Session
from ferx.modules.configuration.postgres import PostgresRepository
engine=create_engine(json.loads(Path('/output/DEV_RUNTIME_ACCESS/runtime-access.json').read_text())['database_url'])
with Session(engine) as s,s.begin():
 s.execute(select(func.set_config('ferx.tenant_id',sys.argv[1],True)))
 repo=PostgresRepository(s,UUID(sys.argv[1]));c=repo.configuration(UUID(sys.argv[2]))
 assert c.revision==2 and str(c.effective_version_id)==sys.argv[3]
 assert repo.version(c.config_id,c.effective_version_id).reference.values_ref==UUID(sys.argv[4])
print('REAL_G_NEW_PROCESS_PASS')
"""
    env = dict(os.environ)
    env["PYTHONPATH"] = str(Path("src").resolve())
    r = subprocess.run(
        [
            sys.executable,
            "-c",
            worker,
            str(cfg.tenant_id),
            str(cfg.config_id),
            str(version.version_id),
            str(p.reference.values_ref),
        ],
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )
    assert r.returncode == 0, "G new process readback failed; credentials suppressed"
    assert r.stdout.strip() == "REAL_G_NEW_PROCESS_PASS"


def test_real_g_pool_switch_cross_tenant_write_and_no_tenant_closed(pg):
    engine, _sessions, uow, p = pg
    cfg, _version = seed_repository(uow, p)
    other = replaced(p.context, tenant_id=uuid4())
    with uow.open(other) as tx:
        assert (
            tx.participant_session.scalar(
                select(ConfigModel).where(ConfigModel.config_id == cfg.config_id)
            )
            is None
        )
        with pytest.raises(DBAPIError) as e:
            tx.participant_session.execute(
                text(
                    "INSERT INTO g_configurations(tenant_id,config_id,module_id,config_key,revision,next_version_no) VALUES(:t,:i,'A',:k,1,2)"
                ),
                {"t": cfg.tenant_id, "i": uuid4(), "k": "synthetic.cross"},
            )
        assert getattr(e.value.orig, "sqlstate", None) == "42501"
        tx.participant_session.rollback()
    with engine.connect() as conn:
        assert (
            conn.scalar(
                select(ConfigModel.config_id).where(
                    ConfigModel.config_id == cfg.config_id
                )
            )
            is None
        )
        assert conn.scalar(select(func.current_setting("ferx.tenant_id", True))) in (
            None,
            "",
        )
    with uow.open(p.context) as tx:
        assert tx.repository.configuration(cfg.config_id).revision == 2


def test_real_g_stale_cas_rejected_and_prior_pointer_unchanged(pg):
    _engine, _sessions, uow, p = pg
    cfg, version = seed_repository(uow, p)
    with pytest.raises(ValueError, match="CAS"), uow.open(p.context) as tx:
        tx.repository.save_configuration(replaced(cfg, revision=2))
    with uow.open(p.context) as tx:
        assert tx.repository.configuration(cfg.config_id) == cfg
        assert tx.repository.version(cfg.config_id, version.version_id) == version


def test_real_g_unknown_original_key_blocks_other_operation(pg):
    _engine, _sessions, uow, p = pg
    key = uuid4()
    target = "config:synthetic." + uuid4().hex
    record = RequestRecord(
        tenant_id=p.context.tenant_id,
        operation="stage_configuration",
        request_key=key,
        target=target,
        payload_digest="0" * 64,
        state="UNKNOWN",
        receipt=None,
    )
    with uow.open(p.context) as tx:
        tx.repository.append_request(record)
    with uow.open(p.context) as tx:
        assert tx.repository.unresolved("activate_configuration", target) is True
        assert tx.repository.request(record.operation, key) == record
    other = replaced(p.context, tenant_id=uuid4())
    with uow.open(other) as tx:
        assert tx.repository.unresolved("activate_configuration", target) is False
        assert tx.repository.request(record.operation, key) is None


@pytest.mark.parametrize(
    "sql",
    [
        "UPDATE g_versions SET schema_version='tampered' WHERE version_id=:v",
        "DELETE FROM g_versions WHERE version_id=:v",
    ],
)
def test_real_g_versions_are_append_only(pg, sql):
    _engine, _sessions, uow, p = pg
    cfg, version = seed_repository(uow, p)
    with pytest.raises(DBAPIError) as e, uow.open(p.context) as tx:
        tx.participant_session.execute(text(sql), {"v": version.version_id})
    assert getattr(e.value.orig, "sqlstate", None) == "42501"
    with uow.open(p.context) as tx:
        assert tx.repository.version(cfg.config_id, version.version_id) == version


def test_real_g_malformed_rejection_cannot_have_null_status(pg):
    _engine, _sessions, uow, p = pg
    with pytest.raises(DBAPIError) as e, uow.open(p.context) as tx:
        tx.participant_session.execute(
            text(
                "INSERT INTO g_requests(tenant_id,operation,request_key,target,payload_digest,state,error_code,error_status) VALUES(:t,'stage_configuration',:k,'synthetic.malformed',:d,'REJECTED','VALIDATION_FAILED',NULL)"
            ),
            {"t": p.context.tenant_id, "k": uuid4(), "d": "0" * 64},
        )
    assert getattr(e.value.orig, "sqlstate", None) == "23514"


class NonpersistentAuditFixture:
    """Intentionally lacks D persistence; actual public FK must reject the ACK."""

    def append(self, tx, event):
        return ParticipantEvidence(
            source_kind="SYNTHETIC_SAME_TRANSACTION",
            transaction_id=tx.transaction_id,
            tenant_id=event.tenant_id,
            principal_id=event.actor_id,
            operation=event.operation,
            target=event.target,
            payload_digest=event.payload_digest,
            evidence_ref=uuid4(),
            confirmed=True,
        )


def application(uow, p):
    return ConfigurationApplication.for_dev_tests(
        environment="DEV",
        purpose="UNIT_TESTS",
        identity=p,
        permissions=p,
        catalog=p,
        values=p,
        uow=uow,
        audit=NonpersistentAuditFixture(),
        clock=lambda: datetime.now(UTC),
    )


def test_real_g_nonpersistent_audit_ack_is_rejected_and_g_writes_roll_back(pg):
    _engine, _sessions, uow, p = pg
    app = application(uow, p)
    req = stage_request(p)
    result = app.stage_configuration(req)
    assert result.code == "DEPENDENCY_UNAVAILABLE"
    with uow.open(p.context) as tx:
        assert tx.repository.configuration_by_key("A", "settings") is None
        assert (
            tx.repository.request("stage_configuration", UUID(req["idempotency_key"]))
            is None
        )
        assert (
            tx.participant_session.scalar(
                select(func.count()).select_from(VersionModel)
            )
            == 0
        )


def test_real_g_absent_state_off_gate_calls_no_consumer(pg):
    _engine, _sessions, uow, p = pg
    app = application(uow, p)
    calls = []
    result = app.dispatch_for_dev_tests(
        runtime(), lambda snapshot: calls.append(snapshot)
    )
    assert result.code == "MODULE_DISABLED" and calls == []
    p.denied = True
    assert (
        app.dispatch_for_dev_tests(
            runtime(), lambda snapshot: calls.append(snapshot)
        ).code
        == "PERMISSION_DENIED"
    )
    assert calls == []


@pytest.fixture
def admitted_g(pg):
    """Actual fixed D provider and RS256/PG; realm/permissions/C/L remain fixtures."""
    import hashlib
    import importlib

    import jwt
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from pydantic import SecretStr

    from ferx.modules.configuration.dev import DevRuntimeAdmission
    from ferx.modules.configuration.identity_adapter import DIdentityAdapter

    d_candidate_paths = [
        os.environ.get("FERX_G_D_PROVIDER_PACKET"),
        "/output/D-95023c9",
        "/output/M2-D-95023c9",
        "/output/D",
        "/output/M1-COMPLETION-20261010-1245/D/P1-D-M1-01-8b4e83c823b9-MILESTONE-COMPLETE",
    ]
    packet = None
    manifest_file = None
    for cand in d_candidate_paths:
        if not cand:
            continue
        p_cand = Path(cand)
        if (p_cand / "MANIFEST.json").is_file():
            packet = p_cand
            manifest_file = p_cand / "MANIFEST.json"
            break
        elif (p_cand / "SOURCE_MANIFEST.json").is_file():
            packet = p_cand
            manifest_file = p_cand / "SOURCE_MANIFEST.json"
            break

    if packet is None or manifest_file is None:
        pytest.skip(
            "NOT_RUN: D provider packet not mounted in runtime environment; "
            "pending coordinator physical mount"
        )

    raw_manifest = manifest_file.read_bytes()
    if manifest_file.name == "MANIFEST.json":
        assert hashlib.sha256(raw_manifest).hexdigest() == (
            "b89a10f86df3854eafd4a8f3fc153a27489344d83d4768a9a451873113f7ee2f"
        )
        sm = json.loads(raw_manifest)
        assert sm["source_commit"] == "95023c99b94441ef9853deb1d31663ef188ce423"
        for item in sm.get("files", []):
            target_path = packet / "source" / item["path"]
            if target_path.is_file():
                assert (
                    hashlib.sha256(target_path.read_bytes()).hexdigest()
                    == item["sha256"]
                )
    else:
        assert hashlib.sha256(raw_manifest).hexdigest() == (
            "1c9a87945b0bef8749362e16fb6fc828ff107881f7f939b531472ebdf9c7d419"
        )
        sm = json.loads(raw_manifest)
        assert sm["source_commit"] == "8b4e83c823b99c07e433fdedd4c88154a6fa4e71"
        for name, expected in sm["source_file_sha256"].items():
            assert (
                hashlib.sha256((packet / "source" / name).read_bytes()).hexdigest()
                == expected
            )
    package = importlib.import_module("ferx.modules.security")
    package.__path__ = [str(packet / "source/src/ferx/modules/security")]
    identity_module = importlib.import_module("ferx.modules.security.identity")
    directory_module = importlib.import_module(
        "ferx.modules.security.identity_directory"
    )
    postgres_module = importlib.import_module("ferx.modules.security.postgres")
    management = importlib.import_module("ferx.modules.security.management")
    dev_module = importlib.import_module("ferx.modules.security.dev")
    for module in [
        identity_module,
        directory_module,
        postgres_module,
        management,
        dev_module,
    ]:
        assert Path(module.__file__).resolve().is_relative_to(packet.resolve())

    _engine, sessions, uow, p = pg
    private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    public = (
        private.public_key()
        .public_bytes(
            serialization.Encoding.PEM,
            serialization.PublicFormat.SubjectPublicKeyInfo,
        )
        .decode()
    )
    policy = identity_module.IssuerPolicy(
        policy_ref="dev.g.assembly.v1",
        issuer="ferx.synthetic.dev",
        audience="ferx.dev",
        max_lifetime_seconds=300,
        test_issuer=True,
        environment="DEV",
    )
    now = datetime.now(UTC)
    subject = "synthetic.g.identity." + p.context.principal_id.hex
    with sessions() as session, session.begin():
        session.execute(
            select(func.set_config("ferx.tenant_id", str(p.context.tenant_id), True))
        )
        postgres_module.PostgresSecurityRepository(
            session, p.context.tenant_id
        ).save_principal(
            management.PrincipalRecord(
                tenant_id=p.context.tenant_id,
                principal_id=p.context.principal_id,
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

    class SyntheticRealmAndRevocation:
        revoked = False

        def read_binding(self, issuer, requested):
            if issuer != policy.issuer or requested != subject:
                return None
            return directory_module.TrustedRealmBinding(
                tenant_id=p.context.tenant_id,
                tenant_active=True,
                instance_binding_confirmed=True,
            )

        def token_revoked(self, issuer, token_ref):
            return self.revoked

    realms = SyntheticRealmAndRevocation()
    d_admission = dev_module.DevRuntimeAdmission()
    identity = identity_module.IdentityApplication.for_admitted_dev(
        admission=d_admission,
        policy=policy,
        public_key=SecretStr(public),
        directory=directory_module.PostgresIdentityDirectory(sessions, realms, realms),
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

    class FixedDRepositoryParticipant:
        def append(self, tx, event):
            record_event = management.AuditEvent(
                event_id=event.event_id,
                event_type=event.event_type,
                tenant_id=event.tenant_id,
                entity_id=event.entity_id,
                occurred_at=event.occurred_at,
                schema_version="d.audit.v1-proposed",
                trace_id=event.trace_id,
                correlation_id=event.correlation_id,
                actor_id=event.actor_id,
                action=event.operation,
                result="RECORDED",
                payload=management.AuditPayload(
                    parameter_digest=event.payload_digest,
                    before_digest=None
                    if event.before_revision is None
                    else management.canonical_digest(
                        {"revision": event.before_revision}
                    ),
                    after_digest=management.canonical_digest(
                        {"revision": event.after_revision}
                    ),
                    reason_ref=event.approval_reason_ref,
                ),
            )
            audit_ref = uuid4()
            record = management.AuditRecord(
                audit_ref=audit_ref,
                event=record_event,
                payload_digest=management.canonical_digest(
                    record_event.model_dump(mode="json")
                ),
            )
            assert tx.participant_session.in_transaction()
            postgres_module.PostgresSecurityRepository(
                tx.participant_session, event.tenant_id
            ).add_audit(record)
            return ParticipantEvidence(
                source_kind="SYNTHETIC_SAME_TRANSACTION",
                transaction_id=tx.transaction_id,
                tenant_id=event.tenant_id,
                principal_id=event.actor_id,
                operation=event.operation,
                target=event.target,
                payload_digest=event.payload_digest,
                evidence_ref=audit_ref,
                confirmed=True,
            )

    class TrackingIdentity(DIdentityAdapter):
        def verify(self, material):
            actual = super().verify(material)
            # The permission fixture must bind the fresh D context, never its old trace/time.
            p.context = actual
            return actual

    app = ConfigurationApplication.for_admitted_dev(
        admission=DevRuntimeAdmission(),
        identity=TrackingIdentity(identity),
        permissions=p,
        catalog=p,
        values=p,
        uow=uow,
        audit=FixedDRepositoryParticipant(),
    )

    def request():
        return {
            **stage_request(p),
            "authentication_material": token,
            "issuer_audience_policy_ref": policy.policy_ref,
        }

    def runtime_request():
        return {
            **runtime(),
            "authentication_material": token,
            "issuer_audience_policy_ref": policy.policy_ref,
        }

    return app, p, realms, request, runtime_request, uow


def test_admitted_g_actual_d_identity_and_repository_audit_commit_replay(admitted_g):
    app, p, _, request, _, uow = admitted_g
    req = request()
    result = app.stage_configuration(req)
    assert hasattr(result, "data"), result.model_dump_json()
    receipt = result.data["receipt"]
    replay = app.stage_configuration(req)
    assert replay.data["replayed"] and replay.data["receipt"] == receipt
    with uow.open(p.context) as tx:
        assert tx.repository.configuration(UUID(receipt["config_id"])).revision == 1
        row = tx.participant_session.execute(
            text("SELECT action,payload FROM d_audit_events WHERE audit_ref=:a"),
            {"a": UUID(receipt["audit_ref"])},
        ).one()
        assert row.action == "stage_configuration"
        assert row.payload["actor_id"] == str(p.context.principal_id)
        assert tx.repository.request(
            "stage_configuration", UUID(req["idempotency_key"])
        ).receipt.audit_ref == UUID(receipt["audit_ref"])


def test_admitted_g_current_d_revocation_and_changed_admission_closed(
    admitted_g, monkeypatch
):
    app, _, realms, request, _, _ = admitted_g
    realms.revoked = True
    assert app.stage_configuration(request()).code == "DEPENDENCY_UNAVAILABLE"
    realms.revoked = False
    monkeypatch.setenv("FERX_DEV_TASK_CONTEXT", "{}")
    assert app.stage_configuration(request()).code == "DEPENDENCY_UNAVAILABLE"


def test_admitted_g_missing_l_and_required_c_no_writes(admitted_g):
    app, p, _, request, _, uow = admitted_g
    app._values = None
    assert app.stage_configuration(request()).code == "DEPENDENCY_UNAVAILABLE"
    app._values = p
    p.mode = "REQUIRED"
    p.reason = None
    assert app.stage_configuration(request()).code == "APPROVAL_REQUIRED"
    with uow.open(p.context) as tx:
        assert tx.repository.configuration_by_key("A", "settings") is None
        assert not tx.repository.unresolved(
            "stage_configuration", "configuration:A:settings"
        )


def test_admitted_g_off_dispatch_stops_before_consumer(admitted_g):
    app, _, _, _, runtime_request, _ = admitted_g
    calls = []
    result = app.dispatch_for_admitted_dev(
        runtime_request(), lambda snapshot: calls.append(snapshot)
    )
    assert result.code == "MODULE_DISABLED" and not calls


def test_admitted_g_real_d_audit_failure_rolls_back_g_entities_and_request(admitted_g):
    app, p, _, request, _, uow = admitted_g
    original = app._audit

    class CrossTenantAudit:
        def append(self, tx, event):
            return original.append(tx, replaced(event, tenant_id=uuid4()))

    app._audit = CrossTenantAudit()
    req = request()
    assert app.stage_configuration(req).code == "AUDIT_UNAVAILABLE"
    with uow.open(p.context) as tx:
        assert tx.repository.configuration_by_key("A", "settings") is None
        assert (
            tx.repository.request("stage_configuration", UUID(req["idempotency_key"]))
            is None
        )
        assert (
            tx.participant_session.scalar(
                select(func.count()).select_from(VersionModel)
            )
            == 0
        )


@pytest.fixture
def fixed_a_module():
    """Load verified A bytes independently, restoring the caller's import cache."""
    import hashlib
    import importlib
    import importlib.util

    fixed = Path("/output/G-ADMITTED-20261009/inputs/A")
    raw_manifest = (fixed / "SOURCE_MANIFEST.json").read_bytes()
    assert hashlib.sha256(raw_manifest).hexdigest() == (
        "149334f027ee53fa148c6906ccb3d43ddb4be74618ced6a4a68b0bb14fc81e94"
    )
    manifest = json.loads(raw_manifest)
    for name, expected in manifest.items():
        assert (
            hashlib.sha256((fixed / "source" / name).read_bytes()).hexdigest()
            == expected
        )
    info = json.loads((fixed / "INPUT.json").read_text())
    assert info["source_commit"] == "2babba7226540ed2ea1f81648200019287a8a8b9"

    prefix = "ferx.modules.data"
    parent = importlib.import_module("ferx.modules")
    saved = {
        name: module
        for name, module in sys.modules.copy().items()
        if name == prefix or name.startswith(prefix + ".")
    }
    absent = object()
    parent_data = getattr(parent, "data", absent)
    source = fixed / "source/src/ferx/modules/data"
    try:
        for name in saved:
            del sys.modules[name]
        spec = importlib.util.spec_from_file_location(
            prefix, source / "__init__.py", submodule_search_locations=[str(source)]
        )
        assert spec is not None and spec.loader is not None
        package = importlib.util.module_from_spec(spec)
        sys.modules[prefix] = package
        parent.data = package
        spec.loader.exec_module(package)
        module = importlib.import_module(prefix + ".service")
        assert Path(module.__file__).resolve() == (source / "service.py").resolve()
        assert module.DataModuleService.__module__ == prefix + ".service"
        assert (
            Path(module.DataModuleService.fetch_data.__code__.co_filename).resolve()
            == (source / "service.py").resolve()
        )
        for name, loaded in sys.modules.copy().items():
            if name == prefix or name.startswith(prefix + "."):
                relative = Path(loaded.__file__).resolve().relative_to(source.resolve())
                expected = manifest["src/ferx/modules/data/" + relative.as_posix()]
                assert (
                    hashlib.sha256(Path(loaded.__file__).read_bytes()).hexdigest()
                    == expected
                )
        yield module
    finally:
        for name in list(sys.modules):
            if name == prefix or name.startswith(prefix + "."):
                del sys.modules[name]
        sys.modules.update(saved)
        if parent_data is absent:
            delattr(parent, "data")
        else:
            parent.data = parent_data
        assert all(sys.modules[name] is value for name, value in saved.items())


def test_admitted_g_off_blocks_exact_fixed_a_consumer(admitted_g, fixed_a_module):
    app, p, _, _, runtime_request, _ = admitted_g
    consumer = fixed_a_module.DataModuleService()
    calls = []

    def invoke(snapshot):
        calls.append("A.fetch_data")
        return consumer.fetch_data(
            {
                "enterprise_id": str(p.context.tenant_id),
                "source_id": str(uuid4()),
                "query": {"asset_id": str(uuid4())},
            },
            fixed_a_module.TrustedContext(
                tenant_id=str(p.context.tenant_id),
                principal_id=str(p.context.principal_id),
            ),
        )

    result = app.dispatch_for_admitted_dev(runtime_request(), invoke)
    assert result.code == "MODULE_DISABLED" and calls == []


def test_admitted_g_version_switch_and_fixed_a_consumer_on_off_persist(
    admitted_g, fixed_a_module
):
    """Real G/D/PG and fixed A call; explicit synthetic C/L/permission fixture."""
    from ferx.modules.configuration.types import ModuleState
    from tests.modules.configuration.test_application import state_request, transition

    app, p, _, request, runtime_request, uow = admitted_g
    p.mode, p.reason = "REQUIRED", None

    class SyntheticCParticipant:
        def __init__(self):
            self.calls = []

        def claim(self, tx, context, permit, key):
            assert tx.participant_session.in_transaction()
            self.calls.append((permit.operation, key))
            return ParticipantEvidence(
                source_kind="SYNTHETIC_SAME_TRANSACTION",
                transaction_id=tx.transaction_id,
                tenant_id=context.tenant_id,
                principal_id=context.principal_id,
                operation=permit.operation,
                target=permit.target,
                payload_digest=permit.payload_digest,
                evidence_ref=uuid4(),
                confirmed=True,
            )

    approval = SyntheticCParticipant()
    app._approval = approval
    auth = {
        k: request()[k]
        for k in ("authentication_material", "issuer_audience_policy_ref")
    }
    with uow.open(p.context) as tx:
        tx.repository.save_module_state(
            ModuleState(
                tenant_id=p.context.tenant_id,
                module_id="A",
                state="DISABLED",
                revision=1,
                manifest_version="0.1.0",
            )
        )
    staged = app.stage_configuration(request())
    assert hasattr(staged, "data"), "G stage with explicit fixture C failed"
    first = staged.data["receipt"]
    activate_req = {**transition(first), **auth}
    activated = app.activate_configuration(activate_req)
    assert hasattr(activated, "data") and activated.data["current_revision"] == 2
    replay = app.activate_configuration(activate_req)
    assert replay.data["replayed"] and len(approval.calls) == 2

    enabled = app.set_module_state({**state_request(), **auth})
    assert (
        hasattr(enabled, "data") and enabled.data["current_module_state"] == "ENABLED"
    )

    # The fixture loads the approved fixed source and restores cached A after use.
    consumer = fixed_a_module.DataModuleService()
    calls = []

    def invoke(snapshot):
        calls.append(snapshot)
        # Valid A input reaches its honest missing-port boundary, not schema refusal.
        result = consumer.fetch_data(
            {
                "enterprise_id": str(p.context.tenant_id),
                "source_id": str(uuid4()),
                "query": {"asset_id": str(uuid4())},
            },
            fixed_a_module.TrustedContext(
                tenant_id=str(p.context.tenant_id),
                principal_id=str(p.context.principal_id),
            ),
        )
        assert result[0] is None and result[1].code == "DEPENDENCY_UNAVAILABLE"
        assert result[1].dependency == "D"
        return {"output": None, "error": result[1].model_dump(mode="json")}

    dispatched = app.dispatch_for_admitted_dev(runtime_request(), invoke)
    assert hasattr(dispatched, "data") and len(calls) == 1
    with uow.open(p.context) as tx:
        cfg = tx.repository.configuration(UUID(first["config_id"]))
        assert cfg.revision == 2 and cfg.effective_version_id == UUID(
            first["version_id"]
        )
        assert tx.repository.module_state("A").state == "ENABLED"

    # A second immutable version actually replaces the effective pointer.
    p.add_values({"count": 3, "label": "SYNTHETIC_NEXT"}, tenant=p.context.tenant_id)
    next_request = {
        **stage_request(
            p, mode="CREATE_VERSION", config_id=first["config_id"], expected_revision=2
        ),
        **auth,
    }
    next_stage = app.stage_configuration(next_request)
    assert hasattr(next_stage, "data")
    second = next_stage.data["receipt"]
    second_activation = app.activate_configuration({**transition(second), **auth})
    assert (
        hasattr(second_activation, "data")
        and second_activation.data["current_revision"] == 4
    )
    disabled = app.set_module_state(
        {**state_request(desired_state="DISABLED", expected_revision=2), **auth}
    )
    assert hasattr(disabled, "data")
    off = app.dispatch_for_admitted_dev(runtime_request(), invoke)
    assert off.code == "MODULE_DISABLED" and len(calls) == 1
    with uow.open(p.context) as tx:
        cfg = tx.repository.configuration(UUID(first["config_id"]))
        assert cfg.revision == 4 and cfg.effective_version_id == UUID(
            second["version_id"]
        )
        assert (
            tx.repository.version(cfg.config_id, UUID(first["version_id"])) is not None
        )
        assert tx.repository.module_state("A").state == "DISABLED"
        audits = tx.participant_session.execute(
            text("SELECT action FROM d_audit_events WHERE tenant_id=:t"),
            {"t": p.context.tenant_id},
        ).all()
        assert len(audits) == len(approval.calls) == 6

    worker = """
import json,sys
from pathlib import Path
from uuid import UUID
from sqlalchemy import create_engine,select,func
from sqlalchemy.orm import Session
from ferx.modules.configuration.postgres import PostgresRepository
engine=create_engine(json.loads(Path('/output/DEV_RUNTIME_ACCESS/runtime-access.json').read_text())['database_url'])
with Session(engine) as s,s.begin():
 s.execute(select(func.set_config('ferx.tenant_id',sys.argv[1],True)))
 repo=PostgresRepository(s,UUID(sys.argv[1]));c=repo.configuration(UUID(sys.argv[2]))
 assert c.revision==4 and str(c.effective_version_id)==sys.argv[3]
 assert repo.version(c.config_id,UUID(sys.argv[4])) is not None
 assert repo.module_state('A').state=='DISABLED'
print('G_ACTUAL_VERSION_SWITCH_AND_OFF_NEW_PROCESS_PASS')
"""
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            worker,
            str(p.context.tenant_id),
            first["config_id"],
            second["version_id"],
            first["version_id"],
        ],
        capture_output=True,
        text=True,
        env={**os.environ, "PYTHONPATH": str(Path("src").resolve())},
        check=False,
    )
    assert result.returncode == 0, (
        "G current pointer/OFF readback failed; secrets suppressed"
    )
    assert result.stdout.strip() == "G_ACTUAL_VERSION_SWITCH_AND_OFF_NEW_PROCESS_PASS"


def test_real_g_two_connection_concurrent_cas_conflict(pg):
    _engine, _sessions, _uow, p = pg
    access = json.loads(
        Path("/output/DEV_RUNTIME_ACCESS/runtime-access.json").read_text()
    )
    engine1 = create_engine(access["database_url"], pool_size=1, max_overflow=0)
    engine2 = create_engine(access["database_url"], pool_size=1, max_overflow=0)
    sessions1 = sessionmaker(engine1, expire_on_commit=False)
    sessions2 = sessionmaker(engine2, expire_on_commit=False)
    uow1 = PostgresUnitOfWork(sessions1)
    uow2 = PostgresUnitOfWork(sessions2)

    try:
        cfg, v1 = seed_repository(uow1, p)
        assert cfg.revision == 2

        with uow1.open(p.context) as tx1:
            c1 = tx1.repository.configuration(cfg.config_id)
            assert c1 is not None and c1.revision == 2

        with uow2.open(p.context) as tx2:
            c2 = tx2.repository.configuration(cfg.config_id)
            assert c2 is not None and c2.revision == 2

        v2 = Version(
            tenant_id=cfg.tenant_id,
            config_id=cfg.config_id,
            version_id=uuid4(),
            version_no=2,
            schema_version="1.0",
            validator_version="g.schema.subset.v1-proposed",
            reference=ValuesRef(
                values_ref=uuid4(),
                values_revision=1,
                payload_digest=hashlib.sha256(b"cas_conn1").hexdigest(),
            ),
            parent_version_id=v1.version_id,
            rollback_from=None,
        )
        with uow1.open(p.context) as tx1:
            tx1.repository.append_version(v2)
            c1_updated = replaced(
                c1, revision=3, next_version_no=3, effective_version_id=v2.version_id
            )
            tx1.repository.save_configuration(c1_updated)

        v2_conflict = Version(
            tenant_id=cfg.tenant_id,
            config_id=cfg.config_id,
            version_id=uuid4(),
            version_no=3,
            schema_version="1.0",
            validator_version="g.schema.subset.v1-proposed",
            reference=ValuesRef(
                values_ref=uuid4(),
                values_revision=1,
                payload_digest=hashlib.sha256(b"cas_conn2").hexdigest(),
            ),
            parent_version_id=v1.version_id,
            rollback_from=None,
        )
        with (
            pytest.raises(ValueError, match="CAS conflict"),
            uow2.open(p.context) as tx2,
        ):
            tx2.repository.append_version(v2_conflict)
            c2_stale_update = replaced(
                c2,
                revision=3,
                next_version_no=4,
                effective_version_id=v2_conflict.version_id,
            )
            tx2.repository.save_configuration(c2_stale_update)

        with uow1.open(p.context) as tx:
            current = tx.repository.configuration(cfg.config_id)
            assert current.revision == 3
            assert current.effective_version_id == v2.version_id
            assert tx.repository.version(cfg.config_id, v2_conflict.version_id) is None
            assert tx.repository.version(cfg.config_id, v2.version_id) == v2
    finally:
        engine1.dispose()
        engine2.dispose()


def test_real_g_commit_ack_lost_new_process_readback(pg):
    _engine, _sessions, uow, p = pg
    cfg, v1 = seed_repository(uow, p)

    v2 = Version(
        tenant_id=cfg.tenant_id,
        config_id=cfg.config_id,
        version_id=uuid4(),
        version_no=2,
        schema_version="1.0",
        validator_version="g.schema.subset.v1-proposed",
        reference=ValuesRef(
            values_ref=uuid4(),
            values_revision=1,
            payload_digest=hashlib.sha256(b"readback_new_proc").hexdigest(),
        ),
        parent_version_id=v1.version_id,
        rollback_from=None,
    )
    req_key = uuid4()
    req_record = RequestRecord(
        tenant_id=cfg.tenant_id,
        operation="stage_configuration",
        request_key=req_key,
        target=f"configuration:{cfg.module_id}:{cfg.config_key}",
        payload_digest="a" * 64,
        state="UNKNOWN",
        receipt=None,
    )
    with uow.open(p.context) as tx:
        tx.repository.append_version(v2)
        cfg_v3 = replaced(
            cfg, revision=3, next_version_no=3, effective_version_id=v2.version_id
        )
        tx.repository.save_configuration(cfg_v3)
        tx.repository.append_request(req_record)

    worker = """
import json, sys
from pathlib import Path
from uuid import UUID
from sqlalchemy import create_engine, select, func
from sqlalchemy.orm import Session
from ferx.modules.configuration.postgres import PostgresRepository

access = json.loads(Path('/output/DEV_RUNTIME_ACCESS/runtime-access.json').read_text())
engine = create_engine(access['database_url'])
tenant_id = UUID(sys.argv[1])
config_id = UUID(sys.argv[2])
version_id = UUID(sys.argv[3])
req_key = UUID(sys.argv[4])

with Session(engine) as s, s.begin():
    s.execute(select(func.set_config('ferx.tenant_id', str(tenant_id), True)))
    repo = PostgresRepository(s, tenant_id)
    c = repo.configuration(config_id)
    assert c is not None, "Configuration missing in new process"
    assert c.revision == 3, f"Expected revision 3, got {c.revision}"
    assert c.effective_version_id == version_id, "Effective version pointer mismatch"
    v = repo.version(config_id, version_id)
    assert v is not None, "Version record missing in new process"
    assert v.version_no == 2, "Version number mismatch"
    req = repo.request("stage_configuration", req_key)
    assert req is not None and req.state == "UNKNOWN", "Committed request ledger missing or state mismatch"
engine.dispose()
print('REAL_G_COMMIT_ACK_LOST_NEW_PROCESS_READBACK_PASS')
"""
    env = dict(os.environ)
    env["PYTHONPATH"] = str(Path("src").resolve())
    r = subprocess.run(
        [
            sys.executable,
            "-c",
            worker,
            str(cfg.tenant_id),
            str(cfg.config_id),
            str(v2.version_id),
            str(req_key),
        ],
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )
    assert r.returncode == 0, f"New process readback failed: {r.stderr}"
    assert r.stdout.strip() == "REAL_G_COMMIT_ACK_LOST_NEW_PROCESS_READBACK_PASS"


def test_real_g_bounded_consumer_closed_zero_calls(pg):
    _engine, _sessions, uow, p = pg
    app = application(uow, p)
    consumer_invocations = []

    def consumer_callback(snapshot):
        consumer_invocations.append(snapshot)
        return "CONSUMED"

    res_disabled = app.dispatch_for_dev_tests(runtime(), consumer_callback)
    assert res_disabled.code == "MODULE_DISABLED"
    assert len(consumer_invocations) == 0

    p.denied = True
    res_denied = app.dispatch_for_dev_tests(runtime(), consumer_callback)
    assert res_denied.code == "PERMISSION_DENIED"
    assert len(consumer_invocations) == 0

    p.denied = False
    from ferx.modules.configuration.types import ModuleState

    with uow.open(p.context) as tx:
        tx.repository.save_module_state(
            ModuleState(
                tenant_id=p.context.tenant_id,
                module_id="A",
                state="DISABLED",
                revision=1,
                manifest_version="0.1.0",
            )
        )
    res_explicit_off = app.dispatch_for_dev_tests(runtime(), consumer_callback)
    assert res_explicit_off.code == "MODULE_DISABLED"
    assert len(consumer_invocations) == 0


def test_real_g_applicable_c_approval_default_deny_when_unintegrated(pg):
    _engine, _sessions, uow, p = pg
    p.mode = "REQUIRED"
    p.reason = None

    app = application(uow, p)
    assert app._approval is None

    req = stage_request(p)
    result = app.stage_configuration(req)
    assert result.code == "APPROVAL_REQUIRED"

    with uow.open(p.context) as tx:
        assert tx.repository.configuration_by_key("A", "settings") is None
        assert not tx.repository.unresolved(
            "stage_configuration", "configuration:A:settings"
        )
        assert (
            tx.participant_session.scalar(
                select(func.count()).select_from(VersionModel)
            )
            == 0
        )
