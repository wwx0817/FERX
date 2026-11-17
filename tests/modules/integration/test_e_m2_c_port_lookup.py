"""E M2 GPT E-M2-AFTER-SEND-PORT-LOOKUP-01: after the send, a C port whose
method binding cannot even be read must not turn the result into an exception
or a not-sent DEPENDENCY_ISOLATED label. Original GT counterexample
(docs/派工包/P1-M2-I与E-T04验收-20261018/probe_C4_after_send.py) plus
variants. OFFLINE_SYNTHETIC."""

from __future__ import annotations

import pytest

from ferx.modules.integration.m2 import write_batch_offline, write_offline
from ferx.modules.integration.runtime_pg import ExplicitSyntheticAdapter as Adapter
from ferx.modules.integration.runtime_pg import RuntimeWrite, WriteIntent
from tests.modules.integration.e_m2_world import World, adapter_of


class CPortLookupUnavailable:
    """GT original: reading either method binding raises."""

    @property
    def consume(self) -> object:
        raise ConnectionError("synthetic C consume binding unavailable")

    @property
    def mark_unknown(self) -> object:
        raise ConnectionError("synthetic C unknown binding unavailable")


def _run(mode: str, world: World, intent: WriteIntent, **ports: object) -> RuntimeWrite:
    wiring = world.ports(c_transitions=CPortLookupUnavailable(), **ports)
    if mode == "single":
        return write_offline(world.trusted(), intent, wiring)
    return write_batch_offline(world.trusted(), [intent], wiring)[0]


def _assert_after_send(out: RuntimeWrite, world: World, intent: WriteIntent) -> None:
    assert (out.code, out.detail) == (
        "RESULT_UNKNOWN",
        "UNEXPECTED_ERROR_AFTER_SEND_POINT",
    )
    assert (out.operation_id, out.idempotency_key) == (
        intent.operation_id,
        intent.idempotency_key,
    )
    assert out.synthetic_adapter_called is True
    assert out.authorization_consumed is False
    assert out.c_transition == "C_TRANSITION_FAILED"
    assert adapter_of(world, intent).sends == [intent.operation_id]


@pytest.mark.parametrize("mode", ["single", "batch"])
def test_gt_original_counterexample(mode: str) -> None:
    world = World()
    intent = world.add()
    out = _run(mode, world, intent)
    _assert_after_send(out, world, intent)


@pytest.mark.parametrize("mode", ["single", "batch"])
def test_lost_result_with_unreadable_c_port_stays_unknown(mode: str) -> None:
    world = World()
    intent = world.add(Adapter(mode="LOSE"))
    out = _run(mode, world, intent)
    _assert_after_send(out, world, intent)


@pytest.mark.parametrize("mode", ["single", "batch"])
def test_outcome_audit_failure_with_unreadable_c_port_stays_unknown(mode: str) -> None:
    world = World()
    intent = world.add()
    world.audit.fail_on.add("e.write.outcome")
    out = _run(mode, world, intent)
    _assert_after_send(out, world, intent)


@pytest.mark.parametrize("mode", ["single", "batch"])
def test_after_send_error_plus_unreadable_c_port_stays_unknown(mode: str) -> None:
    world = World()
    intent = world.add()

    class _Opaque:
        pass

    adapter_of(world, intent).read_back = lambda obj: (200, (("s", _Opaque()),))  # type: ignore[method-assign,assignment]
    out = _run(mode, world, intent)
    _assert_after_send(out, world, intent)


def test_never_resent_and_neighbour_isolated() -> None:
    world = World()
    intent = world.add()
    neighbour = world.add()
    results = write_batch_offline(
        world.trusted(),
        [intent, neighbour],
        world.ports(c_transitions=CPortLookupUnavailable()),
    )
    assert [r.code for r in results] == ["RESULT_UNKNOWN", "RESULT_UNKNOWN"]
    assert all(r.synthetic_adapter_called for r in results)
    assert adapter_of(world, neighbour).sends == [neighbour.operation_id]
    again = write_offline(world.trusted(), intent, world.ports())
    assert (again.code, again.detail) == (
        "RESULT_UNKNOWN",
        "PRIOR_ATTEMPT_RECONCILE_FIRST",
    )
    assert adapter_of(world, intent).sends == [intent.operation_id]


def test_pre_send_refusal_with_unreadable_c_port_still_zero_send() -> None:
    world = World()
    intent = world.add()
    world.decisions[(world.tenant, intent.connector_id)] = "DENY"
    out = _run("batch", world, intent)
    assert out.code == "OBJECT_FORBIDDEN"
    assert out.synthetic_adapter_called is False
    assert adapter_of(world, intent).sends == []
