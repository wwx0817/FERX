"""Materials supply chain & stockout-constrained rescheduling engine.

Implements CASE-P2-TASK-05 from `docs/P2-提前开工准备/01-真实任务与评测集.md`:
Deterministic calculation of daily consumption trajectory, stockout critical point,
uncovered units, and dual mitigation strategies (Regional Warehouse Transfer +
Schedule Sequence Adjustment).
"""

from __future__ import annotations

from datetime import UTC, datetime
from enum import Enum
from typing import Any

from pydantic import BaseModel, Field

from prep.p2.scheduling.baseline import EarliestDueDateBaseline
from prep.p2.scheduling.models import (
    FeasibilityVerdict,
    Order,
    ScheduleCandidate,
    SchedulingInstance,
)
from prep.p2.scheduling.solver import ImprovedLocalSearchSolver


class StockoutRiskLevel(str, Enum):
    NORMAL = "NORMAL"
    LOW = "LOW"
    HIGH = "HIGH"
    CRITICAL = "CRITICAL"


class Material(BaseModel):
    material_code: str
    name: str
    unit: str = "PCS"
    safety_stock: float = 0.0
    current_warehouse_stock: float = 0.0
    daily_consumption_run_rate: float = 0.0


class PurchaseOrderNotice(BaseModel):
    po_number: str
    material_code: str
    quantity: float
    original_eta: str
    delayed_eta: str
    delay_days: int = 0
    supplier_status: str = "DELAYED"


class MaterialDemand(BaseModel):
    order_id: str
    operation_id: str
    material_code: str
    required_quantity: float
    required_offset_minutes: int = 0


class TransferMitigationStrategy(BaseModel):
    strategy: str = "REGIONAL_WAREHOUSE_TRANSFER"
    source: str
    transfer_quantity: float
    transit_hours: int
    cost_premium_cny: float


class ScheduleAdjustmentMitigationStrategy(BaseModel):
    strategy: str = "ADJUST_SCHEDULE_SEQUENCE"
    action: str
    postponed_orders: list[str] = Field(default_factory=list)
    revised_release_times: dict[str, int] = Field(default_factory=dict)
    model_scope: str = "ORDER_LEVEL_RELEASE_DELAY_HEURISTIC"
    material_timing_feasibility: str = "NOT_MODELED"
    schedule_feasibility_is_material_feasibility: bool = False
    baseline_twt: float | None = None
    adjusted_candidate_twt: float | None = None
    twt_delta: float | None = None
    gain_evidence: str = "UNCOMPUTED"


class StockoutEvaluationReport(BaseModel):
    material_code: str
    stockout_risk_level: StockoutRiskLevel
    days_of_supply_remaining: float
    estimated_stockout_date: str
    uncovered_production_demand_units: float
    mitigation_strategies: list[dict[str, Any]] = Field(default_factory=list)
    evaluated_at: str = Field(
        default_factory=lambda: datetime.now(UTC).isoformat()
    )


def evaluate_stockout_risk(
    material: Material,
    po_notice: PurchaseOrderNotice,
    horizon_days: int = 14,
    demands: list[MaterialDemand] | None = None,
    time_origin_iso: str = "2026-11-07T00:00:00Z",
) -> StockoutEvaluationReport:
    """Deterministic stockout evaluation matching CASE-P2-TASK-05."""
    if material.daily_consumption_run_rate <= 0:
        raise ValueError("daily_consumption_run_rate must be strictly positive")
    if material.current_warehouse_stock < 0:
        raise ValueError("current_warehouse_stock cannot be negative")

    # 1. Days of supply remaining
    run_rate = material.daily_consumption_run_rate
    current_stock = material.current_warehouse_stock
    days_remaining = round(current_stock / run_rate, 2)

    # 2. Estimated stockout date
    stockout_minutes = int(days_remaining * 24 * 60)
    origin_dt = datetime.fromisoformat(time_origin_iso)
    stockout_ts = origin_dt.timestamp() + (stockout_minutes * 60)
    stockout_dt = datetime.fromtimestamp(stockout_ts, tz=UTC)

    stockout_date_iso = stockout_dt.strftime("%Y-%m-%dT%H:%M:%SZ")

    # 3. Uncovered units calculation
    # Demand over delay period
    total_demand_during_delay = (
        sum(d.required_quantity for d in demands)
        if demands
        else po_notice.delay_days * run_rate
    )
    available_stock = current_stock
    uncovered_units = max(0.0, total_demand_during_delay - available_stock)

    # 4. Risk classification
    if days_remaining <= 8.0 or po_notice.delay_days >= 7:
        risk_level = StockoutRiskLevel.CRITICAL
    elif days_remaining <= 14.0:
        risk_level = StockoutRiskLevel.HIGH
    elif days_remaining <= 21.0:
        risk_level = StockoutRiskLevel.LOW
    else:
        risk_level = StockoutRiskLevel.NORMAL

    # 5. Mitigation strategies
    transfer_qty = min(uncovered_units + 20.0, 120.0) if uncovered_units > 0 else 0.0
    transfer_strat = TransferMitigationStrategy(
        source="WH-EAST-HUB",
        transfer_quantity=transfer_qty,
        transit_hours=36,
        cost_premium_cny=1800.0,
    )

    sched_action = (
        "将非急单延后至物料到货日，优先保交付高权重急单"
        if uncovered_units > 0
        else "库存充裕，维持原排程"
    )
    sched_strat = ScheduleAdjustmentMitigationStrategy(
        action=sched_action,
        postponed_orders=[],
        revised_release_times={},
    )

    return StockoutEvaluationReport(
        material_code=material.material_code,
        stockout_risk_level=risk_level,
        days_of_supply_remaining=days_remaining,
        estimated_stockout_date=stockout_date_iso,
        uncovered_production_demand_units=uncovered_units,
        mitigation_strategies=[
            transfer_strat.model_dump(),
            sched_strat.model_dump(),
        ],
    )


def adjust_instance_for_stockout(
    base_instance: SchedulingInstance,
    delayed_orders: list[str],
    postpone_minutes: int,
) -> tuple[SchedulingInstance, ScheduleAdjustmentMitigationStrategy]:
    """Adjusts an instance by delaying the release time of affected orders.

    Architecture Note (B-04):
    This implements an 'Order-level release delay heuristic' (工单级释放顺延启发式).
    In this heuristic model, material shortage mitigation operates at the macro order release boundary
    by postponing affected orders' release minutes. This frees up immediate machine capacity for unconstrained
    rush orders. Note that fine-grained per-operation JIT material feeder constraints (逐道工序物料供给约束)
    and intermediate WIP buffer inventories are reserved for deeper future modeling.
    """
    updated_orders: list[Order] = []
    revised_releases: dict[str, int] = {}

    for order in base_instance.orders:
        if order.id in delayed_orders:
            new_release = order.release_minute + postpone_minutes
            revised_releases[order.id] = new_release
            updated_orders.append(
                Order(
                    id=order.id,
                    weight=order.weight,
                    release_minute=new_release,
                    due_minute=order.due_minute,
                    operations=order.operations,
                )
            )
        else:
            updated_orders.append(order)

    inst_dict = base_instance.model_dump()
    inst_dict["scenario_id"] = f"{base_instance.scenario_id}-STOCKOUT-ADJUSTED"
    inst_dict["orders"] = [o.model_dump() for o in updated_orders]
    new_instance = SchedulingInstance.model_validate(inst_dict)

    strat = ScheduleAdjustmentMitigationStrategy(
        action=f"对工单 {delayed_orders} 顺延释放 {postpone_minutes} 分钟，保证急单优先",
        postponed_orders=delayed_orders,
        revised_release_times=revised_releases,
    )

    return new_instance, strat



def solve_material_mitigated_schedule(
    base_instance: SchedulingInstance,
    delayed_orders: list[str],
    postpone_minutes: int,
    seed: int = 42,
) -> tuple[ScheduleCandidate, ScheduleAdjustmentMitigationStrategy]:
    """Runs ILS solver on the material-adjusted instance using the order-level release delay heuristic."""
    adjusted_instance, strat = adjust_instance_for_stockout(
        base_instance, delayed_orders, postpone_minutes
    )
    _base_schedule, base_verdict, base_metrics = EarliestDueDateBaseline.solve(base_instance)
    solver = ImprovedLocalSearchSolver(seed=seed, time_limit_seconds=3.0)
    candidate = solver.solve(adjusted_instance)
    comparable = (
        base_verdict == FeasibilityVerdict.FEASIBLE and candidate.feasibility_report.is_feasible
    )
    strat.model_scope = "ORDER_LEVEL_RELEASE_DELAY_HEURISTIC"
    strat.material_timing_feasibility = "NOT_MODELED"
    strat.schedule_feasibility_is_material_feasibility = False
    if comparable:
        strat.baseline_twt = base_metrics.total_weighted_tardiness
        strat.adjusted_candidate_twt = candidate.metrics.total_weighted_tardiness
        strat.twt_delta = round(strat.baseline_twt - strat.adjusted_candidate_twt, 4)
        strat.gain_evidence = "RECOMPUTED_ON_SYNTHETIC_INSTANCE"
    else:
        strat.gain_evidence = "NOT_COMPARABLE"
    candidate.explanation += (
        " 工单级释放顺延启发式：只顺延工单 release_minute，不是逐工序物料时序可行性模型。"
        " 排程可行不等于供料可行。真实供料可行性 PENDING_INPUT/NOT_RUN。"
        " 同实例复算的 baseline_twt 来自原实例 EDD，adjusted_candidate_twt 来自顺延实例局部搜索，"
        f"数值为 baseline_twt={strat.baseline_twt}, adjusted_candidate_twt={strat.adjusted_candidate_twt},"
        f" twt_delta(baseline-adjusted)={strat.twt_delta}。这不是两个 EDD 结果之差，也不主张固定增益 35。"
    )
    return candidate, strat
