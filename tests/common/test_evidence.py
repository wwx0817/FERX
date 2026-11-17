"""Gate evidence integrity tests; synthetic metadata never counts as actual PG."""

import hashlib
import json

import pytest

from scripts.check_contracts import validate_contract
from scripts.ferx_merge import verify_migrations, verify_module_behavior
from scripts.ferx_sandbox import (
    read_bound_evidence,
    validate_database_admission,
    validate_prerequisites,
)
from tests.common.test_manifest_binding import fixture_contract


def save(control, area, name, data, key="sha256"):
    path = control / area / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data))
    return {
        "path": f"{area}/{name}",
        key: hashlib.sha256(path.read_bytes()).hexdigest(),
    }


@pytest.fixture
def database(tmp_path):
    spec = {
        "task_id": "P1-G-M1-01",
        "owner_epoch": 2,
        "base_commit": "a" * 40,
        "requires_database": True,
    }
    raw = tmp_path / "evidence/raw.log"
    raw.parent.mkdir()
    raw.write_text("synthetic fixture raw log; PG NOT_RUN\n")
    logs = [
        {
            "path": "evidence/raw.log",
            "sha256": hashlib.sha256(raw.read_bytes()).hexdigest(),
        }
    ]
    admission = {
        **spec,
        "environment": "DEV",
        "engine": "PostgreSQL17",
        "database": "ferx_dev_fixture",
        "runtime_role": "runtime_fixture",
        "owner_role": "owner_fixture",
        "can_set_owner": False,
        "createdb": False,
        "createrole": False,
        "superuser": False,
        "bypassrls": False,
        "owns_business_tables": False,
    }
    for kind in [
        "tenant_switch_rls",
        "foreign_database_denial",
        "ddl_denial",
        "owner_role_denial",
    ]:
        proof = {
            **spec,
            "database": admission["database"],
            "runtime_role": admission["runtime_role"],
            "result": "PASS",
            "environment": "DEV",
            "engine": "PostgreSQL17",
            "platform": "Linux",
            "exit_code": 0,
            "raw_logs": logs,
        }
        if kind == "owner_role_denial":
            proof.update(owner_role=admission["owner_role"], can_set_owner=False)
        admission[kind] = save(tmp_path, "evidence", kind + ".json", proof)
    spec["database_admission"] = save(tmp_path, "evidence", "admission.json", admission)
    return tmp_path, spec, admission, logs


def test_bound_db_metadata_and_na(database):
    control, spec, _, _ = database
    validate_database_admission(spec, control)
    validate_database_admission({"requires_database": False}, control)
    assert (
        verify_migrations({"migrations": []}, {"required_migrations": []}, control)[
            "result"
        ]
        == "NOT_APPLICABLE"
    )


@pytest.mark.parametrize(
    "fault",
    [
        "superuser",
        "bypassrls",
        "owns_business_tables",
        "probe_db",
        "production",
        "no_rls",
        "no_raw",
        "wrong_epoch",
        "changed_bytes",
    ],
)
def test_unadmitted_database_metadata_is_rejected(database, fault):
    control, spec, admission, _ = database
    if fault in {"superuser", "bypassrls", "owns_business_tables"}:
        admission[fault] = True
    elif fault == "probe_db":
        admission["database"] = "ferx_m0_probe"
    elif fault == "production":
        admission["environment"] = "PROD"
    elif fault == "no_rls":
        admission.pop("tenant_switch_rls")
    elif fault == "no_raw":
        (control / "evidence/raw.log").write_text("")
    elif fault == "wrong_epoch":
        admission["owner_epoch"] = 1
    else:
        (control / "evidence/ddl_denial.json").write_text("{}")
    spec["database_admission"] = save(control, "evidence", "admission.json", admission)
    with pytest.raises(ValueError):
        validate_database_admission(spec, control)


@pytest.mark.parametrize(
    "fault",
    [
        "no_plan",
        "wrong_declared",
        "two_heads",
        "wrong_head",
        "upgrade_failed",
        "raw_changed",
    ],
)
def test_migration_approval_and_one_head_enforced(database, fault):
    control, spec, _, logs = database
    spec.update(
        required_migrations=["fixture_r1"], approved_migration_head="fixture_r1"
    )
    record = {
        "task_id": spec["task_id"],
        "owner_epoch": 2,
        "source_commit": "b" * 40,
        "migrations": ["fixture_r1"],
    }
    proof = {
        "result": "PASS",
        "business_constraints": "PASS",
        "source_commit": record["source_commit"],
        "engine": "PostgreSQL17",
        "environment": "DEV",
        "platform": "Linux",
        "alembic_head": "fixture_r1",
        "raw_logs": logs,
    }
    plan = {
        **record,
        "base_commit": spec["base_commit"],
        "decision": "APPROVED",
        "alembic_heads": ["fixture_r1"],
        "empty_database": save(control, "evidence", "empty.json", proof),
        "previous_approved_upgrade": save(control, "evidence", "upgrade.json", proof),
    }
    # First prove the positive counterpart before introducing each fault.
    record["migration_evidence"] = save(control, "evidence", "migration.json", plan)
    assert verify_migrations(record, spec, control)["decision"] == "APPROVED"
    if fault == "no_plan":
        record.pop("migration_evidence")
    elif fault == "wrong_declared":
        record["migrations"] = []
    elif fault == "two_heads":
        plan["alembic_heads"].append("unapproved_r2")
    elif fault == "wrong_head":
        plan["alembic_heads"] = ["other"]
    elif fault == "upgrade_failed":
        plan["previous_approved_upgrade"] = save(
            control, "evidence", "upgrade.json", {**proof, "result": "FAIL"}
        )
    else:
        (control / "evidence/raw.log").write_text("changed log")
    if fault != "no_plan":
        record["migration_evidence"] = save(control, "evidence", "migration.json", plan)
    with pytest.raises(ValueError):
        verify_migrations(record, spec, control)


def test_missing_bound_evidence_rejected(tmp_path):
    with pytest.raises(ValueError):
        read_bound_evidence(tmp_path, {})
    with pytest.raises(ValueError):
        read_bound_evidence(tmp_path, {"path": "../outside.json", "sha256": "a" * 64})


def test_m1_prerequisite_cannot_be_claimed_without_bound_t04(tmp_path):
    spec = {
        "milestone": "M1",
        "module": "G",
        "prerequisite_approvals": {
            "G0": {
                "decision": "APPROVED",
                "source_commit": "a" * 40,
                "record_sha256": "b" * 64,
            }
        },
    }
    with pytest.raises(ValueError):
        validate_prerequisites(spec, tmp_path)


@pytest.mark.parametrize(
    "fault", ["missing_case", "not_run", "stale_source", "raw_changed"]
)
def test_business_evidence_must_cover_registered_cases(tmp_path, fault):
    record = {"task_id": "P1-H-M1-01", "owner_epoch": 2, "source_commit": "c" * 40}
    spec = {
        "milestone": "M1",
        "required_behavior_cases": ["success", "denial"],
        "requires_database": False,
    }
    raw = tmp_path / "evidence/raw.log"
    raw.parent.mkdir()
    raw.write_text("fixture only\n")
    proof = {
        **record,
        "exit_code": 0,
        "environment": "DEV",
        "platform": "Linux",
        "architecture": "x86_64",
        "cases": [
            {"case_id": "success", "kind": "SUCCESS", "result": "PASS"},
            {"case_id": "denial", "kind": "DENIAL", "result": "PASS"},
        ],
        "raw_logs": [
            {
                "path": "evidence/raw.log",
                "sha256": hashlib.sha256(raw.read_bytes()).hexdigest(),
            }
        ],
    }
    record["module_behavior_evidence"] = save(
        tmp_path, "evidence", "behavior.json", proof
    )
    assert verify_module_behavior(record, spec, tmp_path)["exit_code"] == 0
    if fault == "missing_case":
        proof["cases"].pop()
    elif fault == "not_run":
        proof["cases"][0]["result"] = "NOT_RUN"
    elif fault == "stale_source":
        proof["source_commit"] = "d" * 40
    else:
        raw.write_text("changed")
    record["module_behavior_evidence"] = save(
        tmp_path, "evidence", "behavior.json", proof
    )
    with pytest.raises(ValueError):
        verify_module_behavior(record, spec, tmp_path)


@pytest.mark.parametrize(
    "fault", ["fake_stage", "fake_implemented", "removed_requirement"]
)
def test_contract_static_stage_keeps_m0_honest(fault):
    contract = fixture_contract(module="D", stage="M0")
    if fault == "fake_stage":
        contract["milestone"] = "M1"
    elif fault == "fake_implemented":
        contract["capabilities"][0]["state"] = "IMPLEMENTED_REAL"
    else:
        contract["requirements"].append(57)
    with pytest.raises(ValueError):
        validate_contract(contract, "D")
