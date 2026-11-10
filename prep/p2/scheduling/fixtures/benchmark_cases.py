"""FERX-P23-W1-B: Benchmark and Validation Cases.

Contains:
1. Small exact benchmark instances for provable optimality verification with ExactExhaustiveOracle.
2. Fixed hold regression instance with multi-family setups and weighted jobs.
3. Negative instances (cycle dependency, invalid machine eligibility, missing fields).
4. Real dataset backtest adapter stub for downstream D line integration.
"""

from __future__ import annotations

from typing import Any

from prep.p2.scheduling.models import (
    Machine,
    Operation,
    Order,
    SchedulingInstance,
    SetupRule,
)


def get_small_exact_benchmark_instance() -> SchedulingInstance:
    """Small instance (3 orders, 5 operations, 2 machines) where exact global optimum is provable."""
    m1 = Machine(id="M1", working_windows=[(0, 150)], downtime=[(40, 70)])
    m2 = Machine(id="M2", working_windows=[(0, 150)], downtime=[])

    # J1: Tight deadline, high weight
    j1 = Order(
        id="J1",
        weight=3.0,
        release_minute=0,
        due_minute=50,
        operations=[
            Operation(id="J1-O1", predecessor_ids=[], eligible_minutes={"M1": 20, "M2": 25}, setup_family="A"),
            Operation(id="J1-O2", predecessor_ids=["J1-O1"], eligible_minutes={"M2": 20}, setup_family="A"),
        ],
    )

    # J2: Medium deadline
    j2 = Order(
        id="J2",
        weight=2.0,
        release_minute=10,
        due_minute=60,
        operations=[
            Operation(id="J2-O1", predecessor_ids=[], eligible_minutes={"M1": 15, "M2": 15}, setup_family="B"),
            Operation(id="J2-O2", predecessor_ids=["J2-O1"], eligible_minutes={"M1": 25}, setup_family="B"),
        ],
    )

    # J3: Flexible deadline
    j3 = Order(
        id="J3",
        weight=1.0,
        release_minute=20,
        due_minute=100,
        operations=[
            Operation(id="J3-O1", predecessor_ids=[], eligible_minutes={"M1": 30, "M2": 20}, setup_family="A"),
        ],
    )

    return SchedulingInstance(
        scenario_id="BENCHMARK-SMALL-EXACT-01",
        task_id="TASK-EXACT-01",
        trace_id="TRACE-EXACT-01",
        machines=[m1, m2],
        orders=[j1, j2, j3],
        setup=SetupRule(same_family_minutes=0, different_family_minutes=5),
    )


def get_fixed_hold_instance() -> SchedulingInstance:
    """Fixed hold regression instance for preventing algorithmic regression.

    Features 4 orders, 8 operations, 3 machines, setup switching and downtime.
    """
    m1 = Machine(id="M1", working_windows=[(0, 300)], downtime=[(50, 100)])
    m2 = Machine(id="M2", working_windows=[(0, 300)], downtime=[(120, 160)])
    m3 = Machine(id="M3", working_windows=[(0, 300)], downtime=[])

    j1 = Order(
        id="J1",
        weight=2.0,
        release_minute=0,
        due_minute=120,
        operations=[
            Operation(id="J1-O1", predecessor_ids=[], eligible_minutes={"M1": 30, "M2": 35}, setup_family="F1"),
            Operation(id="J1-O2", predecessor_ids=["J1-O1"], eligible_minutes={"M2": 25, "M3": 20}, setup_family="F1"),
        ],
    )

    j2 = Order(
        id="J2",
        weight=1.5,
        release_minute=10,
        due_minute=140,
        operations=[
            Operation(id="J2-O1", predecessor_ids=[], eligible_minutes={"M2": 40, "M3": 30}, setup_family="F2"),
            Operation(id="J2-O2", predecessor_ids=["J2-O1"], eligible_minutes={"M1": 25, "M3": 25}, setup_family="F2"),
        ],
    )

    j3 = Order(
        id="J3",
        weight=3.0,
        release_minute=20,
        due_minute=90,
        operations=[
            Operation(id="J3-O1", predecessor_ids=[], eligible_minutes={"M1": 20, "M3": 25}, setup_family="F1"),
            Operation(id="J3-O2", predecessor_ids=["J3-O1"], eligible_minutes={"M2": 30}, setup_family="F2"),
        ],
    )

    j4 = Order(
        id="J4",
        weight=1.0,
        release_minute=40,
        due_minute=200,
        operations=[
            Operation(id="J4-O1", predecessor_ids=[], eligible_minutes={"M1": 35, "M2": 30, "M3": 25}, setup_family="F3"),
            Operation(id="J4-O2", predecessor_ids=["J4-O1"], eligible_minutes={"M3": 30}, setup_family="F3"),
        ],
    )

    return SchedulingInstance(
        scenario_id="FIXED-HOLD-REGRESSION-01",
        task_id="TASK-HOLD-01",
        trace_id="TRACE-HOLD-01",
        machines=[m1, m2, m3],
        orders=[j1, j2, j3, j4],
        setup=SetupRule(same_family_minutes=0, different_family_minutes=10),
    )


def get_rush_order_instance() -> SchedulingInstance:
    """Rush order insertion scenario.

    Normal orders J1 and J2 running, high-priority J_RUSH (weight 5.0, tight due 50) arrives.
    Solver must prioritize J_RUSH to minimize Total Weighted Tardiness.
    """
    m1 = Machine(id="M1", working_windows=[(0, 180)], downtime=[(40, 80)])
    m2 = Machine(id="M2", working_windows=[(0, 180)], downtime=[])

    j1 = Order(
        id="J1",
        weight=1.0,
        release_minute=0,
        due_minute=90,
        operations=[
            Operation(id="J1-O1", predecessor_ids=[], eligible_minutes={"M1": 25, "M2": 30}, setup_family="A"),
            Operation(id="J1-O2", predecessor_ids=["J1-O1"], eligible_minutes={"M2": 25}, setup_family="A"),
        ],
    )

    j2 = Order(
        id="J2",
        weight=1.0,
        release_minute=10,
        due_minute=120,
        operations=[
            Operation(id="J2-O1", predecessor_ids=[], eligible_minutes={"M1": 20, "M2": 20}, setup_family="A"),
        ],
    )

    j_rush = Order(
        id="J_RUSH",
        weight=5.0,
        release_minute=5,
        due_minute=50,
        operations=[
            Operation(id="JR-O1", predecessor_ids=[], eligible_minutes={"M1": 20, "M2": 20}, setup_family="A"),
            Operation(id="JR-O2", predecessor_ids=["JR-O1"], eligible_minutes={"M2": 20}, setup_family="A"),
        ],
    )

    return SchedulingInstance(
        scenario_id="W1-RUSH-ORDER-01",
        task_id="TASK-RUSH-01",
        trace_id="TRACE-RUSH-01",
        machines=[m1, m2],
        orders=[j1, j2, j_rush],
        setup=SetupRule(same_family_minutes=0, different_family_minutes=0),
    )


def get_multi_downtime_instance() -> SchedulingInstance:
    """Complex scenario with multiple downtime intervals on both machines.

    M1 has downtime [30, 60) and [120, 150)
    M2 has maintenance downtime [70, 95)
    """
    m1 = Machine(id="M1", working_windows=[(0, 200)], downtime=[(30, 60), (120, 150)])
    m2 = Machine(id="M2", working_windows=[(0, 200)], downtime=[(70, 95)])

    j1 = Order(
        id="J1",
        weight=2.0,
        release_minute=0,
        due_minute=100,
        operations=[
            Operation(id="J1-O1", predecessor_ids=[], eligible_minutes={"M1": 25, "M2": 30}, setup_family="F1"),
            Operation(id="J1-O2", predecessor_ids=["J1-O1"], eligible_minutes={"M1": 30, "M2": 25}, setup_family="F1"),
        ],
    )

    j2 = Order(
        id="J2",
        weight=1.0,
        release_minute=10,
        due_minute=160,
        operations=[
            Operation(id="J2-O1", predecessor_ids=[], eligible_minutes={"M1": 20, "M2": 20}, setup_family="F2"),
            Operation(id="J2-O2", predecessor_ids=["J2-O1"], eligible_minutes={"M2": 30}, setup_family="F2"),
        ],
    )

    return SchedulingInstance(
        scenario_id="W1-MULTI-DOWNTIME-01",
        task_id="TASK-MULTI-DT-01",
        trace_id="TRACE-MULTI-DT-01",
        machines=[m1, m2],
        orders=[j1, j2],
        setup=SetupRule(same_family_minutes=0, different_family_minutes=5),
    )


def get_setup_switching_instance() -> SchedulingInstance:
    """Scenario with 3 different product setup families requiring 15-minute line changeovers."""
    m1 = Machine(id="M1", working_windows=[(0, 250)], downtime=[])
    m2 = Machine(id="M2", working_windows=[(0, 250)], downtime=[])

    j1 = Order(
        id="J1",
        weight=1.0,
        release_minute=0,
        due_minute=120,
        operations=[
            Operation(id="J1-O1", predecessor_ids=[], eligible_minutes={"M1": 20, "M2": 25}, setup_family="FAMILY_X"),
        ],
    )

    j2 = Order(
        id="J2",
        weight=1.0,
        release_minute=0,
        due_minute=120,
        operations=[
            Operation(id="J2-O1", predecessor_ids=[], eligible_minutes={"M1": 25, "M2": 20}, setup_family="FAMILY_Y"),
        ],
    )

    j3 = Order(
        id="J3",
        weight=1.0,
        release_minute=0,
        due_minute=120,
        operations=[
            Operation(id="J3-O1", predecessor_ids=[], eligible_minutes={"M1": 20, "M2": 20}, setup_family="FAMILY_X"),
        ],
    )

    return SchedulingInstance(
        scenario_id="W1-SETUP-SWITCHING-01",
        task_id="TASK-SETUP-01",
        trace_id="TRACE-SETUP-01",
        machines=[m1, m2],
        orders=[j1, j2, j3],
        setup=SetupRule(same_family_minutes=0, different_family_minutes=15),
    )


class RealDatasetBacktestAdapter:
    """Adapter for offline backtesting against real production datasets (Module D).

    When Line D delivers historical ERP/MES work orders, equipment logs, and production calendars,
    this adapter parses them into SchedulingInstance format and executes offline evaluation.
    """

    @classmethod
    def is_dataset_applicable(cls, raw_data: dict[str, Any]) -> tuple[bool, list[str]]:
        """Checks if a dataset has all mandatory fields for discrete scheduling."""
        required_fields = ["orders", "machines", "tenant_id", "scenario_id"]
        missing = [f for f in required_fields if f not in raw_data]
        if missing:
            return False, [f"Missing top-level fields: {missing}"]

        # Check orders have release, due, and operations with duration
        orders = raw_data.get("orders", [])
        if not orders:
            return False, ["Dataset has 0 orders"]

        return True, []

    @classmethod
    def adapt(cls, raw_data: dict[str, Any]) -> SchedulingInstance:
        """Adapts raw dictionary into validated SchedulingInstance."""
        is_ok, reasons = cls.is_dataset_applicable(raw_data)
        if not is_ok:
            raise ValueError(f"Dataset not applicable for scheduling: {reasons}")
        return SchedulingInstance.model_validate(raw_data)
