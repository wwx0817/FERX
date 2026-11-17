"""Actual temporary Git/control transitions; no host policy or database writes."""

import copy
import hashlib
import json

import pytest

from scripts import ferx_sandbox as gate
from tests.common.test_full_m1_support import (
    batch as batch,  # noqa: PLC0414 -- explicit pytest fixture export
)
from tests.common.test_public_runtime_scope import (
    public_runtime as public_runtime,  # noqa: PLC0414
)
from tests.common.test_public_runtime_scope import (
    runtime_batch as runtime_batch,  # noqa: PLC0414
)
from tests.common.test_successor_dev_context import (
    successor as successor,  # noqa: PLC0414
)
from tests.common.test_successor_v3 import (
    files_v3,
)
from tests.common.test_successor_v3 import (
    successor_v3 as successor_v3,  # noqa: PLC0414
)
from tests.common.test_task_admission import (
    admission as admission,  # noqa: PLC0414 -- explicit pytest fixture export
)
from tests.common.test_task_admission import (
    git,
)


@pytest.fixture
def frozen_batch(batch):
    _root, control, workspace, task, policy, baseline, authority, _document = batch
    pins = {}
    for name in (
        "0002_d_g_runtime.py",
        "0003_b_c_l_runtime.py",
        "0004_l_publish_commit.py",
    ):
        path = workspace / "migrations/versions" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"sealed synthetic fixture bytes\r\n\n")
        pins[path.relative_to(workspace).as_posix()] = hashlib.sha256(
            path.read_bytes()
        ).hexdigest()
    git(workspace, "add", "migrations")
    git(workspace, "commit", "-m", "sealed baseline fixture")
    head = git(workspace, "rev-parse", "HEAD")
    git(workspace, "branch", "-f", "codex/common-m0", head)
    records = task["task_records"]
    for spec in records.values():
        spec["base_commit"] = head
    source = records["P1-G-M0-01"]
    source["state"] = "FROZEN"
    source["review_requested_source"] = head
    frozen_document = b"exact frozen source T01 fixture\n"
    (_root / "docs/source-frozen.md").write_bytes(frozen_document)
    source["execution_task_document"] = "docs/source-frozen.md"
    source["execution_task_document_sha256"] = hashlib.sha256(
        frozen_document
    ).hexdigest()
    task["base_commit"] = baseline["base_commit"] = head
    policy["write_paths"] = []

    def publish():
        task["per_task_records"] = copy.deepcopy(records)
        baseline["task_records"] = copy.deepcopy(records)
        baseline["per_task_records"] = copy.deepcopy(records)
        authority["task_revisions"] = {
            key: gate.task_revision(value) for key, value in records.items()
        }
        for path, data in [
            (control / "tasks/codex.json", task),
            (control / "policies/codex.json", policy),
            (workspace / "BASELINE.json", baseline),
            (workspace / "RUNTIME_POLICY.json", policy),
            (control / "selection-authority/codex.json", authority),
        ]:
            path.write_text(json.dumps(data))

    publish()
    return (*batch, publish, pins)


@pytest.mark.parametrize("target_state", ["READY", "ACTIVE"])
def test_frozen_source_can_leave_without_becoming_a_writer(frozen_batch, target_state):
    _, control, workspace, task, policy, baseline, _, _, publish, pins = frozen_batch
    task["task_records"]["P1-COMMON-M0-01"]["state"] = target_state
    publish()
    original_source = copy.deepcopy(task["task_records"]["P1-G-M0-01"])
    head = git(workspace, "rev-parse", "HEAD")
    with pytest.raises(ValueError, match="FROZEN"):
        gate.current_task(task, policy, workspace, "P1-G-M0-01")
    assert gate.switch_batch_task("codex", "P1-COMMON-M0-01") == 0
    assert git(workspace, "branch", "--show-current") == "codex/common-m0"
    assert git(workspace, "rev-parse", "codex/g-m0") == head
    new = json.loads((control / "tasks/codex.json").read_text())
    selected_policy = json.loads((workspace / "RUNTIME_POLICY.json").read_text())
    assert new["task_records"]["P1-G-M0-01"] == original_source
    assert new["current_task_id"] == "P1-COMMON-M0-01"
    assert set(selected_policy["write_paths"]) == gate.COMMON_PATHS
    assert "contracts/G" not in selected_policy["write_paths"]
    for path, digest in pins.items():
        assert hashlib.sha256((workspace / path).read_bytes()).hexdigest() == digest
    assert baseline["task_records"]["P1-G-M0-01"]["state"] == "FROZEN"


@pytest.mark.parametrize(
    "fault",
    [
        "target_frozen",
        "epoch",
        "source_binding",
        "missing_source",
        "document",
        "source_document",
        "source_symlink",
        "authority",
        "source_alias",
        "baseline",
        "branch",
        "dirty",
        "untracked_foreign",
        "target_scope",
    ],
)
def test_departure_keeps_original_denials_and_published_bytes(frozen_batch, fault):
    root, control, workspace, task, policy, baseline, authority, _, publish, _pins = (
        frozen_batch
    )
    records = task["task_records"]
    if fault == "target_frozen":
        records["P1-COMMON-M0-01"]["state"] = "FROZEN"
    elif fault == "epoch":
        policy["owner_epoch"] = 1
    elif fault == "source_binding":
        records["P1-G-M0-01"]["review_requested_source"] = "b" * 40
    elif fault == "missing_source":
        records["P1-G-M0-01"].pop("review_requested_source")
    elif fault == "target_scope":
        records["P1-COMMON-M0-01"]["allowed_paths"] = ["src/ferx/shared"]
    publish()
    if fault == "document":
        (root / "docs/fixed.md").write_text("changed T01")
    elif fault == "source_document":
        (root / "docs/source-frozen.md").write_text("changed source T01")
    elif fault == "source_symlink":
        source_document = root / "docs/source-frozen.md"
        outside = root / "outside-task.md"
        outside.write_bytes(source_document.read_bytes())
        source_document.unlink()
        source_document.symlink_to(outside)
    elif fault == "authority":
        authority["task_revisions"]["P1-COMMON-M0-01"] = "0" * 64
        (control / "selection-authority/codex.json").write_text(json.dumps(authority))
    elif fault == "source_alias":
        task["per_task_records"]["P1-G-M0-01"]["review_requested_source"] = "c" * 40
        (control / "tasks/codex.json").write_text(json.dumps(task))
    elif fault == "baseline":
        baseline["base_commit"] = "b" * 40
        (workspace / "BASELINE.json").write_text(json.dumps(baseline))
    elif fault == "branch":
        git(workspace, "checkout", "codex/common-m0")
    elif fault == "dirty":
        (workspace / "README.md").write_text("unsaved WIP")
    elif fault == "untracked_foreign":
        path = workspace / "src/ferx/modules/data/foreign.py"
        path.parent.mkdir(parents=True)
        path.write_text("untracked other module")
    paths = [
        control / "tasks/codex.json",
        control / "policies/codex.json",
        workspace / "BASELINE.json",
        workspace / "RUNTIME_POLICY.json",
        workspace / "TASK.md",
    ]
    before = {path: path.read_bytes() for path in paths}
    branch = git(workspace, "branch", "--show-current")
    head = git(workspace, "rev-parse", "HEAD")
    with pytest.raises(ValueError):
        gate.switch_batch_task("codex", "P1-COMMON-M0-01")
    assert git(workspace, "branch", "--show-current") == branch
    assert git(workspace, "rev-parse", "HEAD") == head
    assert all(path.read_bytes() == value for path, value in before.items())


@pytest.mark.parametrize("changed_revision", [None, "0002", "0003", "0004"])
def test_frozen_applied_source_keeps_real_git_pin_checks(
    runtime_batch, successor_v3, changed_revision
):
    control, workspace, oldspec = runtime_batch
    _, _, _, spec, _, seal, publish = successor_v3
    spec.update(
        task_branch=oldspec["task_branch"],
        execution_task_document=oldspec["execution_task_document"],
        execution_task_document_sha256=oldspec["execution_task_document_sha256"],
        prerequisite_approvals=oldspec["prerequisite_approvals"],
        actual_dev_head=gate.REVISION_4,
        runtime_migration_head=gate.REVISION_4,
        candidate_migration_state="APPLIED",
    )
    spec["applied_migration_sha256"] = {
        name: hashlib.sha256(body.encode()).hexdigest()
        for name, body in files_v3().items()
        if "0001" not in name
    }
    spec["immutable_files"] = copy.deepcopy(spec["applied_migration_sha256"])
    seal.update(
        copy.deepcopy(
            {
                key: value
                for key, value in spec.items()
                if key != "public_runtime_scope_seal"
            }
        )
    )
    publish()
    oldbranch = git(workspace, "branch", "--show-current")
    git(workspace, "checkout", spec["task_branch"])
    for name, body in files_v3().items():
        if "0001" not in name:
            path = workspace / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(body)
    git(workspace, "add", "migrations")
    git(workspace, "commit", "-m", "fixed applied fixture bytes")
    git(workspace, "checkout", oldbranch)

    def install_record():
        for path in [control / "tasks/codex.json", workspace / "BASELINE.json"]:
            data = json.loads(path.read_text())
            for key in ["task_records", "per_task_records"]:
                data[key][spec["task_id"]] = copy.deepcopy(spec)
            gate.publish_selection_file(path, json.dumps(data).encode())
        path = control / "selection-authority/codex.json"
        data = json.loads(path.read_text())
        data["task_revisions"][spec["task_id"]] = gate.task_revision(spec)
        gate.publish_selection_file(path, json.dumps(data).encode())

    install_record()
    assert gate.switch_task("codex", spec["task_id"]) == 0
    git(workspace, "add", *spec["allowed_paths"])
    git(workspace, "commit", "-m", "save exact admitted placeholders")
    spec.update(
        state="FROZEN", review_requested_source=git(workspace, "rev-parse", "HEAD")
    )
    seal.update(
        copy.deepcopy(
            {
                key: value
                for key, value in spec.items()
                if key != "public_runtime_scope_seal"
            }
        )
    )
    publish()
    install_record()
    if changed_revision is not None:
        path = next(
            workspace / name
            for name in spec["applied_migration_sha256"]
            if changed_revision in name
        )
        path.chmod(0o644)
        path.write_bytes(path.read_bytes() + b"mutated\n")
    paths = [
        control / "tasks/codex.json",
        control / "policies/codex.json",
        workspace / "BASELINE.json",
        workspace / "RUNTIME_POLICY.json",
        workspace / "TASK.md",
    ]
    before = {path: path.read_bytes() for path in paths}
    source_head = git(workspace, "rev-parse", "HEAD")
    if changed_revision is None:
        assert gate.switch_task("codex", "P1-G-M0-01") == 0
        assert git(workspace, "rev-parse", spec["task_branch"]) == source_head
        new = json.loads((control / "tasks/codex.json").read_text())
        assert new["task_records"][spec["task_id"]]["state"] == "FROZEN"
        assert set(
            json.loads((workspace / "RUNTIME_POLICY.json").read_text())["write_paths"]
        ) == {"contracts/G", "docs/modules/G"}
    else:
        with pytest.raises(ValueError, match="Applied public revision bytes changed"):
            gate.switch_task("codex", "P1-G-M0-01")
        assert git(workspace, "rev-parse", "HEAD") == source_head
        assert all(path.read_bytes() == value for path, value in before.items())
