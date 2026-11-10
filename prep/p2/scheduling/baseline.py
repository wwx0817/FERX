"""FERX-P23-W1-B: Deterministic Earliest Due Date (EDD) List Scheduling Baseline.

Principles:
- Fully deterministic: 0 stochastic components, fixed tie-breaking rules.
- Jobs ordered by (due_minute, job_id).
- Ready operations scheduled greedily onto eligible machines with the earliest feasible completion time.
- Strict constraint enforcement: precedence, release time, machine working calendar, downtime avoidance,
  single-machine non-overlapping, and setup requirements.
- Returns explicit FeasibilityVerdict (FEASIBLE / INFEASIBLE).
"""

from __future__ import annotations

import time

from prep.p2.scheduling.models import (
    FeasibilityVerdict,
    Operation,
    Order,
    ScheduledOperation,
    ScheduleMetrics,
    SchedulingInstance,
)
from prep.p2.scheduling.verifier import IndependentVerifier, compute_metrics


class EarliestDueDateBaseline:
    """Deterministic EDD List Scheduling Baseline Solver."""

    @classmethod
    def find_earliest_slot(
        cls,
        instance: SchedulingInstance,
        machine_id: str,
        duration: int,
        earliest_allowed_start: int,
        machine_occupied_intervals: list[tuple[int, int, str]],  # (start, end, family)
        op_family: str,
    ) -> tuple[int, int] | None:
        """Finds the earliest [start, end) interval for machine_id satisfying:

        1. start >= earliest_allowed_start
        2. end = start + duration
        3. Inside working_windows of machine
        4. No overlap with downtime of machine
        5. No overlap with previously scheduled operations on machine (including setup time)
        """
        mach = instance.get_machine(machine_id)
        if not mach or not mach.working_windows:
            return None

        # Build list of blocked intervals on this machine:
        # - Downtimes: [d_s, d_e)
        # - Machine operations (with required setup gaps): [op_s, op_e)
        # Sort working windows
        working_windows = sorted(mach.working_windows, key=lambda x: x[0])
        max_time_horizon = max(w[1] for w in working_windows) if working_windows else 0

        # We step time forward to find the earliest valid start
        t = max(0, earliest_allowed_start)

        while t + duration <= max_time_horizon:
            # Check 1: Is t within any working window?
            current_window = None
            for w_s, w_e in working_windows:
                if t >= w_s and t < w_e:
                    current_window = (w_s, w_e)
                    break
                elif t < w_s:
                    # t is before next window, advance t to window start
                    t = w_s
                    current_window = (w_s, w_e)
                    break

            if not current_window:
                # Past all working windows
                break

            w_s, w_e = current_window
            if t + duration > w_e:
                # Cannot fit in this window, advance to next window
                next_w = [w for w in working_windows if w[0] > t]
                if not next_w:
                    break
                t = next_w[0][0]
                continue

            # Check 2: Downtime collision
            downtime_hit = None
            for d_s, d_e in mach.downtime:
                if max(t, d_s) < min(t + duration, d_e):
                    downtime_hit = (d_s, d_e)
                    break

            if downtime_hit:
                # Advance t past this downtime
                t = downtime_hit[1]
                continue

            # Check 3: Overlap with previously scheduled operations on this machine
            conflict = False
            for op_s, op_e, prev_family in machine_occupied_intervals:
                # Required setup time if coming after an operation with different family
                required_setup_before = 0
                if t >= op_e and prev_family != op_family:
                    required_setup_before = instance.setup.different_family_minutes

                # If candidate is before op_s, need setup if next has different family
                required_setup_after = 0
                if t + duration <= op_s and prev_family != op_family:
                    required_setup_after = instance.setup.different_family_minutes

                # Check if [t, t + duration) overlaps with [op_s - required_setup_after, op_e + required_setup_before)
                eff_start = op_s - required_setup_after
                eff_end = op_e + required_setup_before

                if max(t, eff_start) < min(t + duration, eff_end):
                    # Collision! Advance t to eff_end
                    t = eff_end
                    conflict = True
                    break

            if not conflict:
                # Found valid slot!
                return t, t + duration

        return None

    @classmethod
    def solve(cls, instance: SchedulingInstance) -> tuple[list[ScheduledOperation], FeasibilityVerdict, ScheduleMetrics]:
        start_time = time.perf_counter()

        # Track completed operations: op_id -> end_minute
        completed_ops: dict[str, int] = {}
        # Track scheduled operations
        schedule: list[ScheduledOperation] = []
        # Track machine busy intervals: machine_id -> list of (start, end, family)
        machine_occupied: dict[str, list[tuple[int, int, str]]] = {m.id: [] for m in instance.machines}

        # Map all ops and dependencies
        op_to_order: dict[str, Order] = {}
        all_ops: dict[str, Operation] = {}
        remaining_preds: dict[str, set[str]] = {}

        for order in instance.orders:
            for op in order.operations:
                op_to_order[op.id] = order
                all_ops[op.id] = op
                remaining_preds[op.id] = set(op.predecessor_ids)

        total_ops_count = len(all_ops)

        # Loop until all operations are scheduled or no progress can be made
        while len(completed_ops) < total_ops_count:
            # 1. Identify ready operations (all predecessors in completed_ops)
            ready_op_ids = [
                op_id for op_id, preds in remaining_preds.items()
                if op_id not in completed_ops and len(preds) == 0
            ]

            if not ready_op_ids:
                # Deadlock or unsatisfied dependencies
                elapsed_ms = (time.perf_counter() - start_time) * 1000
                metrics = compute_metrics(instance, schedule, elapsed_ms)
                return schedule, FeasibilityVerdict.INFEASIBLE, metrics

            # 2. Sort ready operations by EDD rule:
            # Primary: Order due_minute
            # Tie-break 1: Order ID
            # Tie-break 2: Operation ID
            def edd_sort_key(op_id: str):
                order = op_to_order[op_id]
                return (order.due_minute, order.id, op_id)

            ready_op_ids.sort(key=edd_sort_key)

            # Pick the top priority ready operation
            selected_op_id = ready_op_ids[0]
            op = all_ops[selected_op_id]
            order = op_to_order[selected_op_id]

            # Earliest allowed start by release time and predecessors
            earliest_allowed_start = order.release_minute
            for pred_id in op.predecessor_ids:
                pred_end = completed_ops[pred_id]
                earliest_allowed_start = max(earliest_allowed_start, pred_end)

            # Evaluate each eligible machine (sorted by machine ID for determinism)
            best_candidate: tuple[str, int, int] | None = None  # (machine_id, start, end)

            for m_id in sorted(op.eligible_minutes.keys()):
                dur = op.eligible_minutes[m_id]
                slot = cls.find_earliest_slot(
                    instance=instance,
                    machine_id=m_id,
                    duration=dur,
                    earliest_allowed_start=earliest_allowed_start,
                    machine_occupied_intervals=machine_occupied[m_id],
                    op_family=op.setup_family,
                )
                if slot:
                    s_min, e_min = slot
                    if best_candidate is None:
                        best_candidate = (m_id, s_min, e_min)
                    else:
                        # Choose machine with earliest completion time e_min
                        # Tie-break 1: earliest start time s_min
                        # Tie-break 2: machine_id lexicographical
                        if e_min < best_candidate[2] or e_min == best_candidate[2] and (
                            s_min < best_candidate[1]
                            or (s_min == best_candidate[1] and m_id < best_candidate[0])
                        ):
                            best_candidate = (m_id, s_min, e_min)

            if best_candidate is None:
                # No feasible slot could be found on any eligible machine
                elapsed_ms = (time.perf_counter() - start_time) * 1000
                metrics = compute_metrics(instance, schedule, elapsed_ms)
                return schedule, FeasibilityVerdict.INFEASIBLE, metrics

            # Commit the best candidate
            chosen_m_id, chosen_s, chosen_e = best_candidate
            scheduled_item = ScheduledOperation(
                job_id=order.id,
                operation_id=selected_op_id,
                machine_id=chosen_m_id,
                start_minute=chosen_s,
                end_minute=chosen_e,
                setup_family=op.setup_family,
            )
            schedule.append(scheduled_item)
            machine_occupied[chosen_m_id].append((chosen_s, chosen_e, op.setup_family))
            completed_ops[selected_op_id] = chosen_e

            # Update remaining predecessors for remaining ops
            for preds in remaining_preds.values():
                if selected_op_id in preds:
                    preds.remove(selected_op_id)

        # Independent feasibility check to guarantee hard constraint compliance
        report = IndependentVerifier.verify(instance, schedule)
        elapsed_ms = (time.perf_counter() - start_time) * 1000
        metrics = compute_metrics(instance, schedule, elapsed_ms)

        verdict = FeasibilityVerdict.FEASIBLE if report.is_feasible else FeasibilityVerdict.INFEASIBLE
        return schedule, verdict, metrics
