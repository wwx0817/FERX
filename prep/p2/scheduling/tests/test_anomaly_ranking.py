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

    # Safety warning. The verified flag requires an external read-only trace, which this call does not supply.
    assert "严禁在带压状态下拆卸液压管路！" in str(report.safety_warning)
    assert report.zero_side_effect_verified is False
    assert report.probability_calibration_status == "NOT_CALIBRATED"
    assert report.root_cause_ranking[0].score_kind == "UNCALIBRATED_RULE_WEIGHT"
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
    assert report.analysis_kind == "SYNTHETIC_STATISTICAL_HEURISTIC"
    assert report.physical_cause_proven is False
    assert "合成统计启发式" in report.root_cause_analysis
    assert "INSP-HEAT-TREAT-H02" in report.root_cause_analysis
    assert "45" in report.root_cause_analysis and "60" in report.root_cause_analysis
    assert "残余奥氏体" not in report.root_cause_analysis
    assert len(report.corrective_actions) == 2
    assert any("隔离" in a for a in report.corrective_actions)
    assert all("420" not in a for a in report.corrective_actions)
    assert report.evidence_warnings
    assert report.measurement_lengths["INSP-HEAT-TREAT-H02"] == 5


def test_bridge_payload_generators():
    """Tests bridge payload output structures for UI and workflow."""
    telemetry_rep = diagnose_modbus_telemetry(
        "t1", "d1", {"4001": 11.0}, {"4001": "hydraulic_pressure_mpa"}
    )
    p1 = generate_telemetry_diagnosis_payload(telemetry_rep.model_dump())
    assert p1["anomaly_detected"] is True
    assert p1["zero_side_effect_verified"] is False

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


def test_nan_or_invalid_pressure_is_indeterminate_not_normal():
    """A present but non-finite pressure reading must not be treated as a healthy machine."""
    mapping = {"4001": "hydraulic_pressure_mpa", "4002": "oil_temperature_celsius"}
    nan_report = diagnose_modbus_telemetry(
        "t1",
        "d1",
        {"4001": float("nan"), "4002": 40.0},
        mapping,
    )
    assert nan_report.anomaly_detected is True
    assert nan_report.zero_side_effect_verified is False
    assert nan_report.model_dump().get("diagnosis_status") == "INDETERMINATE"
    assert "4001" in nan_report.model_dump().get("invalid_channels", []) or "hydraulic_pressure_mpa" in str(
        nan_report.model_dump().get("invalid_channels", [])
    )

    text_report = diagnose_modbus_telemetry("t1", "d1", {"4001": "11.2 MPa"}, mapping)
    assert text_report.anomaly_detected is True
    assert text_report.zero_side_effect_verified is False


def test_rule_weights_are_not_labeled_as_calibrated_probabilities():
    report = diagnose_modbus_telemetry(
        "t1",
        "d1",
        {"4001": 11.2, "4002": 54.3, "4003": 890.0},
        {"4001": "hydraulic_pressure_mpa", "4002": "oil_temperature_celsius", "4003": "motor_rpm"},
    )
    dumped = report.model_dump()
    assert report.root_cause_ranking[0].probability == 0.78
    assert dumped.get("probability_calibration_status") == "NOT_CALIBRATED"
    assert dumped["root_cause_ranking"][0].get("score_kind") == "UNCALIBRATED_RULE_WEIGHT"
    assert report.zero_side_effect_verified is False


def test_bridge_omitted_verified_flag_defaults_closed():
    payload = generate_telemetry_diagnosis_payload(
        {
            "tenant_id": "t1",
            "device_id": "d1",
            "protocol": "MODBUS_TCP",
            "anomaly_detected": True,
            "confidence": 0.0,
            "root_cause_ranking": [],
            "safety_warning": "missing",
            "suggested_task": {},
        }
    )
    assert payload["zero_side_effect_verified"] is False


def test_quality_trace_does_not_invent_fixed_cause_or_count():
    """Changing the measurement vector must not keep a quench sentence or an isolation count of 420."""
    stages = [
        StageInspectionData(
            stage_id="ASM-01",
            stage_name="装配工位",
            sample_count=99,
            nominal_dimension=10.0,
            tolerance_upper=0.1,
            tolerance_lower=-0.1,
            measured_values=[10.0, 12.5],
            process_duration_minutes=10.0,
            standard_duration_minutes=10.0,
        )
    ]
    report = trace_quality_deviation("t1", "BATCH-ALT", "ASM_DIM", stages)
    actions = " ".join(report.corrective_actions)
    dumped = report.model_dump()
    assert "420" not in actions
    assert "残余奥氏体" not in report.root_cause_analysis
    assert "淬火保温时间不足" not in report.root_cause_analysis
    assert dumped.get("physical_cause_proven") is False
    assert dumped.get("analysis_kind") == "SYNTHETIC_STATISTICAL_HEURISTIC"
    assert dumped.get("evidence_warnings")
    assert dumped.get("measurement_lengths", {}).get("ASM-01") == 2


def test_nonfinite_quality_measurements_are_not_silent_failures():
    """NaN is not a quiet nonconforming sample and does not produce an unwarned finite ratio."""
    import pytest

    mixed = trace_quality_deviation(
        "t1",
        "BATCH-NAN",
        "DIM",
        [
            StageInspectionData(
                stage_id="S1",
                stage_name="测量",
                sample_count=3,
                nominal_dimension=45.0,
                tolerance_upper=0.05,
                tolerance_lower=-0.05,
                measured_values=[float("nan"), 45.0, 45.1],
                process_duration_minutes=10.0,
                standard_duration_minutes=10.0,
            )
        ],
    )
    assert any("nonfinite" in warning for warning in mixed.evidence_warnings)
    # 45.0 conforms and 45.1 does not. NaN is excluded, so the rate is 1/2, not 1/3.
    assert mixed.pass_rate == 0.5
    assert mixed.pass_rate != 0.333

    with pytest.raises(ValueError):
        trace_quality_deviation(
            "t1",
            "BATCH-ALL-NAN",
            "DIM",
            [
                StageInspectionData(
                    stage_id="S1",
                    stage_name="测量",
                    sample_count=2,
                    nominal_dimension=45.0,
                    tolerance_upper=0.05,
                    tolerance_lower=-0.05,
                    measured_values=[float("nan"), float("inf")],
                    process_duration_minutes=10.0,
                    standard_duration_minutes=10.0,
                )
            ],
        )
