"""Admission scenarios use real Git refs and flock; no business behavior claims."""

import copy
import fcntl
import json
import subprocess
from pathlib import Path

import pytest

from scripts import ferx_sandbox as sandbox
from scripts.ferx_merge import verify_scope


def git(workspace, *args):
    return subprocess.check_output(
        ["git", "-C", str(workspace), *args], text=True
    ).strip()


@pytest.fixture
def admission(tmp_path, monkeypatch):
    root = tmp_path
    control = root / ".control"
    for name in [
        "tasks",
        "policies",
        "locks",
        "evidence",
        "reviews",
        "runtime/python",
        "runtime/etc",
        "seats/codex/output",
    ]:
        (control / name).mkdir(parents=True)
    (control / "runtime/python/cpython-test").mkdir()
    workspace = root / "workspaces/codex"
    workspace.mkdir(parents=True)
    git(workspace, "init", "-b", "seed")
    git(workspace, "config", "user.email", "tests@ferx-local.invalid")
    git(workspace, "config", "user.name", "FERX tests")
    (workspace / "README.md").write_text("fixture\n")
    (workspace / ".gitignore").write_text("BASELINE.json\n")
    git(workspace, "add", ".")
    git(workspace, "commit", "-m", "fixture baseline")
    base = git(workspace, "rev-parse", "HEAD")
    records = {}
    for module in ["COMMON", "G"]:
        task_id = f"P1-{module}-M0-01"
        scope = (
            sorted(sandbox.COMMON_PATHS)
            if module == "COMMON"
            else ["contracts/G", "docs/modules/G"]
        )
        records[task_id] = {
            "task_id": task_id,
            "module": module,
            "milestone": "M0",
            "phase": "P1",
            "owner_seat": "codex",
            "owner_epoch": 2,
            "state": "READY",
            "base_commit": base,
            "task_branch": f"codex/{module.lower()}-m0",
            "allowed_paths": scope,
        }
        git(workspace, "branch", records[task_id]["task_branch"])
    git(workspace, "checkout", records["P1-G-M0-01"]["task_branch"])
    task = {"state": "READY", "owner_epoch": 2, "task_records": records}
    policy = {
        "seat": "codex",
        "owner_epoch": 2,
        "write_paths": sorted(sandbox.COMMON_PATHS)
        + [
            "contracts/G",
            "docs/modules/G",
            "src/ferx/modules/configuration",
            "tests/modules/configuration",
        ],
        "isolation_profile": "code-write",
        "tools": {},
    }
    monkeypatch.setattr(sandbox, "ROOT", root)
    monkeypatch.setattr(sandbox, "CONTROL", control)

    def publish():
        (control / "tasks/codex.json").write_text(json.dumps(task))
        (control / "policies/codex.json").write_text(json.dumps(policy))
        (workspace / "BASELINE.json").write_text(
            json.dumps({"owner_epoch": 2, "base_commit": base, "task_records": records})
        )

    publish()
    return root, control, workspace, task, policy, publish


def m1_spec(admission):
    _, _, _, task, _, _ = admission
    spec = copy.deepcopy(task["task_records"]["P1-G-M0-01"])
    spec.update(
        task_id="P1-G-M1-01",
        milestone="M1",
        task_branch="codex/g-m1",
        m1_gate_ready=True,
        requires_database=False,
        required_behavior_cases=["success", "deny"],
        allowed_paths=[
            "contracts/G",
            "docs/modules/G",
            "src/ferx/modules/configuration",
            "tests/modules/configuration",
        ],
    )
    spec["prerequisite_approvals"] = {
        key: {
            "decision": "APPROVED",
            "source_commit": spec["base_commit"],
            "record_sha256": "a" * 64,
        }
        for key in ["G0", "P1-G-M0"]
    }
    return spec


def test_legal_m0_and_m1_exact_scope(admission):
    *_, task, policy, _ = admission
    assert sandbox.validate_task_spec(task["task_records"]["P1-G-M0-01"], policy) == [
        "contracts/G",
        "docs/modules/G",
    ]
    spec = m1_spec(admission)
    sandbox.validate_task_spec(spec, policy)
    verify_scope(
        [
            "src/ferx/modules/configuration/logic.py",
            "tests/modules/configuration/test_logic.py",
        ],
        spec,
    )


@pytest.mark.parametrize(
    "fault",
    [
        "epoch",
        "base",
        "phase",
        "module",
        "gate",
        "prerequisite",
        "database_flag",
        "cases",
        "cases_string",
        "cases_dict",
        "shared",
        "other_module",
        "path_traversal",
        "path_prefix",
        "main_branch",
    ],
)
def test_reject_wrong_m1_admission(admission, fault):
    spec = m1_spec(admission)
    policy = admission[4]
    if fault == "epoch":
        spec["owner_epoch"] = 0
    elif fault == "base":
        spec["base_commit"] = "planning-SHA"
    elif fault == "phase":
        spec["phase"] = "P2"
    elif fault == "module":
        spec["module"] = "D"
    elif fault == "gate":
        spec["m1_gate_ready"] = False
    elif fault == "prerequisite":
        spec["prerequisite_approvals"].pop("G0")
    elif fault == "database_flag":
        spec.pop("requires_database")
    elif fault == "cases":
        spec["required_behavior_cases"] = []
    elif fault == "cases_string":
        spec["required_behavior_cases"] = "abc"
    elif fault == "cases_dict":
        spec["required_behavior_cases"] = {"case1": "value"}
    elif fault == "shared":
        spec["allowed_paths"].append("src/ferx/shared")
    elif fault == "other_module":
        spec["allowed_paths"].append("contracts/D")
    elif fault == "path_traversal":
        spec["allowed_paths"].append("contracts/G/../D")
    elif fault == "path_prefix":
        spec["allowed_paths"].append("contracts/G-extra")
    else:
        spec["task_branch"] = "main"
    with pytest.raises(ValueError):
        sandbox.validate_task_spec(spec, policy)


@pytest.mark.parametrize(
    "path",
    [
        "src/ferx/modules/configuration/logic.py",
        "contracts/G/runtime.py",
        "docs/modules/G/M1.md",
        "contracts/D/contract.json",
    ],
)
def test_m1_disguised_as_m0_is_rejected(admission, path):
    with pytest.raises(ValueError):
        verify_scope([path], admission[3]["task_records"]["P1-G-M0-01"])


@pytest.mark.parametrize("fault", ["epoch", "baseline", "branch", "frozen"])
def test_runtime_requires_current_published_task(admission, fault):
    _, _, workspace, task, policy, publish = admission
    if fault == "epoch":
        policy["owner_epoch"] = 1
    elif fault == "baseline":
        published = json.loads((workspace / "BASELINE.json").read_text())
        published["task_records"]["P1-G-M0-01"]["allowed_paths"] = ["contracts/G"]
        (workspace / "BASELINE.json").write_text(json.dumps(published))
    elif fault == "branch":
        git(workspace, "checkout", "codex/common-m0")
    else:
        task["task_records"]["P1-G-M0-01"]["state"] = "FROZEN"
        publish()
    with pytest.raises(ValueError):
        sandbox.current_task(task, policy, workspace, "P1-G-M0-01")


def test_freeze_one_task_continue_other_and_restore_original_scope(
    admission, monkeypatch
):
    _, _, workspace, task, policy, publish = admission
    task["task_records"]["P1-COMMON-M0-01"]["state"] = "FROZEN"
    publish()
    observed = []
    monkeypatch.setattr(
        sandbox,
        "build",
        lambda seat, socket, command, read_only, allowed, task_id: (
            observed.append((task_id, allowed)) or ["true"]
        ),
    )
    assert sandbox.run("codex", ["true"], False) == 0
    assert observed == [("P1-G-M0-01", ["contracts/G", "docs/modules/G"])]
    assert sandbox.current_task(task, policy, workspace, None)["module"] == "G"
    with pytest.raises(ValueError):
        sandbox.switch_task("codex", "P1-COMMON-M0-01")
    task["task_records"]["P1-COMMON-M0-01"]["state"] = "READY"
    publish()
    sandbox.switch_task("codex", "P1-COMMON-M0-01")
    assert git(workspace, "branch", "--show-current") == "codex/common-m0"
    selected = sandbox.current_task(task, policy, workspace, None)
    assert set(selected["allowed_paths"]) == sandbox.COMMON_PATHS
    assert "contracts/G" not in selected["allowed_paths"]


def test_live_seat_lock_rejects_second_writer_and_switch(admission):
    _, control, _, _, _, _ = admission
    with (control / "locks/codex").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with pytest.raises(SystemExit, match="already has a writer"):
            sandbox.run("codex", ["true"], False)
        with pytest.raises(BlockingIOError):
            sandbox.switch_task("codex", "P1-COMMON-M0-01")


def test_switch_preserves_uncommitted_wip(admission):
    _, _, workspace, _, _, _ = admission
    (workspace / "README.md").write_text("unsaved WIP\n")
    with pytest.raises(ValueError, match="WIP"):
        sandbox.switch_task("codex", "P1-COMMON-M0-01")
    assert git(workspace, "branch", "--show-current") == "codex/g-m0"
    assert (workspace / "README.md").read_text() == "unsaved WIP\n"


def test_selected_mounts_exclude_sibling_task(admission):
    _, _, _, _, _, _ = admission
    command = sandbox.build(
        "codex",
        Path(),
        ["true"],
        False,
        ["contracts/G", "docs/modules/G"],
        "P1-G-M0-01",
    )
    writes = [
        command[index + 2] for index, token in enumerate(command) if token == "--bind"
    ]
    assert "/workspace/contracts/G" in writes
    assert "/workspace/docs/modules/G" in writes
    assert "/workspace/scripts/ferx_merge.py" not in writes
    assert "FERX_TASK_ID" in command


@pytest.mark.parametrize("format_key", ["task_records", "per_task_records"])
def test_desktop_selected_scope_and_explicit_freeze(admission, format_key):
    root, control, workspace, task, policy, _ = admission
    desktop_workspace = root / "workspaces/antigravity"
    workspace.rename(desktop_workspace)
    selected = task["task_records"]["P1-G-M0-01"]
    selected["owner_seat"] = "antigravity"
    task[format_key] = {selected["task_id"]: selected}
    if format_key != "task_records":
        task.pop("task_records")
    policy["seat"] = "antigravity"
    (control / "tasks/codex.json").unlink()
    (control / "tasks/antigravity.json").write_text(json.dumps(task))
    (control / "policies/antigravity.json").write_text(json.dumps(policy))
    (desktop_workspace / "BASELINE.json").write_text(
        json.dumps(
            {
                "owner_epoch": 2,
                "base_commit": selected["base_commit"],
                format_key: task[format_key],
            }
        )
    )
    for name in ["contracts/G", "docs/modules/G", "docs/public"]:
        (desktop_workspace / name).mkdir(parents=True)
        (desktop_workspace / name / "fixture.txt").write_text("mode fixture\n")
    scripts = root / "scripts"
    scripts.mkdir()
    source = Path(__file__).resolve().parents[2] / "scripts"
    for name in ["ferx_sandbox.py", "ferx-antigravity-desktop"]:
        (scripts / name).write_text((source / name).read_text())
    import sys

    command = [
        sys.executable,
        str(scripts / "ferx-antigravity-desktop"),
        "--prepare-only",
        "--task-id",
        selected["task_id"],
    ]
    subprocess.run(command, check=True, capture_output=True)
    assert (desktop_workspace / "contracts/G/fixture.txt").stat().st_mode & 0o200
    assert not (desktop_workspace / "docs/public/fixture.txt").stat().st_mode & 0o200
    subprocess.run(command + ["--freeze-only"], check=True, capture_output=True)
    assert not (desktop_workspace / "contracts/G/fixture.txt").stat().st_mode & 0o200
    assert (desktop_workspace / "DELIVERY").stat().st_mode & 0o200
    record = json.loads((control / "evidence/antigravity-desktop.json").read_text())
    assert record["allowed_paths"] == [] and record["os_security_sandbox"] is False
    print(
        json.dumps(
            {
                "format": format_key,
                "prepared_task": selected["task_id"],
                "selected_write_mode": "PASS",
                "public_read_only_mode": "PASS",
                "freeze_selected_read_only_mode": "PASS",
                "delivery_write_mode": "PASS",
                "actual_gui_launch": "NOT_RUN",
            }
        )
    )


@pytest.mark.parametrize("format_key", ["task_records", "per_task_records"])
def test_registered_formats_keep_frozen_sibling_closed(admission, format_key):
    _, _, workspace, task, policy, publish = admission
    records = copy.deepcopy(task["task_records"])
    records["P1-G-M0-01"]["state"] = "FROZEN"
    if format_key == "per_task_records":
        # Deliberately stale legacy alias must never revive the frozen sibling.
        task[format_key] = records
    else:
        task[format_key] = records
    git(workspace, "checkout", "codex/common-m0")
    policy["write_paths"] = records["P1-COMMON-M0-01"]["allowed_paths"]
    publish()
    baseline = json.loads((workspace / "BASELINE.json").read_text())
    baseline[format_key] = records
    (workspace / "BASELINE.json").write_text(json.dumps(baseline))
    assert sandbox.current_task(task, policy, workspace, None)["module"] == "COMMON"
    with pytest.raises(ValueError, match="FROZEN"):
        sandbox.current_task(task, policy, workspace, "P1-G-M0-01")


def test_per_task_freeze_restore_without_legacy_scope_fallback(admission):
    _, _, workspace, task, policy, publish = admission
    records = copy.deepcopy(task["task_records"])
    records["P1-COMMON-M0-01"]["state"] = "FROZEN"
    task["per_task_records"] = records
    policy["write_paths"] = ["contracts/G", "docs/modules/G"]
    publish()
    baseline = json.loads((workspace / "BASELINE.json").read_text())
    baseline["per_task_records"] = records
    (workspace / "BASELINE.json").write_text(json.dumps(baseline))
    assert sandbox.current_task(task, policy, workspace, None)["module"] == "G"
    with pytest.raises(ValueError, match="FROZEN"):
        sandbox.switch_task("codex", "P1-COMMON-M0-01")
    records["P1-COMMON-M0-01"]["state"] = "READY"
    records["P1-G-M0-01"]["state"] = "FROZEN"
    policy["write_paths"] = records["P1-COMMON-M0-01"]["allowed_paths"]
    publish()
    baseline["per_task_records"] = records
    (workspace / "BASELINE.json").write_text(json.dumps(baseline))
    sandbox.switch_task("codex", "P1-COMMON-M0-01")
    current = sandbox.current_task(task, policy, workspace, None)
    assert "tests/test_registry.py" in current["allowed_paths"]
    assert "contracts/G" not in current["allowed_paths"]
    assert current["owner_epoch"] == 2


@pytest.mark.parametrize(
    "fault",
    [
        "empty",
        "wrong_type",
        "incomplete",
        "wrong_owner",
        "wrong_phase",
        "bad_branch",
        "ready_list",
        "missing_registry",
    ],
)
def test_corrupt_per_task_map_never_uses_stale_legacy_union(admission, fault):
    _, _, workspace, task, policy, _ = admission
    records = copy.deepcopy(task["task_records"])
    task["per_task_records"] = records
    if fault == "empty":
        task["per_task_records"] = {}
    elif fault == "wrong_type":
        task["per_task_records"] = []
    elif fault == "incomplete":
        records["P1-G-M0-01"].pop("allowed_paths")
    elif fault == "wrong_owner":
        records["P1-G-M0-01"]["owner_epoch"] = 1
    elif fault == "wrong_phase":
        records["P1-G-M0-01"]["phase"] = "P2"
    elif fault == "bad_branch":
        records["P1-G-M0-01"]["task_branch"] = "main"
    elif fault == "ready_list":
        task["ready_task_ids"] = []
    else:
        task.pop("per_task_records")
        task.pop("task_records")
        task["task_ids"] = ["P1-COMMON-M0-01", "P1-G-M0-01"]
    with pytest.raises(ValueError):
        sandbox.current_task(task, policy, workspace, None)
