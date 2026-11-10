"""Unit tests for scheduling data models and schema validation."""

import pytest
from pydantic import ValidationError

from prep.p2.scheduling.models import (
    Machine,
    Operation,
    Order,
    SchedulingInstance,
)


def test_machine_interval_availability():
    m = Machine(id="M1", working_windows=[(0, 100)], downtime=[(30, 50)])

    # Valid slots
    ok, err = m.is_available(0, 20)
    assert ok is True
    assert err is None

    ok, err = m.is_available(50, 80)
    assert ok is True
    assert err is None

    # Overlaps with downtime [30, 50)
    # [25, 35) overlaps
    ok, err = m.is_available(25, 35)
    assert ok is False
    assert "overlaps with downtime" in err

    # [30, 50) exact hit
    ok, err = m.is_available(30, 50)
    assert ok is False

    # [45, 55) overlaps
    ok, err = m.is_available(45, 55)
    assert ok is False

    # Border touches: [20, 30) touches 30 at end -> [20, 30) does NOT overlap [30, 50)
    ok, err = m.is_available(20, 30)
    assert ok is True

    # Border touches: [50, 60) touches 50 at start -> [50, 60) does NOT overlap [30, 50)
    ok, err = m.is_available(50, 60)
    assert ok is True

    # Outside working window: [90, 110)
    ok, err = m.is_available(90, 110)
    assert ok is False
    assert "outside working windows" in err


def test_invalid_machine_intervals():
    with pytest.raises(ValidationError):
        Machine(id="M1", working_windows=[(100, 50)])  # start > end

    with pytest.raises(ValidationError):
        Machine(id="M1", working_windows=[(-10, 50)])  # negative start


def test_invalid_operation_durations():
    with pytest.raises(ValidationError):
        Operation(id="O1", eligible_minutes={"M1": 0})  # duration <= 0

    with pytest.raises(ValidationError):
        Operation(id="O1", eligible_minutes={})  # empty eligible machines


def test_order_precedence_cycle_or_unknown():
    # Unknown predecessor
    with pytest.raises(ValidationError):
        Order(
            id="J1",
            due_minute=100,
            operations=[
                Operation(id="O1", predecessor_ids=["NON_EXISTENT"], eligible_minutes={"M1": 10})
            ],
        )

    # due_minute < release_minute
    with pytest.raises(ValidationError):
        Order(
            id="J1",
            release_minute=50,
            due_minute=40,
            operations=[Operation(id="O1", eligible_minutes={"M1": 10})],
        )


def test_instance_duplicate_and_missing_checks():
    m1 = Machine(id="M1", working_windows=[(0, 100)])
    m2 = Machine(id="M1", working_windows=[(0, 100)])  # Duplicate machine ID

    with pytest.raises(ValidationError):
        SchedulingInstance(
            scenario_id="TEST",
            task_id="T1",
            trace_id="TR1",
            machines=[m1, m2],
            orders=[],
        )

    # Reference undefined machine in operation
    with pytest.raises(ValidationError):
        SchedulingInstance(
            scenario_id="TEST",
            task_id="T1",
            trace_id="TR1",
            machines=[m1],
            orders=[
                Order(
                    id="J1",
                    due_minute=100,
                    operations=[
                        Operation(id="O1", eligible_minutes={"M_UNDEFINED": 10})
                    ],
                )
            ],
        )
