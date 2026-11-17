"""L D consumer adapter (prepared for Codex D b39a76d shape). No DB access.

Labels: OFFLINE checks real L event builders against the D AuditEvent field
contract copied from b39a76d (D is not imported). SYNTHETIC tests use
SYNTHETIC_TEST_FIXTURE_D_CONSUMER doubles; they prove adapter behaviour only,
not D authority. Product wiring keeps the existing default.
"""

from __future__ import annotations

import uuid

import psycopg
import pytest

from ferx.modules.instances.d_consumer import (
    D_DECISION_SOURCE,
    D_PORT_MISSING,
    DAuditRefused,
    DConsumerAuditAppender,
    DConsumerPermissionAdapter,
    d_audit_event,
    d_shape_problems,
)
from ferx.modules.instances.runtime_publish import (
    PUBLISH_ACTION,
    PermissionDecision,
    audit_event,
)


def _event() -> dict[str, object]:
    return audit_event(
        str(uuid.uuid4()),
        str(uuid.uuid4()),
        str(uuid.uuid4()),
        "CREATED",
        "0000000000000000000000000000000000000000000000000000000000000000",
        None,
        "1111111111111111111111111111111111111111111111111111111111111111",
    )


def test_offline_l_audit_event_needs_helper_strip_for_d_shape() -> None:
    raw = _event()
    assert "_occurred_at" in raw
    assert d_shape_problems(raw) == ("FIELDS:_occurred_at",)
    public = d_audit_event(raw)
    assert d_shape_problems(public) == ()
    assert set(public) == set(raw) - {"_occurred_at"}


class _Bound:
    """SYNTHETIC_TEST_FIXTURE_D_CONSUMER; records what D would receive."""

    def __init__(
        self, reply: object = "audit-ref", fail: Exception | None = None
    ) -> None:
        self.reply, self.fail = reply, fail
        self.seen: list[tuple[object, dict[str, object]]] = []

    def append(self, transaction: object, event: object) -> object:
        assert isinstance(event, dict)
        self.seen.append((transaction, event))
        if self.fail is not None:
            raise self.fail
        return self.reply


def test_synthetic_l_d_audit_adapter_fails_closed() -> None:
    assert issubclass(DAuditRefused, psycopg.Error)
    cursor = object()
    missing = DConsumerAuditAppender(None)
    assert not missing.available()
    with pytest.raises(DAuditRefused, match=D_PORT_MISSING):
        missing.append(cursor, _event())

    bound = _Bound()
    adapter = DConsumerAuditAppender(bound)
    assert adapter.available() and adapter.append(cursor, _event()) == "audit-ref"
    assert bound.seen[0][0] is cursor
    assert not any(key.startswith("_") for key in bound.seen[0][1])

    bad = {**_event(), "result": "SUCCEEDED"}
    with pytest.raises(DAuditRefused, match="D_AUDIT_SHAPE:RESULT"):
        adapter.append(cursor, bad)
    assert len(bound.seen) == 1

    with pytest.raises(DAuditRefused, match="D_AUDIT_REFUSED"):
        DConsumerAuditAppender(
            _Bound(fail=ValueError("audit principal changed"))
        ).append(cursor, _event())
    for reply in (None, "", 7):
        with pytest.raises(DAuditRefused, match="D_AUDIT_RECEIPT_INVALID"):
            DConsumerAuditAppender(_Bound(reply=reply)).append(cursor, _event())
    passthrough = psycopg.errors.InsufficientPrivilege("synthetic")
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        DConsumerAuditAppender(_Bound(fail=passthrough)).append(cursor, _event())


class _Decision:
    """SYNTHETIC_TEST_FIXTURE_D_CONSUMER decision, b39a76d ConsumerDecision shape."""

    def __init__(self, **kw: object) -> None:
        self.__dict__.update(kw)


class _Decider:
    """SYNTHETIC_TEST_FIXTURE_D_CONSUMER; returns a preset decision."""

    def __init__(self, result: object = None, fail: bool = False) -> None:
        self.result, self.fail = result, fail
        self.calls: list[tuple[object, ...]] = []

    def decide(self, action, resource_ref, fields, *, tenant_id, principal_id):  # type: ignore[no-untyped-def]
        self.calls.append(
            (action, resource_ref, tuple(fields), tenant_id, principal_id)
        )
        if self.fail:
            raise RuntimeError("provider down")
        return self.result


def test_synthetic_l_d_permission_adapter_maps_only_exact_allow() -> None:
    tenant, principal = str(uuid.uuid4()), str(uuid.uuid4())
    action, ref = PUBLISH_ACTION, f"l.instance_profile:{tenant}"
    good = {
        "decision": "ALLOW",
        "source": D_DECISION_SOURCE,
        "runtime_authorization": False,
        "tenant_id": uuid.UUID(tenant),
        "principal_id": uuid.UUID(principal),
        "action": action,
        "resource_ref": ref,
        "identity_revision": 3,
        "policy_revision": 5,
    }
    decider = _Decider(_Decision(**good))
    port = DConsumerPermissionAdapter(decider, ("instance_profile",))
    assert port.available()
    decided = port.decide(tenant, principal, action, ref)
    assert decided == PermissionDecision(
        "ALLOW", tenant, principal, action, 3, 5, D_DECISION_SOURCE
    )
    assert decider.calls == [
        (action, ref, ("instance_profile",), uuid.UUID(tenant), uuid.UUID(principal))
    ]
    for change in (
        {"decision": "DENY"},
        {"decision": "UNAVAILABLE"},
        {"runtime_authorization": True},
        {"source": "SYNTHETIC_TEST_FIXTURE_PERMISSION"},
        {"tenant_id": uuid.uuid4()},
        {"principal_id": uuid.uuid4()},
        {"action": "l.instance_profile.read"},
        {"resource_ref": "l.instance_profile:other"},
        {"identity_revision": None},
        {"policy_revision": "5"},
    ):
        port = DConsumerPermissionAdapter(
            _Decider(_Decision(**{**good, **change})), ("instance_profile",)
        )
        assert port.decide(tenant, principal, action, ref) is None, change
    assert (
        DConsumerPermissionAdapter(_Decider(fail=True), ("instance_profile",)).decide(
            tenant, principal, action, ref
        )
        is None
    )
    assert (
        DConsumerPermissionAdapter(decider, ("instance_profile",)).decide(
            "not-a-uuid", principal, action, ref
        )
        is None
    )
    assert not DConsumerPermissionAdapter(decider, ()).available()
    assert not DConsumerPermissionAdapter(decider, ("Bad Field",)).available()
    assert not DConsumerPermissionAdapter(None, ("instance_profile",)).available()
