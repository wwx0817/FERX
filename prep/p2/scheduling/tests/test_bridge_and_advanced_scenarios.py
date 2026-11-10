"""Unit tests for bridge integration and advanced manufacturing scenarios."""

from prep.p2.scheduling.bridge import (
    generate_a_workflow_approval_payload,
    generate_c_web_payload,
    handle_downtime_event,
)
from prep.p2.scheduling.fixtures.benchmark_cases import (
    get_multi_downtime_instance,
    get_rush_order_instance,
    get_setup_switching_instance,
)
from prep.p2.scheduling.fixtures.w1_shop_01 import (
    get_w1_shop_01_instance,
    get_w1_shop_01_no_machine_instance,
)
from prep.p2.scheduling.models import FeasibilityVerdict
from prep.p2.scheduling.pipeline import run_rescheduling_pipeline
from prep.p2.scheduling.verifier import IndependentVerifier


def test_rush_order_prioritization():
    instance = get_rush_order_instance()
    candidate = run_rescheduling_pipeline(instance, seed=42)

    assert candidate.feasibility_report.is_feasible is True
    assert candidate.feasibility_report.verdict == FeasibilityVerdict.FEASIBLE

    # Ensure Independent Verifier confirms feasibility
    report = IndependentVerifier.verify(instance, candidate.schedule)
    assert report.is_feasible is True

    # Ensure J_RUSH is scheduled and on time
    rush_ops = [op for op in candidate.schedule if op.job_id == "J_RUSH"]
    assert len(rush_ops) == 2
    rush_completion = max(op.end_minute for op in rush_ops)
    assert rush_completion <= 50  # Due is 50


def test_multi_downtime_scheduling():
    instance = get_multi_downtime_instance()
    candidate = run_rescheduling_pipeline(instance, seed=42)

    assert candidate.feasibility_report.is_feasible is True
    report = IndependentVerifier.verify(instance, candidate.schedule)
    assert report.is_feasible is True

    # Explicit check: M1 ops cannot overlap [30, 60) or [120, 150)
    for op in candidate.schedule:
        if op.machine_id == "M1":
            assert not (max(op.start_minute, 30) < min(op.end_minute, 60))
            assert not (max(op.start_minute, 120) < min(op.end_minute, 150))
        elif op.machine_id == "M2":
            assert not (max(op.start_minute, 70) < min(op.end_minute, 95))


def test_setup_switching_scheduling():
    instance = get_setup_switching_instance()
    candidate = run_rescheduling_pipeline(instance, seed=42)

    assert candidate.feasibility_report.is_feasible is True
    report = IndependentVerifier.verify(instance, candidate.schedule)
    assert report.is_feasible is True


def test_generate_c_web_payload():
    instance = get_w1_shop_01_instance()
    candidate = run_rescheduling_pipeline(instance, seed=42)
    payload = generate_c_web_payload(candidate, instance)

    assert payload["scenario_id"] == "W1-SHOP-01"
    assert payload["is_feasible"] is True
    assert "machine_tracks" in payload
    assert len(payload["machine_tracks"]) == 2

    # Check M1 track has downtime alarm block
    m1_track = next(t for t in payload["machine_tracks"] if t["machine_id"] == "M1")
    assert len(m1_track["downtimes"]) == 1
    assert m1_track["downtimes"][0]["start"] == 30
    assert m1_track["downtimes"][0]["end"] == 90

    # Check order cards
    assert len(payload["order_cards"]) == 2
    assert all(c["is_on_time"] for c in payload["order_cards"])


def test_generate_a_workflow_approval_payload():
    instance = get_w1_shop_01_instance()
    candidate = run_rescheduling_pipeline(instance, seed=42)

    # Standard single sign
    appr_single = generate_a_workflow_approval_payload(candidate, instance, requires_dual_sign=False)
    assert appr_single["approval_id"] == "APPR-RESCHED-W1-RESCHEDULE-01"
    assert appr_single["requires_dual_sign"] is False
    assert appr_single["required_roles"] == ["PRODUCTION_DISPATCHER"]
    assert len(appr_single["candidate_hash"]) == 64

    # Critical dual sign
    appr_dual = generate_a_workflow_approval_payload(candidate, instance, requires_dual_sign=True)
    assert appr_dual["requires_dual_sign"] is True
    assert "CHIEF_ENGINEER" in appr_dual["required_roles"]
    assert appr_dual["risk_level"] == "LEVEL_3_HIGH_RISK"


def test_handle_downtime_event_one_stop():
    base_instance = get_w1_shop_01_instance()
    # Ingest a new downtime event on M2 from [120, 160)
    event_payload = {
        "event_id": "EVT-NEW-01",
        "machine_id": "M2",
        "start_minute": 120,
        "end_minute": 160,
    }

    result = handle_downtime_event(event_payload, base_instance)

    assert "candidate" in result
    assert "web_visualization" in result
    assert "approval_ticket" in result

    assert result["candidate"]["feasibility_report"]["is_feasible"] is True
    assert result["approval_ticket"]["approval_status"] == "PENDING_APPROVAL"


def test_b_payloads_carry_six_public_correlation_fields_from_b():
    """B can map its own six correlation fields. This does not invent an A/I contract."""
    instance = get_w1_shop_01_instance()
    candidate = run_rescheduling_pipeline(instance, seed=42)
    web = generate_c_web_payload(candidate, instance)
    approval = generate_a_workflow_approval_payload(candidate, instance)
    expected = {
        "schema_version": instance.schema_version,
        "tenant_id": instance.tenant_id,
        "scenario_id": instance.scenario_id,
        "task_id": instance.task_id,
        "source_ref": instance.source_ref,
        "trace_id": instance.trace_id,
    }
    for payload in (web, approval):
        for key, value in expected.items():
            assert payload[key] == value
        assert payload["public_correlation"]["field_source"] == "B_SCHEDULING_INSTANCE"
        assert payload["public_correlation"]["external_contract_status"] == "PENDING_A_I_CONFIRMATION"
        assert payload["public_correlation"]["fields"] == expected


def test_empty_infeasible_orders_are_not_badged_on_time():
    """A missing completion is unknown, not minute 0 and not on time."""
    instance = get_w1_shop_01_no_machine_instance()
    candidate = run_rescheduling_pipeline(instance, time_limit_seconds=1.0)
    payload = generate_c_web_payload(candidate, instance)

    assert candidate.feasibility_report.is_feasible is False
    assert candidate.schedule == []
    assert payload["is_feasible"] is False
    assert payload["order_cards"]
    assert all(card["status_badge"] != "ON_TIME" for card in payload["order_cards"])
    assert all(card["is_on_time"] is False for card in payload["order_cards"])
    assert all(card["status_badge"] == "NOT_SCHEDULED" for card in payload["order_cards"])
    assert all(card["completion_minute"] is None for card in payload["order_cards"])
