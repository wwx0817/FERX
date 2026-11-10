"""Unit tests for the Reproducible Improved Scheduling Solver."""

from prep.p2.scheduling.fixtures.benchmark_cases import get_fixed_hold_instance
from prep.p2.scheduling.fixtures.w1_shop_01 import get_w1_shop_01_instance
from prep.p2.scheduling.models import FeasibilityVerdict
from prep.p2.scheduling.solver import ImprovedLocalSearchSolver
from prep.p2.scheduling.verifier import IndependentVerifier


def test_improved_solver_reproducibility():
    instance = get_fixed_hold_instance()

    # Seed 42 run 1
    solver1 = ImprovedLocalSearchSolver(seed=42, time_limit_seconds=2.0, max_iterations=50)
    cand1 = solver1.solve(instance)

    # Seed 42 run 2
    solver2 = ImprovedLocalSearchSolver(seed=42, time_limit_seconds=2.0, max_iterations=50)
    cand2 = solver2.solve(instance)

    assert cand1.feasibility_report.is_feasible is True
    assert cand2.feasibility_report.is_feasible is True

    # Check identical metrics
    assert cand1.metrics.total_weighted_tardiness == cand2.metrics.total_weighted_tardiness
    assert cand1.metrics.makespan == cand2.metrics.makespan

    # Check identical schedule
    serialized1 = [s.model_dump() for s in cand1.schedule]
    serialized2 = [s.model_dump() for s in cand2.schedule]
    assert serialized1 == serialized2


def test_improved_solver_on_w1_shop_01():
    instance = get_w1_shop_01_instance()
    solver = ImprovedLocalSearchSolver(seed=42, time_limit_seconds=2.0)
    cand = solver.solve(instance)

    assert cand.feasibility_report.is_feasible is True
    assert cand.feasibility_report.verdict == FeasibilityVerdict.FEASIBLE
    assert cand.metrics.total_weighted_tardiness == 0.0

    # Ensure Independent Verifier agrees
    report = IndependentVerifier.verify(instance, cand.schedule)
    assert report.is_feasible is True


def test_improved_solver_timeout_handling():
    instance = get_fixed_hold_instance()
    # Very short time limit
    solver = ImprovedLocalSearchSolver(seed=42, time_limit_seconds=0.001, max_iterations=5000)
    cand = solver.solve(instance)

    # Must return a valid structure without crashing
    assert cand.diff_from_baseline is not None
    assert cand.diff_from_baseline.get("timed_out") is True
    # If a schedule was returned, it must be independently feasible
    if cand.schedule:
        assert cand.feasibility_report.is_feasible is True
