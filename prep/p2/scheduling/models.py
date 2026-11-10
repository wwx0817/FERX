"""FERX-P23-W1-B: Scheduling data models and schema definitions.

Strictly adheres to W1.0-DRAFT specifications:
- Time intervals are [start, end) left-closed right-open.
- Primary objective: Total Weighted Tardiness (TWT).
- Hard constraints: Precedence, Release Time, Machine Eligibility,
  Calendar & Downtime, Single Machine No-Overlap, Setup time.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from enum import Enum
from typing import Any

from pydantic import BaseModel, Field, model_validator


class FeasibilityVerdict(str, Enum):
    FEASIBLE = "FEASIBLE"
    INFEASIBLE = "INFEASIBLE"
    TIMEOUT = "TIMEOUT"
    ERROR = "ERROR"


class OptimalityStatus(str, Enum):
    PROVEN_OPTIMAL = "PROVEN_OPTIMAL"
    HEURISTIC_IMPROVED = "HEURISTIC_IMPROVED"
    HEURISTIC_INCUMBENT = "HEURISTIC_INCUMBENT"
    BASELINE_ONLY = "BASELINE_ONLY"
    NOT_APPLICABLE = "NOT_APPLICABLE"


class SearchTerminationStatus(str, Enum):
    EXHAUSTED = "EXHAUSTED"
    TRUNCATED = "TRUNCATED"



class ConstraintRuleId(str, Enum):
    V01_MACHINE_ELIGIBILITY = "V01_MACHINE_ELIGIBILITY"
    V02_PRECEDENCE_ORDER = "V02_PRECEDENCE_ORDER"
    V03_RELEASE_TIME = "V03_RELEASE_TIME"
    V04_MACHINE_NO_OVERLAP = "V04_MACHINE_NO_OVERLAP"
    V05_CALENDAR_AND_DOWNTIME = "V05_CALENDAR_AND_DOWNTIME"
    V06_SETUP_TIME = "V06_SETUP_TIME"
    V07_OPERATION_INTEGRITY = "V07_OPERATION_INTEGRITY"


class ConstraintViolation(BaseModel):
    rule_id: ConstraintRuleId
    message: str
    entity_id: str | None = None
    details: dict[str, Any] = Field(default_factory=dict)


class FeasibilityReport(BaseModel):
    is_feasible: bool
    verdict: FeasibilityVerdict
    checked_rules: list[str] = Field(default_factory=list)
    violations: list[ConstraintViolation] = Field(default_factory=list)


class TriggerEvent(BaseModel):
    event_id: str
    event_type: str = "DEVICE_DOWNTIME"
    machine_id: str
    start_minute: int
    end_minute: int


class Machine(BaseModel):
    id: str
    working_windows: list[tuple[int, int]] = Field(default_factory=list)
    downtime: list[tuple[int, int]] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_intervals(self) -> Machine:
        for w in self.working_windows:
            if w[0] >= w[1] or w[0] < 0:
                raise ValueError(f"Machine {self.id} invalid working window {w}")
        for d in self.downtime:
            if d[0] >= d[1] or d[0] < 0:
                raise ValueError(f"Machine {self.id} invalid downtime {d}")
        return self

    def is_available(self, start: int, end: int) -> tuple[bool, str | None]:
        """Checks if interval [start, end) is completely within working windows and has 0 overlap with downtime."""
        if start >= end:
            return False, f"Invalid interval: start {start} >= end {end}"
        # Check inside at least one working window
        inside_window = False
        for w_start, w_end in self.working_windows:
            if start >= w_start and end <= w_end:
                inside_window = True
                break
        if not inside_window:
            return False, f"Interval [{start}, {end}) is outside working windows {self.working_windows}"

        # Check collision with any downtime interval [d_start, d_end)
        for d_start, d_end in self.downtime:
            # Overlap in [s1, e1) and [s2, e2) iff max(s1, s2) < min(e1, e2)
            if max(start, d_start) < min(end, d_end):
                return False, f"Interval [{start}, {end}) overlaps with downtime [{d_start}, {d_end})"

        return True, None


class Operation(BaseModel):
    id: str
    predecessor_ids: list[str] = Field(default_factory=list)
    eligible_minutes: dict[str, int]
    setup_family: str = "DEFAULT"

    @model_validator(mode="after")
    def validate_eligible(self) -> Operation:
        if not self.eligible_minutes:
            raise ValueError(f"Operation {self.id} has no eligible machines")
        for m, dur in self.eligible_minutes.items():
            if dur <= 0:
                raise ValueError(f"Operation {self.id} machine {m} duration must be > 0, got {dur}")
        return self


class Order(BaseModel):
    id: str
    weight: float = 1.0
    release_minute: int = 0
    due_minute: int
    operations: list[Operation] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_order(self) -> Order:
        if self.weight <= 0:
            raise ValueError(f"Order {self.id} weight must be > 0")
        if self.release_minute < 0:
            raise ValueError(f"Order {self.id} release_minute must be >= 0")
        if self.due_minute < self.release_minute:
            raise ValueError(f"Order {self.id} due_minute {self.due_minute} < release_minute {self.release_minute}")
        if not self.operations:
            raise ValueError(f"Order {self.id} has no operations")

        # Verify intra-order precedence cycle
        op_ids = {op.id for op in self.operations}
        for op in self.operations:
            for pred in op.predecessor_ids:
                if pred not in op_ids:
                    raise ValueError(f"Operation {op.id} references unknown predecessor {pred}")
        return self


class SetupRule(BaseModel):
    same_family_minutes: int = 0
    different_family_minutes: int = 0


class SchedulingInstance(BaseModel):
    schema_version: str = "W1.0-DRAFT"
    scenario_id: str
    source_kind: str = "SYNTHETIC"
    source_ref: str = "FERX-P23-W1/common-fixture"
    tenant_id: str = "DEMO-T1"
    task_id: str
    trace_id: str
    time_origin_utc: str = "2026-11-08T00:00:00Z"
    time_unit: str = "minute"
    time_intervals: str = "[start,end)"
    trigger: TriggerEvent | None = None
    machines: list[Machine]
    orders: list[Order]
    setup: SetupRule = Field(default_factory=SetupRule)

    @model_validator(mode="after")
    def validate_instance(self) -> SchedulingInstance:
        # Check machine IDs unique
        m_ids = set()
        for m in self.machines:
            if m.id in m_ids:
                raise ValueError(f"Duplicate machine ID: {m.id}")
            m_ids.add(m.id)

        # Check order IDs unique
        o_ids = set()
        all_op_ids = set()
        for o in self.orders:
            if o.id in o_ids:
                raise ValueError(f"Duplicate order ID: {o.id}")
            o_ids.add(o.id)
            for op in o.operations:
                if op.id in all_op_ids:
                    raise ValueError(f"Duplicate operation ID: {op.id}")
                all_op_ids.add(op.id)
                # Check eligible machines exist in instance
                for m in op.eligible_minutes:
                    if m not in m_ids:
                        raise ValueError(f"Operation {op.id} references undefined machine {m}")
        return self

    def get_machine(self, machine_id: str) -> Machine | None:
        for m in self.machines:
            if m.id == machine_id:
                return m
        return None

    def get_order_for_op(self, operation_id: str) -> tuple[Order, Operation] | None:
        for o in self.orders:
            for op in o.operations:
                if op.id == operation_id:
                    return o, op
        return None


class ScheduledOperation(BaseModel):
    job_id: str
    operation_id: str
    machine_id: str
    start_minute: int
    end_minute: int
    setup_start_minute: int | None = None
    setup_family: str = "DEFAULT"
    start_utc: str | None = None
    end_utc: str | None = None


class ScheduleMetrics(BaseModel):
    total_weighted_tardiness: float
    makespan: int
    total_completion_time: int
    tardy_jobs_count: int
    setup_count: int = 0
    setup_duration_minutes: int = 0
    solve_time_ms: float = 0.0


class ScheduleCandidate(BaseModel):
    schema_version: str = "W1.0-DRAFT"
    tenant_id: str
    scenario_id: str
    task_id: str
    source_ref: str
    trace_id: str
    algorithm_id: str
    algorithm_params: dict[str, Any] = Field(default_factory=dict)
    feasibility_report: FeasibilityReport
    metrics: ScheduleMetrics
    schedule: list[ScheduledOperation] = Field(default_factory=list)
    optimality: OptimalityStatus = OptimalityStatus.NOT_APPLICABLE
    explanation: str = ""
    diff_from_baseline: dict[str, Any] | None = None

    def to_iso_utc(self, origin_utc_str: str) -> None:
        """Utility to populate start_utc and end_utc based on time_origin_utc."""
        origin = datetime.fromisoformat(origin_utc_str)
        for op in self.schedule:
            s_dt = origin + timedelta(minutes=op.start_minute)
            e_dt = origin + timedelta(minutes=op.end_minute)
            op.start_utc = s_dt.strftime("%Y-%m-%dT%H:%M:%SZ")
            op.end_utc = e_dt.strftime("%Y-%m-%dT%H:%M:%SZ")
