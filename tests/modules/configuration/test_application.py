"""Complete G offline chains. SYNTHETIC test stores/participants, no actual PG proof."""

import copy
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest

from ferx.modules.configuration.application import ConfigurationApplication
from ferx.modules.configuration.ports import CommitUnknown
from ferx.modules.configuration.types import (
    BoundValidation,
    Context,
    Error,
    ModuleState,
    ParticipantEvidence,
    Permit,
    Registry,
    RequestRecord,
    Result,
    Schema,
    ValuesRef,
    ValuesSnapshot,
    digest,
    replaced,
)

TENANT = UUID("11111111-1111-4111-8111-111111111111")
OTHER = UUID("22222222-2222-4222-8222-222222222222")
ACTOR = UUID("33333333-3333-4333-8333-333333333333")
NOW = datetime(2026, 10, 6, 13, 0, tzinfo=UTC)
MARKER = "SYNTHETIC_CREDENTIAL_DO_NOT_LOG"


def credentials():
    return {
        "authentication_material": MARKER,
        "issuer_audience_policy_ref": "dev.fixture.v1",
    }


def schema():
    return Schema(
        module_id="A",
        config_key="settings",
        schema_version="1.0",
        contract_version="0.1.0-proposed",
        validator_version="g.schema.subset.v1-proposed",
        nonsecret_fields=["count", "label", "features"],
        document={
            "$schema": "https://json-schema.org/draft/2020-12/schema",
            "type": "object",
            "additionalProperties": False,
            "required": ["count", "label"],
            "properties": {
                "count": {"type": "integer", "minimum": 1, "maximum": 10},
                "label": {"type": "string", "minLength": 1, "maxLength": 20},
                "features": {
                    "type": "array",
                    "minItems": 0,
                    "maxItems": 4,
                    "items": {"type": "boolean"},
                },
            },
        },
    )


class Providers:
    def __init__(self):
        self.context = Context(
            source_kind="SYNTHETIC_D_VERIFIED",
            tenant_id=TENANT,
            principal_id=ACTOR,
            principal_kind="USER",
            department_scope=[],
            trace_id=uuid4(),
            correlation_id=uuid4(),
            identity_revision=2,
            policy_revision=3,
            verified_at=NOW - timedelta(minutes=1),
            expires_at=NOW + timedelta(minutes=5),
            revoked=False,
        )
        self.denied = False
        self.permission_fault = {}
        self.mode = "NOT_REQUIRED"
        self.reason = "policy.no.c.required"
        self.schemas = {("A", "settings", "1.0"): schema()}
        self.definitions = [
            {
                "module_id": "A",
                "manifest_version": "0.1.0",
                "contract_version": "0.1.0-proposed",
                "capability_state": "IMPLEMENTED_SIMULATED",
                "dependencies": [],
                "configuration_keys": ["settings"],
                "graph_confirmed": True,
                "environment": "DEV",
            }
        ]
        self.snapshots = {}
        self.calls = []
        self.add_values({"count": 2, "label": "SYNTHETIC_VALUE"})

    def add_values(self, values, tenant=TENANT):
        ref = ValuesRef(
            values_ref=uuid4(), values_revision=1, payload_digest=digest(values)
        )
        self.snapshots[ref.values_ref] = ValuesSnapshot(
            source_kind="SYNTHETIC_L_IMMUTABLE_VALUES",
            tenant_id=tenant,
            module_id="A",
            config_key="settings",
            schema_version="1.0",
            reference=ref,
            values=values,
            current=True,
        )
        self.reference = ref
        return ref

    def verify(self, material):
        assert material.authentication_material.get_secret_value() == MARKER
        self.calls.append("identity")
        return self.context

    def authorize(self, context, operation, target, payload_digest, fields):
        assert context == self.context
        self.calls.append("permission:" + operation)
        return Permit.model_validate(
            {
                "decision": "DENY" if self.denied else "ALLOW",
                "source_kind": "SYNTHETIC_D_CURRENT_PERMISSION",
                "tenant_id": context.tenant_id,
                "principal_id": context.principal_id,
                "operation": operation,
                "target": target,
                "payload_digest": payload_digest,
                "identity_revision": context.identity_revision,
                "policy_revision": context.policy_revision,
                "requested_fields": fields,
                "approval_mode": self.mode,
                "approval_reason_ref": self.reason,
                **self.permission_fault,
            }
        )

    def registry(self):
        self.calls.append("registry")
        return Registry(registry_version="registry.v1", modules=self.definitions)

    def schema(self, module_id, config_key, version):
        self.calls.append("schema")
        return self.schemas.get((module_id, config_key, version))

    def read(self, context, module_id, config_key, schema_version, reference):
        self.calls.append("values")
        assert MARKER not in repr(
            (context, module_id, config_key, schema_version, reference)
        )
        return self.snapshots[reference.values_ref]


class Store:
    def __init__(self):
        self.configs, self.versions, self.states, self.requests = {}, {}, {}, {}
        self.activations, self.audit_events, self.claims = [], [], []
        self.calls, self.active, self.fail_audit, self.fail_commit = (
            [],
            None,
            False,
            False,
        )
        self.participant_fault = {}
        self.bootstrap()

    def bootstrap(self, tenant=TENANT):
        self.states[tenant, "A"] = ModuleState(
            tenant_id=tenant,
            module_id="A",
            state="DISABLED",
            revision=1,
            manifest_version="0.1.0",
        )

    @contextmanager
    def open(self, context):
        saved = copy.deepcopy(
            (
                self.configs,
                self.versions,
                self.states,
                self.requests,
                self.activations,
                self.audit_events,
                self.claims,
            )
        )
        tx = SimpleNamespace(
            tenant_id=context.tenant_id,
            transaction_id=uuid4(),
            repository=Repo(self, context.tenant_id),
            participant_session=self,
        )
        self.active = tx
        try:
            yield tx
            if self.fail_commit:
                raise CommitUnknown(MARKER)
        except Exception:
            (
                self.configs,
                self.versions,
                self.states,
                self.requests,
                self.activations,
                self.audit_events,
                self.claims,
            ) = saved
            self.calls.append("rollback")
            raise
        finally:
            self.active = None

    def append(self, transaction, event):
        assert transaction is self.active and transaction.participant_session is self
        self.calls.append("audit")
        if self.fail_audit:
            raise RuntimeError(MARKER)
        assert MARKER not in event.model_dump_json()
        self.audit_events.append(event)
        return ParticipantEvidence.model_validate(
            {
                "source_kind": "SYNTHETIC_SAME_TRANSACTION",
                "transaction_id": transaction.transaction_id,
                "tenant_id": event.tenant_id,
                "principal_id": event.actor_id,
                "operation": event.operation,
                "target": event.target,
                "payload_digest": event.payload_digest,
                "evidence_ref": uuid4(),
                "confirmed": True,
                **self.participant_fault,
            }
        )

    def claim(self, transaction, context, permit, key):
        assert transaction is self.active
        self.claims.append(key)
        return ParticipantEvidence.model_validate(
            {
                "source_kind": "SYNTHETIC_SAME_TRANSACTION",
                "transaction_id": transaction.transaction_id,
                "tenant_id": context.tenant_id,
                "principal_id": context.principal_id,
                "operation": permit.operation,
                "target": permit.target,
                "payload_digest": permit.payload_digest,
                "evidence_ref": uuid4(),
                "confirmed": True,
                **self.participant_fault,
            }
        )


class Repo:
    def __init__(self, store, tenant):
        self.store, self.tenant = store, tenant

    def lock(self, operation, key, target):
        self.store.calls.append("lock")

    def configuration(self, key):
        return self.store.configs.get((self.tenant, key))

    def configuration_by_key(self, module, key):
        return next(
            (
                x
                for x in self.store.configs.values()
                if (x.tenant_id, x.module_id, x.config_key)
                == (self.tenant, module, key)
            ),
            None,
        )

    def save_configuration(self, record):
        assert record.tenant_id == self.tenant
        current = self.configuration(record.config_id)
        assert current is None or record.revision == current.revision + 1
        self.store.configs[self.tenant, record.config_id] = record
        self.store.calls.append("config")

    def version(self, config_id, version_id):
        value = self.store.versions.get((self.tenant, version_id))
        return value if value and value.config_id == config_id else None

    def append_version(self, version):
        assert version.tenant_id == self.tenant
        assert (self.tenant, version.version_id) not in self.store.versions
        self.store.versions[self.tenant, version.version_id] = version

    def existing_candidate(self, config_id, schema_version, reference):
        return any(
            v.tenant_id == self.tenant
            and v.config_id == config_id
            and v.schema_version == schema_version
            and v.reference == reference
            and v.rollback_from is None
            for v in self.store.versions.values()
        )

    def was_effective(self, config_id, version_id):
        return any(
            (tenant, config, version) == (self.tenant, config_id, version_id)
            for tenant, config, version, _ in self.store.activations
        )

    def append_activation(self, config_id, version_id, audit_ref):
        self.store.activations.append((self.tenant, config_id, version_id, audit_ref))

    def module_state(self, module):
        return self.store.states.get((self.tenant, module))

    def save_module_state(self, state):
        assert state.tenant_id == self.tenant
        current = self.module_state(state.module_id)
        assert current is None or state.revision == current.revision + 1
        self.store.states[self.tenant, state.module_id] = state
        self.store.calls.append("state")

    def request(self, operation, key):
        self.store.calls.append("request")
        return self.store.requests.get((self.tenant, operation, key))

    def unresolved(self, operation, target):
        return any(
            r.tenant_id == self.tenant
            and r.target == target
            and r.state in ("PENDING", "UNKNOWN")
            for r in self.store.requests.values()
        )

    def append_request(self, record):
        assert record.tenant_id == self.tenant
        key = (self.tenant, record.operation, record.request_key)
        assert key not in self.store.requests
        self.store.requests[key] = record
        self.store.calls.append("request_append")


def service():
    providers, store = Providers(), Store()
    app = ConfigurationApplication.for_dev_tests(
        environment="DEV",
        purpose="UNIT_TESTS",
        identity=providers,
        permissions=providers,
        catalog=providers,
        values=providers,
        uow=store,
        audit=store,
        approval=store,
        clock=lambda: NOW,
    )
    return app, providers, store


def stage_request(providers, **updates):
    return {
        **credentials(),
        "module_id": "A",
        "config_key": "settings",
        "schema_version": "1.0",
        "validation_receipt": BoundValidation(
            validation_scope="BOUND_L_SNAPSHOT",
            tenant_id=providers.context.tenant_id,
            module_id="A",
            config_key="settings",
            schema_version="1.0",
            contract_version="0.1.0-proposed",
            validator_version="g.schema.subset.v1-proposed",
            reference=providers.reference,
            payload_digest=providers.reference.payload_digest,
        ).model_dump(mode="json"),
        "mode": "CREATE_CONFIG",
        "reference": providers.reference.model_dump(mode="json"),
        "idempotency_key": str(uuid4()),
        **updates,
    }


def transition(receipt, **updates):
    return {
        **credentials(),
        "module_id": "A",
        "config_key": "settings",
        "config_id": receipt["config_id"],
        "version_id": receipt["version_id"],
        "expected_revision": receipt["committed_revision"],
        "idempotency_key": str(uuid4()),
        **updates,
    }


def state_request(**updates):
    return {
        **credentials(),
        "module_id": "A",
        "desired_state": "ENABLED",
        "expected_revision": 1,
        "idempotency_key": str(uuid4()),
        "manifest_version": "0.1.0",
        **updates,
    }


def runtime(**updates):
    return {
        **credentials(),
        "module_id": "A",
        "config_key": "settings",
        "requested_fields": ["count"],
        **updates,
    }


def successful(result):
    assert isinstance(result, Result), result
    assert result.data_kind == "SYNTHETIC" and result.runtime_authorization is False
    assert MARKER not in result.model_dump_json()
    return result.data


def rejected(result, code):
    assert isinstance(result, Error), result
    assert result.code == code
    assert "data" not in result.model_dump() and MARKER not in result.model_dump_json()
    return result


def configured(app, providers):
    staged = successful(app.stage_configuration(stage_request(providers)))
    successful(app.activate_configuration(transition(staged["receipt"])))
    return staged


def test_default_app_closes_every_operation_without_provider():
    p = Providers()
    schema_req = {
        **credentials(),
        "module_id": "A",
        "config_key": "settings",
        "schema_version": "1.0",
    }
    dummy = {
        "config_id": str(uuid4()),
        "version_id": str(uuid4()),
        "committed_revision": 1,
    }
    requests = {
        "get_schema": schema_req,
        "validate_configuration": {
            **schema_req,
            "candidate": {"count": 1, "label": "x"},
        },
        "stage_configuration": stage_request(p),
        "activate_configuration": transition(dummy),
        "rollback_configuration": transition(dummy),
        "read_configuration": {
            **credentials(),
            "module_id": "A",
            "config_key": "settings",
            "config_id": dummy["config_id"],
            "view": "EFFECTIVE",
        },
        "describe_modules": {**credentials(), "registry_version": "registry.v1"},
        "get_module_state": {**credentials(), "module_id": "A"},
        "set_module_state": state_request(),
        "resolve_runtime_snapshot": runtime(),
    }
    for method, request in requests.items():
        rejected(
            getattr(ConfigurationApplication(), method)(request),
            "DEPENDENCY_UNAVAILABLE",
        )


def test_get_schema_structure_only_and_bound_l_validation_never_write_values():
    app, p, s = service()
    request = {
        **credentials(),
        "module_id": "A",
        "config_key": "settings",
        "schema_version": "1.0",
    }
    successful(app.get_schema(request))
    candidate = p.snapshots[p.reference.values_ref].values
    result = successful(app.validate_configuration({**request, "candidate": candidate}))
    assert result["validation_scope"] == "STRUCTURE_ONLY"
    bound = successful(
        app.validate_configuration(
            {
                **request,
                "candidate": candidate,
                "reference": p.reference.model_dump(mode="json"),
            }
        )
    )
    assert bound["validation_scope"] == "BOUND_L_SNAPSHOT"
    assert "SYNTHETIC_VALUE" not in repr(bound)
    assert not s.configs and not s.requests and not s.audit_events


def test_stage_activate_stage_next_activate_and_rollback_preserves_all_versions():
    app, p, s = service()
    req = stage_request(p)
    stage = successful(app.stage_configuration(req))
    assert (
        stage["current_revision"] == 1 and stage["current_effective_version_id"] is None
    )
    first = stage["receipt"]
    activated = successful(app.activate_configuration(transition(first)))
    assert activated["current_revision"] == 2
    p.add_values({"count": 3, "label": "next"})
    next_req = stage_request(
        p, mode="CREATE_VERSION", config_id=first["config_id"], expected_revision=2
    )
    second = successful(app.stage_configuration(next_req))["receipt"]
    assert second["committed_revision"] == 3
    successful(app.activate_configuration(transition(second)))
    saved = copy.deepcopy(s.versions)
    rolled = successful(
        app.rollback_configuration(transition(first, expected_revision=4))
    )
    assert rolled["current_revision"] == 5
    assert rolled["receipt"]["version_id"] not in [
        first["version_id"],
        second["version_id"],
    ]
    for key, old in saved.items():
        assert s.versions[key] == old
    new = s.versions[TENANT, UUID(rolled["receipt"]["version_id"])]
    assert new.rollback_from == UUID(first["version_id"]) and new.version_no == 3
    assert len(s.audit_events) == len(s.requests) == 5


def test_same_key_original_revision_replays_current_state_without_writes_or_claim():
    app, p, s = service()
    p.mode, p.reason = "REQUIRED", None
    req = stage_request(p)
    stage = successful(app.stage_configuration(req))
    first = stage["receipt"]
    activate_req = transition(first)
    successful(app.activate_configuration(activate_req))
    p.add_values({"count": 3, "label": "new"})
    second = successful(
        app.stage_configuration(
            stage_request(
                p,
                mode="CREATE_VERSION",
                config_id=first["config_id"],
                expected_revision=2,
            )
        )
    )["receipt"]
    successful(app.activate_configuration(transition(second)))
    counts = (len(s.audit_events), len(s.claims), len(s.requests))
    old = successful(app.activate_configuration(activate_req))
    assert old["replayed"] and old["receipt"]["committed_revision"] == 2
    assert old["current_revision"] == 4 and old["replay_state"] == "APPLIED_NOT_CURRENT"
    assert counts == (len(s.audit_events), len(s.claims), len(s.requests))
    replay_stage = successful(app.stage_configuration(req))
    assert (
        replay_stage["current_revision"] == 4
        and replay_stage["receipt"]["committed_revision"] == 1
    )


def test_natural_config_and_version_uniqueness_cannot_be_bypassed_with_new_key():
    app, p, s = service()
    first = successful(app.stage_configuration(stage_request(p)))["receipt"]
    rejected(app.stage_configuration(stage_request(p)), "IDEMPOTENCY_CONFLICT")
    rejected(
        app.stage_configuration(
            stage_request(
                p,
                mode="CREATE_VERSION",
                config_id=first["config_id"],
                expected_revision=1,
            )
        ),
        "IDEMPOTENCY_CONFLICT",
    )
    assert len(s.audit_events) == len(s.requests) == 1


@pytest.mark.parametrize(
    "expected,code",
    [
        (None, "PRECONDITION_REQUIRED"),
        (2, "REVISION_CONFLICT"),
        (True, "VALIDATION_FAILED"),
        (0, "VALIDATION_FAILED"),
    ],
)
def test_new_key_revision_rejection_has_no_side_effect(expected, code):
    app, p, s = service()
    first = successful(app.stage_configuration(stage_request(p)))["receipt"]
    rejected(
        app.activate_configuration(transition(first, expected_revision=expected)), code
    )
    assert len(s.audit_events) == len(s.requests) == 1


def test_same_key_different_payload_and_target_conflicts():
    app, p, s = service()
    req = stage_request(p)
    successful(app.stage_configuration(req))
    p.add_values({"count": 4, "label": "changed"})
    rejected(
        app.stage_configuration(
            stage_request(p, idempotency_key=req["idempotency_key"])
        ),
        "IDEMPOTENCY_CONFLICT",
    )
    assert len(s.requests) == 1


def test_denied_or_revoked_current_identity_hides_old_request_before_ledger_read():
    app, p, s = service()
    req = stage_request(p)
    successful(app.stage_configuration(req))
    s.calls.clear()
    p.denied = True
    rejected(app.stage_configuration(req), "PERMISSION_DENIED")
    assert "request" not in s.calls
    p.denied = False
    p.context = replaced(p.context, revoked=True)
    rejected(app.stage_configuration(req), "UNAUTHENTICATED")
    assert "request" not in s.calls


@pytest.mark.parametrize(
    "fault",
    [
        {"tenant_id": OTHER},
        {"principal_id": uuid4()},
        {"identity_revision": 1},
        {"policy_revision": 1},
        {"target": "module:E"},
        {"payload_digest": "a" * 64},
        {"requested_fields": ["other"]},
        {"decision": "UNAVAILABLE"},
    ],
)
def test_permission_binding_faults_reject_before_state_changes(fault):
    app, p, s = service()
    p.permission_fault = fault
    rejected(
        app.stage_configuration(stage_request(p)),
        "DEPENDENCY_UNAVAILABLE"
        if fault.get("decision") == "UNAVAILABLE"
        else "PERMISSION_DENIED",
    )
    assert not s.configs and not s.calls


@pytest.mark.parametrize(
    "fault",
    [
        {"tenant_id": OTHER},
        {"current": False},
        {"current": 1},
        {"module_id": "E"},
        {"schema_version": "2.0"},
        {"values": {"count": 100, "label": "bad"}},
        {"values": {"count": 3, "label": "different"}},
    ],
)
def test_l_scope_revision_digest_and_strict_flags_checked_before_write(fault):
    app, p, s = service()
    original = p.snapshots[p.reference.values_ref]
    p.snapshots[p.reference.values_ref] = {**original.model_dump(), **fault}
    result = app.stage_configuration(stage_request(p))
    assert isinstance(result, Error)
    assert not s.configs and not s.audit_events


@pytest.mark.parametrize("mode,reason", [("UNKNOWN", None), ("NOT_REQUIRED", None)])
def test_uncertain_approval_policy_never_silently_skips_c(mode, reason):
    app, p, s = service()
    p.mode, p.reason = mode, reason
    rejected(app.stage_configuration(stage_request(p)), "APPROVAL_REQUIRED")
    assert not s.configs and not s.claims


@pytest.mark.parametrize(
    "fault",
    [
        {"transaction_id": uuid4()},
        {"tenant_id": OTHER},
        {"principal_id": uuid4()},
        {"confirmed": False},
        {"confirmed": 1},
        {"payload_digest": "b" * 64},
    ],
)
def test_audit_and_c_proof_must_bind_same_transaction_and_scope(fault):
    app, p, s = service()
    s.participant_fault = fault
    rejected(app.stage_configuration(stage_request(p)), "AUDIT_UNAVAILABLE")
    assert not s.configs and not s.requests and not s.audit_events
    p.mode, p.reason = "REQUIRED", None
    result = app.stage_configuration(stage_request(p))
    assert isinstance(result, Error)
    assert not s.configs and not s.requests and not s.claims


def test_audit_rollback_and_uncertain_commit_do_not_return_write_success():
    app, p, s = service()
    s.fail_audit = True
    rejected(app.stage_configuration(stage_request(p)), "AUDIT_UNAVAILABLE")
    assert not s.configs and not s.versions and not s.requests
    s.fail_audit, s.fail_commit = False, True
    rejected(app.stage_configuration(stage_request(p)), "RESULT_UNKNOWN")
    assert (
        not s.requests
    )  # Synthetic rollback only; no assertion about real PG outcome.


def test_unknown_target_denies_new_key_and_lookup_no_record_does_not_prove_not_written():
    app, p, s = service()
    key = uuid4()
    s.requests[TENANT, "activate_configuration", key] = RequestRecord(
        tenant_id=TENANT,
        operation="activate_configuration",
        request_key=key,
        target="create:A:settings",
        payload_digest="c" * 64,
        state="UNKNOWN",
        receipt=None,
    )
    rejected(app.stage_configuration(stage_request(p)), "RESULT_UNKNOWN")
    req = {
        **credentials(),
        "module_id": "A",
        "config_key": "settings",
        "view": "REQUEST_OUTCOME",
        "request_operation": "stage_configuration",
        "idempotency_key": str(uuid4()),
    }
    output = successful(app.read_configuration(req))
    assert output == {"state": "NO_RECORD_YET", "proves_not_written": False}
    assert not s.configs


def test_module_switch_requires_explicit_row_and_actual_configuration():
    app, _p, s = service()
    rejected(app.set_module_state(state_request()), "CONFIG_MISSING")
    s.states.clear()
    absent = successful(app.get_module_state({**credentials(), "module_id": "A"}))
    assert (
        absent["current_revision"] is None
        and absent["current_module_state"] == "DISABLED"
    )
    assert absent["registration_state"] == "UNREGISTERED"
    rejected(app.set_module_state(state_request()), "CONFIG_MISSING")


def test_off_blocks_underlying_call_and_old_version_packet_without_clearing_history():
    app, p, s = service()
    configured(app, p)
    enable_req = state_request()
    successful(app.set_module_state(enable_req))
    packet = successful(app.resolve_runtime_snapshot(runtime()))
    calls = []
    successful(
        app.dispatch_for_dev_tests(
            runtime(expected_versions=packet),
            lambda data: calls.append(data) or "SYNTHETIC",
        )
    )
    assert len(calls) == 1
    before = copy.deepcopy(s.versions)
    disable_req = state_request(desired_state="DISABLED", expected_revision=2)
    successful(app.set_module_state(disable_req))
    rejected(
        app.dispatch_for_dev_tests(
            runtime(expected_versions=packet), lambda data: calls.append(data)
        ),
        "MODULE_DISABLED",
    )
    assert len(calls) == 1 and s.versions == before
    replay = successful(app.set_module_state(enable_req))
    assert (
        replay["replay_state"] == "APPLIED_NOT_CURRENT"
        and replay["current_module_state"] == "DISABLED"
    )
    assert s.states[TENANT, "A"].state == "DISABLED"


def test_stale_snapshot_fence_and_current_permission_reject_before_callback():
    app, p, _s = service()
    configured(app, p)
    successful(app.set_module_state(state_request()))
    packet = successful(app.resolve_runtime_snapshot(runtime()))
    successful(
        app.set_module_state(
            state_request(desired_state="DISABLED", expected_revision=2)
        )
    )
    successful(app.set_module_state(state_request(expected_revision=3)))
    calls = []
    rejected(
        app.dispatch_for_dev_tests(
            runtime(expected_versions=packet), lambda data: calls.append(data)
        ),
        "REVISION_CONFLICT",
    )
    p.denied = True
    rejected(
        app.dispatch_for_dev_tests(runtime(), lambda data: calls.append(data)),
        "PERMISSION_DENIED",
    )
    assert not calls


@pytest.mark.parametrize(
    "definition",
    [
        {"capability_state": "CONTRACT_ONLY"},
        {"capability_state": "UNAVAILABLE"},
        {"environment": "PROD"},
        {"graph_confirmed": False},
        {"dependencies": ["E"]},
    ],
)
def test_capability_prod_or_unconfirmed_dependencies_cannot_be_enabled(definition):
    app, p, s = service()
    configured(app, p)
    p.definitions[0].update(definition)
    result = app.set_module_state(state_request())
    assert isinstance(result, Error)
    assert (
        s.states[TENANT, "A"].state == "DISABLED"
        and s.states[TENANT, "A"].revision == 1
    )


def test_two_tenants_do_not_share_configs_switches_or_request_keys():
    app, p, s = service()
    req = stage_request(p)
    first = successful(app.stage_configuration(req))["receipt"]
    p.context = replaced(p.context, tenant_id=OTHER)
    rejected(
        app.read_configuration(
            {
                **credentials(),
                "module_id": "A",
                "config_key": "settings",
                "config_id": first["config_id"],
                "view": "VERSION",
                "version_id": first["version_id"],
            }
        ),
        "RESOURCE_NOT_VISIBLE",
    )
    p.add_values({"count": 2, "label": "tenant2"}, tenant=OTHER)
    s.bootstrap(OTHER)
    second = successful(
        app.stage_configuration(
            stage_request(p, idempotency_key=req["idempotency_key"])
        )
    )["receipt"]
    assert first["config_id"] != second["config_id"]
    assert len(s.requests) == 2 and len(s.configs) == 2
    assert s.states[TENANT, "A"].state == s.states[OTHER, "A"].state == "DISABLED"


def test_platform_and_client_identity_or_configuration_plaintext_are_rejected():
    app, p, s = service()
    rejected(
        app.stage_configuration(stage_request(p, scope_kind="PLATFORM")),
        "DEPENDENCY_UNAVAILABLE",
    )
    for extra in [
        {"tenant_id": str(TENANT)},
        {"principal_id": str(ACTOR)},
        {"values": {"password": MARKER}},
        {"approval_context": {"decision": "ALLOW"}},
        {"authentication_material": ""},
    ]:
        rejected(
            app.stage_configuration(stage_request(p, **extra)), "VALIDATION_FAILED"
        )
    assert not s.configs


def test_management_reads_can_observe_disabled_module_without_enabling_it():
    app, p, s = service()
    staged = configured(app, p)
    successful(
        app.describe_modules(
            {**credentials(), "registry_version": "registry.v1", "module_ids": ["A"]}
        )
    )
    data = successful(
        app.read_configuration(
            {
                **credentials(),
                "module_id": "A",
                "config_key": "settings",
                "config_id": staged["receipt"]["config_id"],
                "view": "EFFECTIVE",
            }
        )
    )
    assert data["is_current"] is True and "SYNTHETIC_VALUE" not in repr(data)
    rejected(app.resolve_runtime_snapshot(runtime()), "MODULE_DISABLED")
    assert s.states[TENANT, "A"].revision == 1


def test_approval_exemption_and_consumed_reference_are_recorded_in_same_transaction_audit():
    app, p, s = service()
    first = successful(app.stage_configuration(stage_request(p)))["receipt"]
    event = s.audit_events[-1]
    assert (
        event.approval_mode == "NOT_REQUIRED"
        and event.approval_reason_ref == "policy.no.c.required"
    )
    assert event.approval_evidence_ref is None
    assert (event.identity_revision, event.policy_revision) == (2, 3)
    p.mode, p.reason = "REQUIRED", None
    successful(app.activate_configuration(transition(first)))
    assert (
        s.audit_events[-1].approval_mode == "REQUIRED"
        and s.audit_events[-1].approval_evidence_ref is not None
    )


def test_activation_rejects_unconfirmed_graph_and_never_rolls_back_unactivated_version():
    app, p, s = service()
    first = successful(app.stage_configuration(stage_request(p)))["receipt"]
    rejected(app.rollback_configuration(transition(first)), "SCHEMA_INCOMPATIBLE")
    p.definitions[0]["graph_confirmed"] = False
    rejected(app.activate_configuration(transition(first)), "CAPABILITY_UNAVAILABLE")
    assert s.configs[TENANT, UUID(first["config_id"])].effective_version_id is None
    assert len(s.audit_events) == 1


def test_current_identity_expiry_and_provider_timeout_are_not_empty_success():
    app, p, s = service()
    p.context = replaced(p.context, expires_at=NOW)
    rejected(app.stage_configuration(stage_request(p)), "UNAUTHENTICATED")
    p.context = replaced(p.context, expires_at=NOW + timedelta(minutes=5))

    def timeout(_):
        raise TimeoutError(MARKER)

    p.verify = timeout
    error = rejected(app.stage_configuration(stage_request(p)), "TIMEOUT")
    assert error.status == 504 and error.retryable is True
    assert not s.configs and not s.requests


def test_total_request_bound_includes_credentials_and_metadata():
    app, p, s = service()
    req = {
        **credentials(),
        "module_id": "A",
        "config_key": "settings",
        "schema_version": "1.0",
        "candidate": "x" * 1048500,
    }
    rejected(app.validate_configuration(req), "RESOURCE_LIMIT_EXCEEDED")
    assert not s.configs and not p.calls


def test_l_revocation_after_valid_packet_denies_before_underlying_call():
    app, p, _s = service()
    configured(app, p)
    successful(app.set_module_state(state_request()))
    old = p.snapshots[p.reference.values_ref]
    p.snapshots[p.reference.values_ref] = replaced(old, current=False)
    calls = []
    rejected(
        app.dispatch_for_dev_tests(runtime(), lambda packet: calls.append(packet)),
        "DEPENDENCY_UNAVAILABLE",
    )
    assert calls == []


def test_runtime_reads_one_registry_snapshot_and_replay_checks_receipt_ownership():
    app, p, s = service()
    req = stage_request(p)
    staged = successful(app.stage_configuration(req))
    successful(app.activate_configuration(transition(staged["receipt"])))
    successful(app.set_module_state(state_request()))
    p.calls.clear()
    successful(app.resolve_runtime_snapshot(runtime()))
    assert p.calls.count("registry") == 1
    key = (TENANT, "stage_configuration", UUID(req["idempotency_key"]))
    original = s.requests[key]
    bad_receipt = replaced(original.receipt, config_id=uuid4())
    s.requests[key] = replaced(original, receipt=bad_receipt)
    result = app.stage_configuration(req)
    assert isinstance(result, Error) and result.code == "DEPENDENCY_UNAVAILABLE"
    assert "receipt" not in result.model_dump()


def test_enable_dependency_cycles_rejected_without_recursive_authorization_loop():
    app, p, s = service()
    configured(app, p)
    p.definitions[0]["dependencies"] = ["A"]
    s.states[TENANT, "A"] = replaced(s.states[TENANT, "A"], state="ENABLED")
    calls = []
    rejected(
        app.dispatch_for_dev_tests(runtime(), lambda packet: calls.append(packet)),
        "DEPENDENCY_UNAVAILABLE",
    )
    assert calls == []


@pytest.mark.parametrize(
    "state,code,status",
    [
        ("PENDING", "RESULT_UNKNOWN", 503),
        ("UNKNOWN", "RESULT_UNKNOWN", 503),
        ("REJECTED", "REVISION_CONFLICT", 412),
    ],
)
def test_unfinished_or_rejected_original_request_cannot_be_reapplied(
    state, code, status
):
    app, p, s = service()
    req = stage_request(p)
    result = successful(app.stage_configuration(req))
    key = (TENANT, "stage_configuration", UUID(req["idempotency_key"]))
    original = s.requests[key]
    s.requests[key] = replaced(
        original,
        state=state,
        receipt=None,
        error_code="REVISION_CONFLICT" if state == "REJECTED" else None,
        error_status=412 if state == "REJECTED" else None,
    )
    before = len(s.audit_events)
    error = rejected(app.stage_configuration(req), code)
    assert error.status == status and len(s.audit_events) == before
    lookup = {
        **credentials(),
        "module_id": "A",
        "config_key": "settings",
        "view": "REQUEST_OUTCOME",
        "request_operation": "stage_configuration",
        "idempotency_key": req["idempotency_key"],
    }
    outcome = successful(app.read_configuration(lookup))
    assert outcome["state"] == state and outcome["receipt"] is None
    assert result["receipt"]["committed_revision"] == 1


def test_pending_target_blocks_other_actions_with_a_new_key():
    app, p, s = service()
    key = uuid4()
    s.requests[TENANT, "activate_configuration", key] = RequestRecord(
        tenant_id=TENANT,
        operation="activate_configuration",
        request_key=key,
        target="create:A:settings",
        payload_digest="c" * 64,
        state="PENDING",
        receipt=None,
    )
    rejected(app.stage_configuration(stage_request(p)), "RESULT_UNKNOWN")
    assert not s.configs and not s.audit_events


def test_read_configuration_can_lookup_module_request_without_config_identity():
    app, p, s = service()
    configured(app, p)
    req = state_request()
    committed = successful(app.set_module_state(req))
    result = successful(
        app.read_configuration(
            {
                **credentials(),
                "module_id": "A",
                "view": "REQUEST_OUTCOME",
                "request_operation": "set_module_state",
                "idempotency_key": req["idempotency_key"],
            }
        )
    )
    assert result["receipt"] == committed["receipt"]
    assert (
        result["state"] == "COMMITTED" and result["current_module_state"] == "ENABLED"
    )
    assert s.states[TENANT, "A"].revision == 2
