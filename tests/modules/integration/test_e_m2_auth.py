"""E M2 AUTH: D refusal, G closed, missing/expired/revoked C approval, intent
digest, target, key, proof or lease mismatch, revision conflict and attempt
audit failure all mean zero sends, zero audit rows, zero C transitions.
OFFLINE_SYNTHETIC."""

from __future__ import annotations

import dataclasses
from datetime import timedelta

import pytest

from ferx.modules.integration.m2 import dry_run_offline, write_offline
from ferx.modules.integration.runtime_pg import ATTEMPT_EVENT, CProof
from tests.modules.integration.e_m2_world import NOW, T1, T2, World, adapter_of


def _assert_zero(world: World) -> None:
    for adapter in world.adapters.values():
        assert adapter.sends == []  # type: ignore[attr-defined]
    assert world.audit.appended == []
    assert world.c.total_transitions() == 0


@pytest.mark.parametrize(
    ("decision", "code", "detail"),
    [
        ("DENY", "OBJECT_FORBIDDEN", "D_NO_EXACT_GRANT"),
        (None, "APPROVAL_REQUIRED", "D_IDENTITY_INVALID"),
        ("ALLOW_ALL", "APPROVAL_REQUIRED", "D_IDENTITY_INVALID"),
    ],
)
def test_d_refusal(decision: str | None, code: str, detail: str) -> None:
    world = World()
    intent = world.add()
    world.decisions[(T1, intent.connector_id)] = decision
    out = write_offline(world.trusted(), intent, world.ports())
    assert (out.code, out.detail) == (code, detail)
    _assert_zero(world)


def test_d_error_is_not_allow() -> None:
    world = World()
    intent = world.add()

    def boom(t: str, who: str, action: str, c: str) -> str:
        raise RuntimeError(action)

    out = write_offline(world.trusted(), intent, world.ports(permission=boom))
    assert (out.code, out.detail) == ("DEPENDENCY_UNAVAILABLE", "D_PERMISSION_ERROR")
    _assert_zero(world)


def test_g_closed() -> None:
    world = World()
    intent = world.add()
    world.switch[T1] = "DISABLED"
    assert write_offline(world.trusted(), intent, world.ports()).code == (
        "MODULE_DISABLED"
    )
    _assert_zero(world)


@pytest.mark.parametrize(
    ("view", "fence"),
    [
        ({"approval_expires_at": NOW}, "C_APPROVAL_EXPIRED"),
        ({"approval_expires_at": NOW - timedelta(seconds=1)}, "C_APPROVAL_EXPIRED"),
        ({"approval_state": "REVOKED"}, "C_APPROVAL_INVALID"),
        ({"state": "ISSUED"}, "C_NOT_CLAIMED"),
        ({"intent_state": "PENDING"}, "C_INTENT_NOT_DURABLE"),
        ({"bound_digest": "0" * 64}, "C_DIGEST_MISMATCH"),
        ({"target_ref": "e.connector:x:obj-1"}, "C_TARGET_MISMATCH"),
        ({"action": "delete"}, "C_TARGET_MISMATCH"),
        ({"idempotency_key": "other"}, "C_KEY_MISMATCH"),
        ({"claim_proof_id": "proof-2"}, "C_PROOF_MISMATCH"),
        ({"lease_epoch": 2}, "C_PROOF_MISMATCH"),
        ({"holder_id": "someone.else"}, "C_PROOF_MISMATCH"),
        ({"lease_expires_at": NOW}, "C_LEASE_EXPIRED"),
        ({"sent": True}, "C_ALREADY_SENT"),
    ],
)
def test_c_fence_refusal(view: dict[str, object], fence: str) -> None:
    world = World()
    intent = world.add(**view)
    out = write_offline(world.trusted(), intent, world.ports())
    assert (out.code, out.detail) == ("APPROVAL_REQUIRED", fence)
    _assert_zero(world)


def test_missing_c_operation_and_other_tenant_view() -> None:
    world = World()
    intent = world.add()
    view = world.c.views.pop((T1, intent.operation_id))
    world.c.views[(T1, intent.operation_id)] = dataclasses.replace(view, tenant_id=T2)
    out = write_offline(world.trusted(), intent, world.ports())
    assert out.detail == "C_OPERATION_MISSING"
    del world.c.views[(T1, intent.operation_id)]
    assert write_offline(world.trusted(), intent, world.ports()).detail == (
        "C_OPERATION_MISSING"
    )
    _assert_zero(world)


def test_missing_or_wrong_proof() -> None:
    world = World()
    intent = world.add()
    out = write_offline(
        world.trusted(), dataclasses.replace(intent, proof=None), world.ports()
    )
    assert out.detail == "C_PROOF_MISSING"
    out = write_offline(
        world.trusted(),
        dataclasses.replace(intent, proof=CProof("proof-1", 7)),
        world.ports(),
    )
    assert out.detail == "C_PROOF_MISMATCH"
    _assert_zero(world)


@pytest.mark.parametrize("revision", [None, "", "rev-0"])
def test_revision_conflict(revision: str | None) -> None:
    world = World()
    intent = dataclasses.replace(world.add(), expected_revision=revision)
    assert write_offline(world.trusted(), intent, world.ports()).code == (
        "REVISION_CONFLICT"
    )
    _assert_zero(world)


def test_attempt_audit_failure_means_no_new_action() -> None:
    world = World()
    intent = world.add()
    world.audit.fail_on.add(ATTEMPT_EVENT)
    out = write_offline(world.trusted(), intent, world.ports())
    assert (out.code, out.detail) == ("AUDIT_UNAVAILABLE", "ATTEMPT_NOT_SENT")
    _assert_zero(world)
    assert world.audit.trail(T1, intent.operation_id) == ()


def test_audit_port_missing_means_no_send() -> None:
    world = World()
    intent = world.add()
    out = write_offline(world.trusted(), intent, world.ports(audit=None))
    assert (out.code, out.detail) == ("AUDIT_UNAVAILABLE", "AUDIT_NOT_WIRED")
    _assert_zero(world)


@pytest.mark.parametrize(
    ("change", "code"),
    [
        ({"tenant_claim": T2}, "TENANT_FORBIDDEN"),
        ({"credential_ref": "d:other:cred"}, "CREDENTIAL_REF_INVALID"),
        ({"payload_fields": (("password", "x"),)}, "PROJECTION_REFUSED"),
        ({"operation_id": "op-1"}, "INPUT_REJECTED"),
        ({"object_ref": " "}, "INPUT_REJECTED"),
        ({"payload_fields": [("a", "b")]}, "INPUT_REJECTED"),
    ],
)
def test_input_and_context_refusals_are_hidden(
    change: dict[str, object], code: str
) -> None:
    world = World()
    intent = dataclasses.replace(world.add(), **change)  # type: ignore[arg-type]
    out = write_offline(world.trusted(), intent, world.ports())
    assert out.code == code
    assert out.operation_id == ""
    _assert_zero(world)


def test_unauthenticated() -> None:
    world = World()
    intent = world.add()
    assert write_offline(None, intent, world.ports()).code == "UNAUTHENTICATED"
    _assert_zero(world)


def test_dry_run_passes_gates_without_any_action() -> None:
    world = World()
    intent = world.add()
    out = dry_run_offline(world.trusted(), intent, world.ports())
    assert (out.code, out.detail) == (
        "DRY_RUN_GATES_PASS",
        "LOCAL_ONLY_NOT_PUBLIC_PREVIEW",
    )
    _assert_zero(world)
    world.decisions[(T1, intent.connector_id)] = "DENY"
    assert dry_run_offline(world.trusted(), intent, world.ports()).code == (
        "OBJECT_FORBIDDEN"
    )
    assert adapter_of(world, intent).sends == []
