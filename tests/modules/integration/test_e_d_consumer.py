"""E D consumer adapter (prepared for Codex D b39a76d shape). No DB access.

Labels: OFFLINE checks real E event builders against the D AuditEvent field
contract copied from b39a76d (D is not imported). SYNTHETIC tests use
SYNTHETIC_TEST_FIXTURE_D_CONSUMER doubles; they prove adapter behaviour only,
not D authority. Product wiring keeps the existing default.
"""

from __future__ import annotations

import uuid

import psycopg
import pytest

from ferx.modules.integration.d_consumer import (
    D_PORT_MISSING,
    DAuditRefused,
    DConsumerAuditAppender,
    d_audit_event,
    d_shape_problems,
)
from ferx.modules.integration.runtime_pg import OUTCOME_EVENT, audit_event


def _event() -> dict[str, object]:
    return audit_event(
        tenant=str(uuid.uuid4()),
        actor=str(uuid.uuid4()),
        operation_id=str(uuid.uuid4()),
        idempotency_key=str(uuid.uuid4()),
        event_type=OUTCOME_EVENT,
        result="UNKNOWN",
        reason="RESULT_UNKNOWN",
        parameter_digest="0000000000000000000000000000000000000000000000000000000000000000",
        after_digest=None,
    )


def test_offline_e_audit_event_needs_helper_strip_for_d_shape() -> None:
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


def test_synthetic_e_d_audit_adapter_fails_closed() -> None:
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
