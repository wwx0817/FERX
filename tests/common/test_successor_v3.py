"""v3 exact successor and actual applied protections, using disposable controls."""

import copy
import hashlib
import json

import pytest

from scripts import ferx_sandbox as gate
from scripts.ferx_merge import inspect_public_migration_chain, verify_final_persistence
from tests.common.test_evidence import database as database  # noqa: PLC0414
from tests.common.test_evidence import save
from tests.common.test_full_m1_support import batch as batch  # noqa: PLC0414
from tests.common.test_public_runtime_scope import (
    public_runtime as public_runtime,  # noqa: PLC0414
)
from tests.common.test_public_runtime_scope import (
    runtime_batch as runtime_batch,  # noqa: PLC0414
)
from tests.common.test_successor_dev_context import (
    dev_fixture as dev_fixture,  # noqa: PLC0414
)
from tests.common.test_successor_dev_context import (
    successor as successor,  # noqa: PLC0414
)
from tests.common.test_successor_dev_context import (
    successor_files,
)
from tests.common.test_task_admission import admission as admission  # noqa: PLC0414
from tests.common.test_task_admission import git


def files_v3():
    return {
        **successor_files(),
        "migrations/versions/0004_l_publish_commit.py": "revision='0004_l_publish_commit'\ndown_revision='0003_b_c_l_runtime'\n",
    }


@pytest.fixture
def successor_v3(successor):
    root, control, workspace, spec, policy, seal, publish = successor
    spec["migration_chain"].append(
        {"revision": gate.REVISION_4, "down_revision": gate.REVISION_3}
    )
    spec["required_migrations"].append(gate.REVISION_4)
    spec.update(
        approved_migration_head=gate.REVISION_4,
        migration_down_revision=gate.REVISION_3,
        actual_dev_head=gate.REVISION_3,
        runtime_migration_head=gate.REVISION_3,
        candidate_migration_state="NOT_APPLIED",
    )
    spec["allowed_paths"].append("migrations/versions/0004_l_publish_commit.py")
    spec["immutable_files"] = {
        path: hashlib.sha256(value.encode()).hexdigest()
        for path, value in successor_files().items()
        if "0001" not in path
    }
    spec["applied_migration_sha256"] = copy.deepcopy(spec["immutable_files"])
    reference = spec["successor_support_approval"]
    reference["capability"] = gate.V3_CAPABILITY
    t04 = json.loads((control / reference["path"]).read_text())
    t04["public_runtime_capability"] = gate.V3_CAPABILITY
    reference.update(
        save(control, "reviews", "support03.json", t04, key="record_sha256")
    )
    seal.update(
        copy.deepcopy(
            {k: v for k, v in spec.items() if k != "public_runtime_scope_seal"}
        )
    )
    seal["schema"] = "FERX-PUBLIC-RUNTIME-SCOPE-SEAL-v3"
    policy["write_paths"] = spec["allowed_paths"].copy()
    publish()
    return root, control, workspace, spec, policy, seal, publish


def test_v3_exact_candidate_remains_unapplied_and_current_0003(successor_v3):
    _, _, _, spec, policy, _, _ = successor_v3
    assert gate.validate_task_spec(spec, policy) == spec["allowed_paths"]
    result = inspect_public_migration_chain(files_v3(), spec)
    assert result["head"] == gate.REVISION_4
    assert result["runtime_head"] == gate.REVISION_3
    assert result["candidate_migration_state"] == "NOT_APPLIED"
    assert len(result["applied_file_sha256"]) == 2


@pytest.mark.parametrize(
    "fault",
    [
        "v1",
        "v2",
        "missing_pin",
        "extra_pin",
        "wrong_sha",
        "missing_revision",
        "extra_revision",
        "reverse",
        "wrong_head",
        "wrong_parent",
        "unsealed_runtime",
        "premature_actual_head",
        "bad_state",
        "old_support",
        "old_support_t04",
        "scope_dir",
        "false_epoch",
        "forged_seal",
    ],
)
def test_v3_rejects_scope_or_applied_binding_forgery(successor_v3, fault):
    _, control, _, spec, policy, seal, publish = successor_v3
    if fault in {"v1", "v2"}:
        seal["schema"] = "FERX-PUBLIC-RUNTIME-SCOPE-SEAL-" + fault
    elif fault in {"missing_pin", "extra_pin"}:
        pins = spec["immutable_files"]
        if fault == "missing_pin":
            pins.pop("migrations/versions/0003_b_c_l_runtime.py")
        else:
            pins["README.md"] = "f" * 64
        spec["applied_migration_sha256"] = copy.deepcopy(pins)
        seal["immutable_files"] = copy.deepcopy(pins)
        seal["applied_migration_sha256"] = copy.deepcopy(pins)
    elif fault == "wrong_sha":
        spec["applied_migration_sha256"][
            "migrations/versions/0003_b_c_l_runtime.py"
        ] = "f" * 64
    elif fault in {"missing_revision", "extra_revision", "reverse", "wrong_parent"}:
        chain = spec["migration_chain"]
        if fault == "missing_revision":
            chain.pop(1)
        elif fault == "extra_revision":
            chain.append({"revision": "0005_extra", "down_revision": gate.REVISION_4})
        elif fault == "reverse":
            chain.reverse()
        else:
            chain[-1]["down_revision"] = gate.REVISION_2
        seal["migration_chain"] = copy.deepcopy(chain)
    elif fault == "wrong_head":
        spec["approved_migration_head"] = gate.REVISION_3
        seal["approved_migration_head"] = gate.REVISION_3
    elif fault == "unsealed_runtime":
        spec["runtime_migration_head"] = gate.REVISION_4
    elif fault == "premature_actual_head":
        spec["actual_dev_head"] = gate.REVISION_4
        seal["actual_dev_head"] = gate.REVISION_4
    elif fault == "bad_state":
        spec["candidate_migration_state"] = True
        seal["candidate_migration_state"] = True
    elif fault == "old_support":
        spec["successor_support_approval"].pop("capability")
        seal["successor_support_approval"] = copy.deepcopy(
            spec["successor_support_approval"]
        )
    elif fault == "old_support_t04":
        ref = spec["successor_support_approval"]
        record = json.loads((control / ref["path"]).read_text())
        record.pop("public_runtime_capability")
        ref.update(
            save(control, "reviews", "support03.json", record, key="record_sha256")
        )
        seal["successor_support_approval"] = copy.deepcopy(ref)
    elif fault == "scope_dir":
        spec["allowed_paths"].append("migrations/versions")
        seal["allowed_paths"] = spec["allowed_paths"].copy()
        policy["write_paths"] = spec["allowed_paths"].copy()
    elif fault == "false_epoch":
        spec["owner_epoch"] = True
        seal["owner_epoch"] = True
    else:
        (control / "public-runtime/scope.json").write_text("{}")
        with pytest.raises(ValueError):
            gate.validate_task_spec(spec, policy)
        return
    publish()
    with pytest.raises(ValueError):
        gate.validate_task_spec(spec, policy)


def test_v2_actual_applied_overlay_cannot_reopen_0003(successor, tmp_path):
    spec = successor[3]
    spec["actual_dev_head"] = gate.REVISION_3
    spec["applied_migration_sha256"] = {
        path: hashlib.sha256(body.encode()).hexdigest()
        for path, body in successor_files().items()
        if "0001" not in path
    }
    for name, body in successor_files().items():
        p = tmp_path / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(body)
    pins = gate.public_runtime_immutable_files(spec)
    gate.protect_selected_workspace(
        tmp_path, spec["allowed_paths"], immutable_paths=pins
    )
    for name in pins:
        assert (tmp_path / name).stat().st_mode & 0o222 == 0
    gate.protect_selected_workspace(tmp_path, [], checkout=True, immutable_paths=pins)
    for name in pins:
        assert (tmp_path / name).stat().st_mode & 0o222 == 0
    gate.verify_immutable_workspace(tmp_path, spec)
    changed = tmp_path / "migrations/versions/0003_b_c_l_runtime.py"
    changed.chmod(0o644)
    changed.write_text("forged")
    with pytest.raises(ValueError, match="Applied public"):
        gate.verify_immutable_workspace(tmp_path, spec)
    files = successor_files()
    files[str(changed.relative_to(tmp_path))] = "forged"
    with pytest.raises(ValueError, match="Applied public"):
        inspect_public_migration_chain(files, spec)


def test_v3_applied_phase_freezes_new_revision_too(successor_v3):
    _, _, _, spec, policy, seal, publish = successor_v3
    spec.update(
        candidate_migration_state="APPLIED",
        actual_dev_head=gate.REVISION_4,
        runtime_migration_head=gate.REVISION_4,
    )
    name = "migrations/versions/0004_l_publish_commit.py"
    spec["immutable_files"][name] = hashlib.sha256(
        files_v3()[name].encode()
    ).hexdigest()
    spec["applied_migration_sha256"] = copy.deepcopy(spec["immutable_files"])
    seal.update(
        copy.deepcopy(
            {k: v for k, v in spec.items() if k != "public_runtime_scope_seal"}
        )
    )
    publish()
    assert gate.validate_task_spec(spec, policy)
    assert len(gate.public_runtime_immutable_files(spec)) == 3
    changed = files_v3()
    changed[name] += "# mutated\n"
    with pytest.raises(ValueError, match="Applied public"):
        inspect_public_migration_chain(changed, spec)


def test_real_git_v3_selection_and_reentry_keep_applied_readonly(
    runtime_batch, successor_v3
):
    control, workspace, oldspec = runtime_batch
    _, _, _, spec, _, seal, publish = successor_v3
    # Share the fixture's registered branch/document and actual base.
    spec.update(
        task_branch=oldspec["task_branch"],
        execution_task_document=oldspec["execution_task_document"],
        execution_task_document_sha256=oldspec["execution_task_document_sha256"],
        prerequisite_approvals=oldspec["prerequisite_approvals"],
    )
    seal.update(
        copy.deepcopy(
            {k: v for k, v in spec.items() if k != "public_runtime_scope_seal"}
        )
    )
    publish()
    oldbranch = git(workspace, "branch", "--show-current")
    git(workspace, "checkout", spec["task_branch"])
    for name, body in files_v3().items():
        if "0001" in name:
            continue  # baseline belongs to coordinator, not this author scope
        p = workspace / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(body)
    git(workspace, "add", "migrations")
    git(workspace, "commit", "-m", "fixed v3 synthetic migration bytes")
    git(workspace, "checkout", oldbranch)
    for name in ["tasks/codex.json", "../workspaces/codex/BASELINE.json"]:
        path = control / name
        data = json.loads(path.read_text())
        for key in ["task_records", "per_task_records"]:
            data[key][spec["task_id"]] = copy.deepcopy(spec)
        path.write_text(json.dumps(data))
    authority = control / "selection-authority/codex.json"
    data = json.loads(authority.read_text())
    data["task_revisions"][spec["task_id"]] = gate.task_revision(spec)
    authority.write_text(json.dumps(data))
    assert gate.switch_task("codex", spec["task_id"]) == 0
    pins = gate.public_runtime_immutable_files(spec)
    assert all((workspace / name).stat().st_mode & 0o222 == 0 for name in pins)
    assert (
        workspace / "migrations/versions/0004_l_publish_commit.py"
    ).stat().st_mode & 0o200
    git(workspace, "add", *spec["allowed_paths"])
    git(workspace, "commit", "-m", "save exact scope fixture before reentry")
    assert gate.switch_task("codex", "P1-G-M0-01") == 0
    assert gate.switch_task("codex", spec["task_id"]) == 0
    gate.verify_immutable_workspace(workspace, spec)
    assert all((workspace / name).stat().st_mode & 0o222 == 0 for name in pins)


def test_v3_candidate_does_not_advance_actual_runtime_or_final_persistence(dev_fixture):
    control, workspace, private, spec, policy, value, publish = dev_fixture
    admission = json.loads((control / spec["database_admission"]["path"]).read_text())
    admission["current_database_head"] = gate.REVISION_3
    spec["database_admission"] = save(control, "evidence", "admission.json", admission)
    spec.update(
        module="COMMON",
        milestone="M1",
        actual_dev_head=gate.REVISION_3,
        runtime_migration_head=gate.REVISION_3,
        candidate_migration_state="NOT_APPLIED",
        approved_migration_head=gate.REVISION_4,
    )
    value["migration_head"] = gate.REVISION_3
    publish()
    context = gate.admitted_dev_context(spec, policy, private, control, workspace)
    assert context["binding"]["migration_head"] == gate.REVISION_3
    with pytest.raises(ValueError, match="unapplied successor"):
        verify_final_persistence(
            {
                "module": "COMMON",
                "milestone": "M1",
                "task_id": spec["task_id"],
                "delivery_kind": "MILESTONE_COMPLETE_REVIEW_REQUEST",
            },
            spec,
            control,
        )
    spec.update(
        candidate_migration_state="APPLIED",
        actual_dev_head=gate.REVISION_4,
        runtime_migration_head=gate.REVISION_4,
    )
    with pytest.raises(ValueError, match="actual admitted runtime head"):
        gate.admitted_dev_context(spec, policy, private, control, workspace)
