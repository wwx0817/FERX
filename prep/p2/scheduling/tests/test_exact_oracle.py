"""Unit tests for the Exact Exhaustive Oracle."""

from prep.p2.scheduling.exact_oracle import ExactExhaustiveOracle
from prep.p2.scheduling.fixtures.benchmark_cases import (
    get_small_exact_benchmark_instance,
)
from prep.p2.scheduling.fixtures.w1_shop_01 import get_w1_shop_01_instance
from prep.p2.scheduling.models import (
    FeasibilityVerdict,
    Machine,
    Operation,
    OptimalityStatus,
    Order,
    SchedulingInstance,
    SearchTerminationStatus,
)
from prep.p2.scheduling.pipeline import run_rescheduling_pipeline
from prep.p2.scheduling.solver import ImprovedLocalSearchSolver
from prep.p2.scheduling.verifier import IndependentVerifier, compute_metrics


def test_exact_oracle_w1_shop_01():
    instance = get_w1_shop_01_instance()
    sched, verdict, metrics, states, search_status = ExactExhaustiveOracle.solve_exact(instance)

    assert verdict == FeasibilityVerdict.FEASIBLE
    assert sched is not None
    assert states > 0
    assert metrics.total_weighted_tardiness == 0.0
    assert search_status == SearchTerminationStatus.EXHAUSTED

    report = IndependentVerifier.verify(instance, sched)
    assert report.is_feasible is True


def test_exact_oracle_small_benchmark():
    instance = get_small_exact_benchmark_instance()
    sched, verdict, _metrics, states, search_status = ExactExhaustiveOracle.solve_exact(instance)

    assert verdict == FeasibilityVerdict.FEASIBLE
    assert sched is not None
    assert states > 0
    assert search_status == SearchTerminationStatus.EXHAUSTED

    report = IndependentVerifier.verify(instance, sched)
    assert report.is_feasible is True


def test_exact_oracle_timeout():
    instance = get_small_exact_benchmark_instance()
    # Force timeout with 0.0000001 seconds
    _sched, verdict, _metrics, _states, _status = ExactExhaustiveOracle.solve_exact(
        instance, time_limit_seconds=0.000001
    )
    # Either found partial before check or returned TIMEOUT
    assert verdict in [FeasibilityVerdict.TIMEOUT, FeasibilityVerdict.FEASIBLE]


def test_exact_oracle_truncated_not_proven_optimal(monkeypatch):
    """B-02 Regression: Truncated search due to max_states must report TRUNCATED and not claim PROVEN_OPTIMAL."""
    instance = get_w1_shop_01_instance()

    # Artificially limit states to 1
    _sched, _verdict, _metrics, _states, search_status = ExactExhaustiveOracle.solve_exact(
        instance, max_states=1
    )
    assert search_status == SearchTerminationStatus.TRUNCATED

    # When exact oracle is truncated in pipeline, candidate optimality must be HEURISTIC_INCUMBENT, not PROVEN_OPTIMAL
    orig_solve_exact = ExactExhaustiveOracle.solve_exact

    def mock_truncated_solve(*args, **kwargs):
        sched_res, v_res, m_res, st_res, _ = orig_solve_exact(*args, **kwargs)
        return sched_res, v_res, m_res, st_res, SearchTerminationStatus.TRUNCATED

    monkeypatch.setattr(ExactExhaustiveOracle, "solve_exact", mock_truncated_solve)
    cand_truncated = run_rescheduling_pipeline(instance, time_limit_seconds=1.0)
    assert cand_truncated.optimality == OptimalityStatus.HEURISTIC_INCUMBENT
    assert "truncated" in cand_truncated.explanation.lower()


def test_empty_infeasible_candidate_is_not_proven_optimal(monkeypatch):
    """An empty infeasible candidate with default TWT 0 must not beat a feasible oracle."""
    instance = get_small_exact_benchmark_instance()
    real_solve = ImprovedLocalSearchSolver.solve

    def fake_solve(self, instance, baseline_schedule=None):
        candidate = real_solve(self, instance, baseline_schedule)
        candidate.schedule = []
        candidate.metrics.total_weighted_tardiness = 0.0
        candidate.feasibility_report.is_feasible = False
        candidate.feasibility_report.verdict = FeasibilityVerdict.INFEASIBLE
        candidate.optimality = OptimalityStatus.NOT_APPLICABLE
        return candidate

    monkeypatch.setattr(ImprovedLocalSearchSolver, "solve", fake_solve)
    candidate = run_rescheduling_pipeline(instance, time_limit_seconds=1.0)
    assert candidate.feasibility_report.is_feasible is False
    assert candidate.schedule == []
    assert candidate.optimality == OptimalityStatus.NOT_APPLICABLE
    assert OptimalityStatus.PROVEN_OPTIMAL.value not in candidate.explanation


def test_nonzero_twt_optimal_label_requires_feasible_exhausted_search():
    """A positive-TWT instance is proven only when the candidate itself is feasible and search is exhausted."""
    instance = SchedulingInstance(
        scenario_id="SYN-NONZERO-TWT",
        task_id="SYN-NONZERO-TWT",
        trace_id="SYN-NONZERO-TWT",
        machines=[Machine(id="M1", working_windows=[(0, 100)])],
        orders=[
            Order(
                id="J1",
                weight=1.0,
                release_minute=0,
                due_minute=10,
                operations=[Operation(id="J1-O1", eligible_minutes={"M1": 20}, setup_family="A")],
            )
        ],
    )
    sched, verdict, metrics, _states, search_status = ExactExhaustiveOracle.solve_exact(instance)
    assert verdict == FeasibilityVerdict.FEASIBLE
    assert search_status == SearchTerminationStatus.EXHAUSTED
    assert metrics.total_weighted_tardiness == 10.0
    assert sched is not None

    candidate = run_rescheduling_pipeline(instance, time_limit_seconds=1.0)
    assert candidate.optimality == OptimalityStatus.PROVEN_OPTIMAL
    assert candidate.feasibility_report.is_feasible is True
    assert candidate.schedule
    assert candidate.metrics.total_weighted_tardiness == 10.0


def test_proof_uses_recomputed_twt_not_stored_zero(monkeypatch):
    """A feasible later window is TWT 40. Stored TWT 0 must not be certified optimal."""
    instance = SchedulingInstance(
        scenario_id="SYN-STALE-TWT",
        task_id="SYN-STALE-TWT",
        trace_id="SYN-STALE-TWT",
        machines=[Machine(id="M1", working_windows=[(0, 100)])],
        orders=[
            Order(
                id="J1",
                weight=1.0,
                release_minute=0,
                due_minute=10,
                operations=[Operation(id="J1-O1", eligible_minutes={"M1": 20}, setup_family="A")],
            )
        ],
    )
    real_solve = ImprovedLocalSearchSolver.solve

    def later_window_with_stored_zero(self, instance, baseline_schedule=None):
        candidate = real_solve(self, instance, baseline_schedule)
        candidate.schedule[0].start_minute = 30
        candidate.schedule[0].end_minute = 50
        candidate.feasibility_report = IndependentVerifier.verify(instance, candidate.schedule)
        candidate.metrics = compute_metrics(instance, candidate.schedule, 0.0)
        candidate.metrics.total_weighted_tardiness = 0.0
        candidate.optimality = OptimalityStatus.BASELINE_ONLY
        return candidate

    monkeypatch.setattr(ImprovedLocalSearchSolver, "solve", later_window_with_stored_zero)
    candidate = run_rescheduling_pipeline(instance, time_limit_seconds=1.0)
    recomputed = compute_metrics(instance, candidate.schedule, 0.0).total_weighted_tardiness
    assert candidate.schedule[0].start_minute == 30
    assert candidate.schedule[0].end_minute == 50
    assert candidate.feasibility_report.is_feasible is True
    assert recomputed == 40.0
    assert candidate.metrics.total_weighted_tardiness == 40.0
    assert candidate.optimality != OptimalityStatus.PROVEN_OPTIMAL
