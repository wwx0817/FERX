"""SYNTHETIC DEV-only examples; these are not identities or durable business data."""

import copy
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID

import pytest
from pydantic import ValidationError

from ferx.modules.security.policy import check_mutation_precondition
from ferx.modules.security.service import SecurityService
from ferx.modules.security.types import (
    AuthorizationRequest,
    MutationPrecondition,
    ResourceRef,
    SyntheticSnapshot,
)

NOW = datetime(2026, 10, 6, 9, 0, tzinfo=UTC)


def uid(n: int) -> str:
    return f"00000000-0000-4000-8000-{n:012x}"


TENANT, OTHER_TENANT, DEPT, OTHER_DEPT, PRINCIPAL, OBJECT = [
    uid(n) for n in range(1, 7)
]


def request() -> dict:
    return {
        "principal_ref": PRINCIPAL,
        "resource_ref": {"object_type": "asset", "object_id": OBJECT},
        "action": "asset.read",
        "requested_fields": ["name"],
    }


def snapshot() -> dict:
    return {
        "data_kind": "SYNTHETIC",
        "fixture_id": "SYNTHETIC_EXACT_SCOPE_V1",
        "identity": {
            "trace_id": uid(11),
            "tenant_id": TENANT,
            "principal_id": PRINCIPAL,
            "principal_kind": "USER",
            "department_scope": [DEPT],
            "verified_at": NOW - timedelta(minutes=1),
            "expires_at": NOW + timedelta(minutes=1),
            "identity_revision": 2,
            "policy_revision": 3,
            "revoked": False,
        },
        "current_identity_revision": 2,
        "current_policy_revision": 3,
        "resource": {
            "resource_ref": {"object_type": "asset", "object_id": OBJECT},
            "owner_tenant_id": TENANT,
            "owner_department_id": DEPT,
            "resource_revision": 4,
            "visible": True,
            "visible_fields": ["name", "total"],
        },
        "vocabulary_revision": 1,
        "actions": [
            {
                "object_type": "asset",
                "action": "asset.read",
                "effect": "READ",
                "fields": ["name", "total"],
            }
        ],
        "grants": [
            {
                "principal_id": PRINCIPAL,
                "vocabulary_revision": 1,
                "tenant_id": TENANT,
                "department_id": DEPT,
                "resource_ref": {"object_type": "asset", "object_id": OBJECT},
                "action": "asset.read",
                "fields": ["name", "total"],
                "identity_revision": 2,
                "policy_revision": 3,
                "resource_revision": 4,
            }
        ],
    }


class FixturePort:
    """Only a test value source; no token issuer, ledger or persistence claims."""

    def __init__(self) -> None:
        self.data = snapshot()
        self.calls = 0

    def read_snapshot(
        self, principal_ref: UUID, resource_ref: ResourceRef
    ) -> SyntheticSnapshot:
        self.calls += 1
        return SyntheticSnapshot.model_validate(copy.deepcopy(self.data))


def dev(port: FixturePort | None = None) -> SecurityService:
    return SecurityService.for_dev_tests(
        environment="DEV",
        purpose="UNIT_TESTS",
        provider=port or FixturePort(),
        clock=lambda: NOW,
    )


def code(result) -> str | None:
    return result.error.code if result.error else None


def test_D_M1_S1_POLICY_exact_allow_has_no_runtime_authority():
    result = dev().authorize_action(request())
    assert result.decision == "ALLOW" and result.allowed_fields == ("name",)
    assert result.data_kind == "SYNTHETIC" and result.runtime_authorization is False
    assert (
        result.identity_revision,
        result.policy_revision,
        result.resource_revision,
    ) == (2, 3, 4)
    assert "trusted_context" not in result.model_dump()
    assert "VERIFIED" not in result.model_dump_json()


def test_D_M1_S1_TENANT_cross_enterprise_absent_invisible_share_404():
    outcomes = []
    for variant in ("cross", "absent", "hidden"):
        port = FixturePort()
        if variant == "cross":
            port.data["resource"]["owner_tenant_id"] = OTHER_TENANT
        elif variant == "absent":
            port.data["resource"] = None
        else:
            port.data["resource"]["visible"] = False
        result = dev(port).authorize_action(request())
        assert code(result) == "RESOURCE_NOT_VISIBLE" and not result.allowed_fields
        problem = result.error.problem()
        assert problem["status"] == 404
        assert OTHER_TENANT not in json.dumps(problem) and OBJECT not in json.dumps(
            problem
        )
        problem.pop("trace_id")
        outcomes.append(problem)
    assert outcomes[0] == outcomes[1] == outcomes[2]
    forged = {**request(), "tenant_id": TENANT, "owner_tenant_id": TENANT}
    assert code(dev().authorize_action(forged)) == "VALIDATION_FAILED"


def test_D_M1_S1_TRUST_missing_real_provider_revoked_expired_reject():
    service = SecurityService()
    assert code(service.authorize_action(request())) == "DEPENDENCY_UNAVAILABLE"
    failure = service.verify_identity({"trusted_context": snapshot()["identity"]})
    assert failure.code == "DEPENDENCY_UNAVAILABLE"
    assert "VERIFIED" not in failure.model_dump_json()
    for name in ("revoked", "expired"):
        port = FixturePort()
        if name == "revoked":
            port.data["identity"]["revoked"] = True
        else:
            port.data["identity"]["expires_at"] = NOW
        assert code(dev(port).authorize_action(request())) == "IDENTITY_INVALID"


def test_D_M1_S1_SCOPE_old_allow_cannot_grant_after_revocation_or_version_change():
    port = FixturePort()
    service = dev(port)
    original = service.authorize_action(request())
    assert original.decision == "ALLOW"
    port.data["grants"] = []
    assert code(service.authorize_action(request())) == "PERMISSION_DENIED"
    assert (
        code(
            service.authorize_action(
                {**request(), "old_decision": original.model_dump()}
            )
        )
        == "VALIDATION_FAILED"
    )
    assert port.calls == 2
    port.data = snapshot()
    port.data["resource"]["resource_revision"] += 1
    assert code(service.authorize_action(request())) == "PERMISSION_DENIED"
    port.data["grants"][0]["resource_revision"] += 1
    assert (
        code(service.authorize_action({**request(), "expected_resource_revision": 4}))
        == "REVISION_CONFLICT"
    )


BLOCKED = (
    "verify_identity",
    "revise_security_principal",
    "revise_role_grants",
    "validate_approval_binding",
    "append_audit",
    "query_audit",
    "validate_secret_reference",
    "evaluate_data_release",
    "record_change",
)


def test_D_M1_S1_DEPENDENCY_all_original_operations_stay_unavailable():
    service = dev()
    for operation in BLOCKED:
        result = getattr(service, operation)(
            {"decision": "VERIFIED", "approval": "APPROVED"}
        )
        assert result.code in ("DEPENDENCY_UNAVAILABLE", "AUDIT_UNAVAILABLE")
        assert result.problem()["status"] == 503
        assert (
            "audit_ref" not in result.model_dump()
            and "trusted_context" not in result.model_dump()
        )
    port = FixturePort()
    port.data["actions"] = []
    assert code(dev(port).authorize_action(request())) == "DEPENDENCY_UNAVAILABLE"


def test_D_M1_S1_NO_IO_no_database_secret_file_subprocess_or_external_calls(
    monkeypatch,
):
    import builtins
    import io
    import os
    import socket
    import subprocess

    import psycopg

    calls = []

    def forbidden(*args, **kwargs):
        calls.append(True)
        raise AssertionError("S1 must not perform I/O")

    class PoisonRequest:
        def __repr__(self):
            raise AssertionError("must not inspect blocked request")

    with monkeypatch.context() as patch:
        for owner, name in (
            (builtins, "open"),
            (io, "open"),
            (os, "open"),
            (socket, "socket"),
            (subprocess, "Popen"),
            (psycopg, "connect"),
        ):
            patch.setattr(owner, name, forbidden)
        service = SecurityService()
        assert code(service.authorize_action(request())) == "DEPENDENCY_UNAVAILABLE"
        for operation in BLOCKED:
            assert (
                getattr(service, operation)(PoisonRequest()).problem()["status"] == 503
            )
        assert dev().authorize_action(request()).decision == "ALLOW"
    assert calls == []


@pytest.mark.parametrize(
    "key,value",
    [
        ("tenant_id", TENANT),
        ("owner_tenant_id", TENANT),
        ("role", "admin"),
        ("trusted_context", snapshot()["identity"]),
        ("decision", "VERIFIED"),
        ("requested_fields", []),
        ("requested_fields", ["name", "name"]),
        ("requested_fields", "name"),
        ("requested_fields", ["*"]),
        ("requested_fields", ["name"] * 201),
        ("action", "asset.*"),
        ("action", "asset.read;rm"),
        ("action", "asset.read\n"),
        ("principal_ref", True),
        ("principal_ref", "not-a-uuid"),
        ("principal_ref", "00000000-0000-1000-8000-000000000001"),
        ("expected_resource_revision", True),
        ("expected_resource_revision", "4"),
        ("expected_resource_revision", 0),
        ("expected_policy_revision", -1),
    ],
)
def test_untrusted_input_rejects_unknown_coercion_wildcard_and_bounds(key, value):
    port = FixturePort()
    result = dev(port).authorize_action({**request(), key: value})
    assert code(result) == "VALIDATION_FAILED" and port.calls == 0


@pytest.mark.parametrize(
    "path,value",
    [
        (("identity", "revoked"), "false"),
        (("identity", "revoked"), 0),
        (("resource", "visible"), "yes"),
        (("resource", "visible"), 1),
        (("identity", "identity_revision"), True),
        (("identity", "verified_at"), NOW.replace(tzinfo=None)),
        (("identity", "expires_at"), NOW.replace(tzinfo=None)),
        (("data_kind",), "REAL"),
        (("fixture_id",), "LIVE_CUSTOMER"),
        (("current_policy_revision",), "3"),
        (("identity", "role"), "admin"),
    ],
)
def test_bad_fixture_provider_values_are_unavailable(path, value):
    port = FixturePort()
    target = port.data
    for item in path[:-1]:
        target = target[item]
    target[path[-1]] = value
    assert code(dev(port).authorize_action(request())) == "DEPENDENCY_UNAVAILABLE"


@pytest.mark.parametrize(
    "path,value,expected",
    [
        (("identity", "principal_id"), uid(99), "IDENTITY_INVALID"),
        (("identity", "verified_at"), NOW + timedelta(seconds=1), "IDENTITY_INVALID"),
        (("current_identity_revision",), 3, "IDENTITY_INVALID"),
        (("current_policy_revision",), 4, "PERMISSION_DENIED"),
        (("identity", "department_scope"), [OTHER_DEPT], "PERMISSION_DENIED"),
        (("resource", "owner_department_id"), OTHER_DEPT, "PERMISSION_DENIED"),
        (("resource", "resource_ref", "object_id"), uid(88), "DEPENDENCY_UNAVAILABLE"),
        (("resource", "visible_fields"), ["total"], "PERMISSION_DENIED"),
    ],
)
def test_current_trusted_snapshot_must_match_exact_requested_scope(
    path, value, expected
):
    port = FixturePort()
    target = port.data
    for item in path[:-1]:
        target = target[item]
    target[path[-1]] = value
    assert code(dev(port).authorize_action(request())) == expected


@pytest.mark.parametrize(
    "key,value",
    [
        ("principal_id", uid(90)),
        ("vocabulary_revision", 2),
        ("tenant_id", OTHER_TENANT),
        ("department_id", OTHER_DEPT),
        ("resource_ref", {"object_type": "asset", "object_id": uid(88)}),
        ("action", "asset.update"),
        ("fields", ["total"]),
        ("identity_revision", 1),
        ("policy_revision", 2),
        ("resource_revision", 3),
    ],
)
def test_grant_has_no_admin_tenant_department_object_field_action_or_version_bypass(
    key, value
):
    port = FixturePort()
    port.data["grants"][0][key] = value
    assert code(dev(port).authorize_action(request())) == "PERMISSION_DENIED"


def test_multiple_partial_grants_do_not_create_a_wider_combined_permission():
    port = FixturePort()
    first = port.data["grants"][0]
    second = copy.deepcopy(first)
    first["fields"], second["fields"] = ["name"], ["total"]
    port.data["grants"].append(second)
    assert (
        code(
            dev(port).authorize_action(
                {**request(), "requested_fields": ["name", "total"]}
            )
        )
        == "PERMISSION_DENIED"
    )
    assert dev(port).authorize_action(request()).allowed_fields == ("name",)


def test_enterprise_scope_is_explicit_not_an_implicit_department_wildcard():
    port = FixturePort()
    port.data["resource"]["owner_department_id"] = None
    assert code(dev(port).authorize_action(request())) == "PERMISSION_DENIED"
    port.data["grants"][0]["department_id"] = None
    assert dev(port).authorize_action(request()).decision == "ALLOW"


@pytest.mark.parametrize(
    "field,value,expected",
    [
        ("expected_identity_revision", 1, "IDENTITY_INVALID"),
        ("expected_policy_revision", 2, "REVISION_CONFLICT"),
        ("expected_resource_revision", 3, "REVISION_CONFLICT"),
        ("expected_resource_revision", 4, None),
    ],
)
def test_current_versions_bind_each_new_evaluation(field, value, expected):
    result = dev().authorize_action({**request(), field: value})
    assert code(result) == expected


@pytest.mark.parametrize(
    "revision,expected",
    [(None, "PRECONDITION_REQUIRED"), (3, "REVISION_CONFLICT"), (4, None)],
)
def test_mutation_rule_checks_revision_but_never_executes(revision, expected):
    port = FixturePort()
    port.data["actions"][0].update(action="asset.update", effect="MUTATE")
    port.data["grants"][0]["action"] = "asset.update"
    result = dev(port).authorize_action(
        {**request(), "action": "asset.update", "expected_resource_revision": revision}
    )
    assert code(result) == expected and result.runtime_authorization is False


@pytest.mark.parametrize(
    "environment,purpose",
    [
        ("PROD", "UNIT_TESTS"),
        ("DEV", "RUNTIME"),
        ("TEST", "UNIT_TESTS"),
        (True, "UNIT_TESTS"),
    ],
)
def test_fixture_factory_refuses_production_or_non_unit_test_use(environment, purpose):
    port = FixturePort()
    with pytest.raises(ValueError):
        SecurityService.for_dev_tests(
            environment=environment, purpose=purpose, provider=port, clock=lambda: NOW
        )
    assert port.calls == 0


def test_unregistered_action_and_ambiguous_vocabulary_reject():
    assert (
        code(dev().authorize_action({**request(), "action": "asset.delete"}))
        == "PERMISSION_DENIED"
    )
    port = FixturePort()
    port.data["actions"].append(copy.deepcopy(port.data["actions"][0]))
    assert code(dev(port).authorize_action(request())) == "DEPENDENCY_UNAVAILABLE"


def test_provider_exception_is_safe_and_never_retried_or_logged(capsys, caplog):
    sentinel = "SYNTHETIC_SECRET_VALUE_NEVER_OUTPUT"

    class BrokenPort(FixturePort):
        def read_snapshot(self, principal_ref, resource_ref):
            self.calls += 1
            raise RuntimeError(sentinel)

    port = BrokenPort()
    result = dev(port).authorize_action(request())
    assert code(result) == "DEPENDENCY_UNAVAILABLE" and port.calls == 1
    assert sentinel not in result.model_dump_json()
    assert sentinel not in json.dumps(result.error.problem())
    captured = capsys.readouterr()
    assert captured.out == captured.err == caplog.text == ""


def test_cancellation_is_not_converted_to_an_unavailable_result():
    class CancelledPort(FixturePort):
        def read_snapshot(self, principal_ref, resource_ref):
            raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        dev(CancelledPort()).authorize_action(request())


def test_constructed_or_copied_models_are_revalidated_at_service_boundary():
    bad_request = AuthorizationRequest.model_construct(
        **request(), expected_policy_revision=True
    )
    assert code(dev().authorize_action(bad_request)) == "VALIDATION_FAILED"

    class ForgedPort(FixturePort):
        def read_snapshot(self, principal_ref, resource_ref):
            valid = SyntheticSnapshot.model_validate(self.data)
            invalid_identity = valid.identity.model_copy(update={"revoked": "false"})
            return valid.model_copy(update={"identity": invalid_identity})

    assert (
        code(dev(ForgedPort()).authorize_action(request())) == "DEPENDENCY_UNAVAILABLE"
    )


@pytest.mark.parametrize(
    "mutation,revision,current,expected",
    [
        ("CREATE", None, None, None),
        ("CREATE", None, 4, "IDEMPOTENCY_CONFLICT"),
        ("CREATE", None, True, "DEPENDENCY_UNAVAILABLE"),
        ("PATCH", None, 4, "PRECONDITION_REQUIRED"),
        ("REVOKE", None, 4, "PRECONDITION_REQUIRED"),
        ("PATCH", 3, 4, "REVISION_CONFLICT"),
        ("REVOKE", 4, 4, None),
        ("PATCH", 4, None, "DEPENDENCY_UNAVAILABLE"),
        ("PATCH", 4, True, "DEPENDENCY_UNAVAILABLE"),
    ],
)
def test_new_request_structural_preconditions_do_not_claim_idempotent_storage(
    mutation, revision, current, expected
):
    values = {
        "mutation": mutation,
        "idempotency_key": uid(100),
        "expected_revision": revision,
    }
    values.update(
        {"create_ref": "SYNTHETIC_target"}
        if mutation == "CREATE"
        else {"target_id": OBJECT}
    )
    assert (
        check_mutation_precondition(
            MutationPrecondition.model_validate(values), current
        )
        == expected
    )


@pytest.mark.parametrize(
    "values",
    [
        {"mutation": "CREATE", "create_ref": "SYNTHETIC_target", "target_id": OBJECT},
        {
            "mutation": "CREATE",
            "create_ref": "SYNTHETIC_target",
            "expected_revision": 1,
        },
        {"mutation": "CREATE", "create_ref": "   "},
        {"mutation": "CREATE"},
        {"mutation": "PATCH", "target_id": OBJECT, "create_ref": "SYNTHETIC_target"},
        {"mutation": "REVOKE"},
        {"mutation": "PATCH", "target_id": OBJECT, "expected_revision": True},
    ],
)
def test_management_intent_shape_preserves_create_patch_revoke_distinction(values):
    with pytest.raises(ValidationError):
        MutationPrecondition.model_validate({"idempotency_key": uid(100), **values})


def test_schema_export_matches_actual_model_definitions():
    from ferx.modules.security import types

    exported = json.loads(Path("contracts/D/S1.schema.json").read_text())
    for name, schema in exported["schemas"].items():
        assert getattr(types, name).model_json_schema() == schema
    original = json.loads(Path("contracts/D/contract.json").read_text())
    assert len(original["operations"]) == 10
    assert {o["name"] for o in original["operations"]} == {"authorize_action", *BLOCKED}
    manifest = json.loads(Path("src/ferx/modules/security/manifest.json").read_text())
    assert manifest["enabled_by_default"] is False
    # Current M1 component claims must match the real schema/contract;
    # the original S1 facade still grants no production authority.
    from scripts.check_contracts import validate_module_binding

    validate_module_binding(manifest, original)
    assert original["task_id"] == "P1-D-M1-01"
    assert original["runtime_readiness"]["full_milestone_complete"] is False


def test_changed_vocabulary_invalidates_previous_grants():
    port = FixturePort()
    service = dev(port)
    assert service.authorize_action(request()).decision == "ALLOW"
    port.data["vocabulary_revision"] += 1
    assert code(service.authorize_action(request())) == "PERMISSION_DENIED"


def test_bad_clock_and_invalid_decision_fail_closed():
    from ferx.modules.security.types import AuthorizationDecision

    service = SecurityService.for_dev_tests(
        environment="DEV",
        purpose="UNIT_TESTS",
        provider=FixturePort(),
        clock=lambda: NOW.replace(tzinfo=None),
    )
    assert code(service.authorize_action(request())) == "DEPENDENCY_UNAVAILABLE"
    with pytest.raises(ValidationError):
        AuthorizationDecision(
            decision="ALLOW",
            data_kind="NONE",
            trace_id=uid(55),
            allowed_fields=["name"],
        )
    with pytest.raises(ValidationError):
        AuthorizationDecision(
            decision="ALLOW",
            data_kind="SYNTHETIC",
            trace_id=uid(55),
            allowed_fields=["name"],
            runtime_authorization=True,
        )
