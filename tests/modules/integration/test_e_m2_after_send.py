"""E M2 DS E-M2-BATCH-LABEL-01: an unexpected error after the send point is
RESULT_UNKNOWN with the original ids, never a not-sent DEPENDENCY_ISOLATED
label, in the single and the batch path. OFFLINE_SYNTHETIC."""

from __future__ import annotations

from ferx.modules.integration.m2 import write_batch_offline, write_offline
from ferx.modules.integration.runtime_pg import ExplicitSyntheticAdapter, WriteIntent
from tests.modules.integration.e_m2_world import World, adapter_of


class _Opaque:
    """A read-back value that cannot be digested (not JSON serialisable)."""


def _poison_readback(world: World, intent: WriteIntent) -> ExplicitSyntheticAdapter:
    adapter = adapter_of(world, intent)
    adapter.read_back = lambda obj: (200, (("status", _Opaque()),))  # type: ignore[method-assign,assignment]
    return adapter


def test_single_write_error_after_send_is_unknown_not_raised() -> None:
    world = World()
    intent = world.add()
    adapter = _poison_readback(world, intent)
    out = write_offline(world.trusted(), intent, world.ports())
    assert (out.code, out.detail) == (
        "RESULT_UNKNOWN",
        "UNEXPECTED_ERROR_AFTER_SEND_POINT",
    )
    assert (out.operation_id, out.idempotency_key) == (
        intent.operation_id,
        intent.idempotency_key,
    )
    assert out.synthetic_adapter_called is True
    assert out.data_origin == "SIMULATED"
    assert out.authorization_consumed is False
    assert adapter.sends == [intent.operation_id]
    assert world.c.consumed == {}
    assert world.c.unknown == {intent.operation_id: 1}


def test_batch_error_after_send_is_unknown_and_neighbour_untouched() -> None:
    world = World()
    poisoned = world.add()
    neighbour = world.add()
    adapter = _poison_readback(world, poisoned)
    results = write_batch_offline(world.trusted(), [poisoned, neighbour], world.ports())
    assert results[0].code == "RESULT_UNKNOWN"
    assert results[0].code != "DEPENDENCY_ISOLATED"
    assert results[0].detail == "UNEXPECTED_ERROR_AFTER_SEND_POINT"
    assert results[0].operation_id == poisoned.operation_id
    assert results[0].synthetic_adapter_called is True
    assert results[1].code == "SIMULATED_READBACK"
    assert adapter.sends == [poisoned.operation_id]
    assert adapter_of(world, neighbour).sends == [neighbour.operation_id]
    assert world.c.consumed == {neighbour.operation_id: 1}
    assert world.c.unknown == {poisoned.operation_id: 1}


def test_after_send_error_is_never_resent() -> None:
    world = World()
    intent = world.add()
    adapter = _poison_readback(world, intent)
    write_batch_offline(world.trusted(), [intent], world.ports())
    again = write_offline(world.trusted(), intent, world.ports())
    assert (again.code, again.detail) == (
        "RESULT_UNKNOWN",
        "PRIOR_ATTEMPT_RECONCILE_FIRST",
    )
    assert adapter.sends == [intent.operation_id]


def test_pre_send_error_in_batch_still_isolated_with_zero_send() -> None:
    world = World()
    broken = world.add()
    neighbour = world.add()

    def bad_revision(obj: str) -> str:
        raise ConnectionError(obj)

    adapter_of(world, broken).current_revision = bad_revision  # type: ignore[method-assign]
    results = write_batch_offline(world.trusted(), [broken, neighbour], world.ports())
    assert results[0].code == "DEPENDENCY_ISOLATED"
    assert results[0].synthetic_adapter_called is False
    assert adapter_of(world, broken).sends == []
    assert results[1].code == "SIMULATED_READBACK"


def test_raising_c_port_after_send_is_not_an_isolation_label() -> None:
    world = World()
    intent = world.add()

    class BrokenC:
        def consume(self, **kw: object) -> str:
            raise RuntimeError("C down")

        def mark_unknown(self, **kw: object) -> None:
            raise RuntimeError("C down")

    results = write_batch_offline(
        world.trusted(), [intent], world.ports(c_transitions=BrokenC())
    )
    assert results[0].code == "SIMULATED_READBACK"
    assert results[0].c_transition == "C_TRANSITION_FAILED"
    assert results[0].authorization_consumed is False
