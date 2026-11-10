"""Unit tests for the End-to-End Pipeline on Scenario W1-SHOP-01."""

import json
from pathlib import Path

from prep.p2.scheduling.fixtures.w1_shop_01 import get_w1_shop_01_instance
from prep.p2.scheduling.models import FeasibilityVerdict, OptimalityStatus
from prep.p2.scheduling.pipeline import (
    export_w1_candidate_file,
    run_rescheduling_pipeline,
)
from prep.p2.scheduling.verifier import IndependentVerifier


def test_pipeline_w1_shop_01_end_to_end(tmp_path: Path):
    instance = get_w1_shop_01_instance()
    candidate = run_rescheduling_pipeline(instance, seed=42)

    # 1. Check top-level contract fields
    assert candidate.schema_version == "W1.0-DRAFT"
    assert candidate.tenant_id == "DEMO-T1"
    assert candidate.scenario_id == "W1-SHOP-01"
    assert candidate.task_id == "W1-RESCHEDULE-01"
    assert candidate.trace_id == "W1-RESCHEDULE-01-TRACE"

    # 2. Check Feasibility
    assert candidate.feasibility_report.is_feasible is True
    assert candidate.feasibility_report.verdict == FeasibilityVerdict.FEASIBLE

    # 3. Independent Verification
    report = IndependentVerifier.verify(instance, candidate.schedule)
    assert report.is_feasible is True

    # 4. Check Objective Values
    # In W1-SHOP-01, both J1 and J2 can complete before their deadlines (due 90 and 95)
    assert candidate.metrics.total_weighted_tardiness == 0.0
    assert candidate.metrics.tardy_jobs_count == 0
    assert candidate.optimality == OptimalityStatus.PROVEN_OPTIMAL

    # 5. Check UTC timestamps populated
    for op in candidate.schedule:
        assert op.start_utc is not None
        assert op.end_utc is not None
        assert op.start_utc.endswith("Z")
        assert op.end_utc.endswith("Z")

    # 6. Test JSON export and round-trip
    export_file = tmp_path / "W1-SHOP-01.candidate.json"
    exported_path = export_w1_candidate_file(export_file)
    assert exported_path.exists()

    with open(exported_path, "r", encoding="utf-8") as f:
        loaded = json.load(f)

    assert loaded["scenario_id"] == "W1-SHOP-01"
    assert loaded["feasibility_report"]["is_feasible"] is True
    assert len(loaded["schedule"]) == 3
