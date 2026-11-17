"""E M2 UNKNOWN: a result lost after the send keeps the original operation id
and key, is held unknown and is never blindly retried. OFFLINE_SYNTHETIC."""

from __future__ import annotations

import dataclasses

from ferx.modules.integration.m2 import write_offline
from ferx.modules.integration.runtime_pg import ATTEMPT_EVENT, OUTCOME_EVENT
from ferx.modules.integration.runtime_pg import ExplicitSyntheticAdapter as Adapter
from tests.modules.integration.e_m2_world import T1, World, adapter_of, cid


def test_lost_result_is_unknown_and_never_resent() -> None:
    world = World()
    intent = world.add(Adapter(mode="LOSE"))
    adapter = adapter_of(world, intent)
    first = write_offline(world.trusted(), intent, world.ports())
    assert (first.code, first.detail) == ("RESULT_UNKNOWN", "RESULT_LOST_AFTER_SEND")
    assert (first.operation_id, first.idempotency_key) == (
        intent.operation_id,
        intent.idempotency_key,
    )
    assert first.synthetic_adapter_called is True
    assert first.new_operation_created is False and first.key_changed is False
    assert world.c.unknown == {intent.operation_id: 1}
    assert world.c.consumed == {}
    for _ in range(3):
        again = write_offline(world.trusted(), intent, world.ports())
        assert (again.code, again.detail) == (
            "RESULT_UNKNOWN",
            "PRIOR_ATTEMPT_RECONCILE_FIRST",
        )
    assert adapter.sends == [intent.operation_id]
    assert world.c.unknown == {intent.operation_id: 1}
    assert world.audit.appended == [(T1, ATTEMPT_EVENT), (T1, OUTCOME_EVENT)]


def test_new_key_for_same_operation_is_conflict() -> None:
    world = World()
    intent = world.add(Adapter(mode="LOSE"))
    write_offline(world.trusted(), intent, world.ports())
    other = dataclasses.replace(intent, idempotency_key=cid())
    out = write_offline(world.trusted(), other, world.ports())
    assert out.code == "IDEMPOTENCY_CONFLICT"
    assert adapter_of(world, intent).sends == [intent.operation_id]


def test_changed_payload_for_same_operation_is_conflict() -> None:
    world = World()
    intent = world.add(Adapter(mode="LOSE"))
    write_offline(world.trusted(), intent, world.ports())
    other = dataclasses.replace(intent, payload_fields=(("status", "cancelled"),))
    assert write_offline(world.trusted(), other, world.ports()).code == (
        "IDEMPOTENCY_CONFLICT"
    )


def test_outcome_audit_failure_holds_unknown() -> None:
    world = World()
    intent = world.add()
    world.audit.fail_on.add(OUTCOME_EVENT)
    out = write_offline(world.trusted(), intent, world.ports())
    assert (out.code, out.detail) == ("RESULT_UNKNOWN", "OUTCOME_AUDIT_UNAVAILABLE")
    assert out.authorization_consumed is False
    assert world.c.consumed == {}
    assert world.c.unknown == {intent.operation_id: 1}


def test_missing_readback_is_unknown() -> None:
    world = World()
    intent = world.add(Adapter(mode="NO_READBACK"))
    out = write_offline(world.trusted(), intent, world.ports())
    assert (out.code, out.detail) == ("RESULT_UNKNOWN", "NO_READBACK")


def test_readback_error_is_unknown() -> None:
    world = World()
    intent = world.add()
    adapter = adapter_of(world, intent)

    def broken(obj: str) -> tuple[int | None, tuple[tuple[str, str], ...] | None]:
        raise OSError(obj)

    adapter.read_back = broken  # type: ignore[method-assign]
    out = write_offline(world.trusted(), intent, world.ports())
    assert (out.code, out.detail) == ("RESULT_UNKNOWN", "READBACK_ERROR")
