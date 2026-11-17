"""D transaction/domain algorithms using explicit SYNTHETIC test doubles only."""

import copy
from contextlib import contextmanager
from types import SimpleNamespace
from uuid import UUID

import pytest

from ferx.modules.security.application import (
    EvidencePermit,
    SecurityApplication,
)
from ferx.modules.security.management import (
    AuditEvent,
    AuditPayload,
    ManagementCommand,
    ManagementPermit,
    MutationReceipt,
    PrincipalRecord,
    RequestRecord,
    RoleRecord,
    canonical_management,
    copy_validated,
)
from ferx.modules.security.policy_source import (
    RepositoryPolicySource,
    VocabularySnapshot,
)
from ferx.modules.security.repository import CommitOutcomeUnknown
from ferx.modules.security.types import ExactGrant, ResolvedResource, SecurityFailure
from tests.modules.security.test_identity import Providers
from tests.modules.security.test_identity import service as identity_service
from tests.modules.security.test_s1_security import (
    DEPT,
    NOW,
    OTHER_TENANT,
    PRINCIPAL,
    TENANT,
    snapshot,
    uid,
)
from tests.modules.security.test_s1_security import request as authz_request


def credentials():
    return {
        "authentication_material": "SYNTHETIC_SECRET_MARKER",
        "issuer_audience_policy_ref": "dev.fixture.v1",
    }


def principal():
    return PrincipalRecord(
        tenant_id=TENANT,
        principal_id=PRINCIPAL,
        create_ref="fixture.manager",
        principal_kind="USER",
        issuer="dev.fixture",
        subject="fixture.user",
        department_scope=[DEPT],
        role_ids=[],
        revision=1,
        identity_revision=2,
        policy_revision=3,
        revoked=False,
    )


class Store:
    def __init__(self):
        self.principals = {(UUID(TENANT), UUID(PRINCIPAL)): principal()}
        self.roles, self.requests, self.audits, self.changes = {}, {}, {}, {}
        self.calls = []
        self.fail_audit = False
        self.fail_commit = False
        self.opens = 0
        self.active = 0

    @contextmanager
    def open(self, context):
        self.opens += 1
        self.active += 1
        saved = copy.deepcopy(
            (self.principals, self.roles, self.requests, self.audits, self.changes)
        )
        try:
            yield SimpleNamespace(
                tenant_id=context.tenant_id,
                repository=Repository(self, context.tenant_id),
            )
            if self.fail_commit:
                raise CommitOutcomeUnknown("SYNTHETIC_SECRET_MARKER")
        except Exception:
            self.principals, self.roles, self.requests, self.audits, self.changes = (
                saved
            )
            self.calls.append("rollback")
            raise
        finally:
            self.active -= 1


class Repository:
    def __init__(self, store, tenant):
        self.store, self.tenant = store, tenant

    def lock_request_target(self, operation, key, target):
        self.store.calls.append("lock")

    def get_request(self, operation, key):
        self.store.calls.append("get_request")
        return self.store.requests.get((self.tenant, operation, key))

    def unresolved_target(self, operation, target):
        return any(
            t == self.tenant
            and o == operation
            and r.canonical_target == target
            and r.state == "UNKNOWN"
            for (t, o, _), r in self.store.requests.items()
        )

    def add_request(self, record):
        self.store.calls.append("add_request")
        assert self.store.active == 1
        self.store.requests[(self.tenant, record.operation, record.idempotency_key)] = (
            record
        )

    def get_principal(self, key):
        return self.store.principals.get((self.tenant, key))

    def principal_by_ref(self, ref):
        return next(
            (
                p
                for (t, _), p in self.store.principals.items()
                if t == self.tenant and p.create_ref == ref
            ),
            None,
        )

    def save_principal(self, record):
        self.store.calls.append("save_principal")
        assert self.store.active == 1
        self.store.principals[(self.tenant, record.principal_id)] = record

    def get_role(self, key):
        return self.store.roles.get((self.tenant, key))

    def role_by_ref(self, ref):
        return next(
            (
                r
                for (t, _), r in self.store.roles.items()
                if t == self.tenant and r.create_ref == ref
            ),
            None,
        )

    def save_role(self, record):
        self.store.calls.append("save_role")
        self.store.roles[(self.tenant, record.role_id)] = record
        for key, p in tuple(self.store.principals.items()):
            if key[0] == self.tenant and record.role_id in p.role_ids:
                self.store.principals[key] = copy_validated(
                    p, policy_revision=p.policy_revision + 1
                )

    def get_audit(self, key):
        return self.store.audits.get((self.tenant, key))

    def add_audit(self, record):
        self.store.calls.append("add_audit")
        assert self.store.active == 1
        if self.store.fail_audit:
            raise RuntimeError("SYNTHETIC_SECRET_MARKER")
        self.store.audits[(self.tenant, record.event.event_id)] = record

    def query_audits(self, action, after, limit):
        return sorted(
            (
                a
                for (t, key), a in self.store.audits.items()
                if t == self.tenant
                and (action is None or a.event.action == action)
                and (after is None or key.int > after.int)
            ),
            key=lambda a: a.event.event_id.int,
        )[:limit]

    def get_change(self, key):
        return self.store.changes.get((self.tenant, key))

    def add_change(self, record):
        self.store.changes[(self.tenant, record.change_id)] = record


class Authority:
    def __init__(self):
        self.decision = "ALLOW"
        self.allowed_grants = [ExactGrant.model_validate(snapshot()["grants"][0])]
        self.allowed_role_ids = []
        self.allowed_departments = [UUID(DEPT)]
        self.modify = {}
        self.calls = []

    def authorize_management(self, context, command, target, digest):
        self.calls.append(command)
        data = {
            "decision": self.decision,
            "data_kind": "SYNTHETIC",
            "tenant_id": context.tenant_id,
            "principal_id": context.principal_id,
            "operation": command.operation,
            "mutation": command.intent.mutation,
            "canonical_target": target,
            "payload_digest": digest,
            "identity_revision": context.identity_revision,
            "policy_revision": context.policy_revision,
            "change_binding_valid": True,
            "delegation_grants": self.allowed_grants,
            "allowed_role_ids": self.allowed_role_ids,
            "allowed_department_ids": self.allowed_departments,
            **self.modify,
        }
        return ManagementPermit.model_validate(data)

    def authorize_evidence(self, context, operation, entity, digest):
        return EvidencePermit.model_validate(
            {
                "decision": self.decision,
                "data_kind": "SYNTHETIC",
                "tenant_id": context.tenant_id,
                "principal_id": context.principal_id,
                "operation": operation,
                "entity_id": entity,
                "payload_digest": digest,
                "identity_revision": context.identity_revision,
                "policy_revision": context.policy_revision,
                "object_binding_verified": True,
                "approval_reference_verified": True,
                **self.modify,
            }
        )


@pytest.fixture
def system():
    providers, store, authority = Providers(), Store(), Authority()
    app = SecurityApplication.for_dev_tests(
        environment="DEV",
        purpose="UNIT_TESTS",
        identity=identity_service(providers),
        clock=lambda: NOW,
        management=authority,
        evidence=authority,
        uow=store,
    )
    return app, providers, store, authority


CREATE_KEY, UPDATE_KEY = uid(100), uid(101)


def create_request(key=CREATE_KEY, ref="fixture.created"):
    return {
        **credentials(),
        "operation": "revise_security_principal",
        "intent": {"mutation": "CREATE", "idempotency_key": key, "create_ref": ref},
        "change_ref": "change.fixture.v1",
        "patch": {"principal_kind": "USER", "department_scope": [DEPT], "role_ids": []},
    }


def update_request(receipt, key=UPDATE_KEY, revision=1, mutation="PATCH"):
    result = {
        **credentials(),
        "operation": "revise_security_principal",
        "intent": {
            "mutation": mutation,
            "idempotency_key": key,
            "target_id": str(receipt.resource_id),
            "expected_revision": revision,
        },
        "change_ref": "change.fixture.v1",
    }
    if mutation == "PATCH":
        result["patch"] = {"department_scope": []}
    return result


def test_create_update_replay_and_new_key_current_revision_chain(system):
    app, _, store, authority = system
    created = app.revise_security_principal(create_request())
    assert (
        created.status == "CREATED"
        and created.revision == 1
        and created.runtime_authorization is False
    )
    updated = app.revise_security_principal(update_request(created))
    assert updated.status == "UPDATED" and updated.revision == 2
    calls = list(store.calls)
    replay = app.revise_security_principal(update_request(created))
    assert (
        replay.replayed
        and replay.revision == 2
        and replay.audit_ref == updated.audit_ref
    )
    assert store.calls.count("save_principal") == calls.count("save_principal") == 2
    next_result = app.revise_security_principal(
        update_request(created, key=uid(102), revision=2)
    )
    assert (
        next_result.revision == 3
        and len(store.audits) == 3
        and len(store.requests) == 3
    )
    assert all(
        isinstance(x, ManagementCommand) and not hasattr(x, "authentication_material")
        for x in authority.calls
    )


@pytest.mark.parametrize(
    "fault,code",
    [
        ("changed_payload", "IDEMPOTENCY_CONFLICT"),
        ("different_target", "IDEMPOTENCY_CONFLICT"),
        ("new_key_duplicate_create", "IDEMPOTENCY_CONFLICT"),
        ("new_key_old_revision", "REVISION_CONFLICT"),
        ("missing_revision", "PRECONDITION_REQUIRED"),
        ("missing_key", "VALIDATION_FAILED"),
        ("null_key", "VALIDATION_FAILED"),
        ("extra_tenant", "VALIDATION_FAILED"),
        ("bad_patch_null", "VALIDATION_FAILED"),
        ("partial_issuer", "VALIDATION_FAILED"),
    ],
)
def test_idempotency_and_structural_failures_do_not_write(system, fault, code):
    app, _, store, _ = system
    created = app.revise_security_principal(create_request())
    original = update_request(created)
    app.revise_security_principal(original)
    changed = copy.deepcopy(original)
    if fault == "changed_payload":
        changed["patch"] = {"department_scope": [DEPT]}
    elif fault == "different_target":
        changed["intent"]["target_id"] = PRINCIPAL
    elif fault == "new_key_duplicate_create":
        changed = create_request(key=uid(202))
    elif fault == "new_key_old_revision":
        changed["intent"]["idempotency_key"] = uid(202)
    elif fault == "missing_revision":
        changed["intent"]["idempotency_key"] = uid(202)
        changed["intent"].pop("expected_revision")
    elif fault == "missing_key":
        changed["intent"].pop("idempotency_key")
    elif fault == "null_key":
        changed["intent"]["idempotency_key"] = None
    elif fault == "extra_tenant":
        changed["tenant_id"] = OTHER_TENANT
    elif fault == "bad_patch_null":
        changed["patch"]["department_scope"] = None
    else:
        changed["patch"] = {"issuer": "dev.other"}
    before = copy.deepcopy((store.principals, store.requests, store.audits))
    result = app.revise_security_principal(changed)
    assert isinstance(result, SecurityFailure) and result.code == code
    assert before == (store.principals, store.requests, store.audits)


@pytest.mark.parametrize(
    "fault",
    [
        "permission_revoked",
        "binding_revoked",
        "repository_revoked",
        "policy_stale",
        "identity_stale",
        "different_tenant",
        "change_binding",
        "wrong_permit_actor",
    ],
)
def test_current_permission_precedes_replay_and_conceals_original_result(system, fault):
    app, providers, store, authority = system
    original = create_request()
    app.revise_security_principal(original)
    if fault == "permission_revoked":
        authority.decision = "DENY"
    elif fault == "binding_revoked":
        providers.binding["revoked"] = True
    elif fault == "repository_revoked":
        store.principals[(UUID(TENANT), UUID(PRINCIPAL))] = copy_validated(
            principal(), revoked=True
        )
    elif fault == "policy_stale":
        authority.modify = {"policy_revision": 2}
    elif fault == "identity_stale":
        providers.claims["identity_revision"] = 1
    elif fault == "different_tenant":
        providers.binding["tenant_id"] = OTHER_TENANT
        providers.claims["claimed_tenant_id"] = OTHER_TENANT
    elif fault == "change_binding":
        authority.modify = {"change_binding_valid": False}
    else:
        authority.modify = {"principal_id": uid(999)}
    before = store.calls.count("get_request")
    result = app.revise_security_principal(original)
    assert (
        isinstance(result, SecurityFailure) and "resource_id" not in result.model_dump()
    )
    assert store.calls.count("get_request") == before


def test_missing_high_risk_provider_and_default_app_have_zero_transaction_calls(system):
    _, providers, store, _ = system
    app = SecurityApplication.for_dev_tests(
        environment="DEV",
        purpose="UNIT_TESTS",
        identity=identity_service(providers),
        clock=lambda: NOW,
        uow=store,
    )
    assert (
        app.revise_security_principal(create_request()).code == "DEPENDENCY_UNAVAILABLE"
    )
    assert store.opens == 0
    assert (
        SecurityApplication().revise_security_principal(create_request()).code
        == "DEPENDENCY_UNAVAILABLE"
    )
    with pytest.raises(ValueError):
        SecurityApplication.for_dev_tests(
            environment="PROD",
            purpose="UNIT_TESTS",
            identity=identity_service(providers),
            clock=lambda: NOW,
        )


def test_audit_failure_rolls_back_all_local_mutation_and_request_records(system):
    app, _, store, _ = system
    before = copy.deepcopy(store.principals)
    store.fail_audit = True
    result = app.revise_security_principal(create_request())
    assert (
        result.code == "AUDIT_UNAVAILABLE"
        and store.principals == before
        and not store.requests
        and not store.audits
    )
    assert (
        store.calls[-1] == "rollback"
        and "SYNTHETIC_SECRET_MARKER" not in result.model_dump_json()
    )


def test_commit_uncertainty_is_not_failed_not_sent_or_success(system):
    app, _, store, _ = system
    store.fail_commit = True
    result = app.revise_security_principal(create_request())
    assert (
        result.status == "UNKNOWN"
        and result.resource_id is None
        and result.audit_ref is None
    )


def test_unknown_original_target_blocks_new_key_without_repeating_write(system):
    app, providers, store, _ = system
    raw = create_request()
    ctx = identity_service(providers).verify_identity(credentials()).trusted_context
    command = ManagementCommand.model_validate(
        {k: v for k, v in raw.items() if k not in credentials()}
    )
    target, digest = canonical_management(command, ctx)
    record = RequestRecord(
        tenant_id=TENANT,
        operation=command.operation,
        idempotency_key=raw["intent"]["idempotency_key"],
        canonical_target=target,
        payload_digest=digest,
        state="UNKNOWN",
        receipt=MutationReceipt(status="UNKNOWN", data_kind="SYNTHETIC"),
    )
    store.requests[(UUID(TENANT), command.operation, record.idempotency_key)] = record
    assert app.revise_security_principal(raw).status == "UNKNOWN"
    assert (
        app.revise_security_principal(create_request(key=uid(987))).code
        == "DEPENDENCY_UNAVAILABLE"
    )
    assert "save_principal" not in store.calls and "add_audit" not in store.calls


def test_role_create_assignment_refresh_then_revoke_invalidates_subject_policy(system):
    app, providers, store, authority = system
    role_req = {
        **credentials(),
        "operation": "revise_role_grants",
        "intent": {
            "mutation": "CREATE",
            "create_ref": "role.fixture",
            "idempotency_key": uid(220),
        },
        "change_ref": "change.fixture.v1",
        "grants": [],
    }
    role = app.revise_role_grants(role_req)
    assert role.status == "CREATED"
    authority.allowed_role_ids = [role.resource_id]
    manager = MutationReceipt(
        status="CREATED",
        data_kind="SYNTHETIC",
        resource_id=PRINCIPAL,
        revision=1,
        audit_ref=uid(301),
    )
    assigned = update_request(manager, key=uid(221))
    assigned["patch"] = {"role_ids": [str(role.resource_id)]}
    assert app.revise_security_principal(assigned).revision == 2
    current = store.principals[(UUID(TENANT), UUID(PRINCIPAL))]
    providers.binding.update(
        identity_revision=current.identity_revision,
        policy_revision=current.policy_revision,
    )
    providers.claims["identity_revision"] = current.identity_revision
    grant = copy_validated(
        authority.allowed_grants[0],
        identity_revision=current.identity_revision,
        policy_revision=current.policy_revision,
    )
    authority.allowed_grants = [grant]
    role_req.update(
        intent={
            "mutation": "PATCH",
            "target_id": str(role.resource_id),
            "expected_revision": 1,
            "idempotency_key": uid(222),
        },
        grants=[grant.model_dump(mode="json")],
    )
    updated = app.revise_role_grants(role_req)
    assert updated.revision == 2
    saved = store.roles[(UUID(TENANT), role.resource_id)]
    assert saved.grants[0].policy_revision == current.policy_revision + 1
    assert (
        store.principals[(UUID(TENANT), UUID(PRINCIPAL))].policy_revision
        == current.policy_revision + 1
    )
    providers.binding["policy_revision"] = current.policy_revision + 1
    revoke = {
        **credentials(),
        "operation": "revise_role_grants",
        "intent": {
            "mutation": "REVOKE",
            "target_id": str(role.resource_id),
            "expected_revision": 2,
            "idempotency_key": uid(223),
        },
        "change_ref": "change.fixture.v1",
    }
    assert app.revise_role_grants(revoke).status == "REVOKED"
    assert store.roles[(UUID(TENANT), role.resource_id)].revoked


@pytest.mark.parametrize(
    "fault",
    [
        "partial_grants",
        "other_tenant",
        "other_subject",
        "resource_version",
        "vocabulary_version",
        "unknown_field",
        "role_overgrant",
    ],
)
def test_delegation_never_combines_or_exceeds_exact_grants(system, fault):
    app, _, store, authority = system
    grant = authority.allowed_grants[0].model_dump(mode="json")
    if fault == "partial_grants":
        authority.allowed_grants = [
            copy_validated(authority.allowed_grants[0], fields=("name",)),
            copy_validated(authority.allowed_grants[0], fields=("total",)),
        ]
    elif fault == "other_tenant":
        grant["tenant_id"] = OTHER_TENANT
    elif fault == "other_subject":
        grant["principal_id"] = uid(444)
    elif fault == "resource_version":
        grant["resource_revision"] = 5
    elif fault == "vocabulary_version":
        grant["vocabulary_revision"] = 2
    elif fault == "unknown_field":
        grant["fields"] = ["password"]
    else:
        data = create_request()
        data["patch"]["role_ids"] = [uid(555)]
        assert (
            app.revise_security_principal(data).code == "PERMISSION_DENIED"
            and not store.opens
        )
        return
    role_req = {
        **credentials(),
        "operation": "revise_role_grants",
        "intent": {
            "mutation": "CREATE",
            "create_ref": "role.new",
            "idempotency_key": uid(301),
        },
        "change_ref": "change.fixture.v1",
        "grants": [grant],
    }
    assert (
        app.revise_role_grants(role_req).code == "PERMISSION_DENIED" and not store.opens
    )


def audit_request(n=400):
    event = AuditEvent(
        event_id=uid(n),
        event_type="fixture.audit",
        tenant_id=TENANT,
        entity_id=None,
        occurred_at=NOW,
        schema_version="d.audit.v1-proposed",
        trace_id=uid(410),
        correlation_id=uid(411),
        actor_id=PRINCIPAL,
        action="fixture.action",
        result="RECORDED",
        payload=AuditPayload(reason_ref="reason.fixture"),
    )
    return {
        **credentials(),
        "event_id": uid(n),
        "event": event.model_dump(mode="json"),
        "payload": event.payload.model_dump(mode="json"),
    }


def test_append_audit_same_event_is_same_record_and_different_payload_conflicts(system):
    app, _, store, _ = system
    original = audit_request()
    first = app.append_audit(original)
    assert (
        app.append_audit(original).audit_ref == first.audit_ref
        and len(store.audits) == 1
    )
    changed = copy.deepcopy(original)
    changed["event"]["payload"]["reason_ref"] = "reason.changed"
    changed["payload"]["reason_ref"] = "reason.changed"
    assert (
        app.append_audit(changed).code == "IDEMPOTENCY_CONFLICT"
        and len(store.audits) == 1
    )
    app.append_audit(audit_request(401))
    page = app.query_audit({**credentials(), "limit": 1})
    assert len(page.data) == 1 and page.has_next and page.cursor == UUID(uid(400))
    last = app.query_audit(
        {**credentials(), "limit": 1, "after_event_id": str(page.cursor)}
    )
    assert len(last.data) == 1 and not last.has_next


@pytest.mark.parametrize(
    "fault",
    [
        "event_id",
        "payload",
        "missing_entity",
        "entity_alias",
        "secret_alias",
        "cross_tenant",
        "spoof_actor",
        "false_binding",
        "non_bool_binding",
    ],
)
def test_audit_bad_binding_secrets_and_tenants_are_rejected(system, fault):
    app, _, store, authority = system
    data = audit_request()
    if fault == "event_id":
        data["event_id"] = uid(404)
    elif fault == "payload":
        data["payload"]["reason_ref"] = "reason.changed"
    elif fault == "missing_entity":
        data["event"].pop("entity_id")
    elif fault == "entity_alias":
        data["event"]["object_id"] = uid(500)
    elif fault == "secret_alias":
        data["payload"]["api_key"] = "SYNTHETIC_SECRET_MARKER"
    elif fault == "cross_tenant":
        data["event"]["tenant_id"] = OTHER_TENANT
    elif fault == "spoof_actor":
        data["event"]["actor_id"] = uid(501)
    elif fault == "false_binding":
        authority.modify = {"object_binding_verified": False}
    else:
        authority.modify = {"object_binding_verified": 1}
    result = app.append_audit(data)
    assert isinstance(result, SecurityFailure) and not store.audits and not store.opens
    assert "SYNTHETIC_SECRET_MARKER" not in result.model_dump_json()


def change_request():
    return {
        **credentials(),
        "change_id": uid(600),
        "change_scope": "TENANT",
        "reason_ref": "reason.fixture",
        "requirements": [34, 75],
        "base_commit": "a" * 40,
        "source_commit": "b" * 40,
        "approval_ref": "approval.fixture",
    }


def test_change_is_append_only_scope_bound_and_platform_is_closed(system):
    app, _, store, authority = system
    original = change_request()
    first = app.record_change(original)
    again = app.record_change(original)
    assert (
        first.change_ref == again.change_ref
        and again.replayed
        and len(store.changes) == len(store.audits) == 1
    )
    changed = copy.deepcopy(original)
    changed["reason_ref"] = "reason.changed"
    assert app.record_change(changed).code == "IDEMPOTENCY_CONFLICT"
    changed = copy.deepcopy(original)
    changed["change_scope"] = "PLATFORM"
    assert app.record_change(changed).code == "DEPENDENCY_UNAVAILABLE"
    authority.decision = "DENY"
    assert app.record_change(original).code == "PERMISSION_DENIED"
    assert len(store.changes) == 1


def test_s1_kernel_current_repository_policy_observes_role_revoke_and_versions(system):
    app, _providers, store, _ = system
    role_id = UUID(uid(701))
    store.roles[(UUID(TENANT), role_id)] = RoleRecord(
        tenant_id=TENANT,
        role_id=role_id,
        create_ref="role.policy",
        revision=1,
        revoked=False,
        grants=[snapshot()["grants"][0]],
    )
    store.principals[(UUID(TENANT), UUID(PRINCIPAL))] = copy_validated(
        principal(), role_ids=(role_id,)
    )
    resources = SimpleNamespace(
        resolve=lambda tenant_id, ref: ResolvedResource.model_validate(
            snapshot()["resource"]
        )
    )
    vocab = SimpleNamespace(
        read_actions=lambda: VocabularySnapshot(
            revision=1, actions=snapshot()["actions"]
        )
    )
    app._policies = RepositoryPolicySource(store, resources, vocab)
    data = {**credentials(), "authorization": authz_request()}
    assert app.authorize_action(data).decision == "ALLOW"
    old = store.roles[(UUID(TENANT), role_id)]
    store.roles[(UUID(TENANT), role_id)] = copy_validated(old, revoked=True)
    assert app.authorize_action(data).decision == "DENY"
    store.roles[(UUID(TENANT), role_id)] = copy_validated(
        old, grants=(copy_validated(old.grants[0], vocabulary_revision=2),)
    )
    assert app.authorize_action(data).decision == "DENY"
