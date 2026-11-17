"""Real files/Git, synthetic control seals; no live PostgreSQL or installed gate."""

import copy
import hashlib
import json

import pytest

from scripts import ferx_sandbox as gate
from scripts.ferx_merge import (
    inspect_public_migration_chain,
    verify_final_persistence,
    verify_public_migration_chain,
    verify_scope,
)
from tests.common.test_evidence import save
from tests.common.test_full_m1_support import batch as batch  # noqa: PLC0414
from tests.common.test_task_admission import admission as admission  # noqa: PLC0414
from tests.common.test_task_admission import git


@pytest.fixture
def public_runtime(admission):
    root, control, workspace, task, policy, _ = admission
    spec = copy.deepcopy(task["task_records"]["P1-COMMON-M0-01"])
    spec.update(
        task_id="P1-COMMON-M1-01",
        milestone="M1",
        task_branch="codex/common-runtime",
        m1_gate_ready=True,
        requires_database=False,
        database_scope="NONE",
        final_database_required_by_original_plan=True,
        required_migrations=["0002_d_g_runtime"],
        approved_migration_head="0002_d_g_runtime",
        migration_down_revision="0001_public_baseline",
        execution_task_document="docs/fixed.md",
        execution_task_document_sha256=hashlib.sha256(
            b"public T01 fixture"
        ).hexdigest(),
        required_behavior_cases=["PUBLIC-SUCCESS", "PUBLIC-DENIAL"],
        allowed_paths=[
            "migrations/env.py",
            "migrations/versions/0002_d_g_runtime.py",
            "src/ferx/bootstrap/p1_runtime.py",
            "tests/common/test_p1_runtime.py",
            "docs/public/runtime.md",
        ],
    )
    spec["prerequisite_approvals"] = {
        key: {
            "decision": "APPROVED",
            "source_commit": spec["base_commit"],
            "record_sha256": "a" * 64,
        }
        for key in ["G0", "P1-COMMON-M0"]
    }
    policy["write_paths"] = spec["allowed_paths"].copy()
    keys = [
        "task_id",
        "owner_seat",
        "owner_epoch",
        "base_commit",
        "task_branch",
        "allowed_paths",
        "requires_database",
        "database_scope",
        "required_migrations",
        "approved_migration_head",
        "migration_down_revision",
        "execution_task_document",
        "execution_task_document_sha256",
    ]
    seal = {key: copy.deepcopy(spec[key]) for key in keys}
    seal.update(
        schema="FERX-PUBLIC-RUNTIME-SCOPE-SEAL-v1",
        publisher="FIRST_COORDINATOR",
        decision="APPROVED_SCOPE",
        phase="P1",
        module="COMMON",
        milestone="M1",
        support_task_id="P1-COMMON-M0-02",
        support_source_commit=spec["base_commit"],
    )

    def seal_again():
        spec["public_runtime_scope_seal"] = save(
            control, "public-runtime", "scope.json", seal
        )

    seal_again()
    return root, control, workspace, spec, policy, seal, seal_again


def test_exact_sealed_public_scope_is_accepted_without_granting_live_db(public_runtime):
    _, control, _, spec, policy, _, _ = public_runtime
    assert gate.validate_task_spec(spec, policy) == spec["allowed_paths"]
    verify_scope(spec["allowed_paths"], spec)
    with pytest.raises(ValueError, match="Offline"):
        gate.validate_database_admission(spec, control, "LIVE_RUNTIME")
    with pytest.raises(ValueError, match="real DB"):
        verify_final_persistence(
            {
                "module": "COMMON",
                "task_id": spec["task_id"],
                "delivery_kind": "MILESTONE_COMPLETE_REVIEW_REQUEST",
            },
            spec,
            control,
        )


@pytest.mark.parametrize(
    "fault",
    [
        "missing",
        "changed_bytes",
        "checksum",
        "author_area",
        "symlink",
        "publisher",
        "decision",
        "task_id",
        "owner_epoch",
        "base_commit",
        "task_branch",
        "allowed_paths",
        "execution_task_document_sha256",
        "support_source_commit",
        "support_task_id",
        "requires_database",
        "database_scope",
        "required_migrations",
        "migration_down_revision",
    ],
)
def test_unsealed_or_wrong_version_public_runtime_is_rejected(public_runtime, fault):
    _, control, _, spec, policy, seal, publish = public_runtime
    gate.validate_task_spec(spec, policy)
    if fault == "missing":
        spec.pop("public_runtime_scope_seal")
    elif fault == "changed_bytes":
        (control / "public-runtime/scope.json").write_text("{}")
    elif fault == "checksum":
        spec["public_runtime_scope_seal"]["sha256"] = "b" * 64
    elif fault == "author_area":
        spec["public_runtime_scope_seal"] = save(
            control, "seats/codex/output", "scope.json", seal
        )
    elif fault == "symlink":
        original = control / "public-runtime/scope.json"
        raw = original.read_bytes()
        original.unlink()
        outside = control.parent / "author-scope.json"
        outside.write_bytes(raw)
        original.symlink_to(outside)
    else:
        seal[fault] = (
            3
            if fault == "owner_epoch"
            else ["src"]
            if fault == "allowed_paths"
            else True
            if fault == "requires_database"
            else ["second"]
            if fault == "required_migrations"
            else "wrong"
        )
        publish()
    with pytest.raises(ValueError):
        gate.validate_task_spec(spec, policy)


@pytest.mark.parametrize(
    "path",
    [
        "src",
        "migrations",
        "src/ferx/bootstrap",
        "src/ferx/shared/auth.py",
        "src/ferx/modules/security/application.py",
        "tests/modules/security/test_new.py",
        "migrations/versions/second_head.py",
        "docs/public",
        "pyproject.toml",
        "uv.lock",
        "src/ferx/bootstrap/p1_runtime.py/escape.py",
        "migrations/../src/app.py",
    ],
)
def test_even_a_seal_cannot_generalize_the_public_file_whitelist(public_runtime, path):
    _, _, _, spec, policy, seal, publish = public_runtime
    gate.validate_task_spec(spec, policy)
    spec["allowed_paths"].append(path)
    seal["allowed_paths"] = spec["allowed_paths"].copy()
    policy["write_paths"] = [
        "src",
        "migrations",
        "tests",
        "docs",
        "pyproject.toml",
        "uv.lock",
    ]
    publish()
    with pytest.raises(ValueError):
        gate.validate_task_spec(spec, policy)


def test_module_cannot_borrow_public_scope_and_public_files_are_exact(public_runtime):
    _, _, _, spec, policy, _, _ = public_runtime
    gate.validate_task_spec(spec, policy)
    with pytest.raises(ValueError, match="Cross-scope"):
        verify_scope(["src/ferx/bootstrap/p1_runtime.py/escape.py"], spec)
    module = copy.deepcopy(spec)
    module.update(module="D", task_id="P1-D-M1-01")
    with pytest.raises(ValueError, match="boundary"):
        gate.validate_task_spec(module, policy)


def chain():
    return {
        "migrations/versions/0001_public_baseline.py": "revision='0001_public_baseline'\ndown_revision=None\n",
        "migrations/versions/0002_d_g_runtime.py": "revision='0002_d_g_runtime'\ndown_revision='0001_public_baseline'\n",
    }


@pytest.mark.parametrize(
    "fault",
    [
        "second_head",
        "missing_parent",
        "wrong_parent",
        "duplicate",
        "cycle",
        "disconnected_cycle",
        "dynamic",
        "reassignment",
        "multiple_parents",
        "branch",
    ],
)
def test_static_chain_rejects_second_heads_and_unbound_or_dynamic_metadata(
    public_runtime, fault
):
    spec = public_runtime[3]
    files = chain()
    assert inspect_public_migration_chain(files, spec)["result"] == "PASS"
    new = "migrations/versions/0002_d_g_runtime.py"
    if fault == "second_head":
        files["migrations/versions/extra.py"] = (
            "revision='extra'\ndown_revision='0001_public_baseline'\n"
        )
    elif fault == "missing_parent":
        files.pop("migrations/versions/0001_public_baseline.py")
    elif fault == "wrong_parent":
        files[new] = files[new].replace("0001_public_baseline", "other")
    elif fault == "duplicate":
        files["migrations/versions/copy.py"] = files[new]
    elif fault == "cycle":
        files["migrations/versions/0001_public_baseline.py"] = (
            "revision='0001_public_baseline'\ndown_revision='0002_d_g_runtime'\n"
        )
    elif fault == "disconnected_cycle":
        files["migrations/versions/x.py"] = "revision='x'\ndown_revision='y'\n"
        files["migrations/versions/y.py"] = "revision='y'\ndown_revision='x'\n"
    elif fault == "dynamic":
        files[new] = "revision=compute()\ndown_revision='0001_public_baseline'\n"
    elif fault == "reassignment":
        files[new] += "revision='unapproved'\n"
    elif fault == "multiple_parents":
        files[new] = (
            "revision='0002_d_g_runtime'\ndown_revision=('0001_public_baseline','extra')\n"
        )
    else:
        files[new] += "branch_labels=('other',)\n"
    with pytest.raises((ValueError, SyntaxError)):
        inspect_public_migration_chain(files, spec)


def test_actual_git_fixed_source_is_checked_without_executing_migration(public_runtime):
    _, _, workspace, spec, _, _, _ = public_runtime
    git(workspace, "checkout", "-b", spec["task_branch"])
    for name, data in chain().items():
        p = workspace / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(
            data
            + "raise RuntimeError('migration must never be executed by static check')\n"
        )
    git(workspace, "add", "migrations")
    git(workspace, "commit", "-m", "synthetic fixed chain")
    source = git(workspace, "rev-parse", "HEAD")
    check = verify_public_migration_chain(workspace, source, spec)
    assert check["head"] == "0002_d_g_runtime"
    assert check["evidence_kind"] == "STATIC_FIXED_SOURCE_NOT_DB_EXECUTION"
    file = workspace / "migrations/versions/extra.py"
    file.write_text("revision='extra'\ndown_revision='0001_public_baseline'\n")
    git(workspace, "add", "migrations")
    git(workspace, "commit", "-m", "synthetic second head")
    with pytest.raises(ValueError, match="heads"):
        verify_public_migration_chain(
            workspace, git(workspace, "rev-parse", "HEAD"), spec
        )


def test_public_m0_keeps_original_bounds_and_no_database(admission):
    spec = admission[3]["task_records"]["P1-COMMON-M0-01"]
    policy = admission[4]
    assert gate.validate_task_spec(spec, policy) == sorted(gate.COMMON_PATHS)
    spec["requires_database"] = True
    with pytest.raises(ValueError, match="M0"):
        gate.validate_task_spec(spec, policy)


@pytest.fixture
def runtime_batch(batch, public_runtime):
    _root, control, workspace, task, policy, baseline, authority, document = batch
    _, _, _, spec, _, seal, publish_seal = public_runtime
    policy["write_paths"] = task["task_records"]["P1-G-M0-01"]["allowed_paths"].copy()
    digest = hashlib.sha256(document.encode()).hexdigest()
    spec["execution_task_document_sha256"] = digest
    seal["execution_task_document_sha256"] = digest
    for key in ["G0", "P1-COMMON-M0"]:
        t04 = {
            "decision": "APPROVED",
            "commander": "codex",
            "module": "COMMON",
            "milestone": "M0",
            "task_id": "P1-COMMON-M0-02",
            "seat": "codex",
            "owner_epoch": 2,
            "source_commit": spec["base_commit"],
            "candidate_commit": spec["base_commit"],
            "actual_main_commit": spec["base_commit"],
            "main_check": {"exit_code": 0},
            "independent_reviewer": "grok",
        }
        ref = save(control, "reviews", key + "-t04.json", t04)
        ref["record_sha256"] = ref.pop("sha256")
        ref["decision"] = "APPROVED"
        ref["source_commit"] = spec["base_commit"]
        ref["independent_review"] = save(
            control,
            "reviews",
            key + "-independent.json",
            {
                "reviewer": "grok",
                "decision": "APPROVED",
                "implementation_participants": ["codex"],
                "source_commit": spec["base_commit"],
                "candidate_commit": spec["base_commit"],
                "evidence": [{"kind": "SYNTHETIC_CONTROL_FIXTURE_NOT_ACTUAL_REVIEW"}],
            },
        )
        spec["prerequisite_approvals"][key] = ref
    publish_seal()
    git(workspace, "branch", spec["task_branch"], spec["base_commit"])
    records = task["task_records"]
    records[spec["task_id"]] = spec
    task["per_task_records"] = copy.deepcopy(records)
    baseline.update(
        task_records=copy.deepcopy(records), per_task_records=copy.deepcopy(records)
    )
    authority["task_revisions"][spec["task_id"]] = gate.task_revision(spec)
    for path, data in [
        (control / "tasks/codex.json", task),
        (control / "policies/codex.json", policy),
        (workspace / "BASELINE.json", baseline),
        (workspace / "RUNTIME_POLICY.json", policy),
        (control / "selection-authority/codex.json", authority),
    ]:
        path.write_text(json.dumps(data))
    return control, workspace, spec


def test_exact_public_switch_creates_files_and_keeps_old_branch(runtime_batch):
    control, workspace, spec = runtime_batch
    old = git(workspace, "rev-parse", "HEAD")
    assert gate.switch_task("codex", spec["task_id"]) == 0
    assert git(workspace, "rev-parse", "codex/g-m0") == old
    assert all((workspace / p).is_file() for p in spec["allowed_paths"])
    current = json.loads((control / "policies/codex.json").read_text())
    assert current["write_paths"] == spec["allowed_paths"]
    assert all((workspace / p).stat().st_mode & 0o200 for p in spec["allowed_paths"])
    assert (workspace / "README.md").stat().st_mode & 0o200 == 0


def test_exact_public_switch_rolls_back_empty_files_and_bindings(
    runtime_batch, monkeypatch
):
    control, workspace, spec = runtime_batch
    files = [
        control / "tasks/codex.json",
        control / "policies/codex.json",
        workspace / "BASELINE.json",
        workspace / "RUNTIME_POLICY.json",
        workspace / "TASK.md",
    ]
    before = {p: p.read_bytes() for p in files}
    original = gate.publish_selection_file
    calls = 0

    def fail_once(path, data):
        nonlocal calls
        calls += 1
        if calls == 3:
            raise OSError("synthetic accurate-file publication failure")
        original(path, data)

    monkeypatch.setattr(gate, "publish_selection_file", fail_once)
    with pytest.raises(OSError):
        gate.switch_task("codex", spec["task_id"])
    assert git(workspace, "branch", "--show-current") == "codex/g-m0"
    assert all(p.read_bytes() == data for p, data in before.items())
    assert all(not (workspace / p).exists() for p in spec["allowed_paths"])
    assert git(workspace, "status", "--porcelain", "--untracked-files=all") == ""


def test_public_runtime_cannot_self_choose_another_owner(public_runtime):
    _, _, _, spec, policy, seal, publish = public_runtime
    spec["owner_seat"] = "grok"
    seal["owner_seat"] = "grok"
    policy["seat"] = "grok"
    publish()
    with pytest.raises(ValueError, match="coordinator/codex"):
        gate.validate_task_spec(spec, policy)


def test_public_runtime_prerequisite_requires_exact_approved_support(runtime_batch):
    control, _, spec = runtime_batch
    gate.validate_prerequisites(spec, control)
    reference = spec["prerequisite_approvals"]["P1-COMMON-M0"]
    path = control / reference["path"]
    t04 = json.loads(path.read_text())
    t04["task_id"] = "P1-COMMON-M0-01"
    path.write_text(json.dumps(t04))
    reference["record_sha256"] = hashlib.sha256(path.read_bytes()).hexdigest()
    with pytest.raises(ValueError, match="exact COMMON-02"):
        gate.validate_prerequisites(spec, control)
