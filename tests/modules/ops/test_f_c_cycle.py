"""SYNTHETIC tests for the prepared F view of a C claim cycle (no DB, no C code).

The readers here are SYNTHETIC_TEST_FIXTURE doubles shaped like Cursor's local
08d78a0 ``read_cycle``; they are not C code and not C evidence.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from ferx.modules.ops.c_cycle import observe_c_cycle


@dataclass(frozen=True)
class _View:
    operation_id: uuid.UUID
    state: str
    approval_state: str
    claim_state: str
    intent_state: str
    lease_epoch: int | None
    handling: str | None


class _Reader:
    def __init__(self, view: object | None = None, fail: bool = False) -> None:
        self.view, self.fail, self.calls = view, fail, 0

    def read_cycle(
        self, *, tenant_id: uuid.UUID, operation_id: uuid.UUID
    ) -> object | None:
        self.calls += 1
        if self.fail:
            raise RuntimeError("down")
        return self.view


T, O = str(uuid.uuid4()), str(uuid.uuid4())


def test_synthetic_c_cycle_unwired_is_not_checked() -> None:
    """SYNTHETIC: product default (no reader) stays NOT_CHECKED, never UP."""

    assert observe_c_cycle(None, tenant_id=T, operation_id=O)["status"] == "NOT_CHECKED"
    assert (
        observe_c_cycle(object(), tenant_id=T, operation_id=O)["status"]
        == "NOT_CHECKED"
    )


def test_synthetic_c_cycle_failures_are_unavailable() -> None:
    """SYNTHETIC: bad ids, reader error, missing or malformed view are UNAVAILABLE."""

    reader = _Reader()
    assert (
        observe_c_cycle(reader, tenant_id="x", operation_id=O)["reason"]
        == "VALIDATION_FAILED"
    )
    assert reader.calls == 0
    assert (
        observe_c_cycle(_Reader(fail=True), tenant_id=T, operation_id=O)["status"]
        == "UNAVAILABLE"
    )
    assert (
        observe_c_cycle(_Reader(None), tenant_id=T, operation_id=O)["reason"]
        == "C_OPERATION_NOT_FOUND"
    )
    bad = _View(uuid.UUID(O), "CLAIMED", "APPROVED", "CLAIMED", "PERSISTED", True, None)
    assert (
        observe_c_cycle(_Reader(bad), tenant_id=T, operation_id=O)["reason"]
        == "C_CYCLE_UNREADABLE"
    )


def test_synthetic_c_cycle_redacted_and_unknown_is_degraded() -> None:
    """SYNTHETIC: only cycle states are exposed; UNKNOWN / NEEDS_HUMAN is DEGRADED."""

    live = _View(uuid.UUID(O), "CLAIMED", "APPROVED", "CLAIMED", "PERSISTED", 1, None)
    seen = observe_c_cycle(_Reader(live), tenant_id=T, operation_id=O)
    assert seen["status"] == "UP"
    assert seen["cycle"] == {
        "state": "CLAIMED",
        "approval_state": "APPROVED",
        "claim_state": "CLAIMED",
        "intent_state": "PERSISTED",
        "handling": None,
        "lease_epoch": 1,
    }
    lost = _View(
        uuid.UUID(O), "UNKNOWN", "APPROVED", "CLAIMED", "UNKNOWN", 1, "NEEDS_HUMAN"
    )
    assert (
        observe_c_cycle(_Reader(lost), tenant_id=T, operation_id=O)["status"]
        == "DEGRADED"
    )
