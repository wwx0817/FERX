"""Finite consumer vocabulary and namespace policy probes; SYNTHETIC only."""

from copy import deepcopy

import pytest

from ferx.modules.security.consumer_ports import L_PROFILE_FIELDS, P1ConsumerVocabulary
from tests.modules.security.test_s1_security import TENANT, FixturePort, dev, snapshot


def namespace_case(action, object_type, fields):
    vocab = P1ConsumerVocabulary().read_actions()
    data = snapshot()
    reference = {"object_type": object_type, "object_id": TENANT}
    data["resource"].update(
        resource_ref=reference,
        owner_department_id=None,
        resource_revision=1,
        visible_fields=list(fields),
    )
    data["vocabulary_revision"] = vocab.revision
    data["actions"] = [a.model_dump(mode="json") for a in vocab.actions]
    data["grants"][0].update(
        resource_ref=reference,
        department_id=None,
        action=action,
        fields=list(fields),
        vocabulary_revision=vocab.revision,
        resource_revision=1,
    )
    port = FixturePort()
    port.data = data
    request = {
        "principal_ref": data["identity"]["principal_id"],
        "resource_ref": reference,
        "action": action,
        "requested_fields": list(fields),
        "expected_resource_revision": 1,
    }
    return port, request


@pytest.mark.parametrize(
    ("action", "kind", "fields"),
    [
        ("integration.read", "integration.connector", ("connector_record",)),
        ("integration.write", "integration.connector", ("connector_record",)),
        ("integration.reconcile", "integration.connector", ("connector_record",)),
        ("ops.telemetry.read", "ops.runtime", ("runtime_status",)),
        ("ops.diagnostic.read", "ops.runtime", ("runtime_status",)),
        ("l.instance_profile.read", "instance_profile", L_PROFILE_FIELDS),
        ("l.instance_profile.publish", "instance_profile", L_PROFILE_FIELDS),
    ],
)
def test_exact_owner_namespace_and_current_grant_allow_without_runtime_authority(
    action, kind, fields
):
    port, request = namespace_case(action, kind, fields)
    result = dev(port).authorize_action(request)
    assert result.decision == "ALLOW"
    assert result.allowed_fields == tuple(sorted(fields))
    assert result.resource_revision == 1 and result.runtime_authorization is False
    # A definition alone never grants access: current exact policy is still required.
    port.data["grants"] = []
    assert dev(port).authorize_action(request).decision == "DENY"


@pytest.mark.parametrize(
    "variant",
    [
        "absent_owner",
        "other_tenant",
        "private_field",
        "stale_namespace",
        "missing_cas",
        "partial_grant",
        "profile_id_substitution",
        "unregistered_action",
    ],
)
def test_l_first_publish_namespace_keeps_missing_foreign_stale_and_partial_paths_closed(
    variant,
):
    port, request = namespace_case(
        "l.instance_profile.publish", "instance_profile", L_PROFILE_FIELDS
    )
    if variant == "absent_owner":
        port.data["resource"] = None
    elif variant == "other_tenant":
        port.data["resource"]["owner_tenant_id"] = (
            "00000000-0000-4000-8000-000000000099"
        )
    elif variant == "private_field":
        request["requested_fields"].append("authentication_material")
    elif variant == "stale_namespace":
        request["expected_resource_revision"] = 2
    elif variant == "missing_cas":
        del request["expected_resource_revision"]
    elif variant == "partial_grant":
        port.data["grants"][0]["fields"] = ["display_name"]
    elif variant == "profile_id_substitution":
        request["resource_ref"] = {
            "object_type": "instance_profile",
            "object_id": "00000000-0000-4000-8000-000000000098",
        }
    else:
        request["action"] = "l.instance_profile.execute"
    result = dev(port).authorize_action(request)
    assert result.decision != "ALLOW" and result.allowed_fields == ()
    assert result.runtime_authorization is False


def test_namespace_authorization_does_not_create_a_profile_or_accept_profile_revision_as_cas():
    # The only authority value here is an owner-confirmed tenant namespace.
    port, request = namespace_case(
        "l.instance_profile.publish", "instance_profile", L_PROFILE_FIELDS
    )
    before = deepcopy(port.data)
    assert dev(port).authorize_action(request).decision == "ALLOW"
    assert (
        port.data == before
    )  # no profile row, profile ID allocation or approval consumption
    request["expected_resource_revision"] = (
        None  # initial profile revision is null; namespace is not
    )
    assert dev(port).authorize_action(request).decision != "ALLOW"
