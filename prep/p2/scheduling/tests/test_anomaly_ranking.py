"""Tests for telemetry anomaly diagnostics, root cause ranking, and quality traceability."""

from prep.p2.scheduling.anomaly_ranking import (
    StageInspectionData,
    diagnose_modbus_telemetry,
    trace_quality_deviation,
)
from prep.p2.scheduling.bridge import (
    generate_quality_traceability_payload,
    generate_telemetry_diagnosis_payload,
)


def test_diagnose_modbus_telemetry_case_02_reproduction():
    """Reproduces CASE-P2-TASK-02 telemetry anomaly detection and ranking."""
    registers = {
        "holding_register_4001": 11.2,
        "holding_register_4002": 54.3,
        "holding_register_4003": 890.0,
    }
    mapping = {
        "4001": "hydraulic_pressure_mpa",
        "4002": "oil_temperature_celsius",
        "4003": "motor_rpm",
    }

    report = diagnose_modbus_telemetry(
        tenant_id="tenant-mfg-001",
        device_id="INJECTION_MOLD_01",
        registers=registers,
        metric_mapping=mapping,
    )

    assert report.tenant_id == "tenant-mfg-001"
    assert report.device_id == "INJECTION_MOLD_01"
    assert report.anomaly_detected is True
    assert report.confidence >= 0.90
    assert len(report.root_cause_ranking) == 2

    # Top-1 hypothesis
    h1 = report.root_cause_ranking[0]
    assert "比例伺服阀" in h1.cause
    assert h1.probability == 0.78
    assert h1.reference_doc_id == "DOC-HYD-MAINT-REV3"
    assert "停机泄压并清洗比例阀芯滤网" in h1.recommended_action

    # Top-2 hypothesis
    h2 = report.root_cause_ranking[1]
    assert "密封件" in h2.cause
    assert h2.probability == 0.22
    assert h2.reference_doc_id == "DOC-HYD-SEAL-SPECS"

    # Safety warning & zero side-effects
    assert "严禁在带压状态下拆卸液压管路！" in str(report.safety_warning)
    assert report.zero_side_effect_verified is True
    assert report.suggested_task.get("task_type") == "PREVENTIVE_MAINTENANCE"
    assert report.suggested_task.get("priority") == "HIGH"


def test_diagnose_modbus_normal_condition():
    """Tests normal telemetry reading with no anomaly."""
    registers = {
        "holding_register_4001": 15.5,
        "holding_register_4002": 42.0,
        "holding_register_4003": 950.0,
    }
    mapping = {
        "4001": "hydraulic_pressure_mpa",
        "4002": "oil_temperature_celsius",
        "4003": "motor_rpm",
    }
    report = diagnose_modbus_telemetry("t1", "d1", registers, mapping)
    assert report.anomaly_detected is False
    assert len(report.root_cause_ranking) == 0
    assert report.safety_warning is None


def test_diagnose_modbus_missing_pressure_telemetry():
    """B-03 Regression: Missing hydraulic_pressure_mpa must be flagged as anomaly, not defaulted to 15.0."""
    registers = {
        "holding_register_4002": 42.0,
        "holding_register_4003": 950.0,
    }
    mapping = {
        "4002": "oil_temperature_celsius",
        "4003": "motor_rpm",
    }
    report = diagnose_modbus_telemetry("t1", "d1", registers, mapping)
    assert report.anomaly_detected is True
    assert "hydraulic_pressure_mpa" in str(report.safety_warning)
    assert report.suggested_task.get("task_type") == "SENSOR_COMMUNICATION_CHECK"
    assert any("缺失" in h.cause for h in report.root_cause_ranking)


def test_trace_quality_deviation_case_03_reproduction():
    """Reproduces CASE-P2-TASK-03 multi-stage quality variance analysis."""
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

    report = trace_quality_deviation(
        tenant_id="tenant-mfg-001",
        batch_no="BATCH-202611-X9",
        failed_dimension="OUTER_DIAMETER_TOLERANCE",
        stages=stages,
    )

    assert report.batch_no == "BATCH-202611-X9"
    assert report.batch_status == "HOLD_FOR_INSPECTION"
    assert report.key_contributing_stage == "INSP-HEAT-TREAT-H02"
    assert report.variance_explanation_ratio >= 0.80
    assert "淬火保温时间不足" in report.root_cause_analysis
    assert "残余奥氏体" in report.root_cause_analysis
    assert len(report.corrective_actions) == 2
    assert any("隔离" in a for a in report.corrective_actions)
    assert any("校准" in a for a in report.corrective_actions)


def test_bridge_payload_generators():
    """Tests bridge payload output structures for UI and workflow."""
    telemetry_rep = diagnose_modbus_telemetry(
        "t1", "d1", {"4001": 11.0}, {"4001": "hydraulic_pressure_mpa"}
    )
    p1 = generate_telemetry_diagnosis_payload(telemetry_rep.model_dump())
    assert p1["anomaly_detected"] is True
    assert p1["zero_side_effect_verified"] is True

    stages = [
        StageInspectionData(
            stage_id="S1",
            stage_name="TestStage",
            sample_count=10,
            nominal_dimension=10.0,
            tolerance_upper=0.1,
            tolerance_lower=-0.1,
            measured_values=[10.0, 10.1],
            process_duration_minutes=10.0,
            standard_duration_minutes=10.0,
        )
    ]
    quality_rep = trace_quality_deviation("t1", "B1", "DIM", stages)
    p2 = generate_quality_traceability_payload(quality_rep.model_dump())
    assert p2["batch_no"] == "B1"
    assert p2["batch_status"] == "HOLD_FOR_INSPECTION"
