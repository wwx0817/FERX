"""FERX-P23-W1-B: Independent Feasibility Verifier and Metric Calculator.

This verifier runs independently of any solver logic and checks:
1. V01: Machine Eligibility & Duration Consistency
2. V02: Precedence Constraints
3. V03: Job Release Times
4. V04: Single Machine No-Overlap (Interval disjointness)
5. V05: Machine Working Calendar & Downtime Avoidance
6. V06: Setup Time Between Different Product Families
7. V07: Operation Completeness and Integrity (No missing, no duplicates)
"""

from __future__ import annotations

from prep.p2.scheduling.models import (
    ConstraintRuleId,
    ConstraintViolation,
    FeasibilityReport,
    FeasibilityVerdict,
    Operation,
    Order,
    ScheduledOperation,
    ScheduleMetrics,
    SchedulingInstance,
)


class IndependentVerifier:
    """Independent Feasibility Verifier for Discrete Scheduling."""

    @staticmethod
    def verify(
        instance: SchedulingInstance,
        schedule: list[ScheduledOperation],
    ) -> FeasibilityReport:
        violations: list[ConstraintViolation] = []
        checked_rules = [r.value for r in ConstraintRuleId]

        # 1. Map operations from instance
        instance_ops: dict[str, tuple[Order, Operation]] = {}
        for o in instance.orders:
            for op in o.operations:
                instance_ops[op.id] = (o, op)

        # Track scheduled ops
        scheduled_op_ids: set[str] = set()
        op_schedule_map: dict[str, ScheduledOperation] = {}
        machine_schedules: dict[str, list[ScheduledOperation]] = {m.id: [] for m in instance.machines}

        # Check V07: Operation Integrity (Part A - Duplicates and Existence)
        for s_op in schedule:
            if s_op.operation_id in scheduled_op_ids:
                violations.append(
                    ConstraintViolation(
                        rule_id=ConstraintRuleId.V07_OPERATION_INTEGRITY,
                        message=f"Duplicate scheduled operation {s_op.operation_id}",
                        entity_id=s_op.operation_id,
                    )
                )
            scheduled_op_ids.add(s_op.operation_id)

            if s_op.operation_id not in instance_ops:
                violations.append(
                    ConstraintViolation(
                        rule_id=ConstraintRuleId.V07_OPERATION_INTEGRITY,
                        message=f"Scheduled operation {s_op.operation_id} not defined in instance",
                        entity_id=s_op.operation_id,
                    )
                )
                continue

            order, op_def = instance_ops[s_op.operation_id]
            if s_op.job_id != order.id:
                violations.append(
                    ConstraintViolation(
                        rule_id=ConstraintRuleId.V07_OPERATION_INTEGRITY,
                        message=f"Scheduled operation {s_op.operation_id} has mismatched job_id: expected {order.id}, got {s_op.job_id}",
                        entity_id=s_op.operation_id,
                    )
                )

            # Reported DEFAULT is not an exemption. Any label other than the instance family is a mismatch.
            if s_op.setup_family != op_def.setup_family:
                violations.append(
                    ConstraintViolation(
                        rule_id=ConstraintRuleId.V06_SETUP_TIME,
                        message=(
                            f"Scheduled operation {s_op.operation_id} reported setup_family '{s_op.setup_family}' "
                            f"does not match authoritative instance definition '{op_def.setup_family}'"
                        ),
                        entity_id=s_op.operation_id,
                    )
                )


            # Check machine existence
            if s_op.machine_id not in machine_schedules:

                violations.append(
                    ConstraintViolation(
                        rule_id=ConstraintRuleId.V01_MACHINE_ELIGIBILITY,
                        message=f"Scheduled machine {s_op.machine_id} does not exist in instance",
                        entity_id=s_op.machine_id,
                    )
                )
                continue

            op_schedule_map[s_op.operation_id] = s_op
            machine_schedules[s_op.machine_id].append(s_op)

            # Check V01: Machine Eligibility and Duration
            if s_op.machine_id not in op_def.eligible_minutes:
                violations.append(
                    ConstraintViolation(
                        rule_id=ConstraintRuleId.V01_MACHINE_ELIGIBILITY,
                        message=f"Machine {s_op.machine_id} is not eligible for operation {s_op.operation_id}. Eligible: {list(op_def.eligible_minutes.keys())}",
                        entity_id=s_op.operation_id,
                        details={"machine_id": s_op.machine_id, "eligible": op_def.eligible_minutes},
                    )
                )
            else:
                expected_dur = op_def.eligible_minutes[s_op.machine_id]
                actual_dur = s_op.end_minute - s_op.start_minute
                if actual_dur != expected_dur:
                    violations.append(
                        ConstraintViolation(
                            rule_id=ConstraintRuleId.V01_MACHINE_ELIGIBILITY,
                            message=f"Operation {s_op.operation_id} on {s_op.machine_id} duration mismatch: expected {expected_dur}, got {actual_dur}",
                            entity_id=s_op.operation_id,
                            details={"expected": expected_dur, "actual": actual_dur},
                        )
                    )

            # Check V03: Job Release Time
            if s_op.start_minute < order.release_minute:
                violations.append(
                    ConstraintViolation(
                        rule_id=ConstraintRuleId.V03_RELEASE_TIME,
                        message=f"Operation {s_op.operation_id} starts at {s_op.start_minute} before job release minute {order.release_minute}",
                        entity_id=s_op.operation_id,
                        details={"start_minute": s_op.start_minute, "release_minute": order.release_minute},
                    )
                )

            # Check V05: Machine Working Windows and Downtime Avoidance
            mach = instance.get_machine(s_op.machine_id)
            if mach:
                avail_ok, avail_reason = mach.is_available(s_op.start_minute, s_op.end_minute)
                if not avail_ok:
                    violations.append(
                        ConstraintViolation(
                            rule_id=ConstraintRuleId.V05_CALENDAR_AND_DOWNTIME,
                            message=f"Operation {s_op.operation_id} on machine {s_op.machine_id} violates calendar/downtime: {avail_reason}",
                            entity_id=s_op.operation_id,
                            details={
                                "machine_id": s_op.machine_id,
                                "interval": [s_op.start_minute, s_op.end_minute],
                                "reason": avail_reason,
                            },
                        )
                    )

        # Check V07: Operation Integrity (Part B - Missing Operations)
        for op_id in instance_ops:
            if op_id not in scheduled_op_ids:
                violations.append(
                    ConstraintViolation(
                        rule_id=ConstraintRuleId.V07_OPERATION_INTEGRITY,
                        message=f"Instance operation {op_id} is missing from schedule",
                        entity_id=op_id,
                    )
                )

        # Check V02: Precedence Constraints
        for op_id, s_op in op_schedule_map.items():
            order, op_def = instance_ops[op_id]
            for pred_id in op_def.predecessor_ids:
                if pred_id not in op_schedule_map:
                    violations.append(
                        ConstraintViolation(
                            rule_id=ConstraintRuleId.V02_PRECEDENCE_ORDER,
                            message=f"Operation {op_id} predecessor {pred_id} is not scheduled",
                            entity_id=op_id,
                        )
                    )
                else:
                    pred_s_op = op_schedule_map[pred_id]
                    if pred_s_op.end_minute > s_op.start_minute:
                        violations.append(
                            ConstraintViolation(
                                rule_id=ConstraintRuleId.V02_PRECEDENCE_ORDER,
                                message=(
                                    f"Operation {op_id} starts at {s_op.start_minute} "
                                    f"before predecessor {pred_id} ends at {pred_s_op.end_minute}"
                                ),
                                entity_id=op_id,
                                details={
                                    "op_id": op_id,
                                    "start": s_op.start_minute,
                                    "pred_id": pred_id,
                                    "pred_end": pred_s_op.end_minute,
                                },
                            )
                        )

        # Check V04 (No-overlap) and V06 (Setup Time) per machine
        for m_id, m_ops in machine_schedules.items():
            if len(m_ops) <= 1:
                continue
            # Sort by start_minute
            sorted_ops = sorted(m_ops, key=lambda x: (x.start_minute, x.end_minute))
            for i in range(len(sorted_ops) - 1):
                cur_op = sorted_ops[i]
                next_op = sorted_ops[i + 1]

                # Check overlap in [start, end)
                # Overlap exists if max(cur_op.start, next_op.start) < min(cur_op.end, next_op.end)
                if cur_op.end_minute > next_op.start_minute:
                    violations.append(
                        ConstraintViolation(
                            rule_id=ConstraintRuleId.V04_MACHINE_NO_OVERLAP,
                            message=(
                                f"Machine {m_id} operations overlap: "
                                f"{cur_op.operation_id} [{cur_op.start_minute}, {cur_op.end_minute}) and "
                                f"{next_op.operation_id} [{next_op.start_minute}, {next_op.end_minute})"
                            ),
                            entity_id=m_id,
                            details={
                                "op1": cur_op.operation_id,
                                "interval1": [cur_op.start_minute, cur_op.end_minute],
                                "op2": next_op.operation_id,
                                "interval2": [next_op.start_minute, next_op.end_minute],
                            },
                        )
                    )
                else:
                    # Check setup time using the same authoritative family source as the metrics.
                    cur_family = _authoritative_setup_family(instance, cur_op)
                    next_family = _authoritative_setup_family(instance, next_op)

                    if cur_family != next_family:
                        required_setup = instance.setup.different_family_minutes
                        actual_gap = next_op.start_minute - cur_op.end_minute
                        if actual_gap < required_setup:
                            violations.append(
                                ConstraintViolation(
                                    rule_id=ConstraintRuleId.V06_SETUP_TIME,
                                    message=(
                                        f"Machine {m_id} setup time violation between "
                                        f"{cur_op.operation_id} (authoritative family: {cur_family}) and "
                                        f"{next_op.operation_id} (authoritative family: {next_family}): "
                                        f"required {required_setup}, got {actual_gap}"
                                    ),
                                    entity_id=m_id,
                                )
                            )


        is_feasible = len(violations) == 0
        verdict = FeasibilityVerdict.FEASIBLE if is_feasible else FeasibilityVerdict.INFEASIBLE

        return FeasibilityReport(
            is_feasible=is_feasible,
            verdict=verdict,
            checked_rules=checked_rules,
            violations=violations,
        )


def _authoritative_setup_family(instance: SchedulingInstance, s_op: ScheduledOperation) -> str:
    """Returns the instance family when the operation is known, otherwise the reported label."""
    found = instance.get_order_for_op(s_op.operation_id)
    if found is None:
        return s_op.setup_family
    return found[1].setup_family


def compute_metrics(
    instance: SchedulingInstance,
    schedule: list[ScheduledOperation],
    solve_time_ms: float = 0.0,
) -> ScheduleMetrics:
    """Computes exact schedule metrics: Total Weighted Tardiness, Makespan, Total Completion Time, etc."""
    if not schedule:
        return ScheduleMetrics(
            total_weighted_tardiness=0.0,
            makespan=0,
            total_completion_time=0,
            tardy_jobs_count=0,
            setup_count=0,
            setup_duration_minutes=0,
            solve_time_ms=solve_time_ms,
        )

    # Calculate job completion times (max end_minute across its operations)
    job_completion_times: dict[str, int] = {}
    for s_op in schedule:
        job_id = s_op.job_id
        if job_id not in job_completion_times or s_op.end_minute > job_completion_times[job_id]:
            job_completion_times[job_id] = s_op.end_minute

    # Calculate Total Weighted Tardiness
    twt = 0.0
    tardy_count = 0
    total_flow_time = 0
    makespan = 0

    for order in instance.orders:
        c_j = job_completion_times.get(order.id, 0)
        makespan = max(makespan, c_j)
        total_flow_time += c_j
        tardiness = max(0, c_j - order.due_minute)
        if tardiness > 0:
            tardy_count += 1
        twt += order.weight * tardiness

    # Calculate setups
    setup_count = 0
    setup_duration = 0
    machine_ops: dict[str, list[ScheduledOperation]] = {}
    for s_op in schedule:
        machine_ops.setdefault(s_op.machine_id, []).append(s_op)

    for ops in machine_ops.values():
        sorted_m_ops = sorted(ops, key=lambda x: x.start_minute)
        for i in range(len(sorted_m_ops) - 1):
            current_family = _authoritative_setup_family(instance, sorted_m_ops[i])
            next_family = _authoritative_setup_family(instance, sorted_m_ops[i + 1])
            if current_family != next_family:
                setup_count += 1
                setup_duration += instance.setup.different_family_minutes

    return ScheduleMetrics(
        total_weighted_tardiness=round(twt, 4),
        makespan=makespan,
        total_completion_time=total_flow_time,
        tardy_jobs_count=tardy_count,
        setup_count=setup_count,
        setup_duration_minutes=setup_duration,
        solve_time_ms=round(solve_time_ms, 2),
    )
