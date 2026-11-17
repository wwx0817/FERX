"""M2 provider registration checks use SYNTHETIC files and the real gate, no PG."""

import copy
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from ferx.modules.security import dev
from scripts import ferx_sandbox as sandbox

SOURCE = "a" * 40
BASE = "b" * 40
PROJECT = Path(__file__).resolve().parents[3]


@pytest.fixture
def registration(tmp_path, monkeypatch):
    root = tmp_path / "projection"
    control = root / "control"
    root.mkdir()
    for area in ["m2/scope", "reviews", "evidence"]:
        (control / area).mkdir(parents=True)
    document = root / "docs/tasks/D-M2.md"
    document.parent.mkdir(parents=True)
    document.write_bytes(b"Frozen SYNTHETIC M2 task\n")
    monkeypatch.chdir(root)
    monkeypatch.setattr(sandbox, "ROOT", root)
    calls = []

    def write(path, record, digest_key="sha256"):
        raw = json.dumps(record, sort_keys=True).encode()
        (control / path).write_bytes(raw)
        return {"path": path, digest_key: hashlib.sha256(raw).hexdigest()}

    refs = {}
    for task, stage in [("P1-M1-BASELINE", "M1"), ("P1-COMMON-M2-02", "M2")]:
        data = {
            "task_id": task,
            "milestone": stage,
            "decision": "APPROVED",
            "source_commit": BASE,
            "actual_main_commit": BASE,
            "main_check": {"exit_code": 0},
            "support_installed": True,
        }
        refs[task] = {
            **write("reviews/" + task + ".json", data, "record_sha256"),
            "source_commit": BASE,
        }
    spec = {
        "task_id": "P1-D-M2-01",
        "phase": "P1",
        "module": "D",
        "milestone": "M2",
        "task_kind": "MODULE",
        "author_id": "codex-dev",
        "role_id": "codex-dev",
        "owner_seat": "codex",
        "owner_epoch": 3,
        "state": "READY",
        "m2_gate_ready": True,
        "base_commit": BASE,
        "task_branch": "codex/synthetic/m2-d",
        "workspace": "workspaces/m2/codex-d",
        "admission_source_commit": BASE,
        "allowed_paths": dev.PATHS,
        "requires_database": True,
        "database_scope": "DEV_RESTRICTED_M2",
        "execution_task_document": "docs/tasks/D-M2.md",
        "execution_task_document_sha256": hashlib.sha256(
            document.read_bytes()
        ).hexdigest(),
        "required_behavior_cases": ["D-M2-CURRENT"],
        "prerequisite_approvals": refs,
        "immutable_files": {},
        "actual_dev_head": dev.M2_RUNTIME_HEAD,
        "runtime_source_commit": SOURCE,
    }
    context = {
        "schema": "FERX-ADMITTED-AUTHOR-DEV-CONTEXT-v1",
        "task_id": spec["task_id"],
        "owner_seat": "codex",
        "owner_epoch": 3,
        "base_commit": BASE,
        "migration_head": dev.M2_RUNTIME_HEAD,
        "source_commit": SOURCE,
        "database_scope": spec["database_scope"],
    }
    baseline = {
        "owner_epoch": 3,
        "base_commit": BASE,
        "per_task_records": {spec["task_id"]: spec},
    }
    log = control / "evidence/probe.log"
    log.write_bytes(b"SYNTHETIC UNIT FIXTURE. NOT ACTUAL PG EXECUTION.\n")

    def seal():
        scope = {key: spec[key] for key in sandbox.M2_BINDING_FIELDS}
        scope.update(
            schema="FERX-P1-M2-TASK-ADMISSION-v1",
            publisher="gpt-coordinator",
            decision="APPROVED_TASK_SCOPE",
        )
        spec["m2_admission"] = write("m2/scope/current.json", scope)
        identity = {
            key: spec[key]
            for key in [
                "task_id",
                "owner_epoch",
                "base_commit",
                "author_id",
                "role_id",
                "task_branch",
                "execution_task_document_sha256",
                "runtime_source_commit",
            ]
        }
        admission = {
            **identity,
            "publisher": "FIRST_COORDINATOR",
            "decision": "APPROVED_RESTRICTED_DEV_ACCESS",
            "database": "ferx_business_dev",
            "runtime_role": "ferx_business_runtime",
            "owner_role": "ferx_business_owner",
            "current_database_head": dev.M2_RUNTIME_HEAD,
            "engine": "PostgreSQL17",
            "environment": "DEV",
            "superuser": False,
            "bypassrls": False,
            "owns_business_tables": False,
            "can_set_owner": False,
            "createdb": False,
            "createrole": False,
        }
        for key in [
            "tenant_switch_rls",
            "foreign_database_denial",
            "ddl_denial",
            "owner_role_denial",
        ]:
            proof = {
                **identity,
                "result": "PASS",
                "database": "ferx_business_dev",
                "runtime_role": "ferx_business_runtime",
                "owner_role": "ferx_business_owner",
                "environment": "DEV",
                "engine": "PostgreSQL17",
                "platform": "Linux",
                "exit_code": 0,
                "can_set_owner": False,
                "raw_logs": [
                    {
                        "path": "evidence/probe.log",
                        "sha256": hashlib.sha256(log.read_bytes()).hexdigest(),
                    }
                ],
            }
            admission[key] = write("evidence/" + key + ".json", proof)
        spec["database_admission"] = write("evidence/admission.json", admission)
        context["database_admission"] = spec["database_admission"]

    def publish():
        (root / "BASELINE.json").write_text(json.dumps(baseline))
        monkeypatch.setenv("FERX_DEV_TASK_CONTEXT", json.dumps(context))
        monkeypatch.setenv("FERX_DEV_EVIDENCE_ROOT", "/run/ferx/dev-control")
        monkeypatch.setenv("FERX_TASK_ID", spec["task_id"])
        monkeypatch.setenv("FERX_ROLE", spec["role_id"])
        monkeypatch.setenv("FERX_OWNER_EPOCH", str(spec["owner_epoch"]))
        monkeypatch.setenv("FERX_SOURCE_COMMIT", spec["runtime_source_commit"])

    def validate(record, path, *, action):
        assert path == Path("/run/ferx/dev-control") and action == "LIVE_RUNTIME"
        sandbox.validate_database_admission(record, control, action=action)
        calls.append(action)

    gate = SimpleNamespace(
        MODULE_DIRECTORIES=sandbox.MODULE_DIRECTORIES,
        validate_database_admission=validate,
        read_bound_evidence=lambda _root, ref: sandbox.read_bound_evidence(
            control, ref
        ),
    )
    monkeypatch.setattr(dev, "_installed_gate", lambda: gate)
    seal()
    publish()
    return spec, context, baseline, seal, publish, control, document, calls


@pytest.mark.parametrize("caller", list(dev.M2_CALLERS))
def test_m2_profiles_use_only_exact_new_registration(registration, caller):
    spec, context, baseline, seal, publish, _, _, calls = registration
    module = dev.M2_CALLERS[caller]
    spec.update(
        task_id=caller, module=module, task_branch="synthetic/m2-" + module.lower()
    )
    if module == "COMMON":
        spec.update(
            task_kind="PUBLIC_RUNTIME",
            allowed_paths=[
                "src/ferx/bootstrap/p1_runtime.py",
                "tests/common/test_p1_runtime.py",
                "docs/public/P1-COMMON-M2-01-运行装配.md",
            ],
        )
        spec["immutable_files"] = {
            path: hashlib.sha256((PROJECT / path).read_bytes()).hexdigest()
            for path in sandbox.M2_MIGRATION_PATHS
        }
    else:
        directory = sandbox.MODULE_DIRECTORIES[module]
        spec["allowed_paths"] = [
            "src/ferx/modules/" + directory,
            "contracts/" + module,
            "docs/modules/" + module,
            "tests/modules/" + directory,
        ]
    context["task_id"] = caller
    baseline["per_task_records"] = {caller: spec}
    seal()
    publish()
    admission = dev.DevRuntimeAdmission()
    admission.require_current()
    assert calls == ["LIVE_RUNTIME", "LIVE_RUNTIME"]


@pytest.mark.parametrize(
    "field,value",
    [
        ("owner_epoch", 2),
        ("owner_epoch", True),
        ("state", "FROZEN"),
        ("base_commit", "c" * 40),
        ("task_branch", "main"),
        ("role_id", "gpt-coordinator"),
        ("author_id", "cursor-dev"),
        ("milestone", "M3"),
        ("phase", "P2"),
        ("m2_gate_ready", False),
        ("requires_database", False),
        ("requires_database", 1),
        ("actual_dev_head", "0003_b_c_l_runtime"),
        ("allowed_paths", ["src"]),
        ("runtime_source_commit", "c" * 40),
        ("execution_task_document_sha256", "c" * 64),
        ("m2_admission", {}),
    ],
)
def test_m2_stale_or_foreign_record_is_denied_before_runtime(
    registration, field, value
):
    spec, _, _, _, publish, _, _, calls = registration
    spec[field] = value
    publish()
    with pytest.raises(dev.DevAdmissionUnavailable):
        dev.DevRuntimeAdmission()
    assert calls == []


@pytest.mark.parametrize(
    "fault",
    [
        "old_alias_only",
        "wrong_current",
        "ambiguous_current",
        "old_source_context",
        "old_database_context",
        "missing_source_env",
        "wrong_role_env",
        "changed_scope",
        "changed_t01",
        "changed_log",
        "duplicate_json",
    ],
)
def test_m2_cannot_use_legacy_or_mutated_context(registration, monkeypatch, fault):
    spec, context, baseline, _, publish, control, document, _ = registration
    if fault == "old_alias_only":
        baseline["task_records"] = baseline.pop("per_task_records")
    elif fault == "wrong_current":
        baseline["current_task_id"] = dev.TASK
    elif fault == "ambiguous_current":
        baseline["per_task_records"]["P1-C-M2-01"] = copy.deepcopy(spec)
    elif fault == "old_source_context":
        context["source_commit"] = BASE
    elif fault == "old_database_context":
        context["task_id"], context["owner_epoch"] = dev.TASK, 2
    elif fault == "changed_scope":
        (control / "m2/scope/current.json").write_bytes(b"{}")
    elif fault == "changed_t01":
        document.write_bytes(b"changed")
    elif fault == "changed_log":
        (control / "evidence/probe.log").write_bytes(b"changed")
    publish()
    if fault == "missing_source_env":
        monkeypatch.delenv("FERX_SOURCE_COMMIT")
    elif fault == "wrong_role_env":
        monkeypatch.setenv("FERX_ROLE", "cursor-dev")
    elif fault == "duplicate_json":
        Path("BASELINE.json").write_text('{"owner_epoch":3,"owner_epoch":2}')
    with pytest.raises(dev.DevAdmissionUnavailable):
        dev.DevRuntimeAdmission()


def test_m2_legacy_alias_cannot_override_canonical_current(registration):
    _, _, baseline, _, publish, _, _, _ = registration
    baseline["task_records"] = {dev.TASK: {"owner_epoch": 2}}
    publish()
    dev.DevRuntimeAdmission()


def test_m2_active_provider_closes_after_runtime_context_revocation(registration):
    spec, _, _, _, publish, _, _, _ = registration
    admission = dev.DevRuntimeAdmission()
    spec["state"] = "FROZEN"
    publish()
    with pytest.raises(dev.DevAdmissionUnavailable):
        admission.require_current()


def test_offline_current_task_does_not_grant_runtime(monkeypatch):
    monkeypatch.delenv("FERX_DEV_TASK_CONTEXT", raising=False)
    with pytest.raises(dev.DevAdmissionUnavailable):
        dev.DevRuntimeAdmission()
