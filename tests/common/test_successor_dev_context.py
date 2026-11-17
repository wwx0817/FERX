"""Disposable real Git and control seals; no business DB or credentials used."""

import copy
import hashlib
import json
from pathlib import Path

import pytest

from scripts import ferx_sandbox as gate
from scripts.ferx_merge import inspect_public_migration_chain, verify_scope
from tests.common.test_evidence import database as database  # noqa: PLC0414
from tests.common.test_evidence import save
from tests.common.test_public_runtime_scope import (
    public_runtime as public_runtime,  # noqa: PLC0414
)
from tests.common.test_task_admission import admission as admission  # noqa: PLC0414
from tests.common.test_task_admission import git


def successor_files():
    return {
        "migrations/versions/0001_public_baseline.py": "revision='0001_public_baseline'\ndown_revision=None\n",
        "migrations/versions/0002_d_g_runtime.py": "revision='0002_d_g_runtime'\ndown_revision='0001_public_baseline'\n",
        "migrations/versions/0003_b_c_l_runtime.py": "revision='0003_b_c_l_runtime'\ndown_revision='0002_d_g_runtime'\n",
    }


@pytest.fixture
def successor(public_runtime):
    root, control, workspace, spec, policy, seal, publish = public_runtime
    old = "migrations/versions/0002_d_g_runtime.py"
    spec.update(
        migration_chain=[
            {"revision": "0001_public_baseline", "down_revision": None},
            {"revision": "0002_d_g_runtime", "down_revision": "0001_public_baseline"},
            {"revision": "0003_b_c_l_runtime", "down_revision": "0002_d_g_runtime"},
        ],
        required_migrations=["0002_d_g_runtime", "0003_b_c_l_runtime"],
        approved_migration_head="0003_b_c_l_runtime",
        migration_down_revision="0002_d_g_runtime",
        immutable_files={
            old: hashlib.sha256(successor_files()[old].encode()).hexdigest()
        },
    )
    spec["allowed_paths"].append("migrations/versions/0003_b_c_l_runtime.py")
    policy["write_paths"] = spec["allowed_paths"].copy()
    review = {
        "reviewer": "grok-build",
        "decision": "APPROVED",
        "implementation_participants": ["codex"],
        "source_commit": "c" * 40,
        "candidate_commit": "d" * 40,
        "evidence": ["SYNTHETIC_CONTROL_ONLY_NOT_REAL_REVIEW"],
    }
    approval = {
        "task_id": "P1-COMMON-M0-03",
        "module": "COMMON",
        "milestone": "M0",
        "seat": "codex",
        "owner_epoch": 2,
        "base_commit": spec["base_commit"],
        "source_commit": "c" * 40,
        "candidate_commit": "d" * 40,
        "actual_main_commit": "e" * 40,
        "decision": "APPROVED",
        "commander": "codex",
        "main_check": {"exit_code": 0},
        "independent_reviewer": "grok-build",
    }
    reference = save(
        control, "reviews", "support03.json", approval, key="record_sha256"
    )
    reference.update(
        decision="APPROVED",
        source_commit=approval["source_commit"],
        independent_review=save(
            control, "reviews", "support03-independent.json", review
        ),
    )
    spec["successor_support_approval"] = reference
    seal.update(
        copy.deepcopy(
            {
                k: spec[k]
                for k in [
                    "allowed_paths",
                    "required_migrations",
                    "approved_migration_head",
                    "migration_down_revision",
                    "migration_chain",
                    "immutable_files",
                    "successor_support_approval",
                ]
            }
        )
    )
    seal["schema"] = "FERX-PUBLIC-RUNTIME-SCOPE-SEAL-v2"
    publish()
    return root, control, workspace, spec, policy, seal, publish


def test_v2_exact_successor_scope_and_chain(successor):
    _, _, _, spec, policy, _, _ = successor
    assert gate.validate_task_spec(spec, policy) == spec["allowed_paths"]
    verify_scope(spec["allowed_paths"], spec)
    check = inspect_public_migration_chain(successor_files(), spec)
    assert check["head"] == "0003_b_c_l_runtime"


@pytest.mark.parametrize(
    "fault",
    [
        "unsealed_chain",
        "unsealed_pin",
        "legacy",
        "missing_pin",
        "extra_pin",
        "wrong_parent",
        "two_heads",
        "wrong_order",
        "wrong_required",
        "extra_path",
        "support_source",
        "support_epoch",
        "support_main",
        "support_reviewer",
    ],
)
def test_successor_scope_rejects_forged_or_incomplete_support(successor, fault):
    _, control, _, spec, policy, seal, publish = successor
    assert gate.validate_task_spec(spec, policy)
    if fault == "unsealed_chain":
        spec["migration_chain"][2]["down_revision"] = "other"
    elif fault == "unsealed_pin":
        spec["immutable_files"]["migrations/versions/0002_d_g_runtime.py"] = "f" * 64
    elif fault == "legacy":
        seal["schema"] = "FERX-PUBLIC-RUNTIME-SCOPE-SEAL-v1"
    elif fault in {"missing_pin", "extra_pin"}:
        spec["immutable_files"] = (
            {} if fault == "missing_pin" else {"README.md": "f" * 64}
        )
        seal["immutable_files"] = copy.deepcopy(spec["immutable_files"])
    elif fault in {"wrong_parent", "two_heads", "wrong_order"}:
        if fault == "wrong_order":
            spec["migration_chain"].reverse()
        else:
            spec["migration_chain"][2]["down_revision"] = (
                "other" if fault == "wrong_parent" else "0001_public_baseline"
            )
        seal["migration_chain"] = copy.deepcopy(spec["migration_chain"])
    elif fault == "wrong_required":
        spec["required_migrations"] = ["0003_b_c_l_runtime"]
        seal["required_migrations"] = spec["required_migrations"].copy()
    elif fault == "extra_path":
        spec["allowed_paths"].append("migrations/versions/0004_extra.py")
        seal["allowed_paths"] = spec["allowed_paths"].copy()
        policy["write_paths"] = spec["allowed_paths"].copy()
    else:
        ref = spec["successor_support_approval"]
        path = control / ref["path"]
        record = json.loads(path.read_text())
        if fault == "support_source":
            record["source_commit"] = "f" * 40
        elif fault == "support_epoch":
            record["owner_epoch"] = 1
        elif fault == "support_main":
            record["main_check"]["exit_code"] = 1
        else:
            record["independent_reviewer"] = "codex"
        updated = save(
            control, "reviews", "support03.json", record, key="record_sha256"
        )
        ref.update(updated)
        seal["successor_support_approval"] = copy.deepcopy(ref)
    publish()
    with pytest.raises(ValueError):
        gate.validate_task_spec(spec, policy)


def test_immutable_revision_pin_rejects_changed_source(successor):
    spec = successor[3]
    files = successor_files()
    assert inspect_public_migration_chain(files, spec)["result"] == "PASS"
    files["migrations/versions/0002_d_g_runtime.py"] += "# altered applied DDL\n"
    with pytest.raises(ValueError, match="Applied public"):
        inspect_public_migration_chain(files, spec)


@pytest.mark.parametrize(
    "fault", ["extra_head", "renamed_parent", "disconnected", "dynamic"]
)
def test_successor_fixed_source_rejects_alternative_chains(successor, fault):
    files = successor_files()
    if fault == "extra_head":
        files["migrations/versions/unapproved.py"] = (
            "revision='unapproved'\ndown_revision='0002_d_g_runtime'\n"
        )
    elif fault == "renamed_parent":
        files["migrations/versions/copy.py"] = files.pop(
            "migrations/versions/0001_public_baseline.py"
        )
    elif fault == "disconnected":
        files["migrations/versions/0003_b_c_l_runtime.py"] = (
            "revision='0003_b_c_l_runtime'\ndown_revision=None\n"
        )
    else:
        files["migrations/versions/0003_b_c_l_runtime.py"] = (
            "revision=execute_code()\ndown_revision='0002_d_g_runtime'\n"
        )
    with pytest.raises(ValueError):
        inspect_public_migration_chain(files, successor[3])


@pytest.fixture
def dev_fixture(database, monkeypatch):
    root, spec, admission, _ = database
    control = root
    workspace = root / "workspaces/codex"
    workspace.mkdir(parents=True)
    (workspace / "README.md").write_text("synthetic fixture\n")
    git(workspace, "init", "-b", "codex/fixture")
    git(workspace, "config", "user.email", "fixture@ferx-local.invalid")
    git(workspace, "config", "user.name", "FERX disposable fixture")
    git(workspace, "add", ".")
    git(workspace, "commit", "-m", "fixture")
    spec.update(owner_seat="codex", database_scope="DEV:fixture", allowed_paths=[])
    admission["current_database_head"] = "0002_d_g_runtime"
    spec["database_admission"] = save(control, "evidence", "admission.json", admission)
    private = control / "seats/codex"
    access_dir = private / "output/DEV_RUNTIME_ACCESS"
    access_dir.mkdir(parents=True, mode=0o700)
    (control / "runtime/python/cpython-fixture").mkdir(parents=True)
    policy = {
        "seat": "codex",
        "owner_epoch": 2,
        "current_task_ids": [spec["task_id"]],
        "write_paths": [],
        "tools": {},
        "isolation_profile": "code-write",
    }
    (control / "policies").mkdir()
    (control / "policies/codex.json").write_text(json.dumps(policy))
    (control / "tasks").mkdir()
    (control / "tasks/codex.json").write_text("{}")
    access = access_dir / "runtime-access.json"
    value = {
        "schema": "FERX-LOCAL-DEDICATED-DEV-RUNTIME-ACCESS-v1",
        "owner_seat": "codex",
        "owner_epoch": 2,
        "environment": "SYNTHETIC_DEV_ONLY",
        "database": admission["database"],
        "runtime_role": admission["runtime_role"],
        "migration_head": "0002_d_g_runtime",
        "database_url": "postgresql+psycopg://runtime_fixture:FIXTURE_ONLY@127.0.0.1:15433/ferx_dev_fixture",
        "ddl_and_owner_access": False,
        "not_for_cloud_or_git": True,
    }

    def publish():
        access.write_text(json.dumps(value))
        access.chmod(0o600)

    publish()
    monkeypatch.setattr(gate, "ROOT", root)
    monkeypatch.setattr(gate, "CONTROL", control)

    # This test isolates launcher view composition. Genuine registry, source
    # ancestry, branch and publication checks are exercised by admission tests.
    def fake_current_task(*args, **kwargs):
        # build() forwards review=read_only for the M3 read-only path; the
        # launcher must accept that selector and nothing else.
        assert set(kwargs) <= {"review"}
        return spec

    monkeypatch.setattr(gate, "current_task", fake_current_task)
    return control, workspace, private, spec, policy, value, publish


def test_unadmitted_output_private_area_is_hidden(dev_fixture):
    _, _, _, spec, _, _, _ = dev_fixture
    spec["requires_database"] = False
    command = gate.build("codex", Path(), ["true"], True, [], spec["task_id"])
    index = command.index("/output/DEV_RUNTIME_ACCESS")
    assert command[index - 1] == "--tmpfs"
    assert "FERX_DEV_RUNTIME_ACCESS" not in command
    assert "FERX_DEV_TASK_CONTEXT" not in command
    assert [str(x) for x in command].count(
        "/output/DEV_RUNTIME_ACCESS/runtime-access.json"
    ) == 0


def test_task_bound_runtime_mount_and_evidence_are_readonly(dev_fixture):
    control, workspace, private, spec, _, value, _ = dev_fixture
    command = gate.build("codex", Path(), ["true"], False, [], spec["task_id"])
    destination = "/output/DEV_RUNTIME_ACCESS/runtime-access.json"
    index = command.index(destination)
    assert command[index - 2] == "--ro-bind"
    assert command[index - 1] == str(
        private / "output/DEV_RUNTIME_ACCESS/runtime-access.json"
    )
    env_index = command.index("FERX_DEV_TASK_CONTEXT")
    binding = json.loads(command[env_index + 1])
    assert binding["task_id"] == spec["task_id"]
    assert binding["owner_epoch"] == 2
    assert binding["base_commit"] == spec["base_commit"]
    assert binding["source_commit"] == git(workspace, "rev-parse", "HEAD")
    assert binding["database_admission"] == spec["database_admission"]
    for i, entry in enumerate(command):
        if entry == "--ro-bind" and command[i + 2].startswith("/run/ferx/dev-control/"):
            assert Path(command[i + 1]).is_relative_to(control / "evidence")
    assert value["database_url"] not in repr(command)
    assert not any("owner-access" in str(x) for x in command)


@pytest.mark.parametrize(
    "fault",
    [
        "missing",
        "epoch",
        "seat",
        "task",
        "admission_base",
        "owner_flag",
        "owner_role",
        "external_host",
        "wrong_database",
        "url_options",
        "extra_secret",
        "permissions",
        "symlink",
        "head",
        "changed_log",
    ],
)
def test_dev_context_rejects_missing_or_unsafe_bindings(dev_fixture, fault):
    control, workspace, private, spec, policy, value, publish = dev_fixture
    assert gate.admitted_dev_context(spec, policy, private, control, workspace)
    access = private / "output/DEV_RUNTIME_ACCESS/runtime-access.json"
    if fault == "missing":
        access.unlink()
    elif fault == "epoch":
        value["owner_epoch"] = 1
    elif fault == "seat":
        value["owner_seat"] = "other"
    elif fault == "task":
        policy["current_task_ids"] = ["P1-D-M1-99"]
    elif fault == "admission_base":
        spec["base_commit"] = "b" * 40
    elif fault == "owner_flag":
        value["ddl_and_owner_access"] = True
    elif fault == "owner_role":
        value["database_url"] = value["database_url"].replace(
            "runtime_fixture:", "owner_fixture:"
        )
    elif fault == "external_host":
        value["database_url"] = value["database_url"].replace(
            "127.0.0.1", "example.invalid"
        )
    elif fault == "wrong_database":
        value["database_url"] = value["database_url"].replace(
            "/ferx_dev_fixture", "/postgres"
        )
    elif fault == "url_options":
        value["database_url"] += "?options=-crole%3Downer_fixture"
    elif fault == "extra_secret":
        value["owner_password"] = "SYNTHETIC_NOT_A_REAL_SECRET"
    elif fault == "permissions":
        access.chmod(0o644)
    elif fault == "symlink":
        target = access.with_name("other.json")
        access.rename(target)
        access.symlink_to(target)
    elif fault == "head":
        value["migration_head"] = "0003_unapplied"
    else:
        (control / "evidence/raw.log").write_text("altered")
    if fault in {
        "epoch",
        "seat",
        "owner_flag",
        "owner_role",
        "external_host",
        "wrong_database",
        "url_options",
        "extra_secret",
        "head",
    }:
        publish()
    with pytest.raises(ValueError):
        gate.admitted_dev_context(spec, policy, private, control, workspace)
