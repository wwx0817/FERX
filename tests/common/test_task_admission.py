"""Admission scenarios use real Git refs and flock; no business behavior claims."""

import copy
import fcntl
import hashlib
import json
import subprocess
from pathlib import Path

import pytest

from scripts import ferx_merge as merge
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


@pytest.fixture
def common_m2_admission(tmp_path, monkeypatch):
    """Synthetic metadata with real independent Git refs; no DB or host grants."""
    import hashlib

    root = tmp_path
    control = root / ".control"
    for name in (
        "m2/tasks",
        "m2/policies",
        "m2/scope",
        "m2/selection-authority",
        "tasks",
        "reviews",
        "evidence",
        "locks",
        "runtime/etc",
    ):
        (control / name).mkdir(parents=True)
    workspace = root / "workspaces/m2/codex"
    workspace.mkdir(parents=True)
    git(workspace, "init", "-b", "seed")
    git(workspace, "config", "user.email", "tests@ferx-local.invalid")
    git(workspace, "config", "user.name", "FERX synthetic M2 tests")
    (workspace / ".gitignore").write_text(
        "BASELINE.json\nRUNTIME_POLICY.json\nTASK.md\nDELIVERY/\n"
    )
    (workspace / "DELIVERY").mkdir()
    paths = [
        "src/ferx/bootstrap/p1_runtime.py",
        "tests/common/test_p1_runtime.py",
        "docs/public/m2-runtime.md",
    ]
    pins = {}
    for path in [*paths, *sorted(sandbox.M2_MIGRATION_PATHS)]:
        target = workspace / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"# original fixture blob\n")
        if path in sandbox.M2_MIGRATION_PATHS:
            pins[path] = hashlib.sha256(target.read_bytes()).hexdigest()
    for path in [
        "src/ferx/modules/security",
        "tests/modules/security",
        "contracts/D",
        "docs/modules/D",
    ]:
        directory = workspace / path
        directory.mkdir(parents=True)
        (directory / "fixture.txt").write_text("fixed D input\n")
    git(workspace, "add", ".")
    git(workspace, "commit", "-m", "synthetic fixed M1 baseline")
    base = git(workspace, "rev-parse", "HEAD")
    approvals = {}
    for key, milestone in [("P1-M1-BASELINE", "M1"), ("P1-COMMON-M2-02", "M2")]:
        data = json.dumps(
            {
                "decision": "APPROVED",
                "task_id": key,
                "milestone": milestone,
                "source_commit": base,
                "actual_main_commit": base,
                "main_check": {"exit_code": 0},
                "support_installed": True,
            }
        ).encode()
        path = f"reviews/{key}.json"
        (control / path).write_bytes(data)
        approvals[key] = {
            "path": path,
            "source_commit": base,
            "record_sha256": hashlib.sha256(data).hexdigest(),
        }
    records = {}
    for module in ("D", "COMMON"):
        task_id = f"P1-{module}-M2-01"
        document = f"docs/tasks/{task_id}.md"
        target = root / document
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(f"frozen {task_id} synthetic original scope\n")
        spec = {
            "task_id": task_id,
            "module": module,
            "phase": "P1",
            "milestone": "M2",
            "task_kind": "MODULE" if module == "D" else "PUBLIC_RUNTIME",
            "author_id": "codex-dev",
            "role_id": "codex-dev",
            "owner_seat": "codex",
            "owner_epoch": 3,
            "state": "READY",
            "m2_gate_ready": True,
            "base_commit": base,
            "admission_source_commit": base,
            "task_branch": f"codex/p1-m2/{module.lower()}",
            "workspace": str(workspace),
            "allowed_paths": paths
            if module == "COMMON"
            else [
                "src/ferx/modules/security",
                "contracts/D",
                "docs/modules/D",
                "tests/modules/security",
            ],
            "requires_database": False,
            "database_scope": "NONE",
            "execution_task_document": document,
            "execution_task_document_sha256": hashlib.sha256(
                target.read_bytes()
            ).hexdigest(),
            "required_behavior_cases": [f"{module}-M2-CURRENT"],
            "prerequisite_approvals": copy.deepcopy(approvals),
            "immutable_files": pins if module == "COMMON" else {},
        }
        records[task_id] = spec
        git(workspace, "branch", spec["task_branch"])
    git(workspace, "checkout", records["P1-D-M2-01"]["task_branch"])
    task = {
        "state": "READY",
        "owner_epoch": 3,
        "base_commit": base,
        "current_task_id": "P1-D-M2-01",
        "workspace": str(workspace),
        "per_task_records": records,
        "task_records": records,
        "task_ids": list(records),
        "ready_task_ids": list(records),
    }
    policy = {
        "seat": "codex",
        "owner_epoch": 3,
        "author_id": "codex-dev",
        "role_id": "codex-dev",
        "workspace": str(workspace),
        "write_paths": records["P1-D-M2-01"]["allowed_paths"],
        "isolation_profile": "code-write",
        "tools": {},
    }
    monkeypatch.setattr(sandbox, "ROOT", root)
    monkeypatch.setattr(sandbox, "CONTROL", control)

    def seal(spec):
        record = {
            "schema": "FERX-P1-M2-TASK-ADMISSION-v1",
            "publisher": "gpt-coordinator",
            "decision": "APPROVED_TASK_SCOPE",
            **{key: spec[key] for key in sandbox.M2_BINDING_FIELDS},
        }
        path = f"m2/scope/{spec['task_id']}.json"
        data = json.dumps(record).encode()
        (control / path).write_bytes(data)
        spec["m2_admission"] = {
            "path": path,
            "sha256": hashlib.sha256(data).hexdigest(),
        }
        return record

    def publish():
        task["ready_task_ids"] = [
            key for key, spec in records.items() if spec["state"] in {"READY", "ACTIVE"}
        ]
        (control / "m2/tasks/codex.json").write_text(json.dumps(task))
        (control / "m2/policies/codex.json").write_text(json.dumps(policy))
        (workspace / "BASELINE.json").write_text(
            json.dumps(
                {
                    "owner_epoch": 3,
                    "base_commit": base,
                    "per_task_records": records,
                    "task_records": records,
                }
            )
        )
        (workspace / "RUNTIME_POLICY.json").write_text(json.dumps(policy))
        (workspace / "TASK.md").write_text("synthetic current D task\n")
        authority = {
            "approved": True,
            "seat": "codex",
            "owner_epoch": 3,
            "task_revisions": {
                key: sandbox.task_revision(spec) for key, spec in records.items()
            },
        }
        (control / "m2/selection-authority/codex.json").write_text(
            json.dumps(authority)
        )

    for spec in records.values():
        seal(spec)
    publish()
    return root, control, workspace, task, policy, records, seal, publish


def test_common_m2_exact_current_registration_and_separate_namespace(
    common_m2_admission,
):
    _, _, workspace, task, policy, records, _, _ = common_m2_admission
    spec = records["P1-D-M2-01"]
    assert sandbox.current_task(task, policy, workspace, spec["task_id"]) == spec
    assert sandbox.seat_context("codex", spec["task_id"])[2] == workspace
    # Missing legacy/new namespaces never select the other one implicitly.
    with pytest.raises(FileNotFoundError):
        sandbox.seat_context("codex", "P1-D-M1-01")
    with pytest.raises(ValueError):
        sandbox.registered_task(task, policy, "P1-D-M2-99", {"READY"})


@pytest.mark.parametrize(
    "field,value",
    [
        ("author_id", "gpt-coordinator"),
        ("role_id", "deepseek-review"),
        ("owner_epoch", 2),
        ("owner_epoch", True),
        ("base_commit", "0" * 40),
        ("task_branch", "codex/foreign"),
        ("admission_source_commit", "f" * 40),
        ("execution_task_document_sha256", "0" * 64),
        ("milestone", "M3"),
        ("phase", "P2"),
        ("m2_gate_ready", False),
        ("requires_database", 1),
        ("allowed_paths", ["src/ferx/modules/workflow"]),
    ],
)
def test_common_m2_rejects_changed_exact_binding(common_m2_admission, field, value):
    _, _, workspace, task, policy, records, _, publish = common_m2_admission
    records["P1-D-M2-01"][field] = value
    publish()
    with pytest.raises((ValueError, KeyError)):
        sandbox.current_task(task, policy, workspace, "P1-D-M2-01")


@pytest.mark.parametrize(
    "fault",
    [
        "missing_seal",
        "changed_t01",
        "duplicate_branch",
        "bad_ready_list",
        "mixed_m1",
        "duplicate_id",
        "duplicate_json",
    ],
)
def test_common_m2_rejects_missing_or_malformed_registration(
    common_m2_admission, fault
):
    root, control, workspace, task, policy, records, _, publish = common_m2_admission
    spec = records["P1-D-M2-01"]
    if fault == "missing_seal":
        spec.pop("m2_admission")
    elif fault == "changed_t01":
        (root / spec["execution_task_document"]).write_text(
            "replaced frozen original\n"
        )
    elif fault == "duplicate_branch":
        records["P1-COMMON-M2-01"]["task_branch"] = spec["task_branch"]
    elif fault == "mixed_m1":
        old = copy.deepcopy(spec)
        old.update(task_id="P1-D-M1-01", milestone="M1", task_branch="codex/old-m1")
        records[old["task_id"]] = old
        task["task_ids"] = list(records)
    elif fault == "duplicate_id":
        task["task_ids"].append(spec["task_id"])
    elif fault == "duplicate_json":
        path = control / "m2/tasks/codex.json"
        path.write_text('{"state":"READY","state":"FROZEN"}')
        with pytest.raises(ValueError, match="Duplicate"):
            sandbox.seat_context("codex", spec["task_id"])
        return
    publish()
    if fault == "bad_ready_list":
        task["ready_task_ids"] = []
    with pytest.raises(ValueError):
        sandbox.current_task(task, policy, workspace, spec["task_id"])


@pytest.mark.parametrize(
    "path",
    [
        "tests/common",
        "src/ferx/bootstrap",
        "migrations/versions/0004_l_publish_commit.py",
        "src/ferx/modules/security/dev.py",
        "docs/public/../secret.md",
    ],
)
def test_common_m2_public_scope_cannot_grant_directory_migration_or_module(
    common_m2_admission, path
):
    _, _, _, _, policy, records, seal, _ = common_m2_admission
    spec = records["P1-COMMON-M2-01"]
    spec["allowed_paths"] = [path]
    seal(spec)
    policy["write_paths"] = [path]
    with pytest.raises(ValueError):
        sandbox.validate_task_spec(spec, policy)


def test_common_m2_pins_raw_git_bytes_and_denies_modified_applied_revision(
    common_m2_admission,
):
    import hashlib

    _, _, workspace, _, _, records, _, _ = common_m2_admission
    spec = records["P1-COMMON-M2-01"]
    sandbox.verify_immutable_workspace(workspace, spec)
    for path, digest in spec["immutable_files"].items():
        raw = subprocess.check_output(
            ["git", "-C", str(workspace), "show", spec["base_commit"] + ":" + path]
        )
        assert hashlib.sha256(raw).hexdigest() == digest
        assert hashlib.sha256(raw.rstrip()).hexdigest() != digest
        assert not sandbox.task_scope_contains(path, "migrations", spec)
    (workspace / next(iter(spec["immutable_files"]))).write_bytes(b"altered\n")
    with pytest.raises(ValueError, match="revision bytes"):
        sandbox.verify_immutable_workspace(workspace, spec)


def test_common_m2_frozen_departure_real_ready_switch_and_old_scope_stays_closed(
    common_m2_admission,
):
    _, _, workspace, task, policy, records, _, publish = common_m2_admission
    old = records["P1-D-M2-01"]
    old.update(
        state="FROZEN", approved_source_commit=git(workspace, "rev-parse", "HEAD")
    )
    publish()
    assert (
        sandbox.current_task(task, policy, workspace, old["task_id"], departing=True)
        == old
    )
    with pytest.raises(ValueError, match="FROZEN"):
        sandbox.current_task(task, policy, workspace, old["task_id"])
    assert sandbox.switch_task("codex", "P1-COMMON-M2-01") == 0
    assert (
        git(workspace, "branch", "--show-current")
        == records["P1-COMMON-M2-01"]["task_branch"]
    )
    observed = json.loads((workspace / "RUNTIME_POLICY.json").read_text())
    assert observed["write_paths"] == records["P1-COMMON-M2-01"]["allowed_paths"]
    assert (
        not (workspace / "src/ferx/modules/security/fixture.txt").stat().st_mode & 0o200
    )
    assert (workspace / "src/ferx/bootstrap/p1_runtime.py").stat().st_mode & 0o200
    assert all(
        not (workspace / path).stat().st_mode & 0o200
        for path in sandbox.M2_MIGRATION_PATHS
    )
    with pytest.raises(ValueError, match="FROZEN"):
        sandbox.switch_task("codex", old["task_id"])


def test_common_m2_uninstalled_support_blocks_before_checkout(common_m2_admission):
    _, control, workspace, task, policy, records, seal, publish = common_m2_admission
    reference = records["P1-D-M2-01"]["prerequisite_approvals"]["P1-COMMON-M2-02"]
    import hashlib

    path = control / reference["path"]
    record = json.loads(path.read_text())
    record["support_installed"] = False
    raw = json.dumps(record).encode()
    path.write_bytes(raw)
    reference["record_sha256"] = hashlib.sha256(raw).hexdigest()
    seal(records["P1-D-M2-01"])
    publish()
    with pytest.raises(ValueError, match="installed"):
        sandbox.current_task(task, policy, workspace, "P1-D-M2-01")
    assert git(workspace, "branch", "--show-current") == "codex/p1-m2/d"


@pytest.mark.parametrize(
    "fault", ["foreign_workspace", "workspace_symlink", "scope_symlink"]
)
def test_common_m2_host_checkout_and_scope_symlinks_fail_closed(
    common_m2_admission, fault
):
    root, control, workspace, task, policy, records, seal, publish = common_m2_admission
    spec = records["P1-D-M2-01"]
    if fault == "foreign_workspace":
        spec["workspace"] = str(root / "other/workspaces/m2/codex")
        seal(spec)
        publish()
    elif fault == "workspace_symlink":
        target = root / "alias"
        target.symlink_to(workspace, target_is_directory=True)
        spec["workspace"] = str(target)
        seal(spec)
        publish()
    else:
        path = control / spec["m2_admission"]["path"]
        saved = control / "m2/scope/fixed.json"
        path.rename(saved)
        path.symlink_to(saved)
    with pytest.raises(ValueError):
        sandbox.current_task(task, policy, workspace, spec["task_id"])


@pytest.mark.parametrize(
    "field,value",
    [
        ("decision", "PROPOSED"),
        ("source_commit", "0" * 40),
        ("task_id", "P1-COMMON-M1-01"),
        ("main_check", {"exit_code": True}),
        ("main_check", []),
        ("actual_main_commit", "not-a-sha"),
    ],
)
def test_common_m2_unapproved_or_misbound_prerequisite_cannot_grant_ready(
    common_m2_admission, field, value
):
    import hashlib

    _, control, workspace, task, policy, records, seal, publish = common_m2_admission
    spec = records["P1-D-M2-01"]
    reference = spec["prerequisite_approvals"]["P1-COMMON-M2-02"]
    path = control / reference["path"]
    record = json.loads(path.read_bytes())
    record[field] = value
    raw = json.dumps(record).encode()
    path.write_bytes(raw)
    reference["record_sha256"] = hashlib.sha256(raw).hexdigest()
    seal(spec)
    publish()
    with pytest.raises(ValueError):
        sandbox.current_task(task, policy, workspace, spec["task_id"])


# --- M3 exact admission and rejection matrix --------------------------------

M3_BOOT_FILES = [
    "scripts/ferx_sandbox.py",
    "scripts/ferx_merge.py",
    "src/ferx/bootstrap/p1_runtime.py",
    "tests/common/test_task_admission.py",
    "tests/common/test_p1_runtime.py",
    "tests/test_merge_gate.py",
    "tests/test_seat_capacity.py",
    "docs/public/P1-COMMON-M3-BOOT-01-准入支撑.md",
]


@pytest.fixture
def common_m3_admission(tmp_path, monkeypatch):
    root = tmp_path
    control = root / ".control"
    for name in [
        "m3/tasks",
        "m3/policies",
        "m3/scope",
        "m3/baseline",
        "evidence",
        "reviews",
        "runtime/python",
        "runtime/etc",
    ]:
        (control / name).mkdir(parents=True)
    workspace = root / "workspaces/m3/ds-bootstrap"
    workspace.mkdir(parents=True)
    git(workspace, "init", "-b", "seed")
    git(workspace, "config", "user.email", "tests@ferx-local.invalid")
    git(workspace, "config", "user.name", "FERX tests")
    (workspace / "README.md").write_text("fixture")
    (workspace / ".gitignore").write_text("BASELINE.json")
    (workspace / "scripts").mkdir()
    (workspace / "scripts/ferx_sandbox.py").write_text("# synthetic gate")
    git(workspace, "add", ".")
    git(workspace, "commit", "-m", "synthetic fixed M3 baseline")
    base = git(workspace, "rev-parse", "HEAD")
    records = {}
    for task_id, module, kind, paths in [
        ("P1-COMMON-M3-BOOT-01", "COMMON", "TOOL_BOOTSTRAP", list(M3_BOOT_FILES)),
        (
            "P1-D-M3-01",
            "D",
            "MODULE",
            [
                "src/ferx/modules/security",
                "contracts/D",
                "docs/modules/D",
                "tests/modules/security",
            ],
        ),
    ]:
        document = "docs/tasks/" + task_id + ".md"
        target = root / document
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("frozen " + task_id + " synthetic original scope")
        spec = {
            "task_id": task_id,
            "module": module,
            "phase": "P1",
            "milestone": "M3",
            "task_kind": kind,
            "author_id": "deepseek4.1flash-1017",
            "role_id": "m3-ds-author",
            "owner_seat": "m3-ds-author",
            "owner_epoch": 1,
            "state": "READY",
            "m3_gate_ready": True,
            "base_commit": base,
            "admission_source_commit": base,
            "task_branch": "codex/p1-m3-20261019/" + module.lower(),
            "workspace": str(workspace),
            "allowed_paths": paths,
            "requires_database": False,
            "database_scope": "NONE",
            "network": "UNSHARED_OFFLINE",
            "credentials": False,
            "execution_task_document": document,
            "execution_task_document_sha256": hashlib.sha256(
                target.read_bytes()
            ).hexdigest(),
            "required_behavior_cases": [module + "-M3-CURRENT"],
        }
        records[task_id] = spec
        git(workspace, "branch", spec["task_branch"])
    git(workspace, "checkout", records["P1-COMMON-M3-BOOT-01"]["task_branch"])
    task = {
        "state": "READY",
        "owner_epoch": 1,
        "base_commit": base,
        "current_task_id": "P1-COMMON-M3-BOOT-01",
        "workspace": str(workspace),
        "per_task_records": records,
        "task_records": records,
        "task_ids": list(records),
        "ready_task_ids": list(records),
    }
    policy = {
        "seat": "m3-ds-author",
        "owner_epoch": 1,
        "author_id": "deepseek4.1flash-1017",
        "role_id": "m3-ds-author",
        "workspace": str(workspace),
        "write_paths": records["P1-COMMON-M3-BOOT-01"]["allowed_paths"],
        "isolation_profile": "code-write",
        "tools": {},
    }
    monkeypatch.setattr(sandbox, "ROOT", root)
    monkeypatch.setattr(sandbox, "CONTROL", control)

    def seal(spec):
        record = {
            "schema": "FERX-P1-M3-TASK-ADMISSION-v1",
            "publisher": "gpt-coordinator",
            "decision": "APPROVED_TASK_SCOPE",
        }
        for key in sandbox.M3_BINDING_FIELDS:
            record[key] = spec[key]
        path = "m3/scope/" + spec["task_id"] + ".json"
        data = json.dumps(record).encode()
        (control / path).write_bytes(data)
        spec["m3_admission"] = {
            "path": path,
            "sha256": hashlib.sha256(data).hexdigest(),
        }

    def publish():
        task["ready_task_ids"] = [
            key
            for key, value in records.items()
            if value["state"] in {"READY", "ACTIVE"}
        ]
        (control / "m3/tasks/m3-ds-author.json").write_text(json.dumps(task))
        (control / "m3/policies/m3-ds-author.json").write_text(json.dumps(policy))
        (workspace / "BASELINE.json").write_text(
            json.dumps(
                {
                    "owner_epoch": 1,
                    "base_commit": base,
                    "per_task_records": records,
                    "task_records": records,
                }
            )
        )

    for spec in records.values():
        seal(spec)
    publish()
    return root, control, workspace, task, policy, records, seal, publish


M3_COMMON01_RUNTIME_FILES = [
    "src/ferx/bootstrap/m3_runtime.py",
    "apps/api/main.py",
    "apps/worker/main.py",
]


def common01_public_runtime_admission(common_m3_admission, paths):
    """Seal a synthetic frozen COMMON01 PUBLIC_RUNTIME registration."""
    root, _, workspace, task, policy, records, seal, publish = common_m3_admission
    document = "docs/tasks/P1-COMMON-M3-01.md"
    target = root / document
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("frozen synthetic M3 COMMON01 exact API/worker scope")
    spec = copy.deepcopy(records["P1-COMMON-M3-BOOT-01"])
    spec.update(
        task_id="P1-COMMON-M3-01",
        task_kind="PUBLIC_RUNTIME",
        task_branch="codex/p1-m3-20261020/dp-common01",
        execution_task_document=document,
        execution_task_document_sha256=hashlib.sha256(target.read_bytes()).hexdigest(),
        allowed_paths=list(paths),
    )
    records[spec["task_id"]] = spec
    task["task_ids"] = list(records)
    task["ready_task_ids"] = list(records)
    policy["write_paths"] = list(paths)
    seal(spec)
    publish()
    git(workspace, "branch", spec["task_branch"])
    return spec


def test_common_m3_exact_current_registration(common_m3_admission):
    _, _, workspace, task, policy, records, _, _ = common_m3_admission
    spec = records["P1-COMMON-M3-BOOT-01"]
    assert sandbox.current_task(task, policy, workspace, spec["task_id"]) == spec
    assert (
        sandbox.validate_task_spec(
            records["P1-D-M3-01"], policy, require_writable=False
        )
        == records["P1-D-M3-01"]["allowed_paths"]
    )
    with pytest.raises(ValueError):
        sandbox.registered_task(task, policy, "P1-COMMON-M3-BOOT-99", {"READY"})


def test_common_m3_scope_is_exact_file_never_directory(common_m3_admission):
    _, _, _, _, _, records, _, _ = common_m3_admission
    spec = records["P1-COMMON-M3-BOOT-01"]
    assert sandbox.task_scope_contains(
        "scripts/ferx_sandbox.py", "scripts/ferx_sandbox.py", spec
    )
    assert not sandbox.task_scope_contains(
        "scripts/other.py", "scripts/ferx_sandbox.py", spec
    )
    assert not sandbox.task_scope_contains("tests/common/x.py", "tests/common", spec)
    verify_scope(["scripts/ferx_sandbox.py"], spec)
    with pytest.raises(ValueError):
        verify_scope(["tests/common/x.py"], spec)


def test_common_m3_common01_exact_api_worker_files_are_admitted(
    common_m3_admission,
):
    _, control, _, _, policy, _, _, _ = common_m3_admission
    spec = common01_public_runtime_admission(
        common_m3_admission, M3_COMMON01_RUNTIME_FILES
    )
    assert sandbox.validate_m3_task_scope(spec, policy, control) is None
    assert (
        sandbox.validate_task_spec(spec, policy, require_writable=False)
        == M3_COMMON01_RUNTIME_FILES
    )


def test_common_m3_common01_api_worker_build_binds_only_exact_files(
    common_m3_admission,
):
    root, control, workspace, _, _, _, _, _ = common_m3_admission
    spec = common01_public_runtime_admission(
        common_m3_admission, M3_COMMON01_RUNTIME_FILES
    )
    (control / "runtime/python/cpython-test").mkdir(parents=True, exist_ok=True)
    git(workspace, "checkout", spec["task_branch"])
    for path in spec["allowed_paths"]:
        target = workspace / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("synthetic exact M3 COMMON01 file\n")
    argv = sandbox.build(
        "m3-ds-author",
        root / "proxy.sock",
        ["/bin/true"],
        False,
        list(spec["allowed_paths"]),
        spec["task_id"],
    )

    def mounted(source):
        return any(
            argv[index] == "--bind" and argv[index + 1] == str(source)
            for index in range(len(argv) - 1)
        )

    for path in spec["allowed_paths"]:
        assert mounted(workspace / path)
    for directory in ["apps", "apps/api", "apps/worker"]:
        assert not mounted(workspace / directory)


@pytest.mark.parametrize(
    "paths",
    [
        ["apps"],
        ["apps/api"],
        ["apps/worker"],
        ["apps/api/other.py"],
        ["apps/worker/other.py"],
        ["apps/web/main.py"],
        ["apps/api/main.js"],
        ["apps/api/main.py.bak"],
        ["apps/api/../api/main.py"],
        ["/apps/api/main.py"],
        ["apps/api/main.py", "apps/api"],
        ["apps/api/main.py", "src/ferx/modules/security/dev.py"],
        ["apps/api/main.py", "migrations/versions/0005_m3.py"],
    ],
)
def test_common_m3_common01_api_worker_scope_rejects_non_exact_files(
    common_m3_admission, paths
):
    _, control, _, _, policy, _, seal, _ = common_m3_admission
    spec = common01_public_runtime_admission(
        common_m3_admission, ["scripts/ferx_sandbox.py"]
    )
    spec["allowed_paths"] = list(paths)
    seal(spec)
    with pytest.raises(ValueError):
        sandbox.validate_m3_task_scope(spec, policy, control)


@pytest.mark.parametrize("task_kind", ["TOOL_BOOTSTRAP", "MODULE"])
def test_common_m3_common01_api_worker_scope_requires_public_runtime(
    common_m3_admission, task_kind
):
    _, control, _, _, policy, _, seal, _ = common_m3_admission
    spec = common01_public_runtime_admission(
        common_m3_admission, M3_COMMON01_RUNTIME_FILES
    )
    spec["task_kind"] = task_kind
    seal(spec)
    with pytest.raises(ValueError):
        sandbox.validate_m3_task_scope(spec, policy, control)


def test_common_m3_boot_task_cannot_borrow_api_worker_files(common_m3_admission):
    _, control, _, _, policy, records, seal, publish = common_m3_admission
    spec = records["P1-COMMON-M3-BOOT-01"]
    spec["allowed_paths"] = ["scripts/ferx_sandbox.py", "apps/api/main.py"]
    seal(spec)
    publish()
    with pytest.raises(ValueError):
        sandbox.validate_m3_task_scope(spec, policy, control)


@pytest.mark.parametrize(
    "field,value",
    [("owner_epoch", 2), ("role_id", "m3-ds-review")],
)
def test_common_m3_common01_api_worker_scope_keeps_exact_binding(
    common_m3_admission, field, value
):
    _, control, _, _, policy, _, seal, _ = common_m3_admission
    spec = common01_public_runtime_admission(
        common_m3_admission, M3_COMMON01_RUNTIME_FILES
    )
    spec[field] = value
    seal(spec)
    with pytest.raises(ValueError):
        sandbox.validate_m3_task_scope(spec, policy, control)


def test_common_m3_common01_api_worker_symlink_is_not_writable_mount(
    common_m3_admission,
):
    root, control, workspace, _, _, _, _, _ = common_m3_admission
    spec = common01_public_runtime_admission(
        common_m3_admission, M3_COMMON01_RUNTIME_FILES
    )
    (control / "runtime/python/cpython-test").mkdir(parents=True, exist_ok=True)
    git(workspace, "checkout", spec["task_branch"])
    for path in spec["allowed_paths"]:
        if path == "apps/api/main.py":
            continue
        target = workspace / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("synthetic exact M3 COMMON01 file\n")
    (workspace / "apps/api").mkdir(parents=True, exist_ok=True)
    (workspace / "apps/api/main.py").symlink_to(workspace / "README.md")
    with pytest.raises(ValueError, match="Writable mount escapes workspace"):
        sandbox.build(
            "m3-ds-author",
            root / "proxy.sock",
            ["/bin/true"],
            False,
            list(spec["allowed_paths"]),
            spec["task_id"],
        )


@pytest.mark.parametrize(
    "field,value",
    [
        ("task_kind", "MODULE"),
        ("task_id", "P1-COMMON-M2-BOOT-01"),
        ("milestone", "M2"),
        ("author_id", "gpt-coordinator"),
        ("role_id", "m3-ds-review"),
        ("owner_epoch", 2),
        ("owner_epoch", True),
        ("base_commit", "0" * 40),
        ("task_branch", "main"),
        ("admission_source_commit", "f" * 40),
        ("execution_task_document_sha256", "0" * 64),
        ("m3_gate_ready", False),
        ("requires_database", True),
        ("database_scope", "ferx_business_dev"),
        ("network", "HOST"),
        ("credentials", True),
        ("workspace", "/tmp/escaping"),
        ("allowed_paths", ["tests/common"]),
        ("allowed_paths", ["migrations/versions/0005_m3.py"]),
        ("allowed_paths", ["../etc/passwd"]),
        (
            "allowed_paths",
            ["scripts/ferx_sandbox.py", "src/ferx/modules/security/dev.py"],
        ),
        ("allowed_paths", ["pyproject.toml"]),
        ("allowed_paths", []),
        ("immutable_files", {"migrations/versions/0004_l_publish_commit.py": "0" * 64}),
        ("m2_admission", {"path": "m2/scope/x.json", "sha256": "0" * 64}),
        ("required_behavior_cases", []),
        ("state", "FROZEN"),
    ],
)
def test_common_m3_rejects_changed_exact_binding(common_m3_admission, field, value):
    _, _, workspace, task, policy, records, seal, publish = common_m3_admission
    spec = records["P1-COMMON-M3-BOOT-01"]
    spec[field] = value
    seal(spec)
    publish()
    with pytest.raises((ValueError, KeyError, subprocess.CalledProcessError)):
        sandbox.current_task(task, policy, workspace, "P1-COMMON-M3-BOOT-01")


@pytest.mark.parametrize(
    "fault", ["missing_seal", "changed_t01", "mixed_m2", "boot_on_module", "boot_kind"]
)
def test_common_m3_rejects_missing_or_malformed_registration(
    common_m3_admission, fault
):
    root, _, workspace, task, policy, records, seal, publish = common_m3_admission
    spec = records["P1-COMMON-M3-BOOT-01"]
    if fault == "missing_seal":
        spec.pop("m3_admission")
    elif fault == "changed_t01":
        (root / spec["execution_task_document"]).write_text("replaced frozen original")
    elif fault == "mixed_m2":
        old = copy.deepcopy(records["P1-D-M3-01"])
        old.update(task_id="P1-D-M2-01", milestone="M2", task_branch="codex/old-m2")
        records[old["task_id"]] = old
        seal(old)
        task["task_ids"] = list(records)
    elif fault == "boot_on_module":
        spec.update(task_id="P1-D-M3-BOOT-01")
        records.pop("P1-COMMON-M3-BOOT-01")
        records[spec["task_id"]] = spec
        seal(spec)
        task["task_ids"] = list(records)
    elif fault == "boot_kind":
        spec["task_kind"] = "PUBLIC_RUNTIME"
        seal(spec)
    publish()
    with pytest.raises((ValueError, KeyError, subprocess.CalledProcessError)):
        sandbox.current_task(task, policy, workspace, "P1-COMMON-M3-BOOT-01")


def test_common_m3_frozen_record_is_reviewable_not_writable(common_m3_admission):
    _, _, _, task, policy, records, seal, publish = common_m3_admission
    spec = records["P1-COMMON-M3-BOOT-01"]
    spec["state"] = "FROZEN"
    seal(spec)
    publish()
    assert sandbox.registered_task(task, policy, spec["task_id"], {"FROZEN"}) == spec
    with pytest.raises(ValueError):
        sandbox.registered_task(task, policy, spec["task_id"], {"READY", "ACTIVE"})


def test_common_m3_frozen_departure_requires_exact_source_binding(common_m3_admission):
    _, _, workspace, task, policy, records, seal, publish = common_m3_admission
    spec = records["P1-COMMON-M3-BOOT-01"]
    spec["state"] = "FROZEN"
    seal(spec)
    publish()
    with pytest.raises(ValueError):
        sandbox.current_task(task, policy, workspace, spec["task_id"], departing=True)


def test_common_m3_author_product_paths_stay_exact(common_m3_admission):
    from scripts.ferx_merge import author_product_paths

    _, _, _, _, _, records, _, _ = common_m3_admission
    spec = records["P1-COMMON-M3-BOOT-01"]
    assert author_product_paths(spec["allowed_paths"], spec) == sorted(
        spec["allowed_paths"]
    )


def test_common_m3_preserved_blobs_reject_integration_byte_change(common_m3_admission):
    from scripts.ferx_merge import verify_preserved_blobs

    _, _, workspace, _, _, _, _, _ = common_m3_admission
    paths = ["scripts/ferx_sandbox.py"]
    author_source = git(workspace, "rev-parse", "HEAD")
    assert verify_preserved_blobs(workspace, author_source, author_source, paths) == {
        "scripts/ferx_sandbox.py": {
            "mode": "100644",
            "object_id": git(
                workspace, "rev-parse", author_source + ":scripts/ferx_sandbox.py"
            ),
        }
    }
    (workspace / "scripts/ferx_sandbox.py").write_text("# integrated change\n")
    git(workspace, "add", ".")
    git(workspace, "commit", "-m", "integration")
    integrated_source = git(workspace, "rev-parse", "HEAD")
    with pytest.raises(ValueError):
        verify_preserved_blobs(workspace, author_source, integrated_source, paths)


def test_common_m3_real_entry_accepts_registered_role():
    """The shipped CLI must route an M3 role, not exit 2 invalid choice."""
    root = Path(__file__).resolve().parents[2]
    result = subprocess.run(
        [
            "python3",
            str(root / "scripts/ferx_sandbox.py"),
            "m3-ds-author",
            "--read-only",
            "--task-id",
            "P1-COMMON-M3-BOOT-01",
            "--",
            "/bin/true",
        ],
        capture_output=True,
        text=True,
        check=False,
        env={
            "FERX_CGROUP": "1",
            "PATH": "/usr/bin:/bin",
            "FERX_RUNTIME_VENV": str(root / ".venv"),
        },
    )
    assert result.returncode != 2
    assert "invalid choice" not in (result.stdout + result.stderr)


def test_common_m3_seat_context_uses_protected_namespace(common_m3_admission):
    _, control, workspace, _, _, _, _, _ = common_m3_admission
    task_path, policy_path, resolved, task, policy = sandbox.seat_context(
        "m3-ds-author", "P1-COMMON-M3-BOOT-01"
    )
    assert task_path == control / "m3/tasks/m3-ds-author.json"
    assert policy_path == control / "m3/policies/m3-ds-author.json"
    assert resolved == workspace
    assert task["task_ids"] == ["P1-COMMON-M3-BOOT-01", "P1-D-M3-01"]
    assert policy["seat"] == "m3-ds-author"


def test_common_m3_entry_rejects_cross_milestone_role(common_m3_admission):
    with pytest.raises(ValueError):
        sandbox.seat_context("m3-ds-author", "P1-COMMON-M2-02")
    with pytest.raises(ValueError):
        sandbox.seat_context("codex", "P1-COMMON-M3-BOOT-01")


def test_common_m3_build_rejects_unsanctioned_mount_scope(common_m3_admission):
    _, _, workspace, _, _, _, _, _ = common_m3_admission
    with pytest.raises(ValueError):
        sandbox.build(
            "m3-ds-author",
            workspace / "proxy.sock",
            ["/bin/true"],
            False,
            ["scripts/ferx_sandbox.py", "scripts/other.py"],
            "P1-COMMON-M3-BOOT-01",
        )


def test_common_m3_merge_rejects_absent_support_evidence(common_m3_admission):
    from scripts.ferx_merge import verify_module_behavior

    _, control, _, _, _, records, _, _ = common_m3_admission
    spec = records["P1-COMMON-M3-BOOT-01"]
    with pytest.raises(ValueError):
        verify_module_behavior(
            {"task_id": spec["task_id"], "owner_epoch": 1, "source_commit": "0" * 40},
            spec,
            control,
        )


def test_common_m3_final_persistence_requires_explicit_offline_declaration(
    common_m3_admission,
):
    from scripts.ferx_merge import verify_final_persistence

    _, control, _, _, _, records, _, _ = common_m3_admission
    spec = records["P1-COMMON-M3-BOOT-01"]
    record = {"task_id": spec["task_id"], "owner_epoch": 1, "source_code": "x"}
    with pytest.raises(ValueError):
        verify_final_persistence(record, spec, control)


def test_common_m3_build_mounts_only_signed_scope(common_m3_admission):
    root, control, workspace, _, _, records, _, _ = common_m3_admission
    (control / "runtime/python/cpython-test").mkdir(parents=True, exist_ok=True)
    spec = records["P1-COMMON-M3-BOOT-01"]
    argv = sandbox.build(
        "m3-ds-author",
        root / "proxy.sock",
        ["/bin/true"],
        False,
        list(spec["allowed_paths"]),
        spec["task_id"],
    )

    def mounted(flag, source, target):
        return any(
            argv[index] == flag
            and argv[index + 1] == str(source)
            and argv[index + 2] == target
            for index in range(len(argv) - 2)
        )

    for path in spec["allowed_paths"]:
        assert mounted("--bind", workspace / path, "/workspace/" + path)
    document = spec["execution_task_document"]
    assert mounted("--ro-bind", root / document, "/workspace/" + document)
    assert not mounted("--bind", workspace / "README.md", "/workspace/README.md")


def test_module_m3_scope_ownership_is_module_f_alone(common_m3_admission):
    _, _, _, _, policy, records, seal, publish = common_m3_admission
    d_spec = records["P1-D-M3-01"]
    for module in ["B", "C", "D"]:
        directory = sandbox.MODULE_DIRECTORIES[module]
        other = records["P1-D-M3-01"]
        other["module"] = module
        other["task_id"] = "P1-" + module + "-M3-01"
        other["task_branch"] = "codex/p1-m3-20261019/" + module.lower()
        for extra in sandbox.M3_MODULE_EXTRA_BOUNDS:
            other["allowed_paths"] = ["src/ferx/modules/" + directory, extra]
            seal(other)
            publish()
            with pytest.raises(ValueError):
                sandbox.validate_task_spec(other, policy, require_writable=False)
    f_directory = sandbox.MODULE_DIRECTORIES["F"]
    f_scope = [
        "src/ferx/modules/" + f_directory,
        "contracts/F",
        "docs/modules/F",
        "tests/modules/" + f_directory,
        *sandbox.M3_MODULE_EXTRA_BOUNDS,
    ]
    f_spec = dict(d_spec)
    f_spec["task_id"] = "P1-F-M3-01"
    f_spec["module"] = "F"
    f_spec["task_branch"] = "codex/p1-m3-20261019/f"
    f_spec["allowed_paths"] = f_scope
    records["P1-F-M3-01"] = f_spec
    seal(f_spec)
    publish()
    assert sandbox.validate_task_spec(f_spec, policy, require_writable=False) == f_scope
    f_spec["allowed_paths"] = ["scripts/ferx_sandbox.py"]
    seal(f_spec)
    publish()
    with pytest.raises(ValueError):
        sandbox.validate_task_spec(f_spec, policy, require_writable=False)
    d_spec["allowed_paths"] = ["src/ferx/modules/security"]
    d_spec["milestone"] = "M2"
    d_spec["task_id"] = "P1-D-M2-01"
    seal(d_spec)
    publish()
    with pytest.raises(ValueError):
        sandbox.validate_task_spec(d_spec, policy, require_writable=False)


def test_m3_code_write_profile_never_shares_host_network(common_m3_admission):
    root, control, _, _, policy, records, _, _ = common_m3_admission
    spec = records["P1-COMMON-M3-BOOT-01"]
    (control / "runtime/python/cpython-test").mkdir(parents=True, exist_ok=True)
    assert policy["isolation_profile"] == "code-write"
    argv = sandbox.build(
        "m3-ds-author",
        root / "proxy.sock",
        ["/usr/bin/true"],
        False,
        list(spec["allowed_paths"]),
        spec["task_id"],
    )
    assert "--share-net" not in argv
    assert argv.count("--unshare-all") == 1
    assert not any(str(value).endswith("resolv.conf") for value in argv)
    env = {
        argv[index + 1]: argv[index + 2]
        for index, value in enumerate(argv)
        if value == "--setenv"
    }
    # Only the local offline relay may appear; a host proxy copy would mean the
    # code-write profile leaked the host network into an offline M3 task.
    for key, value in env.items():
        if "proxy" in key.lower():
            assert value in {
                "http://127.0.0.1:18080",
                "localhost,127.0.0.1",
            }, key
    assert "_child" in argv
    assert "_child_direct" not in argv


def test_m3_read_only_build_keeps_explicit_task_registration(common_m3_admission):
    root, control, _, _, _, records, _, _ = common_m3_admission
    spec = records["P1-COMMON-M3-BOOT-01"]
    (control / "runtime/python/cpython-test").mkdir(parents=True, exist_ok=True)
    with pytest.raises(FileNotFoundError):
        sandbox.build("m3-ds-author", root / "proxy.sock", ["/usr/bin/true"], True)
    argv = sandbox.build(
        "m3-ds-author",
        root / "proxy.sock",
        ["/usr/bin/true"],
        True,
        task_id=spec["task_id"],
    )
    document = spec["execution_task_document"]
    assert str(root / document) in argv
    assert "/workspace/" + document in argv


def test_m3_run_forwards_explicit_task_id_to_read_only_build(
    common_m3_admission, monkeypatch
):
    root, control, _, _, _, records, _, _ = common_m3_admission
    spec = records["P1-COMMON-M3-BOOT-01"]
    runtime = root / "runtime-dir"
    runtime.mkdir()
    policy_file = control / "m3/policies/m3-ds-author.json"
    published = json.loads(policy_file.read_text())
    published["allowed_hosts"] = []
    policy_file.write_text(json.dumps(published))
    seen = {}

    def fake_build(
        seat, socket_path, command, read_only, allowed_paths=None, task_id=None
    ):
        seen.update(task_id=task_id, read_only=read_only)
        return ["/usr/bin/true"]

    class FakeServer:
        def __init__(self, *args, **kwargs):
            pass

        def serve_forever(self):
            pass

        def shutdown(self):
            pass

        def server_close(self):
            pass

    class FakeThread:
        def __init__(self, *args, **kwargs):
            pass

        def start(self):
            pass

    monkeypatch.setattr(sandbox, "build", fake_build)
    monkeypatch.setattr(sandbox.tempfile, "mkdtemp", lambda **kwargs: str(runtime))
    monkeypatch.setattr(sandbox, "UnixServer", FakeServer)
    monkeypatch.setattr(sandbox.threading, "Thread", FakeThread)
    monkeypatch.setattr(sandbox.os, "chmod", lambda *args, **kwargs: None)
    monkeypatch.setattr(sandbox.subprocess, "call", lambda argv: 0)
    assert sandbox.run("m3-ds-author", ["/usr/bin/true"], True, spec["task_id"]) == 0
    assert seen == {"task_id": spec["task_id"], "read_only": True}


def test_m3_writer_lock_uses_the_merge_lock_domain(common_m3_admission, monkeypatch):
    _, control, _, _, _, records, _, _ = common_m3_admission
    spec = records["P1-COMMON-M3-BOOT-01"]
    opened = []

    def lock_open(path, *args, **kwargs):
        opened.append(str(path))
        raise RuntimeError("STOP_BEFORE_LOCK_OR_PROCESS")

    monkeypatch.setattr(sandbox, "require_start_authorization", lambda *a, **k: None)
    monkeypatch.setattr("builtins.open", lock_open)
    with pytest.raises(RuntimeError):
        sandbox.run("m3-ds-author", ["/usr/bin/true"], False, spec["task_id"])
    assert opened[0] == str(control / "m3/locks/m3-ds-author")


def m3_support_record(control, spec, delivery_kind, case_kinds):
    log = control / "evidence/m3-boot.raw.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_text("REAL M3 BOOT RAW LOG\n")
    proof = {
        "task_id": spec["task_id"],
        "owner_epoch": spec["owner_epoch"],
        "source_commit": "a" * 40,
        "base_commit": spec["base_commit"],
        "environment": "DEV",
        "platform": "Linux",
        "architecture": "x86_64",
        "exit_code": 0,
        "cases": [
            {"case_id": case_id, "result": "PASS", "kind": kind}
            for case_id, kind in zip(spec["required_behavior_cases"], case_kinds)
        ],
        "raw_logs": [
            {
                "path": "evidence/m3-boot.raw.log",
                "sha256": hashlib.sha256(log.read_bytes()).hexdigest(),
            }
        ],
    }
    path = control / "evidence/m3-support.json"
    path.write_text(json.dumps(proof))
    record = {
        "task_id": spec["task_id"],
        "owner_epoch": spec["owner_epoch"],
        "source_commit": "a" * 40,
        "base_commit": spec["base_commit"],
        "database_scope": "NONE",
        "delivery_kind": delivery_kind,
        "support_evidence": {
            "path": "evidence/m3-support.json",
            "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        },
    }
    return record, proof


def test_m3_support_evidence_never_bypasses_the_final_gate(common_m3_admission):
    _, control, _, _, _, records, _, _ = common_m3_admission
    spec = records["P1-COMMON-M3-BOOT-01"]
    spec["required_behavior_cases"] = ["COMMON-M3-ACCEPT", "COMMON-M3-DENIAL"]
    wip, _ = m3_support_record(control, spec, "WIP", ["ACCEPTANCE", "DENIAL"])
    with pytest.raises(ValueError):
        merge.verify_module_behavior(wip, spec, control)
    denial_only, _ = m3_support_record(control, spec, "FINAL", ["DENIAL", "DENIAL"])
    with pytest.raises(ValueError):
        merge.verify_module_behavior(denial_only, spec, control)
    final, proof = m3_support_record(control, spec, "FINAL", ["ACCEPTANCE", "DENIAL"])
    assert merge.verify_module_behavior(final, spec, control) == proof


def test_m3_final_gate_rejects_missing_or_unknown_kinds(common_m3_admission):
    _, control, _, _, _, records, _, _ = common_m3_admission
    spec = records["P1-COMMON-M3-BOOT-01"]
    spec["required_behavior_cases"] = ["COMMON-M3-ACCEPT", "COMMON-M3-DENIAL"]
    missing_final, _ = m3_support_record(control, spec, None, ["ACCEPTANCE", "DENIAL"])
    with pytest.raises(ValueError):
        merge.verify_module_behavior(missing_final, spec, control)
    unknown_final, _ = m3_support_record(
        control, spec, "SOMEDAY", ["ACCEPTANCE", "DENIAL"]
    )
    with pytest.raises(ValueError):
        merge.verify_module_behavior(unknown_final, spec, control)
    missing_kind, _ = m3_support_record(control, spec, "FINAL", [None, "DENIAL"])
    with pytest.raises(ValueError):
        merge.verify_module_behavior(missing_kind, spec, control)
    unknown_kind, _ = m3_support_record(control, spec, "FINAL", ["SUCCESS", "DENIAL"])
    with pytest.raises(ValueError):
        merge.verify_module_behavior(unknown_kind, spec, control)
    final, proof = m3_support_record(control, spec, "FINAL", ["ACCEPTANCE", "DENIAL"])
    assert merge.verify_module_behavior(final, spec, control) == proof


def test_m3_persistent_final_cannot_use_the_offline_exemption(common_m3_admission):
    _, control, _, _, _, records, _, _ = common_m3_admission
    spec = records["P1-COMMON-M3-BOOT-01"]
    persistent = copy.deepcopy(spec)
    persistent.update(
        task_id="P1-COMMON-M3-01",
        task_kind="PUBLIC_RUNTIME",
        final_database_required_by_original_plan=True,
        original_full_target_database_applicability=True,
    )
    record = {
        "task_id": persistent["task_id"],
        "owner_epoch": persistent["owner_epoch"],
        "source_commit": "a" * 40,
        "database_scope": "NONE",
        "delivery_kind": "FINAL",
    }
    with pytest.raises(ValueError):
        merge.verify_final_persistence(record, persistent, control)
    module_d = copy.deepcopy(persistent)
    module_d.update(module="D", final_database_required_by_original_plan=False)
    module_d.pop("original_full_target_database_applicability")
    module_d["task_id"] = "P1-D-M3-01"
    module_d_record = dict(record, task_id="P1-D-M3-01")
    with pytest.raises(ValueError):
        merge.verify_final_persistence(module_d_record, module_d, control)
    boot_record = {
        "task_id": spec["task_id"],
        "owner_epoch": spec["owner_epoch"],
        "source_commit": "a" * 40,
        "database_scope": "NONE",
        "delivery_kind": "FINAL",
    }
    assert merge.verify_final_persistence(boot_record, spec, control) is None
    drifted = dict(boot_record, database_scope="DEV")
    with pytest.raises(ValueError):
        merge.verify_final_persistence(drifted, spec, control)


def test_m3_frozen_read_only_review_is_exactly_bound(common_m3_admission):
    root, control, workspace, _, _, records, seal, publish = common_m3_admission
    spec = records["P1-COMMON-M3-BOOT-01"]
    (control / "runtime/python/cpython-test").mkdir(parents=True, exist_ok=True)
    head = git(workspace, "rev-parse", "HEAD")
    spec["state"] = "FROZEN"
    spec["review_requested_source"] = head
    seal(spec)
    publish()
    argv = sandbox.build(
        "m3-ds-author",
        root / "proxy.sock",
        ["/usr/bin/true"],
        True,
        task_id=spec["task_id"],
    )
    assert "--share-net" not in argv
    spec["review_requested_source"] = "b" * 40
    seal(spec)
    publish()
    with pytest.raises(ValueError):
        sandbox.build(
            "m3-ds-author",
            root / "proxy.sock",
            ["/usr/bin/true"],
            True,
            task_id=spec["task_id"],
        )
    spec.pop("review_requested_source")
    seal(spec)
    publish()
    with pytest.raises(ValueError):
        sandbox.build(
            "m3-ds-author",
            root / "proxy.sock",
            ["/usr/bin/true"],
            True,
            task_id=spec["task_id"],
        )


def test_m3_binding_rejects_traversal_and_symlinked_task_document(common_m3_admission):
    root, _, workspace, _, policy, records, seal, publish = common_m3_admission
    spec = records["P1-COMMON-M3-BOOT-01"]
    spec["workspace"] = str(workspace).replace("workspaces/m3/", "workspaces/m3/../m3/")
    seal(spec)
    publish()
    with pytest.raises(ValueError):
        sandbox.validate_task_spec(spec, policy, require_writable=False)
    spec["workspace"] = str(workspace)
    spec["allowed_paths"] = ["scripts/../scripts/ferx_sandbox.py"]
    seal(spec)
    publish()
    with pytest.raises(ValueError):
        sandbox.validate_task_spec(spec, policy, require_writable=False)
    spec["allowed_paths"] = list(records["P1-D-M3-01"]["allowed_paths"])
    document = root / "docs/tasks/symlinked-task.md"
    document.write_text("synthetic symlink target")
    link = root / "docs/tasks/P1-COMMON-M3-BOOT-01.md"
    link.unlink()
    link.symlink_to(document)
    seal(spec)
    publish()
    with pytest.raises(ValueError):
        sandbox.validate_task_spec(spec, policy, require_writable=False)


def test_m3_grok_bot_public_seat_mapping(common_m3_admission):
    _, _, _, task, policy, records, seal, publish = common_m3_admission
    bot = copy.deepcopy(records["P1-D-M3-01"])
    bot.update(
        task_id="P1-B-M3-01",
        module="B",
        role_id="m3-grok-bot-author",
        author_id="grok-bot-dev",
        owner_seat="m3-grok-bot-author",
        owner_epoch=2,
        task_branch="codex/p1-m3-20261020/grok-bot-b",
        allowed_paths=[
            "src/ferx/modules/ai_runtime",
            "contracts/B",
            "docs/modules/B",
            "tests/modules/ai_runtime",
        ],
    )
    bot_policy = dict(
        policy,
        seat="m3-grok-bot-author",
        role_id="m3-grok-bot-author",
        author_id="grok-bot-dev",
        owner_epoch=2,
        write_paths=bot["allowed_paths"],
    )
    assert "m3-grok-bot-author" in sandbox.M3_WRITER_SEATS
    assert "m3-grok-bot-author" in sandbox.SUPPORTED_SEATS
    records["P1-B-M3-01"] = bot
    seal(bot)
    publish()
    assert (
        sandbox.validate_task_spec(bot, bot_policy, require_writable=False)
        == bot["allowed_paths"]
    )
    with pytest.raises(ValueError):
        sandbox.registered_task(task, bot_policy, "P1-D-M3-01", {"READY", "ACTIVE"})
    with pytest.raises(ValueError):
        sandbox.validate_task_spec(
            bot, dict(bot_policy, owner_epoch=1), require_writable=False
        )
    with pytest.raises(ValueError):
        sandbox.seat_context("grok-bot", "P1-B-M3-01")
    with pytest.raises(ValueError):
        sandbox.seat_context("m3-unknown-author", "P1-B-M3-01")
    bot["state"] = "FROZEN"
    seal(bot)
    publish()
    with pytest.raises(ValueError):
        sandbox.registered_task(task, bot_policy, "P1-B-M3-01", {"READY", "ACTIVE"})
