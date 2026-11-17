"""Actual fixed D PG policy consumed by G. Realm/grant provisioning is SYNTHETIC.

No claim that seed authority or C record-only approvals authorize G changes.
"""

import importlib
import os
from uuid import UUID, uuid4

import pytest
from sqlalchemy import func, select

from ferx.modules.configuration.consumer_ports import ConfigurationVersionPort
from ferx.modules.configuration.dev import DevRuntimeAdmission
from ferx.modules.configuration.permission_adapter import (
    DPermissionAdapter,
    GPermissionVocabulary,
    PostgresGPermissionResources,
)
from ferx.modules.configuration.types import Credentials, replaced
from tests.modules.configuration import test_configuration_real_dev as real

pg = real.pg
admitted_g = real.admitted_g
pytestmark = pytest.mark.skipif(
    os.environ.get("FERX_RUN_G_REAL_DEV") != "1",
    reason="NOT_RUN: exact admitted G invocation and original D packet required",
)


@pytest.fixture
def actual_policy(pg, admitted_g):
    app, p, realms, request, runtime_request, uow = admitted_g
    _engine, sessions, _, _ = pg
    d_app = importlib.import_module("ferx.modules.security.application")
    d_pg = importlib.import_module("ferx.modules.security.postgres")
    d_source = importlib.import_module("ferx.modules.security.policy_source")
    d_ports = importlib.import_module("ferx.modules.security.consumer_ports")
    management = importlib.import_module("ferx.modules.security.management")
    d_types = importlib.import_module("ferx.modules.security.types")
    identity = app._identity._provider
    admission = DevRuntimeAdmission()
    vocabulary = GPermissionVocabulary(p, tuple(p.schemas.values()), revision=1)
    owner = PostgresGPermissionResources(admission, sessions, vocabulary)
    policy = d_source.RepositoryPolicySource.for_admitted_dev(
        identity._admission,
        d_pg.PostgresSecurityUnitOfWork(sessions),
        owner,
        vocabulary,
    )
    security = d_app.SecurityApplication.for_admitted_dev(
        admission=identity._admission,
        identity=identity,
        uow=d_pg.PostgresSecurityUnitOfWork(sessions),
        policies=policy,
    )
    raw = request()
    credentials = {
        key: raw[key]
        for key in (
            "authentication_material",
            "issuer_audience_policy_ref",
        )
    }
    bound = d_ports.ConsumerPorts(security, owner).bind(credentials)
    app._permissions = DPermissionAdapter(admission, bound)
    p.context = app._identity.verify(Credentials.model_validate(credentials))
    role_id = uuid4()
    state = {"revision": 0}

    def grants(entries, revoked=False):
        definitions = []
        for action, target, fields in entries:
            binding = owner.resolve_reference(p.context.tenant_id, p.context, target)
            assert binding is not None
            definitions.append(
                d_types.ExactGrant(
                    principal_id=p.context.principal_id,
                    tenant_id=p.context.tenant_id,
                    department_id=None,
                    resource_ref=binding["resource"],
                    action=action,
                    fields=fields,
                    identity_revision=2,
                    policy_revision=3,
                    vocabulary_revision=1,
                    resource_revision=binding["resource_revision"],
                )
            )
        with sessions() as session, session.begin():
            session.execute(
                select(
                    func.set_config("ferx.tenant_id", str(p.context.tenant_id), True)
                )
            )
            repo = d_pg.PostgresSecurityRepository(session, p.context.tenant_id)
            state["revision"] += 1
            repo.save_role(
                management.RoleRecord(
                    tenant_id=p.context.tenant_id,
                    role_id=role_id,
                    create_ref="synthetic.g.permission." + role_id.hex,
                    revision=state["revision"],
                    revoked=revoked,
                    grants=definitions,
                )
            )
            principal = repo.get_principal(p.context.principal_id)
            if principal.role_ids != (role_id,):
                repo.save_principal(
                    management.copy_validated(
                        principal,
                        revision=principal.revision + 1,
                        role_ids=(role_id,),
                    )
                )

    return app, p, realms, request, runtime_request, uow, owner, grants, bound


def test_real_d_g_schema_permission_revoked_role_and_token_closed(actual_policy):
    app, _p, realms, request, _, _, _, grants, bound = actual_policy
    target = "create:A:settings"
    grants([("g.get_schema", target, ("configuration_metadata",))])
    req = {
        **request(),
        "module_id": "A",
        "config_key": "settings",
        "schema_version": "1.0",
    }
    req = {
        key: req[key]
        for key in (
            "authentication_material",
            "issuer_audience_policy_ref",
            "module_id",
            "config_key",
            "schema_version",
        )
    }
    assert hasattr(app.get_schema(req), "data")
    permit = bound.decide("g.get_schema", target, ("configuration_metadata",))
    assert (
        permit.runtime_authorization is True
        and permit.authorized_task_id == "P1-G-M1-01"
    )
    grants([("g.get_schema", target, ("configuration_metadata",))], revoked=True)
    assert app.get_schema(req).code == "PERMISSION_DENIED"
    grants([("g.get_schema", target, ("configuration_metadata",))])
    realms.revoked = True
    assert app.get_schema(req).code == "DEPENDENCY_UNAVAILABLE"
    assert (
        bound.decide(
            "g.get_schema", target, ("configuration_metadata",)
        ).runtime_authorization
        is False
    )


def test_real_d_allow_does_not_authorize_g_write_without_c(actual_policy):
    app, p, _, request, _, uow, _, grants, _ = actual_policy
    grants(
        [("g.stage_configuration", "create:A:settings", ("configuration_metadata",))]
    )
    req = request()
    result = app.stage_configuration(req)
    assert result.code == "APPROVAL_REQUIRED"
    with uow.open(p.context) as tx:
        assert tx.repository.configuration_by_key("A", "settings") is None
        assert (
            tx.repository.request("stage_configuration", UUID(req["idempotency_key"]))
            is None
        )


def test_real_d_g_configuration_owner_rls_revision_and_version_port(actual_policy):
    app, p, _, request, _, uow, owner, grants, bound = actual_policy
    config, version = real.seed_repository(uow, p)
    # Register the exact seeded fixture key before publishing a new owner snapshot.
    p.schemas = {
        ("A", config.config_key, version.schema_version): replaced(
            next(iter(p.schemas.values())),
            config_key=config.config_key,
        )
    }
    p.definitions[0]["configuration_keys"] = [config.config_key]
    sessions = owner._sessions
    vocabulary = GPermissionVocabulary(p, tuple(p.schemas.values()), revision=1)
    owner._vocabulary = vocabulary
    owner._modules = {m.module_id: m for m in vocabulary.registry.modules}
    bound._ports._application._policies._vocabulary = vocabulary
    target = "config:" + str(config.config_id)
    grants(
        [
            ("g.read_configuration", target, ("configuration_metadata",)),
            (
                "g.read_configuration",
                "create:A:" + config.config_key,
                ("configuration_version",),
            ),
        ]
    )
    decision = bound.decide("g.read_configuration", target, ("configuration_metadata",))
    assert decision.runtime_authorization is True and decision.resource_revision == 2
    foreign = owner.resolve_reference(uuid4(), p.context, target)
    assert foreign is None
    assert (
        owner.resolve(
            uuid4(), {"object_type": "g.configuration", "object_id": config.config_id}
        )
        is None
    )
    assert (
        owner.resolve_reference(
            p.context.tenant_id, p.context, "config:" + str(uuid4())
        )
        is None
    )
    raw = request()
    port = ConfigurationVersionPort(app).bind(
        {
            key: raw[key]
            for key in ("authentication_material", "issuer_audience_policy_ref")
        }
    )
    result = port.read("A", config.config_key)
    assert result.data["version_id"] == str(version.version_id)
    assert result.data["configuration_revision"] == 2
    with uow.open(p.context) as tx:
        tx.repository.save_configuration(replaced(config, revision=3))
    assert (
        bound.decide(
            "g.read_configuration", target, ("configuration_metadata",)
        ).decision
        == "DENY"
    )
    assert (
        port.read("A", config.config_key, expected_configuration_revision=2).code
        == "REVISION_CONFLICT"
    )
    # The row lookup uses G's actual pool and tenant RLS, no private D SQL.
    assert sessions is owner._sessions


def test_real_d_g_off_at_consumer_boundary_and_changed_admission(
    actual_policy, monkeypatch
):
    app, _, _, _, runtime_request, _, _, grants, _ = actual_policy
    req = runtime_request()
    grants(
        [
            (
                "g.resolve_runtime_snapshot",
                "create:A:settings",
                tuple(req["requested_fields"]),
            )
        ]
    )
    calls = []
    assert (
        app.dispatch_for_admitted_dev(req, lambda snapshot: calls.append(snapshot)).code
        == "MODULE_DISABLED"
    )
    assert calls == []
    monkeypatch.setenv("FERX_DEV_TASK_CONTEXT", "{}")
    assert (
        app.dispatch_for_admitted_dev(req, lambda snapshot: calls.append(snapshot)).code
        == "DEPENDENCY_UNAVAILABLE"
    )
    assert calls == []
