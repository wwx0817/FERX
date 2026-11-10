"""Unit tests for negative cases and failure semantics.

Verifies:
1. W1-SHOP-01-NO-MACHINE (empty working windows) returns INFEASIBLE.
2. Full downtime blackout returns INFEASIBLE.
3. Dataset missing critical fields is rejected by RealDatasetBacktestAdapter.
4. Hard constraints are never relaxed to force pseudo-feasibility.
"""

from prep.p2.scheduling.baseline import EarliestDueDateBaseline
from prep.p2.scheduling.fixtures.benchmark_cases import RealDatasetBacktestAdapter
from prep.p2.scheduling.fixtures.w1_shop_01 import (
    get_w1_shop_01_all_downtime_instance,
    get_w1_shop_01_no_machine_instance,
)
from prep.p2.scheduling.models import FeasibilityVerdict
from prep.p2.scheduling.pipeline import run_rescheduling_pipeline
from prep.p2.scheduling.solver import ImprovedLocalSearchSolver


def test_negative_no_machine_available():
    instance = get_w1_shop_01_no_machine_instance()

    # 1. Baseline must return INFEASIBLE
    _base_sched, base_verdict, _base_metrics = EarliestDueDateBaseline.solve(instance)
    assert base_verdict == FeasibilityVerdict.INFEASIBLE

    # 2. Solver must return INFEASIBLE without relaxing constraints
    solver = ImprovedLocalSearchSolver(seed=42)
    cand = solver.solve(instance)
    assert cand.feasibility_report.is_feasible is False
    assert cand.feasibility_report.verdict == FeasibilityVerdict.INFEASIBLE

    # 3. Pipeline candidate output
    pipeline_cand = run_rescheduling_pipeline(instance)
    assert pipeline_cand.feasibility_report.is_feasible is False
    assert pipeline_cand.feasibility_report.verdict == FeasibilityVerdict.INFEASIBLE


def test_negative_all_downtime_blackout():
    instance = get_w1_shop_01_all_downtime_instance()

    cand = run_rescheduling_pipeline(instance)
    assert cand.feasibility_report.is_feasible is False
    assert cand.feasibility_report.verdict == FeasibilityVerdict.INFEASIBLE


def test_negative_missing_fields_in_dataset_adapter():
    # Empty payload
    ok, reasons = RealDatasetBacktestAdapter.is_dataset_applicable({})
    assert ok is False
    assert any("Missing top-level fields" in r for r in reasons)

    # Missing orders
    bad_payload = {
        "tenant_id": "T1",
        "scenario_id": "SC1",
        "machines": [{"id": "M1"}],
        "orders": [],
    }
    ok, reasons = RealDatasetBacktestAdapter.is_dataset_applicable(bad_payload)
    assert ok is False
    assert any("0 orders" in r for r in reasons)
