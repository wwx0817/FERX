"""Unit tests for the Independent Feasibility Verifier.

Tests adversarial corruptions:
- V01: Machine eligibility and duration tampering
- V02: Precedence inversion
- V03: Starting before order release minute
- V04: Single machine interval overlap
- V05: Calendar & Downtime violation
- V06: Setup time deficit
- V07: Operation duplication and omission
"""

from prep.p2.scheduling.fixtures.w1_shop_01 import get_w1_shop_01_instance
from prep.p2.scheduling.models import (
    ConstraintRuleId,
    FeasibilityVerdict,
    Machine,
    Operation,
    Order,
    ScheduledOperation,
    SchedulingInstance,
    SetupRule,
)
from prep.p2.scheduling.verifier import IndependentVerifier, compute_metrics


def test_verifier_valid_schedule():
    instance = get_w1_shop_01_instance()
    # A perfectly valid schedule:
    # J1-O1 on M1 [0, 20) (M1 downtime is [30, 90))
    # J1-O2 on M2 [20, 45)
    # J2-O1 on M2 [45, 75) (J2 release is 35)
    valid_schedule = [
        ScheduledOperation(job_id="J1", operation_id="J1-O1", machine_id="M1", start_minute=0, end_minute=20, setup_family="F1"),
        ScheduledOperation(job_id="J1", operation_id="J1-O2", machine_id="M2", start_minute=20, end_minute=45, setup_family="F1"),
        ScheduledOperation(job_id="J2", operation_id="J2-O1", machine_id="M2", start_minute=45, end_minute=75, setup_family="F1"),
    ]

    report = IndependentVerifier.verify(instance, valid_schedule)
    assert report.is_feasible is True
    assert report.verdict == FeasibilityVerdict.FEASIBLE
    assert len(report.violations) == 0

    metrics = compute_metrics(instance, valid_schedule)
    # J1 completes at 45 <= 90 (tardiness 0)
    # J2 completes at 75 <= 95 (tardiness 0)
    assert metrics.total_weighted_tardiness == 0.0
    assert metrics.makespan == 75
    assert metrics.tardy_jobs_count == 0


def test_verifier_v01_ineligible_machine_or_duration():
    instance = get_w1_shop_01_instance()
    # J1-O2 is only eligible on M2, let's maliciously put it on M1
    corrupt_schedule = [
        ScheduledOperation(job_id="J1", operation_id="J1-O1", machine_id="M1", start_minute=0, end_minute=20),
        ScheduledOperation(job_id="J1", operation_id="J1-O2", machine_id="M1", start_minute=20, end_minute=45),
        ScheduledOperation(job_id="J2", operation_id="J2-O1", machine_id="M2", start_minute=35, end_minute=65),
    ]

    report = IndependentVerifier.verify(instance, corrupt_schedule)
    assert report.is_feasible is False
    assert any(v.rule_id == ConstraintRuleId.V01_MACHINE_ELIGIBILITY for v in report.violations)


def test_verifier_v02_precedence_violation():
    instance = get_w1_shop_01_instance()
    # J1-O2 starts at 10, but its predecessor J1-O1 ends at 20!
    corrupt_schedule = [
        ScheduledOperation(job_id="J1", operation_id="J1-O1", machine_id="M1", start_minute=0, end_minute=20),
        ScheduledOperation(job_id="J1", operation_id="J1-O2", machine_id="M2", start_minute=10, end_minute=35),
        ScheduledOperation(job_id="J2", operation_id="J2-O1", machine_id="M2", start_minute=45, end_minute=75),
    ]

    report = IndependentVerifier.verify(instance, corrupt_schedule)
    assert report.is_feasible is False
    assert any(v.rule_id == ConstraintRuleId.V02_PRECEDENCE_ORDER for v in report.violations)


def test_verifier_v03_release_time_violation():
    instance = get_w1_shop_01_instance()
    # J2 release_minute is 35, let's schedule it at start_minute = 10
    corrupt_schedule = [
        ScheduledOperation(job_id="J1", operation_id="J1-O1", machine_id="M1", start_minute=0, end_minute=20),
        ScheduledOperation(job_id="J1", operation_id="J1-O2", machine_id="M2", start_minute=40, end_minute=65),
        ScheduledOperation(job_id="J2", operation_id="J2-O1", machine_id="M2", start_minute=10, end_minute=40),
    ]

    report = IndependentVerifier.verify(instance, corrupt_schedule)
    assert report.is_feasible is False
    assert any(v.rule_id == ConstraintRuleId.V03_RELEASE_TIME for v in report.violations)


def test_verifier_v04_machine_overlap():
    instance = get_w1_shop_01_instance()
    # Both J1-O2 and J2-O1 are on M2 with overlapping intervals [35, 60) and [40, 70)
    corrupt_schedule = [
        ScheduledOperation(job_id="J1", operation_id="J1-O1", machine_id="M1", start_minute=0, end_minute=20),
        ScheduledOperation(job_id="J1", operation_id="J1-O2", machine_id="M2", start_minute=35, end_minute=60),
        ScheduledOperation(job_id="J2", operation_id="J2-O1", machine_id="M2", start_minute=40, end_minute=70),
    ]

    report = IndependentVerifier.verify(instance, corrupt_schedule)
    assert report.is_feasible is False
    assert any(v.rule_id == ConstraintRuleId.V04_MACHINE_NO_OVERLAP for v in report.violations)


def test_verifier_v05_downtime_violation():
    instance = get_w1_shop_01_instance()
    # M1 downtime is [30, 90). Schedule J1-O1 on M1 from [35, 55)!
    corrupt_schedule = [
        ScheduledOperation(job_id="J1", operation_id="J1-O1", machine_id="M1", start_minute=35, end_minute=55),
        ScheduledOperation(job_id="J1", operation_id="J1-O2", machine_id="M2", start_minute=55, end_minute=80),
        ScheduledOperation(job_id="J2", operation_id="J2-O1", machine_id="M2", start_minute=80, end_minute=110),
    ]

    report = IndependentVerifier.verify(instance, corrupt_schedule)
    assert report.is_feasible is False
    assert any(v.rule_id == ConstraintRuleId.V05_CALENDAR_AND_DOWNTIME for v in report.violations)


def test_verifier_v07_missing_or_duplicate_op():
    instance = get_w1_shop_01_instance()
    # Omit J2-O1
    missing_schedule = [
        ScheduledOperation(job_id="J1", operation_id="J1-O1", machine_id="M1", start_minute=0, end_minute=20),
        ScheduledOperation(job_id="J1", operation_id="J1-O2", machine_id="M2", start_minute=20, end_minute=45),
    ]
    report = IndependentVerifier.verify(instance, missing_schedule)
    assert report.is_feasible is False
    assert any(v.rule_id == ConstraintRuleId.V07_OPERATION_INTEGRITY for v in report.violations)

    # Duplicate J1-O1
    duplicate_schedule = [
        ScheduledOperation(job_id="J1", operation_id="J1-O1", machine_id="M1", start_minute=0, end_minute=20),
        ScheduledOperation(job_id="J1", operation_id="J1-O1", machine_id="M1", start_minute=90, end_minute=110),
        ScheduledOperation(job_id="J1", operation_id="J1-O2", machine_id="M2", start_minute=110, end_minute=135),
        ScheduledOperation(job_id="J2", operation_id="J2-O1", machine_id="M2", start_minute=35, end_minute=65),
    ]
    report_dup = IndependentVerifier.verify(instance, duplicate_schedule)
    assert report_dup.is_feasible is False
    assert any(v.rule_id == ConstraintRuleId.V07_OPERATION_INTEGRITY for v in report_dup.violations)


def test_verifier_v06_setup_time_and_adversarial_family_tampering():
    """B-01 Regression: Verifies setup time check and intercepts forged setup_family attacks."""
    from prep.p2.scheduling.fixtures.benchmark_cases import get_setup_switching_instance

    instance = get_setup_switching_instance()
    # In setup_switching_instance:
    # J1-O1 is FAMILY_X, J2-O1 is FAMILY_Y, J3-O1 is FAMILY_X.
    # different_family_minutes is 15.

    # 1. Deficit gap on M1: J1-O1 [0, 20) (FAMILY_X), followed immediately by J2-O1 [20, 50) (FAMILY_Y) -> gap 0 < 15
    deficit_schedule = [
        ScheduledOperation(job_id="J1", operation_id="J1-O1", machine_id="M1", start_minute=0, end_minute=20, setup_family="FAMILY_X"),
        ScheduledOperation(job_id="J2", operation_id="J2-O1", machine_id="M1", start_minute=20, end_minute=50, setup_family="FAMILY_Y"),
        ScheduledOperation(job_id="J3", operation_id="J3-O1", machine_id="M2", start_minute=0, end_minute=30, setup_family="FAMILY_X"),
    ]
    report_deficit = IndependentVerifier.verify(instance, deficit_schedule)
    assert report_deficit.is_feasible is False
    assert any(v.rule_id == ConstraintRuleId.V06_SETUP_TIME for v in report_deficit.violations)

    # 2. Adversarial attack: Candidate disguises J2-O1 as FAMILY_X to bypass setup gap check!
    # Even if setup_family is forged, the verifier must detect family forgery AND enforce authoritative gap
    forged_schedule = [
        ScheduledOperation(job_id="J1", operation_id="J1-O1", machine_id="M1", start_minute=0, end_minute=20, setup_family="FAMILY_X"),
        ScheduledOperation(job_id="J2", operation_id="J2-O1", machine_id="M1", start_minute=20, end_minute=50, setup_family="FAMILY_X"),  # FORGED!
        ScheduledOperation(job_id="J3", operation_id="J3-O1", machine_id="M2", start_minute=0, end_minute=30, setup_family="FAMILY_X"),
    ]
    report_forged = IndependentVerifier.verify(instance, forged_schedule)
    assert report_forged.is_feasible is False
    v06_violations = [v for v in report_forged.violations if v.rule_id == ConstraintRuleId.V06_SETUP_TIME]
    assert len(v06_violations) >= 1
    # Check that either falsified family or gap violation is caught
    assert any("does not match authoritative" in v.message or "setup time violation" in v.message for v in v06_violations)


def test_default_family_label_cannot_hide_authoritative_changeover():
    """Reported DEFAULT must not skip a family mismatch or erase the changeover metric."""
    from prep.p2.scheduling.fixtures.benchmark_cases import get_setup_switching_instance

    instance = get_setup_switching_instance()
    schedule = [
        ScheduledOperation(job_id="J1", operation_id="J1-O1", machine_id="M1", start_minute=0, end_minute=20, setup_family="DEFAULT"),
        ScheduledOperation(job_id="J2", operation_id="J2-O1", machine_id="M1", start_minute=20, end_minute=45, setup_family="DEFAULT"),
        ScheduledOperation(job_id="J3", operation_id="J3-O1", machine_id="M2", start_minute=0, end_minute=20, setup_family="DEFAULT"),
    ]
    report = IndependentVerifier.verify(instance, schedule)
    assert report.is_feasible is False
    assert any("does not match authoritative" in v.message for v in report.violations)
    metrics = compute_metrics(instance, schedule)
    assert metrics.setup_count == 1
    assert metrics.setup_duration_minutes == instance.setup.different_family_minutes


def test_metrics_use_authoritative_family_when_labels_are_forged():
    """Same authoritative family must not be counted as a changeover because the labels differ."""
    from prep.p2.scheduling.fixtures.benchmark_cases import get_setup_switching_instance

    instance = get_setup_switching_instance()
    schedule = [
        ScheduledOperation(job_id="J1", operation_id="J1-O1", machine_id="M1", start_minute=0, end_minute=20, setup_family="FAMILY_X"),
        ScheduledOperation(job_id="J3", operation_id="J3-O1", machine_id="M1", start_minute=20, end_minute=40, setup_family="FAMILY_Z"),
        ScheduledOperation(job_id="J2", operation_id="J2-O1", machine_id="M2", start_minute=0, end_minute=25, setup_family="FAMILY_Y"),
    ]
    metrics = compute_metrics(instance, schedule)
    assert metrics.setup_count == 0
    report = IndependentVerifier.verify(instance, schedule)
    assert report.is_feasible is False
    assert any("does not match authoritative" in v.message for v in report.violations)


def test_same_family_boundary_and_changeover_across_downtime():
    """Same-family gap can be zero. A cross-family gap must still cover setup time when downtime sits in the gap."""
    machine = Machine(id="M1", working_windows=[(0, 200)], downtime=[(20, 30)])
    first = Order(
        id="J1",
        due_minute=80,
        operations=[Operation(id="J1-O1", eligible_minutes={"M1": 20}, setup_family="FA")],
    )
    second = Order(
        id="J2",
        due_minute=120,
        operations=[Operation(id="J2-O1", eligible_minutes={"M1": 20}, setup_family="FA")],
    )
    same_family = SchedulingInstance(
        scenario_id="SYN-SAME-FAMILY",
        task_id="SYN-SAME-FAMILY",
        trace_id="SYN-SAME-FAMILY",
        machines=[machine],
        orders=[first, second],
        setup=SetupRule(same_family_minutes=0, different_family_minutes=15),
    )
    adjacent = [
        ScheduledOperation(job_id="J1", operation_id="J1-O1", machine_id="M1", start_minute=40, end_minute=60, setup_family="FA"),
        ScheduledOperation(job_id="J2", operation_id="J2-O1", machine_id="M1", start_minute=60, end_minute=80, setup_family="FA"),
    ]
    same_report = IndependentVerifier.verify(same_family, adjacent)
    assert same_report.is_feasible is True
    assert compute_metrics(same_family, adjacent).setup_count == 0

    cross = SchedulingInstance(
        scenario_id="SYN-CROSS-FAMILY",
        task_id="SYN-CROSS-FAMILY",
        trace_id="SYN-CROSS-FAMILY",
        machines=[machine],
        orders=[
            first,
            Order(
                id="J2",
                due_minute=120,
                operations=[Operation(id="J2-O1", eligible_minutes={"M1": 20}, setup_family="FB")],
            ),
        ],
        setup=SetupRule(same_family_minutes=0, different_family_minutes=15),
    )
    short_gap = [
        ScheduledOperation(job_id="J1", operation_id="J1-O1", machine_id="M1", start_minute=0, end_minute=20, setup_family="FA"),
        ScheduledOperation(job_id="J2", operation_id="J2-O1", machine_id="M1", start_minute=30, end_minute=50, setup_family="FB"),
    ]
    short_report = IndependentVerifier.verify(cross, short_gap)
    assert short_report.is_feasible is False
    assert any(v.rule_id == ConstraintRuleId.V06_SETUP_TIME for v in short_report.violations)

    enough_gap = [
        ScheduledOperation(job_id="J1", operation_id="J1-O1", machine_id="M1", start_minute=0, end_minute=20, setup_family="FA"),
        ScheduledOperation(job_id="J2", operation_id="J2-O1", machine_id="M1", start_minute=40, end_minute=60, setup_family="FB"),
    ]
    enough_report = IndependentVerifier.verify(cross, enough_gap)
    assert enough_report.is_feasible is True
    assert compute_metrics(cross, enough_gap).setup_count == 1


def test_setup_gap_is_wall_clock_in_the_existing_interval_model():
    """The existing model compares start minus previous end. Downtime inside that gap is not subtracted."""
    machine = Machine(id="M1", working_windows=[(0, 200)], downtime=[(20, 30)])
    instance = SchedulingInstance(
        scenario_id="SYN-WALL-GAP",
        task_id="SYN-WALL-GAP",
        trace_id="SYN-WALL-GAP",
        machines=[machine],
        orders=[
            Order(
                id="J1",
                due_minute=80,
                operations=[Operation(id="J1-O1", eligible_minutes={"M1": 20}, setup_family="FA")],
            ),
            Order(
                id="J2",
                due_minute=120,
                operations=[Operation(id="J2-O1", eligible_minutes={"M1": 20}, setup_family="FB")],
            ),
        ],
        setup=SetupRule(same_family_minutes=0, different_family_minutes=15),
    )
    schedule = [
        ScheduledOperation(job_id="J1", operation_id="J1-O1", machine_id="M1", start_minute=0, end_minute=20, setup_family="FA"),
        ScheduledOperation(job_id="J2", operation_id="J2-O1", machine_id="M1", start_minute=35, end_minute=55, setup_family="FB"),
    ]
    report = IndependentVerifier.verify(instance, schedule)
    metrics = compute_metrics(instance, schedule)
    assert report.is_feasible is True
    assert metrics.setup_count == 1

