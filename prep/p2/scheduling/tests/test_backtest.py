"""Unit tests for the Historical Dataset Backtest & Delay Attribution Engine."""

import json
import shutil
from pathlib import Path

from prep.p2.scheduling.backtest import (
    DelayCauseCategory,
    evaluate_backtest_scenario,
    run_all_d_backtest_scenarios,
)
from prep.p2.scheduling.models import FeasibilityVerdict


def test_backtest_all_five_d_shops():
    """Runs all 5 synthetic backtest scenarios from D Line and checks overall statistics."""
    report = run_all_d_backtest_scenarios()

    assert report.total_scenarios == 5
    assert report.total_orders_evaluated == 14
    assert report.actual_total_late_orders == 2  # B3 in SHOP-03, D1 in SHOP-05

    # Root cause distribution verification
    dist = report.root_cause_distribution
    assert dist.get(DelayCauseCategory.NO_DELAY.value) == 12
    assert dist.get(DelayCauseCategory.UNPLANNED_DOWNTIME.value) == 1
    assert dist.get(DelayCauseCategory.STRUCTURAL_LEAD_TIME_DEFICIT.value) == 1

    # Feasibility check: All 5 scenarios must be 100% FEASIBLE
    for sc in report.scenarios:
        assert sc.b_solver_feasibility == FeasibilityVerdict.FEASIBLE


def test_backtest_shop_03_r1_unplanned_downtime_attribution():
    """Validates exact attribution of B3 delay to M2 unexpected downtime in BT-SHOP-03-r1."""
    fpath = Path(__file__).parents[1] / "fixtures" / "d_backtest" / "backtest_shop_03-r1.json"
    rep, _cand = evaluate_backtest_scenario(fpath)

    assert rep.scenario_id == "BT-SHOP-03"
    assert rep.actual_late_orders == 1
    assert rep.planned_makespan == 240
    assert rep.actual_makespan == 260

    # Delay attribution on B3
    b3_attr = next(a for a in rep.delay_attributions if a.order_id == "B3")
    assert b3_attr.on_time is False
    assert b3_attr.late_by_minutes == 10
    assert b3_attr.primary_cause == DelayCauseCategory.UNPLANNED_DOWNTIME
    assert b3_attr.attribution_details.get("machine_id") == "M2"
    assert b3_attr.attribution_details.get("downtime_window") == [150, 210]
    assert b3_attr.attribution_details.get("affected_operation") == "B3-O2"

    # Other orders in BT-SHOP-03 must be on time
    b1_attr = next(a for a in rep.delay_attributions if a.order_id == "B1")
    assert b1_attr.on_time is True
    b2_attr = next(a for a in rep.delay_attributions if a.order_id == "B2")
    assert b2_attr.on_time is True

    # Reactive rescheduling evaluation
    assert rep.reactive_reschedule_available is True
    assert rep.reactive_twt == 5.0  # TWT reduced from historical actual 10.0 to 5.0
    assert rep.reactive_makespan == 255  # Makespan compressed from 260 to 255


def test_backtest_shop_05_structural_deficit_attribution():
    """Validates physical lead time deficit detection on negative control scenario BT-SHOP-05."""
    fpath = Path(__file__).parents[1] / "fixtures" / "d_backtest" / "backtest_shop_05.json"
    rep, _cand = evaluate_backtest_scenario(fpath)

    assert rep.scenario_id == "BT-SHOP-05"
    assert rep.actual_late_orders == 1
    assert rep.b_solver_twt == 30.0

    d1_attr = next(a for a in rep.delay_attributions if a.order_id == "D1")
    assert d1_attr.on_time is False
    assert d1_attr.late_by_minutes == 30
    assert d1_attr.primary_cause == DelayCauseCategory.STRUCTURAL_LEAD_TIME_DEFICIT
    assert d1_attr.attribution_details.get("min_processing_minutes") == 80
    assert d1_attr.attribution_details.get("available_lead_time") == 50
    assert d1_attr.attribution_details.get("deficit_minutes") == 30


def test_backtest_shop_01_02_04_efficiency():
    """Validates 100% on-time performance and makespan compression on normal scenarios."""
    fdir = Path(__file__).parents[1] / "fixtures" / "d_backtest"

    for shop_file in ["backtest_shop_01.json", "backtest_shop_02.json", "backtest_shop_04.json"]:
        rep, _cand = evaluate_backtest_scenario(fdir / shop_file)
        assert rep.actual_late_orders == 0
        assert rep.b_solver_late_orders == 0
        assert rep.b_solver_twt == 0.0
        # B solver makespan should be better than or equal to historical actual
        assert rep.b_solver_makespan <= rep.actual_makespan


def test_missing_backtest_sample_does_not_claim_five_of_five(tmp_path: Path):
    """A skipped fixture must not remain inside a fixed 5/5 FEASIBLE summary."""
    source = Path(__file__).parents[1] / "fixtures" / "d_backtest"
    copied = tmp_path / "d_backtest"
    shutil.copytree(source, copied)
    (copied / "backtest_shop_02.json").unlink()

    report = run_all_d_backtest_scenarios(copied)
    findings = "\n".join(report.summary_findings)

    assert report.total_scenarios == 4
    assert report.expected_scenario_files == 5
    assert report.loaded_scenario_files == 4
    assert report.missing_scenario_files == ["backtest_shop_02.json"]
    assert report.real_backtest_status == "PENDING_INPUT_NOT_RUN"
    assert "5/5" not in findings
    assert "5/5 FEASIBLE" not in findings
    assert "backtest_shop_02.json" in findings
    assert "SYNTHETIC" in findings


def test_infeasible_loaded_shop_is_not_called_twt_zero(tmp_path: Path):
    """A loaded infeasible shop must not be named in the normal-shop TWT 0 sentence."""
    source = Path(__file__).parents[1] / "fixtures" / "d_backtest"
    copied = tmp_path / "d_backtest"
    shutil.copytree(source, copied)
    raw = json.loads((copied / "backtest_shop_01.json").read_text(encoding="utf-8"))
    for resource in raw["resources"]:
        resource["calendar"]["windows"] = [[0, 1]]
    (copied / "backtest_shop_01.json").write_text(json.dumps(raw), encoding="utf-8")

    report = run_all_d_backtest_scenarios(copied)
    shop01 = next(item for item in report.scenarios if item.scenario_id == "BT-SHOP-01")
    findings = "\n".join(report.summary_findings)
    on_time_lines = [
        line for line in report.summary_findings if "BT-SHOP-01" in line and "b_solver_twt=0.0" in line
    ]

    assert shop01.b_solver_feasibility == FeasibilityVerdict.INFEASIBLE
    assert report.loaded_scenario_files == 5
    assert report.feasible_scenario_count == 4
    assert on_time_lines == []
    assert "4/5" in findings
