"""E M2 REPLAY/AUTH boundaries the sequential tests do not reach.

E-M2-CONCURRENT-SAMEKEY-01: two real threads with the same tenant, original
operation id and key, both reading an empty trail, send at most once.
E-M2-LATE-AUTHORITY-01: an authority change while the attempt row is being
recorded (expiry, G disabled, D deny, C revoked) means zero sends.
OFFLINE_SYNTHETIC: fake D/G/C/audit ports only, no database or network."""

from __future__ import annotations

import concurrent.futures
import threading
from collections.abc import Callable
from dataclasses import replace
from datetime import timedelta

import pytest

from ferx.modules.integration.c_gateway import CONSUMED
from ferx.modules.integration.m2 import (
    AuditRecord,
    RuntimeWrite,
    reconcile_offline,
    write_offline,
)
from ferx.modules.integration.runtime_pg import (
    ATTEMPT_EVENT,
    OUTCOME_EVENT,
    WriteIntent,
)
from tests.modules.integration.e_m2_world import T1, T2, World, adapter_of

ROUNDS = 25


def _kinds(world: World, tenant: str, op: str) -> list[str]:
    return [r.event_type for r in world.audit.trail(tenant, op)]


def _race(
    world: World, intents: list[tuple[str, WriteIntent]], *, every_call: bool
) -> list[RuntimeWrite]:
    """Run the writes in real threads; every caller's first trail read (or
    every read, as in the GT probe) returns its snapshot and then waits for
    the others, so all of them see the same empty trail."""

    barrier = threading.Barrier(len(intents))
    seen = threading.local()
    original = world.audit.trail

    def synchronised(tenant: str, op: str) -> tuple[AuditRecord, ...]:
        snapshot = original(tenant, op)
        if every_call or not getattr(seen, "done", False):
            seen.done = True
            barrier.wait(timeout=5)
        return snapshot

    world.audit.trail = synchronised  # type: ignore[method-assign]
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(intents)) as pool:
        futures = [
            pool.submit(write_offline, world.trusted(tenant), intent, world.ports())
            for tenant, intent in intents
        ]
        outs = [f.result(timeout=10) for f in futures]
    world.audit.trail = original  # type: ignore[method-assign]
    return outs


@pytest.mark.parametrize("every_call", [True, False])
def test_two_threads_same_key_send_and_consume_at_most_once(every_call: bool) -> None:
    for _ in range(ROUNDS):
        world = World()
        intent = world.add()
        outs = _race(world, [(T1, intent), (T1, intent)], every_call=every_call)
        codes = sorted((o.code, o.detail) for o in outs)
        assert codes == [
            ("RESULT_UNKNOWN", "CONCURRENT_ATTEMPT_RECONCILE_FIRST"),
            ("SIMULATED_READBACK", None),
        ]
        assert adapter_of(world, intent).sends == [intent.operation_id]
        assert world.c.consumed == {intent.operation_id: 1}
        assert world.c.unknown == {}
        kinds = _kinds(world, T1, intent.operation_id)
        # Both attempts stay recorded as they happened; one outcome only.
        assert kinds.count(ATTEMPT_EVENT) == 2
        assert kinds.count(OUTCOME_EVENT) == 1
        loser = next(o for o in outs if o.code == "RESULT_UNKNOWN")
        assert loser.synthetic_adapter_called is False
        assert loser.authorization_consumed is False
        assert len(loser.audit_refs) == 1


def test_three_threads_same_key_still_send_once() -> None:
    for _ in range(ROUNDS):
        world = World()
        intent = world.add()
        outs = _race(world, [(T1, intent)] * 3, every_call=False)
        assert [o.code for o in outs].count("SIMULATED_READBACK") == 1
        assert len(adapter_of(world, intent).sends) == 1
        assert world.c.consumed == {intent.operation_id: 1}


def test_same_key_race_then_replays_never_resend() -> None:
    world = World()
    intent = world.add()
    _race(world, [(T1, intent), (T1, intent)], every_call=True)
    for _ in range(5):
        again = write_offline(world.trusted(), intent, world.ports())
        assert (again.code, again.detail) == (
            "RESULT_UNKNOWN",
            "PRIOR_ATTEMPT_RECONCILE_FIRST",
        )
    assert len(adapter_of(world, intent).sends) == 1
    recon = reconcile_offline(
        world.trusted(),
        connector_id=intent.connector_id,
        object_ref=intent.object_ref,
        operation_id=intent.operation_id,
        idempotency_key=intent.idempotency_key,
        ports=world.ports(),
    )
    assert recon.code == "SIMULATED_READBACK"
    assert len(adapter_of(world, intent).sends) == 1


def test_same_operation_different_key_race_is_a_conflict_not_a_second_send() -> None:
    for _ in range(ROUNDS):
        world = World()
        first = world.add()
        other = replace(first, idempotency_key="44444444-4444-4444-8444-444444444444")
        outs = _race(world, [(T1, first), (T1, other)], every_call=False)
        assert len(adapter_of(world, first).sends) <= 1
        assert sum(world.c.consumed.values()) <= 1
        assert all(
            o.code
            in {"SIMULATED_READBACK", "IDEMPOTENCY_CONFLICT", "APPROVAL_REQUIRED"}
            for o in outs
        )


def test_two_tenants_same_operation_and_key_race_send_once_each() -> None:
    for _ in range(ROUNDS):
        world = World()
        a = world.add(tenant=T1)
        b = world.add(
            tenant=T2,
            connector_id=a.connector_id,
            operation_id=a.operation_id,
            key=a.idempotency_key,
        )
        b = replace(b, credential_ref=f"d:{T2}:cred-1")
        outs = _race(world, [(T1, a), (T2, b)], every_call=True)
        assert [o.code for o in outs] == ["SIMULATED_READBACK", "SIMULATED_READBACK"]
        assert adapter_of(world, a, T1).sends == [a.operation_id]
        assert adapter_of(world, b, T2).sends == [b.operation_id]
        assert _kinds(world, T1, a.operation_id) == [ATTEMPT_EVENT, OUTCOME_EVENT]
        assert _kinds(world, T2, b.operation_id) == [ATTEMPT_EVENT, OUTCOME_EVENT]


def test_attempt_not_read_back_sends_nothing() -> None:
    """A trail port that returns rows without the event id cannot prove the
    order: fail closed, zero sends."""

    world = World()
    intent = world.add()
    original = world.audit.trail

    def without_refs(tenant: str, op: str) -> tuple[AuditRecord, ...]:
        return tuple(replace(r, event_ref="") for r in original(tenant, op))

    world.audit.trail = without_refs  # type: ignore[method-assign]
    out = write_offline(world.trusted(), intent, world.ports())
    assert (out.code, out.detail) == ("RESULT_UNKNOWN", "ATTEMPT_NOT_READ_BACK")
    assert adapter_of(world, intent).sends == []
    assert world.c.total_transitions() == 0


def _late(world: World, intent: WriteIntent, change: Callable[[], None]) -> None:
    original = world.audit.append

    def append(tenant: str, event: dict[str, object]) -> str:
        ref = original(tenant, event)
        if event["event_type"] == ATTEMPT_EVENT:
            change()
        return ref

    world.audit.append = append  # type: ignore[method-assign]


def _revoke(world: World, intent: WriteIntent) -> None:
    key = (T1, intent.operation_id)
    world.c.views[key] = replace(world.c.views[key], approval_state="REVOKED")


def _advance(world: World, minutes: int) -> None:
    world.now += timedelta(minutes=minutes)


LATE = {
    "expiry": (
        lambda w, i: _advance(w, 10),
        ("APPROVAL_REQUIRED", "C_APPROVAL_EXPIRED;NOT_SENT_AFTER_ATTEMPT_AUDIT"),
    ),
    "G_disabled": (
        lambda w, i: w.switch.__setitem__(T1, "DISABLED"),
        ("MODULE_DISABLED", "MODULE_DISABLED;NOT_SENT_AFTER_ATTEMPT_AUDIT"),
    ),
    "G_config_missing": (
        lambda w, i: w.configured.__setitem__((T1, i.connector_id), False),
        ("CONFIG_MISSING", "CONFIG_MISSING;NOT_SENT_AFTER_ATTEMPT_AUDIT"),
    ),
    "D_denied": (
        lambda w, i: w.decisions.__setitem__((T1, i.connector_id), "DENY"),
        ("OBJECT_FORBIDDEN", "D_NO_EXACT_GRANT;NOT_SENT_AFTER_ATTEMPT_AUDIT"),
    ),
    "D_unknown": (
        lambda w, i: w.decisions.__setitem__((T1, i.connector_id), None),
        ("APPROVAL_REQUIRED", "D_IDENTITY_INVALID;NOT_SENT_AFTER_ATTEMPT_AUDIT"),
    ),
    "C_revoked": (
        _revoke,
        ("APPROVAL_REQUIRED", "C_APPROVAL_INVALID;NOT_SENT_AFTER_ATTEMPT_AUDIT"),
    ),
}


@pytest.mark.parametrize("name", sorted(LATE))
def test_authority_change_after_attempt_audit_sends_nothing(name: str) -> None:
    change, expected = LATE[name]
    world = World()
    intent = world.add()
    _late(world, intent, lambda: change(world, intent))
    out = write_offline(world.trusted(), intent, world.ports())
    assert (out.code, out.detail) == expected
    assert out.code != "SIMULATED_READBACK" and out.code != "SUCCEEDED"
    assert adapter_of(world, intent).sends == []
    assert out.synthetic_adapter_called is False
    assert out.authorization_consumed is False
    assert world.c.total_transitions() == 0
    # The attempt row is kept as it happened, plus a NOT_SENT outcome row.
    assert _kinds(world, T1, intent.operation_id) == [ATTEMPT_EVENT, OUTCOME_EVENT]
    assert world.audit.trail(T1, intent.operation_id)[-1].reason == (
        "NOT_SENT_AUTHORITY_CHANGED"
    )
    assert len(out.audit_refs) == 2


def test_lease_expiry_alone_after_attempt_audit_sends_nothing() -> None:
    world = World()
    intent = world.add(lease_expires_at=World().now + timedelta(minutes=1))
    _late(world, intent, lambda: _advance(world, 2))
    out = write_offline(world.trusted(), intent, world.ports())
    assert (out.code, out.detail) == (
        "APPROVAL_REQUIRED",
        "C_LEASE_EXPIRED;NOT_SENT_AFTER_ATTEMPT_AUDIT",
    )
    assert adapter_of(world, intent).sends == []
    assert world.c.total_transitions() == 0


def test_late_refusal_is_never_resent_under_the_same_key() -> None:
    world = World()
    intent = world.add()
    _late(world, intent, lambda: _revoke(world, intent))
    write_offline(world.trusted(), intent, world.ports())
    # Authority comes back; the same key still never sends.
    key = (T1, intent.operation_id)
    world.c.views[key] = replace(world.c.views[key], approval_state="APPROVED")
    for _ in range(3):
        again = write_offline(world.trusted(), intent, world.ports())
        assert (again.code, again.detail) == (
            "RESULT_UNKNOWN",
            "PRIOR_ATTEMPT_RECONCILE_FIRST",
        )
    assert adapter_of(world, intent).sends == []
    recon = reconcile_offline(
        world.trusted(),
        connector_id=intent.connector_id,
        object_ref=intent.object_ref,
        operation_id=intent.operation_id,
        idempotency_key=intent.idempotency_key,
        ports=world.ports(),
    )
    assert recon.code == "RESULT_UNKNOWN"
    assert recon.detail == "NO_READBACK;LAST_RECORDED:NOT_SENT_AUTHORITY_CHANGED"
    assert adapter_of(world, intent).sends == []
    assert world.c.total_transitions() == 0


def test_late_refusal_with_outcome_audit_down_still_sends_nothing() -> None:
    world = World()
    intent = world.add()
    world.audit.fail_on.add(OUTCOME_EVENT)
    _late(world, intent, lambda: world.switch.__setitem__(T1, "DISABLED"))
    out = write_offline(world.trusted(), intent, world.ports())
    assert out.code == "MODULE_DISABLED"
    assert adapter_of(world, intent).sends == []
    assert len(out.audit_refs) == 1
    assert world.c.total_transitions() == 0


def test_no_late_change_still_sends_once() -> None:
    """Positive control for the hook: an unchanged authority sends once."""

    world = World()
    intent = world.add()
    _late(world, intent, lambda: None)
    out = write_offline(world.trusted(), intent, world.ports())
    assert out.code == "SIMULATED_READBACK"
    assert (out.c_transition, out.authorization_consumed) == (CONSUMED, True)
    assert adapter_of(world, intent).sends == [intent.operation_id]
