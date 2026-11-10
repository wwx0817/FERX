"""FERX-P23-W1-B: Command Line Interface for Scheduling Solver & Verification.

Provides a single-line command for independent line reviewers and coordinators:
uv run python -m prep.p2.scheduling.cli --scenario W1-SHOP-01 --export
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from prep.p2.scheduling.bridge import (
    generate_a_workflow_approval_payload,
    generate_c_web_payload,
)
from prep.p2.scheduling.fixtures.benchmark_cases import (
    get_fixed_hold_instance,
    get_multi_downtime_instance,
    get_rush_order_instance,
    get_setup_switching_instance,
    get_small_exact_benchmark_instance,
)
from prep.p2.scheduling.fixtures.w1_shop_01 import (
    get_w1_shop_01_all_downtime_instance,
    get_w1_shop_01_instance,
    get_w1_shop_01_no_machine_instance,
)
from prep.p2.scheduling.pipeline import run_rescheduling_pipeline


def main() -> int:
    parser = argparse.ArgumentParser(description="FERX P2/P3 W1-B Discrete Scheduling Runner")
    parser.add_argument(
        "--scenario",
        default="W1-SHOP-01",
        choices=[
            "W1-SHOP-01",
            "W1-SHOP-01-NO-MACHINE",
            "W1-SHOP-01-ALL-DOWNTIME",
            "W1-RUSH-ORDER",
            "W1-MULTI-DOWNTIME",
            "W1-SETUP-SWITCHING",
            "BENCHMARK-SMALL",
            "FIXED-HOLD",
        ],
        help="Scenario ID to execute",
    )
    parser.add_argument("--seed", type=int, default=42, help="Random seed for reproducibility")
    parser.add_argument("--time-limit", type=float, default=3.0, help="Time limit in seconds")
    parser.add_argument("--export", action="store_true", help="Export candidate JSON")
    parser.add_argument("--export-web", action="store_true", help="Export C-Web Workbench mock payload")
    parser.add_argument("--export-approval", action="store_true", help="Export Line A Approval Ticket payload")
    parser.add_argument("--output", type=str, default="", help="Custom output JSON path")

    parser.add_argument("--evaluate-stockout", action="store_true", help="Run CASE-P2-TASK-05 stockout evaluation & mitigation")
    parser.add_argument("--diagnose-telemetry", action="store_true", help="Run CASE-P2-TASK-02 Modbus telemetry diagnosis")
    parser.add_argument("--trace-quality", action="store_true", help="Run CASE-P2-TASK-03 multi-stage quality variance analysis")
    parser.add_argument("--query-knowledge", type=str, default="", help="Query industrial knowledge base & terminology")
    parser.add_argument("--run-backtest", action="store_true", help="Run batch evaluation & delay attribution on all 5 D-Line backtest scenarios")

    args = parser.parse_args()

    if args.evaluate_stockout:
        from prep.p2.scheduling.materials import (
            Material,
            PurchaseOrderNotice,
            evaluate_stockout_risk,
            solve_material_mitigated_schedule,
        )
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
        base_inst = get_w1_shop_01_instance()
        cand, strat = solve_material_mitigated_schedule(base_inst, ["J1"], postpone_minutes=60)
        out = {
            "stockout_evaluation": report.model_dump(),
            "mitigation_strategy": strat.model_dump(),
            "rescheduled_candidate": cand.model_dump(),
        }
        print(json.dumps(out, indent=2, ensure_ascii=False))
        return 0

    if args.diagnose_telemetry:
        from prep.p2.scheduling.anomaly_ranking import diagnose_modbus_telemetry
        diag = diagnose_modbus_telemetry(
            tenant_id="tenant-mfg-001",
            device_id="INJECTION_MOLD_01",
            registers={"holding_register_4001": 11.2, "holding_register_4002": 54.3, "holding_register_4003": 890.0},
            metric_mapping={"4001": "hydraulic_pressure_mpa", "4002": "oil_temperature_celsius", "4003": "motor_rpm"},
        )
        print(json.dumps(diag.model_dump(), indent=2, ensure_ascii=False))
        return 0

    if args.trace_quality:
        from prep.p2.scheduling.anomaly_ranking import (
            StageInspectionData,
            trace_quality_deviation,
        )
        stages = [
            StageInspectionData(
                stage_id="INSP-STAMPING-S01",
                stage_name="冲压成型",
                sample_count=50,
                nominal_dimension=45.0,
                tolerance_upper=0.05,
                tolerance_lower=-0.05,
                measured_values=[45.01, 45.02, 44.99, 45.03],
                process_duration_minutes=15.0,
                standard_duration_minutes=15.0,
            ),
            StageInspectionData(
                stage_id="INSP-HEAT-TREAT-H02",
                stage_name="热处理炉二区淬火",
                sample_count=50,
                nominal_dimension=45.0,
                tolerance_upper=0.05,
                tolerance_lower=-0.05,
                measured_values=[45.12, 45.14, 45.09, 45.18, 45.15],
                process_duration_minutes=45.0,
                standard_duration_minutes=60.0,
            ),
            StageInspectionData(
                stage_id="INSP-SURFACE-COAT-C01",
                stage_name="表面涂装",
                sample_count=50,
                nominal_dimension=45.0,
                tolerance_upper=0.05,
                tolerance_lower=-0.05,
                measured_values=[45.02, 45.01, 45.04],
                process_duration_minutes=20.0,
                standard_duration_minutes=20.0,
            ),
        ]
        trace = trace_quality_deviation(
            tenant_id="tenant-mfg-001",
            batch_no="BATCH-202611-X9",
            failed_dimension="OUTER_DIAMETER_TOLERANCE",
            stages=stages,
        )
        print(json.dumps(trace.model_dump(), indent=2, ensure_ascii=False))
        return 0

    if args.query_knowledge:
        from prep.p2.scheduling.knowledge_retrieval import DeterministicBM25Retriever
        retriever = DeterministicBM25Retriever()
        res = retriever.query(args.query_knowledge)
        print(json.dumps(res.model_dump(), indent=2, ensure_ascii=False))
        return 0

    if args.run_backtest:
        from prep.p2.scheduling.backtest import run_all_d_backtest_scenarios
        report = run_all_d_backtest_scenarios()
        print(json.dumps(report.model_dump(), indent=2, ensure_ascii=False))
        return 0

    if args.scenario == "W1-SHOP-01":
        instance = get_w1_shop_01_instance()
    elif args.scenario == "W1-SHOP-01-NO-MACHINE":
        instance = get_w1_shop_01_no_machine_instance()
    elif args.scenario == "W1-SHOP-01-ALL-DOWNTIME":
        instance = get_w1_shop_01_all_downtime_instance()
    elif args.scenario == "W1-RUSH-ORDER":
        instance = get_rush_order_instance()
    elif args.scenario == "W1-MULTI-DOWNTIME":
        instance = get_multi_downtime_instance()
    elif args.scenario == "W1-SETUP-SWITCHING":
        instance = get_setup_switching_instance()
    elif args.scenario == "BENCHMARK-SMALL":
        instance = get_small_exact_benchmark_instance()
    elif args.scenario == "FIXED-HOLD":
        instance = get_fixed_hold_instance()
    else:
        print(f"Unknown scenario: {args.scenario}", file=sys.stderr)
        return 1

    candidate = run_rescheduling_pipeline(
        instance=instance,
        seed=args.seed,
        time_limit_seconds=args.time_limit,
    )


    out_data = candidate.model_dump()
    print(json.dumps(out_data, indent=2, ensure_ascii=False))

    if args.export:
        out_path = Path(args.output) if args.output else Path(__file__).parent / "fixtures" / f"{args.scenario}.candidate.json"
        out_path.parent.mkdir(parents=True, exist_ok=True)
        with open(out_path, "w", encoding="utf-8") as f:
            json.dump(out_data, f, indent=2, ensure_ascii=False)
        print(f"\n[INFO] Candidate exported to: {out_path}", file=sys.stderr)

    if args.export_web:
        web_payload = generate_c_web_payload(candidate, instance)
        web_path = Path(__file__).parent / "fixtures" / f"{args.scenario}.web_workbench.json"
        with open(web_path, "w", encoding="utf-8") as f:
            json.dump(web_payload, f, indent=2, ensure_ascii=False)
        print(f"\n[INFO] C-Web Workbench mock payload exported to: {web_path}", file=sys.stderr)

    if args.export_approval:
        appr_payload = generate_a_workflow_approval_payload(candidate, instance)
        appr_path = Path(__file__).parent / "fixtures" / f"{args.scenario}.approval_ticket.json"
        with open(appr_path, "w", encoding="utf-8") as f:
            json.dump(appr_payload, f, indent=2, ensure_ascii=False)
        print(f"\n[INFO] Line A Approval Ticket payload exported to: {appr_path}", file=sys.stderr)

    return 0 if candidate.feasibility_report.is_feasible else 2


if __name__ == "__main__":
    sys.exit(main())
