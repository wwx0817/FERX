"""E M2 REPLAY: duplicate submissions and interrupted recovery never send or
consume twice; two enterprises are isolated; synthetic is never SUCCEEDED.
OFFLINE_SYNTHETIC."""

from __future__ import annotations

import dataclasses

import pytest

from ferx.modules.integration.c_gateway import CONSUMED
from ferx.modules.integration.m2 import reconcile_offline, write_offline
from ferx.modules.integration.runtime_pg import ExplicitSyntheticAdapter as Adapter
from tests.modules.integration.e_m2_world import T1, T2, World, adapter_of


class Crash(BaseException):
    """Process dies mid-send (not an ordinary error)."""


def test_success_is_simulated_and_consumed_once() -> None:
    world = World()
    intent = world.add()
    out = write_offline(world.trusted(), intent, world.ports())
    assert out.code == "SIMULATED_READBACK"
    assert out.code != "SUCCEEDED"
    assert out.data_origin == "SIMULATED"
    assert out.confirmed_succeeded is False and out.business_success is False
    assert out.customer_request_sent is False
    assert (out.c_transition, out.authorization_consumed) == (CONSUMED, True)
    assert len(out.audit_refs) == 2
    for _ in range(5):
        again = write_offline(world.trusted(), intent, world.ports())
        assert again.code == "RESULT_UNKNOWN"
        assert again.detail == "PRIOR_ATTEMPT_RECONCILE_FIRST"
        assert again.authorization_consumed is False
    assert adapter_of(world, intent).sends == [intent.operation_id]
    assert world.c.consumed == {intent.operation_id: 1}
    assert len(world.audit.appended) == 2


def test_without_c_port_nothing_is_consumed() -> None:
    world = World()
    intent = world.add()
    out = write_offline(world.trusted(), intent, world.ports(c_transitions=None))
    assert out.code == "SIMULATED_READBACK"
    assert out.authorization_consumed is False
    assert out.c_transition == "NOT_PERFORMED_C_PORT_MISSING"


def test_interrupted_send_recovers_without_resend_or_consume() -> None:
    world = World()
    intent = world.add()
    adapter = adapter_of(world, intent)
    real_send = adapter.send

    def die(op: str, obj: str, fields: tuple[tuple[str, str], ...]) -> None:
        real_send(op, obj, fields)
        raise Crash()

    adapter.send = die  # type: ignore[method-assign]
    with pytest.raises(Crash):
        write_offline(world.trusted(), intent, world.ports())
    adapter.send = real_send  # type: ignore[method-assign]
    # restart: the attempt row exists, the outcome row does not.
    assert [r.event_type for r in world.audit.trail(T1, intent.operation_id)] == [
        "e.write.attempt"
    ]
    resumed = write_offline(world.trusted(), intent, world.ports())
    assert (resumed.code, resumed.detail) == (
        "RESULT_UNKNOWN",
        "PRIOR_ATTEMPT_RECONCILE_FIRST",
    )
    assert adapter.sends == [intent.operation_id]
    recon = reconcile_offline(
        world.trusted(),
        connector_id=intent.connector_id,
        object_ref=intent.object_ref,
        operation_id=intent.operation_id,
        idempotency_key=intent.idempotency_key,
        ports=world.ports(),
    )
    assert recon.code == "SIMULATED_READBACK"
    assert "LAST_RECORDED:SEND_POINT_REACHED" in str(recon.detail)
    assert adapter.sends == [intent.operation_id]
    assert world.c.total_transitions() == 0


def test_two_enterprises_are_isolated() -> None:
    world = World()
    shared_connector = "44444444-4444-4444-8444-444444444444"
    shared_op = "55555555-5555-4555-8555-555555555555"
    shared_key = "66666666-6666-4666-8666-666666666666"
    a = world.add(
        tenant=T1, connector_id=shared_connector, operation_id=shared_op, key=shared_key
    )
    b = world.add(
        Adapter(mode="HTTP200_BAD"),
        tenant=T2,
        connector_id=shared_connector,
        operation_id=shared_op,
        key=shared_key,
    )
    out_a = write_offline(world.trusted(T1), a, world.ports())
    out_b = write_offline(world.trusted(T2), b, world.ports())
    assert out_a.code == "SIMULATED_READBACK"
    assert out_b.code == "BUSINESS_RESULT_MISMATCH"
    assert adapter_of(world, a, T1).sends == [shared_op]
    assert adapter_of(world, b, T2).sends == [shared_op]
    assert world.c.consumed == {shared_op: 1}
    assert len(world.audit.trail(T1, shared_op)) == 2
    assert len(world.audit.trail(T2, shared_op)) == 2
    # T2's mismatch does not leak into T1's reconcile, and vice versa.
    for tenant, expected in (
        (T1, "SIMULATED_READBACK"),
        (T2, "BUSINESS_RESULT_MISMATCH"),
    ):
        recon = reconcile_offline(
            world.trusted(tenant),
            connector_id=shared_connector,
            object_ref="obj-1",
            operation_id=shared_op,
            idempotency_key=shared_key,
            ports=world.ports(),
        )
        assert recon.code == expected


def test_tenant_cannot_use_other_tenants_connector() -> None:
    world = World()
    intent = dataclasses.replace(world.add(tenant=T1), credential_ref=f"d:{T2}:cred-1")
    out = write_offline(world.trusted(T2), intent, world.ports())
    assert out.detail == "CONNECTOR_UNKNOWN"
    assert adapter_of(world, intent, T1).sends == []


def test_other_tenants_credential_is_refused_first() -> None:
    world = World()
    intent = world.add(tenant=T1)
    out = write_offline(world.trusted(T2), intent, world.ports())
    assert out.code == "CREDENTIAL_REF_INVALID"
    assert out.operation_id == ""
    assert adapter_of(world, intent, T1).sends == []
