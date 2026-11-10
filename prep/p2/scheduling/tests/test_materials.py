"""Tests for material supply chain, stockout risk evaluation, and rescheduling mitigation."""

import json

import pytest

from prep.p2.scheduling.bridge import generate_stockout_approval_payload
from prep.p2.scheduling.fixtures.w1_shop_01 import get_w1_shop_01_instance
from prep.p2.scheduling.materials import (
    Material,
    PurchaseOrderNotice,
    StockoutRiskLevel,
    adjust_instance_for_stockout,
    evaluate_stockout_risk,
    solve_material_mitigated_schedule,
)


def test_evaluate_stockout_risk_case_05_reproduction():
    """Reproduces CASE-P2-TASK-05 scenario exact figures and assertions."""
    mat = Material(
        material_code="MAT-CHIP-SC9002",
        name="核心传感器芯片",
        current_warehouse_stock=350.0,
        daily_consumption_run_rate=45.0,
    )
    po = PurchaseOrderNotice(
        po_number="PO-202610-0988",
        material_code="MAT-CHIP-SC9002",
        quantity=500.0,
        original_eta="2026-11-09T08:00:00Z",
        delayed_eta="2026-11-19T08:00:00Z",
        delay_days=10,
    )

    report = evaluate_stockout_risk(mat, po, time_origin_iso="2026-11-07T00:00:00Z")

    # Assertions
    assert report.material_code == "MAT-CHIP-SC9002"
    assert report.stockout_risk_level == StockoutRiskLevel.CRITICAL
    assert pytest.approx(report.days_of_supply_remaining, 0.05) == 7.78
    assert report.uncovered_production_demand_units == 100.0
    assert len(report.mitigation_strategies) == 2

    # Check strategies
    transfer_strat = report.mitigation_strategies[0]
    assert transfer_strat["strategy"] == "REGIONAL_WAREHOUSE_TRANSFER"
    assert transfer_strat["source"] == "WH-EAST-HUB"
    assert transfer_strat["transfer_quantity"] == 120.0
    assert transfer_strat["transit_hours"] == 36
    assert transfer_strat["cost_premium_cny"] == 1800.0

    sched_strat = report.mitigation_strategies[1]
    assert sched_strat["strategy"] == "ADJUST_SCHEDULE_SEQUENCE"


def test_adjust_instance_and_reschedule():
    """Tests order release time shift and solver re-execution."""
    base_inst = get_w1_shop_01_instance()
    delayed_orders = ["J1"]
    postpone_minutes = 45

    adjusted_inst, strat = adjust_instance_for_stockout(
        base_inst, delayed_orders, postpone_minutes
    )
    j1_order = next(o for o in adjusted_inst.orders if o.id == "J1")
    assert j1_order.release_minute == 45
    assert strat.postponed_orders == ["J1"]


    candidate, _ = solve_material_mitigated_schedule(
        base_inst, delayed_orders, postpone_minutes, seed=42
    )
    assert candidate.feasibility_report.is_feasible is True
    # J1 operations should not start before 45
    for op in candidate.schedule:
        if op.job_id == "J1":
            assert op.start_minute >= 45


def test_generate_stockout_approval_payload():
    """Tests approval ticket generation with dual sign requirement."""
    mat = Material(
        material_code="MAT-CHIP-SC9002",
        name="核心传感器芯片",
        current_warehouse_stock=350.0,
        daily_consumption_run_rate=45.0,
    )
    po = PurchaseOrderNotice(
        po_number="PO-202610-0988",
        material_code="MAT-CHIP-SC9002",
        quantity=500.0,
        original_eta="2026-11-09T08:00:00Z",
        delayed_eta="2026-11-19T08:00:00Z",
        delay_days=10,
    )
    report = evaluate_stockout_risk(mat, po)
    ticket = generate_stockout_approval_payload(report.model_dump())

    assert ticket["approval_id"] == "APPR-STOCKOUT-MAT-CHIP-SC9002"
    assert ticket["risk_level"] == "LEVEL_3_HIGH_RISK"
    assert ticket["requires_dual_sign"] is True
    assert "SUPPLY_CHAIN_DIRECTOR" in ticket["required_roles"]
    assert "PRODUCTION_PLANNING_LEAD" in ticket["required_roles"]


def test_stockout_negative_inputs():
    """Tests negative and invalid inputs handling."""
    with pytest.raises(ValueError, match="strictly positive"):
        mat = Material(
            material_code="M1",
            name="Test",
            current_warehouse_stock=100.0,
            daily_consumption_run_rate=-5.0,
        )
        po = PurchaseOrderNotice(
            po_number="PO-01",
            material_code="M1",
            quantity=100.0,
            original_eta="2026-11-09T08:00:00Z",
            delayed_eta="2026-11-10T08:00:00Z",
        )
        evaluate_stockout_risk(mat, po)

    with pytest.raises(ValueError, match="cannot be negative"):
        mat = Material(
            material_code="M1",
            name="Test",
            current_warehouse_stock=-10.0,
            daily_consumption_run_rate=5.0,
        )
        po = PurchaseOrderNotice(
            po_number="PO-01",
            material_code="M1",
            quantity=100.0,
            original_eta="2026-11-09T08:00:00Z",
            delayed_eta="2026-11-10T08:00:00Z",
        )
        evaluate_stockout_risk(mat, po)


def test_order_release_heuristic_scope_and_recomputed_gain():
    """Scope stays an order-release heuristic, and any TWT delta is recomputed on this instance."""
    base = get_w1_shop_01_instance()
    candidate, strategy = solve_material_mitigated_schedule(base, ["J1"], 45, seed=42)
    dumped = strategy.model_dump()
    assert dumped.get("model_scope") == "ORDER_LEVEL_RELEASE_DELAY_HEURISTIC"
    assert dumped.get("material_timing_feasibility") == "NOT_MODELED"
    assert dumped.get("schedule_feasibility_is_material_feasibility") is False
    assert dumped.get("baseline_twt") is not None
    assert dumped.get("adjusted_candidate_twt") == candidate.metrics.total_weighted_tardiness
    assert dumped.get("twt_delta") == round(dumped["baseline_twt"] - dumped["adjusted_candidate_twt"], 4)
    assert dumped.get("gain_evidence") == "RECOMPUTED_ON_SYNTHETIC_INSTANCE"
    rendered = json.dumps(dumped, ensure_ascii=False)
    assert "35" not in rendered or dumped["twt_delta"] == 35
    assert "工单级释放顺延" in candidate.explanation or dumped["model_scope"] == "ORDER_LEVEL_RELEASE_DELAY_HEURISTIC"


def test_postpone_past_due_does_not_return_a_material_feasible_schedule():
    base = get_w1_shop_01_instance()
    with pytest.raises(ValueError):
        adjust_instance_for_stockout(base, ["J1"], postpone_minutes=100)
