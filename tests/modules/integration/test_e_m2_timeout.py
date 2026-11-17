"""E M2 TIMEOUT: a timeout before the send point sends nothing; after it, the
outcome is unknown. One connector failing never changes a neighbour.
OFFLINE_SYNTHETIC."""

from __future__ import annotations

from ferx.modules.integration.m2 import write_batch_offline, write_offline
from ferx.modules.integration.runtime_pg import ExplicitSyntheticAdapter
from tests.modules.integration.e_m2_world import World, adapter_of


def test_timeout_before_send_point_sends_nothing() -> None:
    world = World()
    intent = world.add(ExplicitSyntheticAdapter(timed_out=True))
    out = write_offline(world.trusted(), intent, world.ports())
    assert (out.code, out.detail) == ("TIMEOUT", "BEFORE_SEND_POINT")
    assert adapter_of(world, intent).sends == []
    assert world.audit.appended == []


def test_isolated_connector_sends_nothing() -> None:
    world = World()
    intent = world.add(ExplicitSyntheticAdapter(isolated=True))
    out = write_offline(world.trusted(), intent, world.ports())
    assert out.code == "DEPENDENCY_ISOLATED"
    assert adapter_of(world, intent).sends == []


def test_timeout_inside_send_is_unknown_with_original_ids() -> None:
    world = World()
    intent = world.add()
    adapter = adapter_of(world, intent)

    def hang(op: str, obj: str, fields: tuple[tuple[str, str], ...]) -> None:
        adapter.sends.append(op)
        raise TimeoutError(obj)

    adapter.send = hang  # type: ignore[method-assign]
    out = write_offline(world.trusted(), intent, world.ports())
    assert (out.code, out.detail) == ("RESULT_UNKNOWN", "SEND_ERROR_AFTER_SEND_POINT")
    assert (out.operation_id, out.idempotency_key) == (
        intent.operation_id,
        intent.idempotency_key,
    )
    assert adapter.sends == [intent.operation_id]
    assert out.business_success is False and out.key_changed is False
    assert world.c.consumed == {}
    assert world.c.unknown == {intent.operation_id: 1}


def test_late_answer_is_discarded_as_unknown() -> None:
    world = World()
    intent = world.add()
    out = write_offline(
        world.trusted(), intent, world.ports(send_budget_ms=100), elapsed_ms=lambda: 101
    )
    assert (out.code, out.detail) == ("RESULT_UNKNOWN", "LATE_ANSWER_DISCARDED")
    assert world.c.consumed == {}


def test_batch_isolates_each_connector() -> None:
    world = World()
    good = world.add()
    slow = world.add(ExplicitSyntheticAdapter(timed_out=True))
    broken = world.add()
    lookup = world.add()
    neighbour = world.add()

    def explode(op: str, obj: str, fields: tuple[tuple[str, str], ...]) -> None:
        raise RuntimeError("connector crashed")

    def bad_revision(obj: str) -> str:
        raise ConnectionError(obj)

    adapter_of(world, broken).send = explode  # type: ignore[method-assign]
    adapter_of(world, lookup).current_revision = bad_revision  # type: ignore[method-assign]
    results = write_batch_offline(
        world.trusted(), [good, slow, broken, lookup, neighbour], world.ports()
    )
    assert [r.code for r in results] == [
        "SIMULATED_READBACK",
        "TIMEOUT",
        "RESULT_UNKNOWN",
        "DEPENDENCY_ISOLATED",
        "SIMULATED_READBACK",
    ]
    assert [r.operation_id for r in results] == [
        i.operation_id for i in (good, slow, broken, lookup, neighbour)
    ]
    assert adapter_of(world, good).sends == [good.operation_id]
    assert adapter_of(world, slow).sends == []
    assert adapter_of(world, lookup).sends == []
    assert adapter_of(world, neighbour).sends == [neighbour.operation_id]
    assert world.c.consumed == {good.operation_id: 1, neighbour.operation_id: 1}


def test_batch_contains_unexpected_item_error() -> None:
    world = World()
    good = world.add()
    results = write_batch_offline(world.trusted(), [object(), good], world.ports())  # type: ignore[list-item]
    assert results[0].code == "DEPENDENCY_ISOLATED"
    assert results[1].code == "SIMULATED_READBACK"
