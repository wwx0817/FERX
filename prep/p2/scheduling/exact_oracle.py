"""FERX-P23-W1-B: Exact Exhaustive Enumeration Oracle for Small Benchmark Instances.

Provides a mathematical ground truth oracle by exhaustively exploring:
1. Valid topological execution sequences respecting precedence constraints.
2. All eligible machine assignment combinations.
3. Evaluates exact Total Weighted Tardiness (TWT).
4. Returns the proven theoretical global optimum.

Used for validating both the baseline and the improved heuristic solver.
"""

from __future__ import annotations

import time

from prep.p2.scheduling.baseline import EarliestDueDateBaseline
from prep.p2.scheduling.models import (
    FeasibilityVerdict,
    Operation,
    Order,
    ScheduledOperation,
    ScheduleMetrics,
    SchedulingInstance,
    SearchTerminationStatus,
)
from prep.p2.scheduling.verifier import IndependentVerifier, compute_metrics


class ExactExhaustiveOracle:
    """Exact branch-and-bound / exhaustive search oracle for small instances."""

    @classmethod
    def solve_exact(
        cls,
        instance: SchedulingInstance,
        max_states: int = 100_000,
        time_limit_seconds: float = 10.0,
    ) -> tuple[
        list[ScheduledOperation] | None,
        FeasibilityVerdict,
        ScheduleMetrics,
        int,
        SearchTerminationStatus,
    ]:
        """Exhaustively searches for the global minimum Total Weighted Tardiness.

        Returns: (best_schedule, verdict, metrics, explored_states, search_status)
        """

        start_time = time.perf_counter()

        # Build op graph
        op_to_order: dict[str, Order] = {}
        all_ops: dict[str, Operation] = {}
        all_preds: dict[str, set[str]] = {}

        for o in instance.orders:
            for op in o.operations:
                op_to_order[op.id] = o
                all_ops[op.id] = op
                all_preds[op.id] = set(op.predecessor_ids)

        total_ops = len(all_ops)
        best_twt: float = float("inf")
        best_makespan: int = int(1e9)
        best_schedule: list[ScheduledOperation] | None = None
        explored_states = 0
        timed_out = False
        hit_max_states = False

        def search_dfs(
            completed_ops: dict[str, int],
            current_schedule: list[ScheduledOperation],
            machine_occupied: dict[str, list[tuple[int, int, str]]],
        ):
            nonlocal best_twt, best_makespan, best_schedule, explored_states, timed_out, hit_max_states

            if time.perf_counter() - start_time > time_limit_seconds:
                timed_out = True
                return

            if explored_states >= max_states:
                hit_max_states = True
                return

            explored_states += 1


            # Base case: all operations scheduled
            if len(completed_ops) == total_ops:
                # Calculate current metrics
                cur_metrics = compute_metrics(instance, current_schedule, 0.0)
                cur_twt = cur_metrics.total_weighted_tardiness
                cur_makespan = cur_metrics.makespan

                if cur_twt < best_twt or (cur_twt == best_twt and cur_makespan < best_makespan):
                    best_twt = cur_twt
                    best_makespan = cur_makespan
                    best_schedule = list(current_schedule)
                return

            # Find ready operations
            ready_ops = [
                op_id for op_id in all_ops
                if op_id not in completed_ops and all_preds[op_id].issubset(completed_ops.keys())
            ]

            # Branch on each ready operation and each eligible machine
            for op_id in ready_ops:
                op = all_ops[op_id]
                order = op_to_order[op_id]

                # Determine earliest allowed start
                earliest_start = order.release_minute
                for p_id in op.predecessor_ids:
                    p_end = completed_ops[p_id]
                    earliest_start = max(earliest_start, p_end)

                for m_id in sorted(op.eligible_minutes.keys()):
                    dur = op.eligible_minutes[m_id]
                    slot = EarliestDueDateBaseline.find_earliest_slot(
                        instance=instance,
                        machine_id=m_id,
                        duration=dur,
                        earliest_allowed_start=earliest_start,
                        machine_occupied_intervals=machine_occupied[m_id],
                        op_family=op.setup_family,
                    )
                    if not slot:
                        continue

                    s_min, e_min = slot

                    # Prune: partial tardiness lower bound
                    # If this op is the last op of its order, we can check if its tardiness exceeds best_twt
                    is_last_op = all(
                        other_op.id in completed_ops or other_op.id == op_id
                        for other_op in order.operations
                    )
                    if is_last_op:
                        op_tardiness = max(0, e_min - order.due_minute)
                        if order.weight * op_tardiness > best_twt:
                            # Prune branch
                            continue

                    # Forward step
                    s_item = ScheduledOperation(
                        job_id=order.id,
                        operation_id=op_id,
                        machine_id=m_id,
                        start_minute=s_min,
                        end_minute=e_min,
                        setup_family=op.setup_family,
                    )

                    completed_ops[op_id] = e_min
                    current_schedule.append(s_item)
                    machine_occupied[m_id].append((s_min, e_min, op.setup_family))

                    search_dfs(completed_ops, current_schedule, machine_occupied)

                    # Backtrack step
                    machine_occupied[m_id].pop()
                    current_schedule.pop()
                    del completed_ops[op_id]

                    if timed_out:
                        return

        initial_completed: dict[str, int] = {}
        initial_schedule: list[ScheduledOperation] = []
        initial_occupied: dict[str, list[tuple[int, int, str]]] = {m.id: [] for m in instance.machines}

        search_dfs(initial_completed, initial_schedule, initial_occupied)

        elapsed_ms = (time.perf_counter() - start_time) * 1000

        search_status = (
            SearchTerminationStatus.TRUNCATED
            if (timed_out or hit_max_states)
            else SearchTerminationStatus.EXHAUSTED
        )

        if best_schedule is not None:
            # Independent verification
            report = IndependentVerifier.verify(instance, best_schedule)
            metrics = compute_metrics(instance, best_schedule, elapsed_ms)
            verdict = FeasibilityVerdict.FEASIBLE if report.is_feasible else FeasibilityVerdict.INFEASIBLE
            return best_schedule, verdict, metrics, explored_states, search_status
        else:
            verdict = FeasibilityVerdict.TIMEOUT if timed_out else FeasibilityVerdict.INFEASIBLE
            empty_metrics = compute_metrics(instance, [], elapsed_ms)
            return None, verdict, empty_metrics, explored_states, search_status
