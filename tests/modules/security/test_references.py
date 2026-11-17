"""Synthetic metadata and C read-only binding tests; no secret resolution or sends."""

from datetime import timedelta

import pytest

from ferx.modules.security.application import SecurityApplication
from ferx.modules.security.references import (
    ApprovalSnapshot,
    ReferenceEvaluator,
    ReleaseCommand,
    ReleaseSnapshot,
    SecretMetadata,
)
from ferx.modules.security.types import SecurityFailure, SyntheticSnapshot
from tests.modules.security.test_identity import Providers
from tests.modules.security.test_identity import service as identity_service
from tests.modules.security.test_management import credentials
from tests.modules.security.test_s1_security import (
    NOW,
    OBJECT,
    OTHER_TENANT,
    PRINCIPAL,
    TENANT,
    snapshot,
    uid,
)


class Policies:
    def __init__(self):
        self.calls = []
        self.other_tenant = False
        self.old_policy = False

    def read_snapshot(self, context, resource):
        self.calls.append(resource)
        data = snapshot()
        data["identity"] = context.model_dump()
        data["current_policy_revision"] = (
            2 if self.old_policy else context.policy_revision
        )
        data["resource"]["resource_ref"] = resource.model_dump()
        data["resource"]["owner_tenant_id"] = (
            OTHER_TENANT if self.other_tenant else TENANT
        )
        fields = [
            "name",
            "total",
            "metadata",
            "pwd",
            "api_key",
            "connection_string",
            "freeform",
        ]
        data["resource"]["visible_fields"] = fields
        actions = [
            "asset.read",
            "asset.write",
            "data.release.evaluate",
            "secret.reference.use",
        ]
        data["actions"] = [
            {
                "object_type": resource.object_type,
                "action": a,
                "effect": "MUTATE" if a == "asset.write" else "READ",
                "fields": fields,
            }
            for a in actions
        ]
        data["grants"] = [
            {
                **snapshot()["grants"][0],
                "resource_ref": resource.model_dump(),
                "action": a,
                "fields": fields,
            }
            for a in actions
        ]
        return SyntheticSnapshot.model_validate(data)


class Readers:
    def __init__(self):
        self.approval = {
            "source_kind": "SYNTHETIC_C_REFERENCE",
            "approval_ref": "approval.fixture",
            "tenant_id": TENANT,
            "executor_id": PRINCIPAL,
            "approver_id": uid(802),
            "approver_kind": "USER",
            "approver_permission_current": True,
            "state": "APPROVED",
            "expires_at": NOW + timedelta(minutes=1),
            "executor_identity_revision": 2,
            "policy_revision": 3,
            "target": approval_request()["canonical_action"],
        }
        self.secret = {
            "secret_ref": "dref:" + OBJECT,
            "reference_id": OBJECT,
            "tenant_id": TENANT,
            "purpose": "fixture.read",
            "allowed_principals": [PRINCIPAL],
            "revision": 4,
            "expires_at": NOW + timedelta(minutes=1),
            "revoked": False,
        }
        self.release = {
            "source_kind": "SYNTHETIC_RELEASE_POLICY",
            "tenant_id": TENANT,
            "principal_id": PRINCIPAL,
            "source_ref": {"object_type": "asset", "object_id": OBJECT},
            "destination_ref": "destination.fixture",
            "purpose": "fixture.export",
            "policy_revision": 3,
            "allowed_fields": ["name", "total"],
            "blocked_fields": [],
            "classifications": [
                {"field": "name", "classification": "INTERNAL"},
                {"field": "total", "classification": "PUBLIC"},
            ],
            "redactions": [{"field": "name", "method": "MASK"}],
        }
        self.calls = []

    def read_approval(self, context, reference):
        self.calls.append("read_approval")
        return ApprovalSnapshot.model_validate(self.approval)

    def read_metadata(self, context, reference):
        self.calls.append("read_metadata")
        return SecretMetadata.model_validate(self.secret)

    def read_release(self, context, command):
        assert isinstance(command, ReleaseCommand) and not hasattr(
            command, "authentication_material"
        )
        self.calls.append("read_release")
        return ReleaseSnapshot.model_validate(self.release)

    def consume(self, *args):
        raise AssertionError("D must not consume C authorization")

    def decrypt(self, *args):
        raise AssertionError("no plaintext secret resolution")

    def send(self, *args):
        raise AssertionError("no data release send")


def approval_request():
    return {
        **credentials(),
        "approval_ref": "approval.fixture",
        "canonical_action": {
            "resource_ref": {"object_type": "asset", "object_id": OBJECT},
            "system_ref": "system.fixture",
            "account_ref": "account.fixture",
            "action": "asset.write",
            "requested_fields": ["name"],
            "payload_digest": "c" * 64,
            "resource_revision": 4,
            "precondition_digest": "d" * 64,
        },
    }


def secret_request():
    return {
        **credentials(),
        "secret_ref": "dref:" + OBJECT,
        "purpose": "fixture.read",
        "expected_secret_revision": 4,
    }


def release_request():
    return {
        **credentials(),
        "source_ref": {"object_type": "asset", "object_id": OBJECT},
        "destination_ref": "destination.fixture",
        "purpose": "fixture.export",
        "read_action": "asset.read",
        "requested_fields": ["name", "total"],
        "policy_revision": 3,
    }


@pytest.fixture
def system():
    policies, readers, identity = Policies(), Readers(), Providers()
    app = SecurityApplication.for_dev_tests(
        environment="DEV",
        purpose="UNIT_TESTS",
        identity=identity_service(identity),
        clock=lambda: NOW,
        references=ReferenceEvaluator(
            policies, approvals=readers, secrets=readers, releases=readers
        ),
    )
    return app, policies, readers, identity


def test_all_three_metadata_algorithms_succeed_without_runtime_authorization_or_side_effect(
    system,
):
    app, policies, readers, _ = system
    binding = app.validate_approval_binding(approval_request())
    secret = app.validate_secret_reference(secret_request())
    release = app.evaluate_data_release(release_request())
    assert (
        binding.decision == secret.decision == "VALID" and release.decision == "ALLOW"
    )
    assert (
        release.allowed_fields == ("name", "total")
        and release.redactions[0].method == "MASK"
    )
    for result in [binding, secret, release]:
        assert result.runtime_authorization is False and result.data_kind == "SYNTHETIC"
        assert "SYNTHETIC_SECRET_MARKER" not in result.model_dump_json()
    assert (
        readers.calls == ["read_approval", "read_metadata", "read_release"]
        and len(policies.calls) == 4
    )


@pytest.mark.parametrize(
    "fault",
    [
        "tenant",
        "executor",
        "approver_service",
        "approver_revoked",
        "expired",
        "state",
        "target",
        "digest",
        "policy",
        "identity",
        "non_bool",
    ],
)
def test_approval_binding_denies_changes_and_never_consumes(system, fault):
    app, _, readers, _ = system
    if fault == "tenant":
        readers.approval["tenant_id"] = OTHER_TENANT
    elif fault == "executor":
        readers.approval["executor_id"] = uid(803)
    elif fault == "approver_service":
        readers.approval["approver_kind"] = "SERVICE"
    elif fault == "approver_revoked":
        readers.approval["approver_permission_current"] = False
    elif fault == "expired":
        readers.approval["expires_at"] = NOW
    elif fault == "state":
        readers.approval["state"] = "REVOKED"
    elif fault == "target":
        readers.approval["target"]["account_ref"] = "account.other"
    elif fault == "digest":
        readers.approval["target"]["payload_digest"] = "e" * 64
    elif fault == "policy":
        readers.approval["policy_revision"] = 2
    elif fault == "identity":
        readers.approval["executor_identity_revision"] = 1
    else:
        readers.approval["approver_permission_current"] = "False"
    result = app.validate_approval_binding(approval_request())
    assert (
        result.decision in {"INVALID", "UNAVAILABLE"} and result.binding_digest is None
    )
    assert readers.calls == ["read_approval"]


@pytest.mark.parametrize(
    "fault",
    [
        "tenant",
        "purpose",
        "revoked",
        "expired",
        "rotated",
        "principal",
        "non_bool",
        "secret_value",
    ],
)
def test_secret_reference_has_no_plaintext_and_current_metadata_required(system, fault):
    app, _, readers, _ = system
    if fault == "tenant":
        readers.secret["tenant_id"] = OTHER_TENANT
    elif fault == "purpose":
        readers.secret["purpose"] = "wrong.purpose"
    elif fault == "revoked":
        readers.secret["revoked"] = True
    elif fault == "expired":
        readers.secret["expires_at"] = NOW
    elif fault == "rotated":
        readers.secret["revision"] = 5
    elif fault == "principal":
        readers.secret["allowed_principals"] = [uid(803)]
    elif fault == "non_bool":
        readers.secret["revoked"] = "False"
    else:
        readers.secret["value"] = "SYNTHETIC_SECRET_MARKER"
    result = app.validate_secret_reference(secret_request())
    assert result.decision in {"INVALID", "UNAVAILABLE"} and result.secret_ref is None
    assert "SYNTHETIC_SECRET_MARKER" not in result.model_dump_json()


@pytest.mark.parametrize("field", ["pwd", "api_key", "connection_string", "freeform"])
def test_release_requires_field_white_list_and_trusted_classification_even_if_alias_allowed(
    system, field
):
    app, policies, readers, _ = system
    readers.release["allowed_fields"].append(field)
    readers.release["classifications"].append(
        {
            "field": field,
            "classification": "SECRET" if field == "freeform" else "PUBLIC",
        }
    )
    data = release_request()
    data["requested_fields"] = [field]
    result = app.evaluate_data_release(data)
    assert (
        result.decision == "DENY" and not result.allowed_fields and not policies.calls
    )


@pytest.mark.parametrize(
    "fault",
    [
        "no_fields",
        "unknown_field",
        "wrong_destination",
        "wrong_purpose",
        "old_policy",
        "cross_tenant_source",
        "backend_failure",
        "read_is_mutate",
        "no_classification",
    ],
)
def test_release_missing_or_stale_provider_denies_without_send(system, fault):
    app, policies, readers, _ = system
    data = release_request()
    if fault == "no_fields":
        data["requested_fields"] = []
    elif fault == "unknown_field":
        data["requested_fields"] = ["unknown"]
    elif fault == "wrong_destination":
        data["destination_ref"] = "destination.other"
    elif fault == "wrong_purpose":
        data["purpose"] = "fixture.other"
    elif fault == "old_policy":
        policies.old_policy = True
    elif fault == "cross_tenant_source":
        policies.other_tenant = True
    elif fault == "backend_failure":
        readers.read_release = lambda *args: (_ for _ in ()).throw(
            RuntimeError("SYNTHETIC_SECRET_MARKER")
        )
    elif fault == "read_is_mutate":
        data["read_action"] = "asset.write"
    else:
        readers.release.pop("classifications")
    result = app.evaluate_data_release(data)
    assert isinstance(result, SecurityFailure) or result.decision in {
        "DENY",
        "UNAVAILABLE",
    }
    assert "SYNTHETIC_SECRET_MARKER" not in result.model_dump_json()


def test_missing_reference_providers_have_zero_calls_and_client_claims_rejected():
    readers = Readers()
    app = SecurityApplication()
    assert (
        app.validate_approval_binding(approval_request()).code
        == "DEPENDENCY_UNAVAILABLE"
    )
    assert (
        app.validate_secret_reference(secret_request()).code == "DEPENDENCY_UNAVAILABLE"
    )
    assert app.evaluate_data_release(release_request()).code == "DEPENDENCY_UNAVAILABLE"
    assert readers.calls == []
    request = secret_request()
    request["trusted_context"] = {"tenant_id": TENANT}
    assert app.validate_secret_reference(request).code == "VALIDATION_FAILED"
