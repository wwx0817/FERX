"""Unit tests for the Deterministic EDD Baseline Solver."""

from prep.p2.scheduling.baseline import EarliestDueDateBaseline
from prep.p2.scheduling.fixtures.benchmark_cases import (
    get_fixed_hold_instance,
    get_small_exact_benchmark_instance,
)
from prep.p2.scheduling.fixtures.w1_shop_01 import get_w1_shop_01_instance
from prep.p2.scheduling.models import FeasibilityVerdict
from prep.p2.scheduling.verifier import IndependentVerifier


def test_edd_baseline_w1_shop_01():
    instance = get_w1_shop_01_instance()
    sched, verdict, metrics = EarliestDueDateBaseline.solve(instance)

    assert verdict == FeasibilityVerdict.FEASIBLE
    assert len(sched) == 3

    # Independent check
    report = IndependentVerifier.verify(instance, sched)
    assert report.is_feasible is True

    # Check metrics
    # J1 due=90, J2 due=95
    # Should avoid M1 downtime [30, 90)
    assert metrics.total_weighted_tardiness == 0.0
    assert metrics.tardy_jobs_count == 0

    # Ensure operations do not touch M1 downtime [30, 90)
    for s_op in sched:
        if s_op.machine_id == "M1":
            assert s_op.end_minute <= 30 or s_op.start_minute >= 90


def test_edd_baseline_determinism():
    instance = get_fixed_hold_instance()
    # Run 5 times, ensure schedules are byte-by-byte identical
    first_sched, first_verdict, first_metrics = EarliestDueDateBaseline.solve(instance)
    assert first_verdict == FeasibilityVerdict.FEASIBLE

    first_serialized = [s.model_dump() for s in first_sched]

    for _ in range(4):
        run_sched, run_verdict, run_metrics = EarliestDueDateBaseline.solve(instance)
        assert run_verdict == first_verdict
        assert [s.model_dump() for s in run_sched] == first_serialized
        assert run_metrics.total_weighted_tardiness == first_metrics.total_weighted_tardiness
        assert run_metrics.makespan == first_metrics.makespan


def test_edd_baseline_on_small_benchmark():
    instance = get_small_exact_benchmark_instance()
    sched, verdict, metrics = EarliestDueDateBaseline.solve(instance)

    assert verdict == FeasibilityVerdict.FEASIBLE
    report = IndependentVerifier.verify(instance, sched)
    assert report.is_feasible is True
    assert metrics.makespan > 0
