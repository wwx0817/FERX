"""FERX-P23-W1-B: End-to-End Scheduling Pipeline and Candidate Generator.

Provides the primary callable interface for:
- Line A (Adapter / Workflow Approval Engine)
- Line C (Web UI diff & preview consumer)
- Line Review (Independent offline test harness)
"""

from __future__ import annotations

import json
from pathlib import Path

from prep.p2.scheduling.baseline import EarliestDueDateBaseline
from prep.p2.scheduling.exact_oracle import ExactExhaustiveOracle
from prep.p2.scheduling.fixtures.w1_shop_01 import get_w1_shop_01_instance
from prep.p2.scheduling.models import (
    FeasibilityVerdict,
    OptimalityStatus,
    ScheduleCandidate,
    SchedulingInstance,
    SearchTerminationStatus,
)
from prep.p2.scheduling.solver import ImprovedLocalSearchSolver
from prep.p2.scheduling.verifier import IndependentVerifier, compute_metrics


def run_rescheduling_pipeline(
    instance: SchedulingInstance,
    seed: int = 42,
    time_limit_seconds: float = 3.0,
    run_exact_oracle_if_small: bool = True,
) -> ScheduleCandidate:
    """Primary pipeline entrypoint.

    Executes both Baseline and Improved solver, independently verifies feasibility,
    compares metrics, and produces the complete candidate package.
    """
    # 1. Run Baseline
    base_schedule, _, _ = EarliestDueDateBaseline.solve(instance)

    # 2. Run Improved Solver
    solver = ImprovedLocalSearchSolver(seed=seed, time_limit_seconds=time_limit_seconds)
    candidate = solver.solve(instance, baseline_schedule=base_schedule)

    # Publish the schedule's own feasibility and TWT. A stored objective is not evidence.
    stored_twt = candidate.metrics.total_weighted_tardiness
    candidate.feasibility_report = IndependentVerifier.verify(instance, candidate.schedule)
    candidate.metrics = compute_metrics(instance, candidate.schedule, candidate.metrics.solve_time_ms)
    metrics_consistent = stored_twt == candidate.metrics.total_weighted_tardiness
    if not metrics_consistent:
        candidate.explanation += (
            f" [Stored TWT {stored_twt} disagreed with schedule TWT {candidate.metrics.total_weighted_tardiness}; "
            "published metrics use the schedule, and an optimality proof is not granted from the inconsistent package.]"
        )
    if not candidate.feasibility_report.is_feasible:
        candidate.optimality = OptimalityStatus.NOT_APPLICABLE

    # 3. If instance is small (operations <= 8), verify against Exact Oracle
    total_ops = sum(len(o.operations) for o in instance.orders)
    if run_exact_oracle_if_small and total_ops <= 8:
        exact_sched, exact_verdict, exact_metrics, states, search_status = ExactExhaustiveOracle.solve_exact(
            instance, time_limit_seconds=2.0
        )
        candidate_can_be_proven = candidate.feasibility_report.is_feasible and bool(candidate.schedule)
        if exact_verdict == FeasibilityVerdict.FEASIBLE and exact_sched is not None:
            if not candidate_can_be_proven:
                candidate.optimality = OptimalityStatus.NOT_APPLICABLE
                candidate.explanation += (
                    " [Exact Oracle found a feasible schedule, but this candidate is empty or infeasible."
                    " A default objective of 0 does not win an optimality proof.]"
                )
            elif not metrics_consistent:
                candidate.explanation += (
                    " [Optimality was not upgraded because the stored objective did not match the schedule.]"
                )
            elif candidate.metrics.total_weighted_tardiness <= exact_metrics.total_weighted_tardiness:
                if search_status == SearchTerminationStatus.EXHAUSTED:
                    candidate.optimality = OptimalityStatus.PROVEN_OPTIMAL
                    candidate.explanation += f" [Verified by Exact Oracle: Proven global optimum in {states} states]."
                else:
                    candidate.optimality = OptimalityStatus.HEURISTIC_INCUMBENT
                    candidate.explanation += (
                        f" [Exact Oracle search truncated in {states} states; matches incumbent minimum TWT {exact_metrics.total_weighted_tardiness}]."
                    )
            else:
                candidate.explanation += (
                    f" [Exact Oracle found lower TWT: {exact_metrics.total_weighted_tardiness} "
                    f"vs heuristic {candidate.metrics.total_weighted_tardiness}.]"
                )

    return candidate


def export_w1_candidate_file(output_path: Path | None = None) -> Path:
    """Runs pipeline on standard W1-SHOP-01 instance and exports candidate JSON."""
    if output_path is None:
        output_path = Path(__file__).parent / "fixtures" / "W1-SHOP-01.candidate.json"

    instance = get_w1_shop_01_instance()
    candidate = run_rescheduling_pipeline(instance)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    with open(output_path, "w", encoding="utf-8") as f:
        json.dump(candidate.model_dump(), f, indent=2, ensure_ascii=False)

    return output_path
