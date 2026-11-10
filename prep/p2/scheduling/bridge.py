"""FERX-P23-W1-B: Cross-Line Bridge for Line A (Workflow/Approval) and Line C (Web UI).

Generates consumption-ready payloads:
1. Web Gantt Chart and Approval Drawer payload for Line C (P3 Web Frontend).
2. Approval Request payload for Line A (Controlled Workflow Engine with dual-sign support).
3. One-stop downtime handler for Line A protocol integration.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

from prep.p2.scheduling.models import (
    ScheduleCandidate,
    SchedulingInstance,
)
from prep.p2.scheduling.pipeline import run_rescheduling_pipeline

_PUBLIC_CORRELATION_FIELDS = (
    "schema_version",
    "tenant_id",
    "scenario_id",
    "task_id",
    "source_ref",
    "trace_id",
)


def b_public_correlation(
    instance: SchedulingInstance,
    candidate: ScheduleCandidate | None = None,
) -> dict[str, Any]:
    """Maps the six correlation fields already stored on the B instance.

    This is a B-owned copy, not an A or I contract. Consumption of these fields
    by another line stays pending until that line supplies its own mapping.
    """
    fields = {name: getattr(instance, name) for name in _PUBLIC_CORRELATION_FIELDS}
    mismatches: list[str] = []
    if candidate is not None:
        mismatches = [name for name, value in fields.items() if getattr(candidate, name) != value]
    return {
        "fields": fields,
        "field_source": "B_SCHEDULING_INSTANCE",
        "external_contract_status": "PENDING_A_I_CONFIRMATION",
        "candidate_field_mismatches": mismatches,
    }


def generate_candidate_hash(candidate: ScheduleCandidate) -> str:
    """Computes SHA256 hash of schedule candidate for tamper-evident approval."""
    canonical_bytes = json.dumps(candidate.model_dump(), sort_keys=True).encode("utf-8")
    return hashlib.sha256(canonical_bytes).hexdigest()


def generate_c_web_payload(
    candidate: ScheduleCandidate,
    instance: SchedulingInstance,
) -> dict[str, Any]:
    """Generates ready-to-render payload for Line C (Web UI & Gantt Visualization).

    Provides:
    - Machine timeline tracks with downtime alarms and scheduled operations.
    - Order summary cards with due date, completion time, and tardiness status.
    - Rescheduling diff drawer data.
    """
    # 1. Machine Timeline Tracks
    machine_tracks: dict[str, dict[str, Any]] = {}
    for m in instance.machines:
        machine_tracks[m.id] = {
            "machine_id": m.id,
            "working_windows": m.working_windows,
            "downtimes": [
                {
                    "start": d[0],
                    "end": d[1],
                    "type": "DEVICE_DOWNTIME",
                    "alarm_color": "#ef4444",
                    "label": f"停机维护 [{d[0]}m - {d[1]}m)",
                }
                for d in m.downtime
            ],
            "operations": [],
        }

    for op in candidate.schedule:
        if op.machine_id in machine_tracks:
            machine_tracks[op.machine_id]["operations"].append(
                {
                    "job_id": op.job_id,
                    "operation_id": op.operation_id,
                    "start_minute": op.start_minute,
                    "end_minute": op.end_minute,
                    "duration_minutes": op.end_minute - op.start_minute,
                    "setup_family": op.setup_family,
                    "start_utc": op.start_utc,
                    "end_utc": op.end_utc,
                    "block_color": "#3b82f6" if op.job_id == "J1" else "#10b981",
                }
            )

    # 2. Order Status Cards
    order_cards: list[dict[str, Any]] = []
    job_completion_map: dict[str, int] = {}
    for op in candidate.schedule:
        job_completion_map[op.job_id] = max(job_completion_map.get(op.job_id, 0), op.end_minute)

    for o in instance.orders:
        if o.id not in job_completion_map:
            order_cards.append(
                {
                    "order_id": o.id,
                    "weight": o.weight,
                    "release_minute": o.release_minute,
                    "due_minute": o.due_minute,
                    "completion_minute": None,
                    "is_on_time": False,
                    "tardiness_minutes": None,
                    "status_badge": "NOT_SCHEDULED",
                }
            )
            continue
        comp_time = job_completion_map[o.id]
        tardiness = max(0, comp_time - o.due_minute)
        order_cards.append(
            {
                "order_id": o.id,
                "weight": o.weight,
                "release_minute": o.release_minute,
                "due_minute": o.due_minute,
                "completion_minute": comp_time,
                "is_on_time": tardiness == 0,
                "tardiness_minutes": tardiness,
                "status_badge": "ON_TIME" if tardiness == 0 else "TARDY",
            }
        )

    # 3. Parameter Diffs for Approval Drawer
    diff_items = []
    comparison_valid = True
    if candidate.diff_from_baseline is not None:
        comparison_valid = bool(candidate.diff_from_baseline.get("comparison_valid", True))
    if candidate.diff_from_baseline and comparison_valid:
        diff_items.append(
            {
                "label": "总加权逾期 (TWT)",
                "baseline_val": f"{candidate.diff_from_baseline['baseline_twt']} min",
                "recommended_val": f"{candidate.diff_from_baseline['improved_twt']} min",
                "is_critical": True,
            }
        )
        diff_items.append(
            {
                "label": "最大完工时间 (Makespan)",
                "baseline_val": f"{candidate.diff_from_baseline['baseline_makespan']} min",
                "recommended_val": f"{candidate.diff_from_baseline['improved_makespan']} min",
                "is_critical": False,
            }
        )

    cand_hash = generate_candidate_hash(candidate)
    correlation = b_public_correlation(instance, candidate)

    return {
        **correlation["fields"],
        "public_correlation": correlation,
        "candidate_hash": cand_hash,
        "is_feasible": candidate.feasibility_report.is_feasible,
        "optimality": candidate.optimality.value,
        "explanation": candidate.explanation,
        "metrics": candidate.metrics.model_dump(),
        "machine_tracks": list(machine_tracks.values()),
        "order_cards": order_cards,
        "diff_items": diff_items,
    }


def generate_a_workflow_approval_payload(
    candidate: ScheduleCandidate,
    instance: SchedulingInstance,
    requires_dual_sign: bool = False,
    initiator: str = "李强 (调度员)",
) -> dict[str, Any]:
    """Generates structured Approval Ticket payload for Line A (Workflow Approval Engine).

    Strictly satisfies dual-sign and claim-proof security requirements.
    """
    cand_hash = generate_candidate_hash(candidate)
    ticket_id = f"APPR-RESCHED-{instance.task_id}"
    correlation = b_public_correlation(instance, candidate)

    return {
        **correlation["fields"],
        "public_correlation": correlation,
        "approval_id": ticket_id,
        "initiator": initiator,
        "action": "DISPATCH_RESCHEDULE",
        "risk_level": "LEVEL_2_MEDIUM_RISK" if not requires_dual_sign else "LEVEL_3_HIGH_RISK",
        "requires_dual_sign": requires_dual_sign,
        "required_roles": ["PRODUCTION_DISPATCHER"] if not requires_dual_sign else ["PRODUCTION_DISPATCHER", "CHIEF_ENGINEER"],
        "candidate_hash": cand_hash,
        "schedule_summary": {
            "total_operations": len(candidate.schedule),
            "makespan_minutes": candidate.metrics.makespan,
            "total_weighted_tardiness": candidate.metrics.total_weighted_tardiness,
            "is_feasible": candidate.feasibility_report.is_feasible,
        },
        "trigger_event": instance.trigger.model_dump() if instance.trigger else None,
        "approval_status": "PENDING_APPROVAL",
    }


def handle_downtime_event(
    event_payload: dict[str, Any],
    base_instance: SchedulingInstance,
) -> dict[str, Any]:
    """One-stop integration endpoint for Line A.

    1. Injects downtime event into base instance calendar.
    2. Runs complete rescheduling pipeline.
    3. Produces candidate, Web visualization payload, and approval ticket in a single atomic response.
    """
    # Clone and inject downtime into affected machine
    inst_dict = base_instance.model_dump()
    machine_id = event_payload.get("machine_id")
    start_min = event_payload.get("start_minute", 0)
    end_min = event_payload.get("end_minute", 0)

    for m in inst_dict["machines"]:
        if m["id"] == machine_id:
            m["downtime"].append((start_min, end_min))

    updated_instance = SchedulingInstance.model_validate(inst_dict)
    candidate = run_rescheduling_pipeline(updated_instance)

    web_payload = generate_c_web_payload(candidate, updated_instance)
    approval_payload = generate_a_workflow_approval_payload(candidate, updated_instance)

    return {
        "candidate": candidate.model_dump(),
        "web_visualization": web_payload,
        "approval_ticket": approval_payload,
    }


def generate_stockout_approval_payload(
    stockout_report: dict[str, Any],
    tenant_id: str = "tenant-mfg-001",
    initiator: str = "张伟 (供应链采购经理)",
) -> dict[str, Any]:
    """Generates approval ticket for material stockout mitigation (CASE-P2-TASK-05)."""
    return {
        "approval_id": f"APPR-STOCKOUT-{stockout_report['material_code']}",
        "tenant_id": tenant_id,
        "initiator": initiator,
        "action": "APPROVE_MATERIAL_TRANSFER_AND_RESCHEDULE",
        "risk_level": "LEVEL_3_HIGH_RISK" if stockout_report.get("stockout_risk_level") == "CRITICAL" else "LEVEL_2_MEDIUM_RISK",
        "requires_dual_sign": stockout_report.get("stockout_risk_level") == "CRITICAL",
        "required_roles": ["SUPPLY_CHAIN_DIRECTOR", "PRODUCTION_PLANNING_LEAD"],
        "stockout_summary": {
            "material_code": stockout_report["material_code"],
            "stockout_risk_level": stockout_report["stockout_risk_level"],
            "days_of_supply_remaining": stockout_report["days_of_supply_remaining"],
            "estimated_stockout_date": stockout_report["estimated_stockout_date"],
            "uncovered_production_demand_units": stockout_report["uncovered_production_demand_units"],
        },
        "mitigation_strategies": stockout_report.get("mitigation_strategies", []),
        "approval_status": "PENDING_APPROVAL",
    }


def generate_telemetry_diagnosis_payload(
    diagnosis_report: dict[str, Any],
) -> dict[str, Any]:
    """Generates web view & dispatch payload for telemetry anomaly diagnosis (CASE-P2-TASK-02)."""
    return {
        "tenant_id": diagnosis_report["tenant_id"],
        "device_id": diagnosis_report["device_id"],
        "protocol": diagnosis_report["protocol"],
        "anomaly_detected": diagnosis_report["anomaly_detected"],
        "confidence": diagnosis_report["confidence"],
        "root_causes": diagnosis_report["root_cause_ranking"],
        "safety_warning": diagnosis_report["safety_warning"],
        "suggested_task": diagnosis_report["suggested_task"],
        "zero_side_effect_verified": diagnosis_report.get("zero_side_effect_verified", False) is True,
        "software_boundary_statement": diagnosis_report.get(
            "software_boundary_statement",
            "Missing verification evidence. A software boundary is not a device zero-write proof.",
        ),
        "probability_calibration_status": diagnosis_report.get("probability_calibration_status", "NOT_CALIBRATED"),
    }


def generate_quality_traceability_payload(
    traceability_report: dict[str, Any],
) -> dict[str, Any]:
    """Generates web view & quarantine action payload for quality deviation (CASE-P2-TASK-03)."""
    return {
        "tenant_id": traceability_report["tenant_id"],
        "batch_no": traceability_report["batch_no"],
        "batch_status": traceability_report["batch_status"],
        "failed_dimension": traceability_report["failed_dimension"],
        "pass_rate": traceability_report["pass_rate"],
        "target_pass_rate": traceability_report["target_pass_rate"],
        "key_contributing_stage": traceability_report["key_contributing_stage"],
        "variance_explanation_ratio": traceability_report["variance_explanation_ratio"],
        "root_cause_analysis": traceability_report["root_cause_analysis"],
        "corrective_actions": traceability_report["corrective_actions"],
    }

