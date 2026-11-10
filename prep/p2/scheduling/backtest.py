"""FERX-P23-W2-B: Historical Dataset Backtest & Delay Root Cause Attribution Engine.

Parses Module D's FERX-P23-W2-BACKTEST-0.1 synthetic backtest instances, executes
offline baseline and improved scheduling, cross-validates against historical execution,
and performs root cause attribution on delayed orders.
"""

from __future__ import annotations

import json
from enum import Enum
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from prep.p2.scheduling.baseline import EarliestDueDateBaseline
from prep.p2.scheduling.models import (
    FeasibilityVerdict,
    Machine,
    Operation,
    Order,
    ScheduleCandidate,
    SchedulingInstance,
    SetupRule,
)
from prep.p2.scheduling.solver import ImprovedLocalSearchSolver
from prep.p2.scheduling.verifier import IndependentVerifier


class DelayCauseCategory(str, Enum):
    NO_DELAY = "NO_DELAY"
    UNPLANNED_DOWNTIME = "UNPLANNED_DOWNTIME"
    STRUCTURAL_LEAD_TIME_DEFICIT = "STRUCTURAL_LEAD_TIME_DEFICIT"
    OPERATION_PROLONGATION = "OPERATION_PROLONGATION"
    RESOURCE_CONTENTION = "RESOURCE_CONTENTION"


class OrderDelayAttribution(BaseModel):
    order_id: str
    due_minute: int
    planned_finish_minute: int | None = None
    actual_finish_minute: int | None = None
    late_by_minutes: int = 0
    on_time: bool = True
    primary_cause: DelayCauseCategory = DelayCauseCategory.NO_DELAY
    cause_explanation: str = ""
    attribution_details: dict[str, Any] = Field(default_factory=dict)
    mitigation_recommendation: str = ""


class BacktestScenarioReport(BaseModel):
    scenario_id: str
    title: str
    orders_count: int
    planned_makespan: int
    actual_makespan: int
    b_solver_makespan: int
    planned_late_orders: int
    actual_late_orders: int
    b_solver_late_orders: int
    planned_twt: float
    actual_twt: float
    b_solver_twt: float
    b_solver_feasibility: FeasibilityVerdict = FeasibilityVerdict.FEASIBLE
    reactive_reschedule_available: bool = False
    reactive_twt: float | None = None
    reactive_makespan: int | None = None
    delay_attributions: list[OrderDelayAttribution] = Field(default_factory=list)


class MultiScenarioBacktestBatchReport(BaseModel):
    schema_version: str = "FERX-P23-W2-BACKTEST-REPORT-1.0"
    scenarios: list[BacktestScenarioReport]
    total_scenarios: int
    total_orders_evaluated: int
    actual_total_late_orders: int
    b_solver_total_late_orders: int
    root_cause_distribution: dict[str, int]
    summary_findings: list[str]
    expected_scenario_files: int = 0
    loaded_scenario_files: int = 0
    missing_scenario_files: list[str] = Field(default_factory=list)
    feasible_scenario_count: int = 0
    data_origin: str = "SYNTHETIC"
    real_backtest_status: str = "PENDING_INPUT_NOT_RUN"


def parse_d_backtest_instance(raw_data: dict[str, Any]) -> tuple[SchedulingInstance, dict[str, Any]]:
    """Adapts D Line FERX-P23-W2-BACKTEST-0.1 json into SchedulingInstance and metadata."""
    scenario_id = raw_data.get("scenario_id", "UNKNOWN-BT-SHOP")

    machines: list[Machine] = []
    for r in raw_data.get("resources", []):
        cal = r.get("calendar", {})
        windows = [(int(w[0]), int(w[1])) for w in cal.get("windows", [])]
        downtimes = [(int(dt[0]), int(dt[1])) for dt in cal.get("downtimes", [])]
        machines.append(Machine(id=r["resource_id"], working_windows=windows, downtime=downtimes))

    orders: list[Order] = []
    for o in raw_data.get("work_orders", []):
        ops: list[Operation] = []
        for op in o.get("operations", []):
            dur_map = {m_id: int(dur) for m_id, dur in op.get("durations", {}).items()}
            ops.append(
                Operation(
                    id=op["op_id"],
                    predecessor_ids=op.get("predecessors", []),
                    eligible_minutes=dur_map,
                    setup_family="DEFAULT",
                )
            )
        orders.append(
            Order(
                id=o["order_id"],
                weight=1.0,
                release_minute=int(o.get("release", 0)),
                due_minute=int(o.get("due", 0)),
                operations=ops,
            )
        )

    instance = SchedulingInstance(
        scenario_id=scenario_id,
        tenant_id=raw_data.get("tenant_id", "DEMO-T1"),
        task_id=raw_data.get("task_id", f"{scenario_id}-BACKTEST"),
        trace_id=raw_data.get("trace_id", f"{scenario_id}-TRACE"),
        source_ref=raw_data.get("source_ref", "D-LINE synthetic backtest"),
        machines=machines,
        orders=orders,
        setup=SetupRule(same_family_minutes=0, different_family_minutes=0),
    )

    metadata = {
        "title": raw_data.get("title", ""),
        "note": raw_data.get("note", ""),
        "historical_result": raw_data.get("historical_result", {}),
    }

    return instance, metadata


def attribute_order_delays(
    work_orders: list[dict[str, Any]],
    historical_result: dict[str, Any],
) -> list[OrderDelayAttribution]:
    """Diagnoses and attributes delay root causes for orders in a backtest scenario."""
    attributions: list[OrderDelayAttribution] = []

    planned_sched = historical_result.get("planned_schedule", {})
    actual_sched = historical_result.get("actual_schedule", {})
    extra_downtimes = historical_result.get("actual_extra_downtime", [])
    order_comp = historical_result.get("order_completion", {})

    # Map order to operations
    order_ops_map: dict[str, list[dict[str, Any]]] = {}
    for wo in work_orders:
        order_ops_map[wo["order_id"]] = wo.get("operations", [])

    for wo in work_orders:
        oid = wo["order_id"]
        due = int(wo.get("due", 0))
        rel = int(wo.get("release", 0))
        ops = order_ops_map.get(oid, [])

        comp_info = order_comp.get(oid, {})
        actual_finish = comp_info.get("actual_finish")
        late_by = int(comp_info.get("late_by", 0))
        is_on_time = comp_info.get("on_time", late_by <= 0)

        # Planned finish
        planned_finish = None
        for op in ops:
            op_id = op["op_id"]
            if op_id in planned_sched:
                p_end = planned_sched[op_id]["end"]
                if planned_finish is None or p_end > planned_finish:
                    planned_finish = p_end

        if is_on_time and late_by <= 0:
            attributions.append(
                OrderDelayAttribution(
                    order_id=oid,
                    due_minute=due,
                    planned_finish_minute=planned_finish,
                    actual_finish_minute=actual_finish,
                    late_by_minutes=0,
                    on_time=True,
                    primary_cause=DelayCauseCategory.NO_DELAY,
                    cause_explanation=f"工单 {oid} 交付准时（交期 {due}m，实际完工 {actual_finish}m，节拍余量 {due - actual_finish}m）。",
                    attribution_details={"slack_minutes": due - actual_finish if actual_finish else 0},
                    mitigation_recommendation="维持当前工序节拍与机台调度队列，无需额外人工干预。",
                )
            )
            continue

        # Diagnose delay causes
        # 1. Check structural lead time deficit (min processing duration > available lead time)
        min_proc_sum = 0
        for op in ops:
            durs = op.get("durations", {}).values()
            min_proc_sum += min(durs) if durs else 0

        available_lead_time = due - rel
        if min_proc_sum > available_lead_time:
            deficit = min_proc_sum - available_lead_time
            attributions.append(
                OrderDelayAttribution(
                    order_id=oid,
                    due_minute=due,
                    planned_finish_minute=planned_finish,
                    actual_finish_minute=actual_finish,
                    late_by_minutes=late_by,
                    on_time=False,
                    primary_cause=DelayCauseCategory.STRUCTURAL_LEAD_TIME_DEFICIT,
                    cause_explanation=(
                        f"交期物理不可达（工单 {oid} 最小加工工期 {min_proc_sum}m > 可用交期窗口 "
                        f"{available_lead_time}m，结构性工期赤字 {deficit}m，实际延期 {late_by}m）。"
                    ),
                    attribution_details={
                        "min_processing_minutes": min_proc_sum,
                        "available_lead_time": available_lead_time,
                        "deficit_minutes": deficit,
                    },
                    mitigation_recommendation="商务交期重议或前移释放时间（工单提早下达），常规排程优化无法消除物理工时硬缺口。",
                )
            )
            continue

        # 2. Check unplanned downtime overlap/blocking
        hit_downtime = False
        dt_detail: dict[str, Any] = {}
        for dt_item in extra_downtimes:
            # Format: ["M2", [150, 210]] or dict
            if isinstance(dt_item, list) and len(dt_item) >= 2:
                dt_mach = dt_item[0]
                dt_start, dt_end = dt_item[1][0], dt_item[1][1]
            elif isinstance(dt_item, dict):
                dt_mach = dt_item.get("resource_id", "")
                dt_start, dt_end = dt_item.get("start", 0), dt_item.get("end", 0)
            else:
                continue

            # Check if any operation runs on this machine
            for op in ops:
                op_id = op["op_id"]
                actual_op = actual_sched.get(op_id, {})
                if actual_op.get("resource_id") == dt_mach:
                    a_start = actual_op.get("start", 0)
                    a_end = actual_op.get("end", 0)
                    # If execution was pushed to or after downtime
                    if a_start >= dt_start or (a_start < dt_end and a_end > dt_start):
                        hit_downtime = True
                        dt_detail = {
                            "machine_id": dt_mach,
                            "downtime_window": [dt_start, dt_end],
                            "downtime_duration": dt_end - dt_start,
                            "affected_operation": op_id,
                            "operation_start": a_start,
                        }
                        break
            if hit_downtime:
                break

        if hit_downtime:
            attributions.append(
                OrderDelayAttribution(
                    order_id=oid,
                    due_minute=due,
                    planned_finish_minute=planned_finish,
                    actual_finish_minute=actual_finish,
                    late_by_minutes=late_by,
                    on_time=False,
                    primary_cause=DelayCauseCategory.UNPLANNED_DOWNTIME,
                    cause_explanation=(
                        f"突发设备停机延误（机台 {dt_detail['machine_id']} 在执行期发生突发停机 "
                        f"[{dt_detail['downtime_window'][0]}, {dt_detail['downtime_window'][1]}) 历时 {dt_detail['downtime_duration']}m，"
                        f"阻塞工序 {dt_detail['affected_operation']}，将工单完工推迟至 {actual_finish}m，导致延期 {late_by}m）。"
                    ),
                    attribution_details=dt_detail,
                    mitigation_recommendation="触发动态重排产引擎（Reactive Rescheduling），将受阻工序贴紧机台复工时刻紧凑排程，或转产至同类机台。",
                )
            )
            continue

        # 3. Check operation duration prolongation
        prolonged = False
        prolong_detail: dict[str, Any] = {}
        for op in ops:
            op_id = op["op_id"]
            if op_id in actual_sched and op_id in planned_sched:
                act_dur = actual_sched[op_id]["end"] - actual_sched[op_id]["start"]
                plan_dur = planned_sched[op_id]["end"] - planned_sched[op_id]["start"]
                if act_dur > plan_dur:
                    prolonged = True
                    prolong_detail[op_id] = {"planned_dur": plan_dur, "actual_dur": act_dur}

        if prolonged:
            attributions.append(
                OrderDelayAttribution(
                    order_id=oid,
                    due_minute=due,
                    planned_finish_minute=planned_finish,
                    actual_finish_minute=actual_finish,
                    late_by_minutes=late_by,
                    on_time=False,
                    primary_cause=DelayCauseCategory.OPERATION_PROLONGATION,
                    cause_explanation=f"工序加工用时漂移超时（实际加工工时超过计划工时定额，累积导致延期 {late_by}m）。",
                    attribution_details=prolong_detail,
                    mitigation_recommendation="工艺节拍校准与操作员标准化作业，结合维保排查刀具磨损或加工转速偏离。",
                )
            )
            continue

        # 4. Default to resource contention
        attributions.append(
            OrderDelayAttribution(
                order_id=oid,
                due_minute=due,
                planned_finish_minute=planned_finish,
                actual_finish_minute=actual_finish,
                late_by_minutes=late_by,
                on_time=False,
                primary_cause=DelayCauseCategory.RESOURCE_CONTENTION,
                cause_explanation=f"多工单资源排队竞争等待（机台饱和度高，排队等待耗尽缓冲，累积延期 {late_by}m）。",
                attribution_details={},
                mitigation_recommendation="调整工单权重优先级或自适应局部搜索再优化，均衡机台负荷。",
            )
        )

    return attributions


def evaluate_backtest_scenario(
    raw_json_path: Path | str,
    time_limit_seconds: float = 1.0,
) -> tuple[BacktestScenarioReport, ScheduleCandidate]:
    """Runs end-to-end evaluation and delay attribution on a single D-line backtest file."""
    path = Path(raw_json_path)
    with open(path, encoding="utf-8") as f:
        data = json.load(f)

    instance, metadata = parse_d_backtest_instance(data)
    hist = metadata.get("historical_result", {})
    order_comp = hist.get("order_completion", {})
    summary = hist.get("summary", {})

    # 1. Run B-Line baseline & solver
    base_sched, _, _ = EarliestDueDateBaseline.solve(instance)
    solver = ImprovedLocalSearchSolver(seed=42, time_limit_seconds=time_limit_seconds)
    cand = solver.solve(instance, baseline_schedule=base_sched)

    # 2. Independent verification of candidate
    rep = IndependentVerifier.verify(instance, cand.schedule)

    # 3. Calculate planned / actual metrics
    planned_makespan = 0
    for p_info in hist.get("planned_schedule", {}).values():
        planned_makespan = max(planned_makespan, p_info.get("end", 0))

    actual_makespan = summary.get("makespan_actual", 0)

    actual_late_count = summary.get("late", 0)
    actual_twt = sum(c.get("late_by", 0) for c in order_comp.values())

    planned_late_count = 0
    planned_twt = 0.0
    for o in instance.orders:
        op_ends = [hist.get("planned_schedule", {}).get(op.id, {}).get("end", 0) for op in o.operations]
        if op_ends:
            p_finish = max(op_ends)
            if p_finish > o.due_minute:
                planned_late_count += 1
                planned_twt += (p_finish - o.due_minute) * o.weight

    # 4. Perform delay attribution
    attributions = attribute_order_delays(data.get("work_orders", []), hist)

    # 5. Check reactive rescheduling if extra downtime exists
    extra_downtimes = hist.get("actual_extra_downtime", [])
    reactive_available = len(extra_downtimes) > 0
    reactive_twt = None
    reactive_makespan = None

    if reactive_available:
        # Create reactive instance incorporating actual_extra_downtime
        reactive_machines: list[Machine] = []
        for m in instance.machines:
            new_dt = list(m.downtime)
            for edt in extra_downtimes:
                if isinstance(edt, list) and len(edt) >= 2 and edt[0] == m.id:
                    new_dt.append((edt[1][0], edt[1][1]))
                elif isinstance(edt, dict) and edt.get("resource_id") == m.id:
                    new_dt.append((edt.get("start", 0), edt.get("end", 0)))
            reactive_machines.append(Machine(id=m.id, working_windows=m.working_windows, downtime=new_dt))

        reactive_inst = SchedulingInstance(
            scenario_id=f"{instance.scenario_id}-REACTIVE",
            tenant_id=instance.tenant_id,
            task_id=f"{instance.task_id}-REACTIVE",
            trace_id=f"{instance.trace_id}-REACTIVE",
            machines=reactive_machines,
            orders=instance.orders,
            setup=instance.setup,
        )
        r_solver = ImprovedLocalSearchSolver(seed=42, time_limit_seconds=time_limit_seconds)
        r_cand = r_solver.solve(reactive_inst)
        reactive_twt = r_cand.metrics.total_weighted_tardiness
        reactive_makespan = r_cand.metrics.makespan

    scenario_rep = BacktestScenarioReport(
        scenario_id=instance.scenario_id,
        title=metadata.get("title", ""),
        orders_count=len(instance.orders),
        planned_makespan=planned_makespan,
        actual_makespan=actual_makespan,
        b_solver_makespan=cand.metrics.makespan,
        planned_late_orders=planned_late_count,
        actual_late_orders=actual_late_count,
        b_solver_late_orders=cand.metrics.tardy_jobs_count,
        planned_twt=planned_twt,
        actual_twt=actual_twt,
        b_solver_twt=cand.metrics.total_weighted_tardiness,
        b_solver_feasibility=FeasibilityVerdict.FEASIBLE if rep.is_feasible else FeasibilityVerdict.INFEASIBLE,
        reactive_reschedule_available=reactive_available,
        reactive_twt=reactive_twt,
        reactive_makespan=reactive_makespan,
        delay_attributions=attributions,
    )

    return scenario_rep, cand


def run_all_d_backtest_scenarios(
    fixtures_dir: Path | str | None = None,
) -> MultiScenarioBacktestBatchReport:
    """Executes scheduling and delay attribution across all five D-line synthetic backtest instances."""
    if fixtures_dir is None:
        fixtures_dir = Path(__file__).parent / "fixtures" / "d_backtest"

    fdir = Path(fixtures_dir)
    target_files = [
        "backtest_shop_01.json",
        "backtest_shop_02.json",
        "backtest_shop_03-r1.json",
        "backtest_shop_04.json",
        "backtest_shop_05.json",
    ]

    scenarios: list[BacktestScenarioReport] = []
    cause_counts: dict[str, int] = {}
    total_orders = 0
    actual_late = 0
    solver_late = 0
    missing_files = [fname for fname in target_files if not (fdir / fname).exists()]

    for fname in target_files:
        fpath = fdir / fname
        if not fpath.exists():
            continue
        s_rep, _ = evaluate_backtest_scenario(fpath)
        scenarios.append(s_rep)
        total_orders += s_rep.orders_count
        actual_late += s_rep.actual_late_orders
        solver_late += s_rep.b_solver_late_orders

        for attr in s_rep.delay_attributions:
            c_name = attr.primary_cause.value
            cause_counts[c_name] = cause_counts.get(c_name, 0) + 1

    loaded_count = len(scenarios)
    feasible_count = sum(1 for s in scenarios if s.b_solver_feasibility == FeasibilityVerdict.FEASIBLE)
    loaded_ids = ", ".join(s.scenario_id for s in scenarios) if scenarios else "无"
    missing_text = ", ".join(missing_files) if missing_files else "无"
    findings = [
        (
            f"合成回测样本：期望 {len(target_files)} 个文件，实际加载并完成校验 {loaded_count} 个"
            f"（{loaded_ids}）。缺失文件：{missing_text}。"
            "数据属性为 SYNTHETIC，不是真实生产回测。真实 D 回测保持 PENDING_INPUT/NOT_RUN。"
        ),
        (
            f"已加载样本的独立约束校验可行 {feasible_count}/{loaded_count}。"
            "未加载或未完成的样本不计入可行数。"
        ),
    ]
    shop03 = next((s for s in scenarios if s.scenario_id == "BT-SHOP-03"), None)
    if shop03 is None:
        findings.append("BT-SHOP-03 未加载，不报告停机归因或重排结果。")
    else:
        findings.append(
            "BT-SHOP-03 已加载。"
            f" reactive_twt={shop03.reactive_twt}, reactive_makespan={shop03.reactive_makespan}。"
            "延期归因以该样本的 delay_attributions 为准。"
        )
    shop05 = next((s for s in scenarios if s.scenario_id == "BT-SHOP-05"), None)
    if shop05 is None:
        findings.append("BT-SHOP-05 未加载，不报告结构性缺口。")
    else:
        findings.append("BT-SHOP-05 已加载。结构性交期缺口以该样本的 delay_attributions 为准。")
    normal = [s for s in scenarios if s.scenario_id in {"BT-SHOP-01", "BT-SHOP-02", "BT-SHOP-04"}]
    feasible_on_time = [
        s
        for s in normal
        if s.b_solver_feasibility == FeasibilityVerdict.FEASIBLE
        and s.b_solver_twt == 0.0
        and s.b_solver_late_orders == 0
    ]
    infeasible_normal = [s for s in normal if s.b_solver_feasibility != FeasibilityVerdict.FEASIBLE]
    if feasible_on_time and not missing_files:
        names = "、".join(s.scenario_id for s in feasible_on_time)
        findings.append(f"已加载且独立校验可行的 {names} 在本次运行中 b_solver_twt=0.0。")
    if infeasible_normal:
        names = "、".join(s.scenario_id for s in infeasible_normal)
        findings.append(f"{names} 未通过独立校验，不把缺省目标值当作准时比较。")
    elif missing_files:
        findings.append("存在缺失样本，不对未加载场景宣称满额可行或全部准时。")

    return MultiScenarioBacktestBatchReport(
        scenarios=scenarios,
        total_scenarios=loaded_count,
        total_orders_evaluated=total_orders,
        actual_total_late_orders=actual_late,
        b_solver_total_late_orders=solver_late,
        root_cause_distribution=cause_counts,
        summary_findings=findings,
        expected_scenario_files=len(target_files),
        loaded_scenario_files=loaded_count,
        missing_scenario_files=missing_files,
        feasible_scenario_count=feasible_count,
        data_origin="SYNTHETIC",
        real_backtest_status="PENDING_INPUT_NOT_RUN",
    )
