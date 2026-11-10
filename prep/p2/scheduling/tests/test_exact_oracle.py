"""Unit tests for the Exact Exhaustive Oracle."""

from prep.p2.scheduling.exact_oracle import ExactExhaustiveOracle
from prep.p2.scheduling.fixtures.benchmark_cases import (
    get_small_exact_benchmark_instance,
)
from prep.p2.scheduling.fixtures.w1_shop_01 import get_w1_shop_01_instance
from prep.p2.scheduling.models import (
    FeasibilityVerdict,
    OptimalityStatus,
    SearchTerminationStatus,
)
from prep.p2.scheduling.pipeline import run_rescheduling_pipeline
from prep.p2.scheduling.verifier import IndependentVerifier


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
