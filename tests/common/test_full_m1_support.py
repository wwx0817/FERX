"""Synthetic control metadata tests; actual Docker/PG/RLS NOT_RUN."""

import copy
import hashlib
import json
import subprocess
from pathlib import Path

import pytest

from scripts import ferx_sandbox as gate
from scripts.ferx_merge import verify_final_persistence
from tests.common.test_evidence import (
    database as database,  # noqa: PLC0414 -- explicit pytest fixture export
)
from tests.common.test_evidence import (
    save,
)
from tests.common.test_task_admission import (
    admission as admission,  # noqa: PLC0414 -- explicit pytest fixture export
)
from tests.common.test_task_admission import (
    git,
)


@pytest.fixture
def final_packet(database):
    control, spec, admission_record, logs = database
    spec.update(
        module="G",
        milestone="M1",
        database_scope="BUSINESS_DEV",
        approved_migration_head="approved_r1",
    )
    record = {
        "task_id": spec["task_id"],
        "owner_epoch": 2,
        "source_commit": "c" * 40,
        "delivery_kind": "MILESTONE_COMPLETE_REVIEW_REQUEST",
    }
    proof = {
        **record,
        "base_commit": spec["base_commit"],
        "environment": "DEV",
        "engine": "PostgreSQL17",
        "platform": "Linux",
        "architecture": "x86_64",
        "exit_code": 0,
        "result": "PASS",
        "data_kind": "SYNTHETIC_DEV_PG",
        "database": admission_record["database"],
        "runtime_role": admission_record["runtime_role"],
        "alembic_heads": ["approved_r1"],
        "raw_logs": logs,
        "checks": dict.fromkeys(
            ["restart_preserves_state", "pool_tenant_switch", "force_rls_denial"],
            "PASS",
        ),
    }
    record["persistence_evidence"] = save(
        control, "evidence", "persistence.json", proof
    )
    return control, spec, record, proof


def test_final_exact_packet_format_and_offline_development(final_packet):
    control, spec, record, _ = final_packet
    verify_final_persistence(record, spec, control)
    gate.validate_database_admission({"requires_database": False}, control)
    for action in ["LIVE_RUNTIME", "FINAL_ACCEPTANCE"]:
        with pytest.raises(ValueError, match="Offline"):
            gate.validate_database_admission(
                {"requires_database": False}, control, action
            )


@pytest.mark.parametrize(
    "fault",
    [
        "false",
        "none_scope",
        "probe_role",
        "missing",
        "task",
        "epoch",
        "base",
        "source",
        "simulated",
        "restart",
        "rls",
        "two_heads",
        "head",
        "logs",
        "wip",
    ],
)
def test_final_persistence_denies_missing_or_mismatched_proof(final_packet, fault):
    control, spec, record, proof = final_packet
    if fault == "false":
        spec["requires_database"] = False
    elif fault == "none_scope":
        spec["database_scope"] = "NONE"
    elif fault == "probe_role":
        admission_record = gate.read_bound_evidence(control, spec["database_admission"])
        admission_record["runtime_role"] = "ferx_m0_admin"
        spec["database_admission"] = save(
            control, "evidence", "admission.json", admission_record
        )
    elif fault == "missing":
        record.pop("persistence_evidence")
    elif fault in {"task", "epoch", "base", "source"}:
        key = {
            "task": "task_id",
            "epoch": "owner_epoch",
            "base": "base_commit",
            "source": "source_commit",
        }[fault]
        proof[key] = "wrong" if fault != "epoch" else 1
    elif fault == "simulated":
        proof["data_kind"] = "SYNTHETIC_UNIT_TEST"
    elif fault == "restart":
        proof["checks"].pop("restart_preserves_state")
    elif fault == "rls":
        proof["checks"]["force_rls_denial"] = "NOT_RUN"
    elif fault == "two_heads":
        proof["alembic_heads"].append("extra")
    elif fault == "head":
        proof["alembic_heads"] = ["wrong"]
    elif fault == "logs":
        proof["raw_logs"] = []
    else:
        record["delivery_kind"] = "WIP"
    if fault != "missing":
        record["persistence_evidence"] = save(
            control, "evidence", "persistence.json", proof
        )
    with pytest.raises(ValueError):
        verify_final_persistence(record, spec, control)


def test_d_requires_same_transaction_failure_rollback_and_append_only(final_packet):
    control, spec, record, proof = final_packet
    spec["module"] = "D"
    with pytest.raises(ValueError, match="transaction"):
        verify_final_persistence(record, spec, control)
    proof["checks"].update(
        dict.fromkeys(
            ["audit_same_transaction", "audit_failure_rollback", "append_only_denial"],
            "PASS",
        )
    )
    record["persistence_evidence"] = save(
        control, "evidence", "persistence.json", proof
    )
    verify_final_persistence(record, spec, control)


@pytest.fixture
def batch(admission):
    root, control, workspace, task, policy, _ = admission
    records = task["task_records"]
    text = "fixed T01 fixture; no live runtime\n"
    (root / "docs").mkdir()
    (root / "docs/fixed.md").write_text(text)
    for spec in records.values():
        spec.update(
            execution_task_document="docs/fixed.md",
            execution_task_document_sha256=hashlib.sha256(text.encode()).hexdigest(),
        )
    task.update(
        base_commit=records["P1-G-M0-01"]["base_commit"],
        current_task_id="P1-G-M0-01",
        continuous_batch={"manual_preapproved_task_selection": True},
        per_task_records=copy.deepcopy(records),
    )
    policy["write_paths"] = records["P1-G-M0-01"]["allowed_paths"]
    baseline = {
        "owner_epoch": 2,
        "base_commit": task["base_commit"],
        "task_records": copy.deepcopy(records),
        "per_task_records": copy.deepcopy(records),
    }
    authority = {
        "approved": True,
        "seat": "codex",
        "owner_epoch": 2,
        "task_revisions": {
            key: gate.task_revision(value) for key, value in records.items()
        },
    }
    for path, data in [
        (control / "tasks/codex.json", task),
        (control / "policies/codex.json", policy),
        (workspace / "BASELINE.json", baseline),
        (workspace / "RUNTIME_POLICY.json", policy),
        (control / "selection-authority/codex.json", authority),
    ]:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data))
    (workspace / "TASK.md").write_text(text)
    with (workspace / ".git/info/exclude").open("a") as out:
        out.write("TASK.md\nRUNTIME_POLICY.json\n")
    yield root, control, workspace, task, policy, baseline, authority, text
    gate.protect_selected_workspace(workspace, [], checkout=True)


def test_batch_switch_synchronizes_all_bindings_and_preserves_old_head(batch):
    _, control, workspace, task, _, _, _, _ = batch
    old_head = git(workspace, "rev-parse", "HEAD")
    gate.switch_task("codex", "P1-COMMON-M0-01")
    assert git(workspace, "rev-parse", "codex/g-m0") == old_head
    baseline = json.loads((workspace / "BASELINE.json").read_text())
    policy = json.loads((workspace / "RUNTIME_POLICY.json").read_text())
    current = json.loads((control / "tasks/codex.json").read_text())
    assert (
        current["current_task_id"] == baseline["current_task_id"] == "P1-COMMON-M0-01"
    )
    assert set(policy["write_paths"]) == gate.COMMON_PATHS
    assert "contracts/G" not in policy["write_paths"]
    assert (workspace / "TASK.md").stat().st_mode & 0o200 == 0
    assert task["task_records"]["P1-G-M0-01"]["state"] == "READY"


@pytest.mark.parametrize(
    "fault", ["task", "epoch", "base", "scope", "alias", "baseline", "t01", "dirty"]
)
def test_batch_switch_rejects_stale_and_cross_scope_without_checkout(batch, fault):
    root, control, workspace, task, _policy, baseline, authority, _text = batch
    selected = "P1-COMMON-M0-01"
    if fault == "task":
        selected = "P1-D-M1-99"
    elif fault == "epoch":
        authority["owner_epoch"] = 1
    elif fault in {"base", "scope"}:
        task["per_task_records"][selected][
            "base_commit" if fault == "base" else "allowed_paths"
        ] = "b" * 40 if fault == "base" else ["src/ferx/shared"]
    elif fault == "alias":
        task["task_records"][selected]["state"] = "FROZEN"
    elif fault == "baseline":
        baseline["base_commit"] = "b" * 40
    elif fault == "t01":
        (root / "docs/fixed.md").write_text("changed")
    else:
        (workspace / "README.md").write_text("unsaved WIP")
    (control / "tasks/codex.json").write_text(json.dumps(task))
    (control / "selection-authority/codex.json").write_text(json.dumps(authority))
    (workspace / "BASELINE.json").write_text(json.dumps(baseline))
    with pytest.raises(ValueError):
        gate.switch_task("codex", selected)
    assert git(workspace, "branch", "--show-current") == "codex/g-m0"


def test_batch_partial_publication_rolls_back_all_files_and_branch(batch, monkeypatch):
    _, control, workspace, _, _, _, _, _ = batch
    files = [
        control / "tasks/codex.json",
        control / "policies/codex.json",
        workspace / "BASELINE.json",
        workspace / "RUNTIME_POLICY.json",
        workspace / "TASK.md",
    ]
    before = {p: p.read_bytes() for p in files}
    original = gate.publish_selection_file
    count = 0

    def fail_once(path, data):
        nonlocal count
        count += 1
        if count == 3:
            raise OSError("synthetic publication failure")
        original(path, data)

    monkeypatch.setattr(gate, "publish_selection_file", fail_once)
    with pytest.raises(OSError):
        gate.switch_task("codex", "P1-COMMON-M0-01")
    assert git(workspace, "branch", "--show-current") == "codex/g-m0"
    assert all(p.read_bytes() == data for p, data in before.items())


def test_explicit_option_after_seat_is_not_treated_as_command():
    script = Path(__file__).parents[2] / "scripts/ferx_sandbox.py"
    result = subprocess.run(
        ["python3", str(script), "codex", "--switch-task", "P1-D-M1-01", "--read-only"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 2 and "standalone" in result.stderr


@pytest.mark.parametrize("fault", ["none", "source", "hash", "traversal", "symlink"])
def test_readonly_review_inbox_integrity(tmp_path, fault):
    directory = tmp_path / "REVIEW_INBOX"
    if fault == "none":
        assert gate.read_review_inbox(directory, "P1-D-M1-01", 2, "a" * 40) is None
        return
    directory.mkdir()
    report = directory / "R1.md"
    report.write_text("fixed report; static only\n")
    item = {"path": "R1.md", "sha256": hashlib.sha256(report.read_bytes()).hexdigest()}
    manifest = {
        "task_id": "P1-D-M1-01",
        "owner_epoch": 2,
        "source_commit": "a" * 40,
        "files": [item],
    }
    (directory / "MANIFEST.json").write_text(json.dumps(manifest))
    assert gate.read_review_inbox(directory, "P1-D-M1-01", 2, "a" * 40) == {
        "R1.md": report.read_text()
    }
    if fault == "source":
        manifest["source_commit"] = "b" * 40
    elif fault == "hash":
        report.write_text("changed")
    elif fault == "traversal":
        item["path"] = "../R1.md"
    else:
        report.unlink()
        report.symlink_to(tmp_path / "outside.md")
    (directory / "MANIFEST.json").write_text(json.dumps(manifest))
    with pytest.raises(ValueError):
        gate.read_review_inbox(directory, "P1-D-M1-01", 2, "a" * 40)
