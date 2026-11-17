"""Adapter boundary tests. All provider doubles here are explicit SYNTHETIC."""

from uuid import uuid4

import pytest

from ferx.modules.configuration.dev import DevRuntimeAdmission
from ferx.modules.configuration.permission_adapter import (
    DPermissionAdapter,
    GPermissionVocabulary,
    PostgresGPermissionResources,
)
from tests.modules.configuration.test_application import Providers


@pytest.fixture
def fixture_admission(monkeypatch):
    monkeypatch.setenv("FERX_TASK_ID", "P1-G-M1-01")
    monkeypatch.setattr(DevRuntimeAdmission, "require_current", lambda self: None)
    return DevRuntimeAdmission()


class SyntheticDConsumer:
    def __init__(self):
        self.fault = {}

    def decide(self, action, target, fields, **kwargs):
        return {
            "decision": "ALLOW",
            "source": "SYNTHETIC_D_CURRENT_PERMISSION",
            "runtime_authorization": True,
            "authorization_scope": "RESTRICTED_DEV",
            "authorized_task_id": "P1-G-M1-01",
            "action": action,
            "resource_ref": target,
            "tenant_id": kwargs["tenant_id"],
            "principal_id": kwargs["principal_id"],
            "allowed_fields": fields,
            "identity_revision": 2,
            "policy_revision": 3,
            "resource_revision": 1,
            "vocabulary_revision": 1,
            **self.fault,
        }


@pytest.mark.parametrize(
    "fault",
    [
        {"runtime_authorization": False},
        {"runtime_authorization": 1},
        {"authorization_scope": "NONE"},
        {"authorized_task_id": "P1-D-M1-01"},
        {"tenant_id": uuid4()},
        {"principal_id": uuid4()},
        {"resource_ref": "module:L"},
        {"action": "g.set_module_state"},
        {"identity_revision": 9},
        {"policy_revision": 9},
        {"allowed_fields": ("module_state", "secret")},
        {"allowed_fields": ("module_state", "module_state")},
        {"resource_revision": True},
        {"vocabulary_revision": 0},
        {"source": "client"},
    ],
)
def test_current_d_adapter_rejects_wrong_scope_identity_fields_and_versions(
    fixture_admission, fault
):
    p = Providers()
    d = SyntheticDConsumer()
    d.fault = fault
    result = DPermissionAdapter(fixture_admission, d).authorize(
        p.context, "get_module_state", "module:A", "0" * 64, ()
    )
    assert result.decision == "UNAVAILABLE" and result.approval_mode == "UNKNOWN"


def test_d_allow_never_exempts_g_writes_from_c(fixture_admission):
    p = Providers()
    adapter = DPermissionAdapter(fixture_admission, SyntheticDConsumer())
    read = adapter.authorize(p.context, "get_module_state", "module:A", "0" * 64, ())
    assert read.decision == "ALLOW" and read.approval_mode == "NOT_REQUIRED"
    assert read.approval_reason_ref == "g.read_only.operation"
    write = adapter.authorize(p.context, "set_module_state", "module:A", "1" * 64, ())
    assert write.decision == "ALLOW" and write.approval_mode == "REQUIRED"
    assert write.approval_reason_ref is None and write.payload_digest == "1" * 64


def test_g_owner_namespace_is_tenant_module_and_exact_registered_key(fixture_admission):
    p = Providers()
    vocab = GPermissionVocabulary(p, tuple(p.schemas.values()), revision=1)
    resources = PostgresGPermissionResources(fixture_admission, lambda: None, vocab)
    binding = resources.resolve_reference(
        p.context.tenant_id, p.context, "create:A:settings"
    )
    assert binding["resource"] == {
        "object_type": "g.configuration_namespace.a",
        "object_id": p.context.tenant_id,
    }
    assert resources.resolve_reference(uuid4(), p.context, "create:A:settings") is None
    assert (
        resources.resolve_reference(p.context.tenant_id, p.context, "create:L:settings")
        is None
    )
    assert (
        resources.resolve_reference(p.context.tenant_id, p.context, "create:A:unknown")
        is None
    )
    assert (
        resources.resolve_reference(p.context.tenant_id, p.context, "registry:other")
        is None
    )
    assert (
        resources.resolve(
            p.context.tenant_id,
            {
                "object_type": "g.module.a",
                "object_id": uuid4(),
            },
        )
        is None
    )
    actions = vocab.read_actions()["actions"]
    assert len({(a["object_type"], a["action"]) for a in actions}) == len(actions)
    p.schemas.clear()
    with pytest.raises(ValueError, match="catalogue changed"):
        vocab.read_actions()


def test_g_permission_schema_inventory_cannot_contain_unregistered_module():
    p = Providers()
    from ferx.modules.configuration.types import replaced

    with pytest.raises(ValueError, match="inventory"):
        GPermissionVocabulary(
            p, (replaced(next(iter(p.schemas.values())), module_id="L"),), revision=1
        )
