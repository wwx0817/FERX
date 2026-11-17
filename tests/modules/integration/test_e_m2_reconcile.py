"""E M2 RECONCILE: read-back must match target, base revision, digest and
fields of the recorded attempt. HTTP 200 alone is not business success.
Reconcile is read-only. OFFLINE_SYNTHETIC."""

from __future__ import annotations

import pytest

from ferx.modules.integration.m2 import reconcile_offline, write_offline
from ferx.modules.integration.runtime_pg import ExplicitSyntheticAdapter as Adapter
from ferx.modules.integration.runtime_pg import RuntimeWrite, WriteIntent
from tests.modules.integration.e_m2_world import T2, World, adapter_of, cid


def _rec(world: World, intent: WriteIntent, **kw: str) -> RuntimeWrite:
    args = {
        "connector_id": intent.connector_id,
        "object_ref": intent.object_ref,
        "operation_id": intent.operation_id,
        "idempotency_key": intent.idempotency_key,
    }
    args.update(kw)
    return reconcile_offline(world.trusted(), ports=world.ports(), **args)


def _counts(world: World, intent: WriteIntent) -> tuple[int, int, int]:
    return (
        len(adapter_of(world, intent).sends),
        len(world.audit.appended),
        world.c.total_transitions(),
    )


def test_lost_then_reconciled_by_original_operation() -> None:
    world = World()
    intent = world.add(Adapter(mode="LOSE"))
    write_offline(world.trusted(), intent, world.ports())
    before = _counts(world, intent)
    out = _rec(world, intent)
    assert out.code == "SIMULATED_READBACK"
    assert out.data_origin == "SIMULATED"
    assert out.confirmed_succeeded is False
    assert out.authorization_consumed is False
    assert _counts(world, intent) == before


def test_no_readback_stays_unknown() -> None:
    world = World()
    intent = world.add(Adapter(mode="NO_READBACK"))
    write_offline(world.trusted(), intent, world.ports())
    out = _rec(world, intent)
    assert out.code == "RESULT_UNKNOWN"
    assert str(out.detail).startswith("NO_READBACK")


def test_http200_with_wrong_fields_is_mismatch() -> None:
    world = World()
    intent = world.add(Adapter(mode="HTTP200_BAD"))
    written = write_offline(world.trusted(), intent, world.ports())
    assert written.code == "BUSINESS_RESULT_MISMATCH"
    assert written.business_success is False
    assert world.c.consumed == {}
    out = _rec(world, intent)
    assert out.code == "BUSINESS_RESULT_MISMATCH"
    assert str(out.detail).startswith("DIGEST_OR_FIELDS_MISMATCH")


def test_non_200_status_is_mismatch() -> None:
    world = World()
    intent = world.add(Adapter(mode="LOSE"))
    write_offline(world.trusted(), intent, world.ports())
    adapter_of(world, intent).read_back = lambda obj: (500, intent.payload_fields)  # type: ignore[method-assign]
    out = _rec(world, intent)
    assert str(out.detail).startswith("STATUS_NOT_200")


def test_moved_revision_is_mismatch() -> None:
    world = World()
    intent = world.add(Adapter(mode="LOSE"))
    write_offline(world.trusted(), intent, world.ports())
    adapter_of(world, intent).revision = "rev-9"
    out = _rec(world, intent)
    assert out.code == "BUSINESS_RESULT_MISMATCH"
    assert str(out.detail).startswith("REVISION_MISMATCH")


def test_wrong_target_is_mismatch_without_readback() -> None:
    world = World()
    intent = world.add(Adapter(mode="LOSE"))
    write_offline(world.trusted(), intent, world.ports())
    adapter = adapter_of(world, intent)
    reads = len(adapter.readbacks)
    out = _rec(world, intent, object_ref="obj-2")
    assert str(out.detail).startswith("TARGET_MISMATCH")
    assert len(adapter.readbacks) == reads


def test_wrong_key_is_conflict_and_unknown_operation_hidden() -> None:
    world = World()
    intent = world.add(Adapter(mode="LOSE"))
    write_offline(world.trusted(), intent, world.ports())
    assert _rec(world, intent, idempotency_key=cid()).code == "IDEMPOTENCY_CONFLICT"
    hidden = _rec(world, intent, operation_id=cid())
    assert hidden.code == "OPERATION_NOT_FOUND"
    assert hidden.operation_id == ""


def test_other_tenant_cannot_see_operation() -> None:
    world = World()
    intent = world.add(Adapter(mode="LOSE"))
    write_offline(world.trusted(), intent, world.ports())
    world.adapters[(T2, intent.connector_id)] = Adapter()
    out = reconcile_offline(
        world.trusted(T2),
        connector_id=intent.connector_id,
        object_ref=intent.object_ref,
        operation_id=intent.operation_id,
        idempotency_key=intent.idempotency_key,
        ports=world.ports(),
    )
    assert out.code == "OPERATION_NOT_FOUND"


@pytest.mark.parametrize("decision", ["DENY", None])
def test_reconcile_needs_permission(decision: str | None) -> None:
    world = World()
    intent = world.add(Adapter(mode="LOSE"))
    write_offline(world.trusted(), intent, world.ports())
    world.decisions[(world.tenant, intent.connector_id)] = decision
    assert _rec(world, intent).code in ("OBJECT_FORBIDDEN", "APPROVAL_REQUIRED")


def test_reconcile_rejects_bad_input_and_tenant_claim() -> None:
    world = World()
    intent = world.add()
    assert _rec(world, intent, operation_id="not-a-uuid").code == "INPUT_REJECTED"
    out = reconcile_offline(
        world.trusted(),
        connector_id=intent.connector_id,
        object_ref=intent.object_ref,
        operation_id=intent.operation_id,
        idempotency_key=intent.idempotency_key,
        ports=world.ports(),
        tenant_claim=T2,
    )
    assert out.code == "TENANT_FORBIDDEN"
