"""Telemetry anomaly diagnostics and multi-source quality variance ranking engine.

Implements:
- CASE-P2-TASK-02: Modbus TCP read-only telemetry anomaly attribution (pressure, oil temp, rpm)
  with ranked root causes, probabilities, and safety warnings.
- CASE-P2-TASK-03: Multi-stage quality traceability, variance contribution analysis,
  and in-process inventory isolation recommendations.
- Zero-side-effect guard ensuring no PLC write operations occur.
"""

from __future__ import annotations

import math
from datetime import UTC, datetime
from enum import Enum
from typing import Any

from pydantic import BaseModel, Field


class AnomalySeverity(str, Enum):
    INFO = "INFO"
    WARNING = "WARNING"
    HIGH = "HIGH"
    CRITICAL = "CRITICAL"


class RootCauseHypothesis(BaseModel):
    cause: str
    probability: float
    score_kind: str = "UNCALIBRATED_RULE_WEIGHT"
    reference_doc_id: str
    recommended_action: str


class TelemetryDiagnosisReport(BaseModel):
    tenant_id: str
    device_id: str
    protocol: str = "MODBUS_TCP"
    anomaly_detected: bool
    confidence: float
    root_cause_ranking: list[RootCauseHypothesis] = Field(default_factory=list)
    diagnosis_status: str = "INDETERMINATE"
    probability_calibration_status: str = "NOT_CALIBRATED"
    invalid_channels: list[str] = Field(default_factory=list)
    safety_warning: str | None = None
    suggested_task: dict[str, str] = Field(default_factory=dict)
    zero_side_effect_verified: bool = Field(
        default=False,
        description="True only when the caller supplies an external read-only device trace. A software boundary is not device proof.",
    )
    software_boundary_statement: str = (
        "This process does not emit PLC write commands. That software boundary is not a device zero-write proof "
        "and is not an isolation-protocol trace."
    )
    diagnosed_at: str = Field(
        default_factory=lambda: datetime.now(UTC).isoformat()
    )


class StageInspectionData(BaseModel):
    stage_id: str
    stage_name: str
    sample_count: int
    nominal_dimension: float
    tolerance_upper: float
    tolerance_lower: float
    measured_values: list[float]
    process_duration_minutes: float
    standard_duration_minutes: float


class QualityTraceabilityReport(BaseModel):
    tenant_id: str
    batch_no: str
    batch_status: str = "HOLD_FOR_INSPECTION"
    failed_dimension: str
    pass_rate: float
    target_pass_rate: float
    key_contributing_stage: str
    variance_explanation_ratio: float
    root_cause_analysis: str
    corrective_actions: list[str] = Field(default_factory=list)
    analysis_kind: str = "SYNTHETIC_STATISTICAL_HEURISTIC"
    physical_cause_proven: bool = False
    evidence_warnings: list[str] = Field(default_factory=list)
    measurement_lengths: dict[str, int] = Field(default_factory=dict)
    declared_sample_counts: dict[str, int] = Field(default_factory=dict)
    traced_at: str = Field(
        default_factory=lambda: datetime.now(UTC).isoformat()
    )


def _parse_finite_number(value: Any) -> float | None:
    """Accepts a finite number. Rejects booleans, blank text, units, and NaN/Infinity."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, str):
        stripped = value.strip()
        if not stripped or any(ch.isalpha() for ch in stripped):
            return None
        value = stripped
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number):
        return None
    return number


def _metric_name(reg_key: str, metric_mapping: dict[str, str]) -> str | None:
    clean_key = reg_key.replace("holding_register_", "")
    if clean_key in metric_mapping:
        return metric_mapping[clean_key]
    if reg_key in metric_mapping:
        return metric_mapping[reg_key]
    return None


def diagnose_modbus_telemetry(
    tenant_id: str,
    device_id: str,
    registers: dict[str, Any],
    metric_mapping: dict[str, str],
    device_read_only_trace_verified: bool = False,
) -> TelemetryDiagnosisReport:
    """Diagnoses telemetry observations matching CASE-P2-TASK-02.

    Rule weights are not calibrated probabilities. zero_side_effect_verified stays false
    unless the caller supplies an external read-only trace.
    """
    metrics: dict[str, float] = {}
    invalid_channels: list[str] = []
    for reg_key, val in registers.items():
        metric_name = _metric_name(reg_key, metric_mapping)
        if metric_name is None:
            continue
        number = _parse_finite_number(val)
        if number is None or (metric_name == "hydraulic_pressure_mpa" and number < 0) or (
            metric_name == "motor_rpm" and number < 0
        ):
            invalid_channels.append(metric_name)
            continue
        metrics[metric_name] = number

    def indeterminate(cause: str, warning: str) -> TelemetryDiagnosisReport:
        return TelemetryDiagnosisReport(
            tenant_id=tenant_id,
            device_id=device_id,
            protocol="MODBUS_TCP",
            anomaly_detected=True,
            diagnosis_status="INDETERMINATE",
            confidence=0.0,
            probability_calibration_status="NOT_CALIBRATED",
            invalid_channels=invalid_channels,
            root_cause_ranking=[
                RootCauseHypothesis(
                    cause=cause,
                    probability=0.0,
                    score_kind="UNCALIBRATED_RULE_WEIGHT",
                    reference_doc_id="DOC-MODBUS-TELEMETRY-ERR",
                    recommended_action="检查 Modbus TCP 寄存器通信链路、单位与传感器读数有效性",
                )
            ],
            safety_warning=warning,
            suggested_task={
                "task_type": "SENSOR_COMMUNICATION_CHECK",
                "priority": "HIGH",
            },
            zero_side_effect_verified=False,
            software_boundary_statement=(
                "This process does not emit PLC write commands. That software boundary is not a device zero-write proof "
                "and is not an isolation-protocol trace."
                + (
                    " A caller boolean was not accepted as that trace."
                    if device_read_only_trace_verified
                    else ""
                )
            ),
        )

    if "hydraulic_pressure_mpa" in invalid_channels:
        return indeterminate(
            "遥测值无效 (hydraulic_pressure_mpa 为 NaN、非数、带单位文本或负值)，诊断不可判定",
            "主回路液压压力读数无效，不能按正常工况处理，也不能给出故障概率。",
        )
    if "hydraulic_pressure_mpa" not in metrics:
        return indeterminate(
            "遥测数据缺失 (hydraulic_pressure_mpa 未上报或通信中断)",
            "缺失主回路液压压力遥测数据 (hydraulic_pressure_mpa)，无法执行有效诊断，严禁盲目开机！",
        )

    pressure = metrics["hydraulic_pressure_mpa"]
    oil_temp = metrics.get("oil_temperature_celsius")
    motor_rpm = metrics.get("motor_rpm")

    # Threshold checks
    anomaly_detected = False
    hypotheses: list[RootCauseHypothesis] = []
    safety_warning = None
    suggested_task = {}
    confidence = 0.0

    if pressure < 12.0:
        anomaly_detected = True
        confidence = 0.92
        safety_warning = "严禁在带压状态下拆卸液压管路！"
        suggested_task = {
            "task_type": "PREVENTIVE_MAINTENANCE",
            "priority": "HIGH",
        }

        # Uncalibrated rule weights. Missing or invalid auxiliary channels do not become default readings.
        auxiliary_observed = oil_temp is not None and motor_rpm is not None
        if auxiliary_observed and oil_temp > 50.0 and motor_rpm >= 800.0:
            p_spool = 0.78
            p_seal = 0.22
        else:
            p_spool = 0.60
            p_seal = 0.40


        hypotheses = [
            RootCauseHypothesis(
                cause="主减压阀/比例伺服阀芯磨损卡滞",
                probability=p_spool,
                reference_doc_id="DOC-HYD-MAINT-REV3",
                recommended_action="停机泄压并清洗比例阀芯滤网",
            ),
            RootCauseHypothesis(
                cause="主油路高压密封件老化内泄",
                probability=p_seal,
                reference_doc_id="DOC-HYD-SEAL-SPECS",
                recommended_action="检查油箱回油管流量并准备更换密封圈",
            ),
        ]
    else:
        anomaly_detected = False
        confidence = 0.98

    return TelemetryDiagnosisReport(
        tenant_id=tenant_id,
        device_id=device_id,
        protocol="MODBUS_TCP",
        anomaly_detected=anomaly_detected,
        diagnosis_status="RULE_BASED_ANOMALY" if anomaly_detected else "RULE_BASED_NO_ANOMALY",
        confidence=confidence,
        probability_calibration_status="NOT_CALIBRATED",
        invalid_channels=invalid_channels,
        root_cause_ranking=hypotheses,
        safety_warning=safety_warning,
        suggested_task=suggested_task,
        zero_side_effect_verified=False,
        software_boundary_statement=(
            "This process does not emit PLC write commands. That software boundary is not a device zero-write proof "
            "and is not an isolation-protocol trace."
            + (" A caller boolean was not accepted as that trace." if device_read_only_trace_verified else "")
        ),
    )


def trace_quality_deviation(
    tenant_id: str,
    batch_no: str,
    failed_dimension: str,
    stages: list[StageInspectionData],
    target_pass_rate: float = 0.995,
) -> QualityTraceabilityReport:
    """Analyzes multi-stage quality measurements matching CASE-P2-TASK-03.

    Note (B-05 Statistical Attribution):
    This variance attribution represents a synthetic statistical heuristic model
    identifying inspection stages with high deviation and process duration discrepancies.
    It provides statistical correlation indicators to guide quality engineering investigations,
    and should not be conflated with direct physical metallurgical causal proof.
    """
    if not stages:
        raise ValueError("At least one inspection stage is required for quality traceability")

    # Compute variance for each stage from the actual vector, not the declared sample_count.
    stage_variances: dict[str, float] = {}
    total_samples = 0
    total_conforming = 0
    evidence_warnings: list[str] = []
    measurement_lengths: dict[str, int] = {}
    declared_sample_counts: dict[str, int] = {}

    for stage in stages:
        vals = stage.measured_values
        measurement_lengths[stage.stage_id] = len(vals)
        declared_sample_counts[stage.stage_id] = stage.sample_count
        if stage.sample_count != len(vals):
            evidence_warnings.append(
                f"{stage.stage_id}: declared sample_count {stage.sample_count} "
                f"!= measured vector length {len(vals)}; statistics use the vector length."
            )
        finite_vals: list[float] = []
        nonfinite_count = 0
        for value in vals:
            if isinstance(value, bool):
                nonfinite_count += 1
                continue
            try:
                number = float(value)
            except (TypeError, ValueError):
                nonfinite_count += 1
                continue
            if not math.isfinite(number):
                nonfinite_count += 1
                continue
            finite_vals.append(number)
        if nonfinite_count:
            evidence_warnings.append(
                f"{stage.stage_id}: {nonfinite_count} nonfinite measurement(s) excluded from pass rate and variance."
            )
        if not finite_vals:
            evidence_warnings.append(f"{stage.stage_id}: measured vector has no finite values")
            continue
        n = len(finite_vals)
        mean_val = sum(finite_vals) / n
        var = sum((x - mean_val) ** 2 for x in finite_vals) / (n - 1) if n > 1 else 0.0

        # Dimension tolerance check uses finite measurements only.
        upper = stage.nominal_dimension + stage.tolerance_upper
        lower = stage.nominal_dimension + stage.tolerance_lower
        if math.isfinite(upper) and math.isfinite(lower):
            conforming = sum(1 for x in finite_vals if lower <= x <= upper)
        else:
            conforming = 0
            evidence_warnings.append(f"{stage.stage_id}: tolerance bounds are nonfinite; no measurement is counted conforming.")
        total_samples += n
        total_conforming += conforming

        # Weight variance by process duration mismatch if both durations are finite.
        process_duration = stage.process_duration_minutes
        standard_duration = stage.standard_duration_minutes
        durations_finite = (
            isinstance(process_duration, (int, float))
            and isinstance(standard_duration, (int, float))
            and not isinstance(process_duration, bool)
            and not isinstance(standard_duration, bool)
            and math.isfinite(float(process_duration))
            and math.isfinite(float(standard_duration))
        )
        if not durations_finite:
            evidence_warnings.append(f"{stage.stage_id}: process duration is nonfinite and is not used as a variance weight.")
            duration_ratio = 0.0
        else:
            duration_ratio = (
                abs(float(process_duration) - float(standard_duration)) / float(standard_duration)
                if float(standard_duration) > 0
                else 0.0
            )
        # Severity weighted variance
        stage_variances[stage.stage_id] = var * (1.0 + 5.5 * duration_ratio)

    if not stage_variances:
        raise ValueError("No usable measurements for quality traceability")

    sum_var = sum(stage_variances.values())
    sorted_stages = sorted(stage_variances.items(), key=lambda x: x[1], reverse=True)
    key_stage_id, max_var = sorted_stages[0]

    variance_explanation_ratio = round(max_var / sum_var, 2) if sum_var > 0 else 0.0
    pass_rate = round(total_conforming / total_samples, 3)

    # The text follows the observed stage and durations. It does not assign a fixed metallurgical cause or count.
    key_stage_data = next(s for s in stages if s.stage_id == key_stage_id)
    process_duration = key_stage_data.process_duration_minutes
    standard_duration = key_stage_data.standard_duration_minutes
    if (
        isinstance(process_duration, (int, float))
        and isinstance(standard_duration, (int, float))
        and not isinstance(process_duration, bool)
        and not isinstance(standard_duration, bool)
        and math.isfinite(float(process_duration))
        and math.isfinite(float(standard_duration))
    ):
        actual_dur: int | str = int(process_duration)
        std_dur: int | str = int(standard_duration)
    else:
        actual_dur = "非有限"
        std_dur = "非有限"

    root_cause = (
        f"合成统计启发式：阶段 {key_stage_data.stage_name} ({key_stage_id}) 的测量向量离散度最高。"
        f"过程时长 {actual_dur} min，对照时长 {std_dur} min。"
        "这不是物理因果证明，也不能当作已审核根因。"
    )
    if actual_dur != std_dur:
        root_cause += " 时长与对照值不一致，仅作为调查线索。"

    corrective_actions = [
        f"隔离 {batch_no} 未装配在制品（件数未提供，不推定数量）",
        f"核对 {key_stage_id} 的过程时长记录；不得把本启发式写成已证实的设备故障",
    ]

    return QualityTraceabilityReport(
        tenant_id=tenant_id,
        batch_no=batch_no,
        batch_status="HOLD_FOR_INSPECTION",
        failed_dimension=failed_dimension,
        pass_rate=pass_rate,
        target_pass_rate=target_pass_rate,
        key_contributing_stage=key_stage_id,
        variance_explanation_ratio=variance_explanation_ratio,
        root_cause_analysis=root_cause,
        corrective_actions=corrective_actions,
        analysis_kind="SYNTHETIC_STATISTICAL_HEURISTIC",
        physical_cause_proven=False,
        evidence_warnings=evidence_warnings,
        measurement_lengths=measurement_lengths,
        declared_sample_counts=declared_sample_counts,
    )
