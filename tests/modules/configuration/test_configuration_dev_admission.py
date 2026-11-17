"""Admission binding denials; no private connection or database access."""

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from ferx.modules.configuration import dev
from ferx.modules.configuration.dev import DevAdmissionUnavailable, DevRuntimeAdmission


@pytest.fixture
def binding(monkeypatch, tmp_path):
    spec = {
        "task_id": dev.TASK,
        "owner_seat": "codex",
        "owner_epoch": 2,
        "base_commit": dev.BASE,
        "task_branch": dev.BRANCH,
        "state": "READY",
        "requires_database": True,
        "actual_dev_head": dev.HEAD,
        "allowed_paths": dev.PATHS,
        "database_scope": "DEV:exact",
        "database_admission": {"path": "evidence/admission.json", "sha256": "a" * 64},
    }
    context = {
        "schema": "FERX-ADMITTED-AUTHOR-DEV-CONTEXT-v1",
        "task_id": dev.TASK,
        "owner_seat": "codex",
        "owner_epoch": 2,
        "base_commit": dev.BASE,
        "migration_head": dev.HEAD,
        "source_commit": "a" * 40,
        "database_scope": spec["database_scope"],
        "database_admission": spec["database_admission"],
    }
    baseline = {
        "current_task_id": dev.TASK,
        "owner_epoch": 2,
        "base_commit": dev.BASE,
        "task_records": {dev.TASK: spec},
    }
    admission = {
        "publisher": "FIRST_COORDINATOR",
        "decision": "APPROVED_RESTRICTED_DEV_ACCESS",
        "database": "ferx_business_dev",
        "runtime_role": "ferx_business_runtime",
        "owner_role": "ferx_business_owner",
        "current_database_head": dev.HEAD,
    }
    calls = []

    def validate(s, root, *, action):
        calls.append(action)
        assert s == spec and action == "LIVE_RUNTIME"

    gate = SimpleNamespace(
        validate_database_admission=validate,
        read_bound_evidence=lambda *args: admission,
    )
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("FERX_TASK_ID", dev.TASK)
    monkeypatch.setenv("FERX_DEV_EVIDENCE_ROOT", "/run/ferx/dev-control")
    monkeypatch.setattr(dev, "_installed_gate", lambda: gate)

    def publish():
        (tmp_path / "BASELINE.json").write_text(json.dumps(baseline))
        monkeypatch.setenv("FERX_DEV_TASK_CONTEXT", json.dumps(context))

    publish()
    return spec, context, admission, calls, publish


@pytest.mark.parametrize(
    "fault",
    [
        "other_task",
        "old_head",
        "epoch_bool",
        "offline",
        "frozen",
        "different_branch",
        "broader_paths",
        "different_admission",
        "owner_role",
    ],
)
def test_live_factory_rejects_wrong_binding(binding, fault):
    spec, context, admission, calls, publish = binding
    if fault == "other_task":
        context["task_id"] = "P1-D-M1-01"
    elif fault == "old_head":
        context["migration_head"] = "0002_d_g_runtime"
    elif fault == "epoch_bool":
        spec["owner_epoch"] = True
    elif fault == "offline":
        spec["requires_database"] = False
    elif fault == "frozen":
        spec["state"] = "FROZEN"
    elif fault == "different_branch":
        spec["task_branch"] = "main"
    elif fault == "broader_paths":
        spec["allowed_paths"] = ["src"]
    elif fault == "different_admission":
        context["database_admission"] = {"path": "self.json", "sha256": "b" * 64}
    else:
        admission["runtime_role"] = "ferx_business_owner"
    publish()
    with pytest.raises(DevAdmissionUnavailable):
        DevRuntimeAdmission()
    assert calls == (["LIVE_RUNTIME"] if fault == "owner_role" else [])


def test_existing_gate_failure_is_preserved_as_closed_boundary(binding, monkeypatch):
    def reject(*args, **kwargs):
        raise ValueError("raw log digest changed")

    monkeypatch.setattr(
        dev,
        "_installed_gate",
        lambda: SimpleNamespace(
            validate_database_admission=reject,
        ),
    )
    with pytest.raises(DevAdmissionUnavailable, match="unavailable"):
        DevRuntimeAdmission()


def test_admission_is_rechecked_when_process_context_changes(binding, monkeypatch):
    _, _, _, calls, _ = binding
    admission = DevRuntimeAdmission()
    assert calls == ["LIVE_RUNTIME"]
    monkeypatch.setenv("FERX_TASK_ID", "P1-D-M1-01")
    with pytest.raises(DevAdmissionUnavailable):
        admission.require_current()
    assert calls == ["LIVE_RUNTIME"]


@pytest.mark.parametrize("caller", ["P1-COMMON-M1-01"])
def test_g_provider_accepts_only_exact_already_registered_caller(
    binding, monkeypatch, caller
):
    spec, context, _, calls, publish = binding
    base, branch, paths = dev.CALLERS[caller]
    spec.update(
        task_id=caller, base_commit=base, task_branch=branch, allowed_paths=paths
    )
    context.update(task_id=caller, base_commit=base)
    publish()
    from pathlib import Path

    baseline = json.loads(Path("BASELINE.json").read_text())
    baseline.update(current_task_id=caller, base_commit=base)
    baseline["task_records"] = {caller: spec}
    Path("BASELINE.json").write_text(json.dumps(baseline))
    monkeypatch.setenv("FERX_TASK_ID", caller)
    DevRuntimeAdmission()
    assert calls == ["LIVE_RUNTIME"]


@pytest.mark.parametrize(
    "fault", ["owner", "foreign_database", "superuser", "missing_forced_rls"]
)
def test_session_guard_rejects_before_business_queries(binding, fault):
    admission = DevRuntimeAdmission()
    row = [
        "ferx_business_dev",
        "ferx_business_runtime",
        "ferx_business_runtime",
        17,
        False,
        False,
        False,
        False,
        False,
        False,
    ]
    if fault == "owner":
        row[1] = "ferx_business_owner"
    elif fault == "foreign_database":
        row[0] = "another_database"
    elif fault == "superuser":
        row[4] = True
    rows = [
        (name, True, True, "ferx_business_owner")
        for name in [
            "g_configurations",
            "g_versions",
            "g_module_states",
            "g_requests",
            "g_activation_history",
        ]
    ]
    if fault == "missing_forced_rls":
        rows[0] = ("g_configurations", True, False, "ferx_business_owner")

    class ConnectionSpy:
        calls = 0

        def get_bind(self):
            return SimpleNamespace(dialect=SimpleNamespace(name="postgresql"))

        def execute(self, statement):
            self.calls += 1
            assert self.calls <= 2, "Admission failure reached business SQL"
            return SimpleNamespace(one=lambda: row, all=lambda: rows)

    session = ConnectionSpy()
    with pytest.raises(DevAdmissionUnavailable):
        admission.verify_session(session)
    assert session.calls == (2 if fault == "missing_forced_rls" else 1)


def peer_binding(binding, monkeypatch, caller, head):
    """SYNTHETIC task envelope; actual peer entry is not impersonated."""
    from pathlib import Path

    spec, context, admission, calls, publish = binding
    base, branch, paths = dev.CALLERS[caller]
    spec.update(
        task_id=caller,
        owner_seat="grok-build",
        author_id="antigravity-efl",
        owner_epoch=4,
        base_commit=base,
        task_branch=branch,
        allowed_paths=list(paths),
        actual_dev_head=head,
    )
    context.update(
        task_id=caller,
        owner_seat="grok-build",
        owner_epoch=4,
        base_commit=base,
        migration_head=head,
    )
    admission["current_database_head"] = head
    publish()
    baseline = json.loads(Path("BASELINE.json").read_text())
    baseline.update(
        current_task_id=caller,
        base_commit=base,
        author_id="antigravity-efl",
        owner_epoch=4,
    )
    baseline["task_records"] = {caller: spec}
    Path("BASELINE.json").write_text(json.dumps(baseline))
    monkeypatch.setenv("FERX_TASK_ID", caller)
    return spec, context, admission, calls, baseline


@pytest.mark.parametrize("caller", ["P1-E-M1-01", "P1-F-M1-01", "P1-L-M1-01"])
@pytest.mark.parametrize("head", ["0004_l_publish_commit"])
def test_peer_admission_requires_current_exact_task_and_installed_gate(
    binding, monkeypatch, caller, head
):
    _, _, _, calls, _ = peer_binding(binding, monkeypatch, caller, head)
    DevRuntimeAdmission()
    assert calls == ["LIVE_RUNTIME"]


@pytest.mark.parametrize("caller", ["P1-E-M1-01", "P1-F-M1-01", "P1-L-M1-01"])
@pytest.mark.parametrize(
    "fault",
    [
        "old_build_author",
        "old_bot_author",
        "old_muse_author",
        "old_epoch1",
        "old_epoch2",
        "old_epoch3",
        "bool_epoch",
        "wrong_seat",
        "broader_paths",
        "candidate_head",
        "stale_protected_head",
        "wrong_branch",
        "unbound_admission",
    ],
)
def test_peer_whitelist_never_replaces_exact_admission(
    binding, monkeypatch, caller, fault
):
    from pathlib import Path

    spec, context, admission, calls, baseline = peer_binding(
        binding, monkeypatch, caller, "0004_l_publish_commit"
    )
    if fault in {"old_build_author", "old_bot_author", "old_muse_author"}:
        spec["author_id"] = {
            "old_build_author": "grok-build",
            "old_bot_author": "grok-bot",
            "old_muse_author": "grok-muse",
        }[fault]
    elif fault.startswith("old_epoch") or fault == "bool_epoch":
        epoch = True if fault == "bool_epoch" else int(fault[-1])
        spec["owner_epoch"] = context["owner_epoch"] = epoch
        baseline["owner_epoch"] = epoch
    elif fault == "wrong_seat":
        spec["owner_seat"] = context["owner_seat"] = "codex"
    elif fault == "broader_paths":
        spec["allowed_paths"] = ["src/ferx/modules"]
    elif fault == "candidate_head":
        context["migration_head"] = "0005_not_admitted"
    elif fault == "stale_protected_head":
        admission["current_database_head"] = "0002_d_g_runtime"
    elif fault == "wrong_branch":
        spec["task_branch"] = "main"
    else:
        context["database_admission"] = {"path": "self.json", "sha256": "b" * 64}
    Path("BASELINE.json").write_text(json.dumps(baseline))
    monkeypatch.setenv("FERX_DEV_TASK_CONTEXT", json.dumps(context))
    with pytest.raises(DevAdmissionUnavailable):
        DevRuntimeAdmission()
    assert calls == (["LIVE_RUNTIME"] if fault == "stale_protected_head" else [])


def m2_peer_binding(binding, monkeypatch, caller):
    """Synthetic task envelope for M2 admitted callers."""
    spec, context, admission, calls, publish = binding
    profile = dev.CALLER_PROFILES[caller]
    base = profile["base_commit"]
    branch = profile["task_branch"]
    paths = profile["allowed_paths"]
    seat = profile["owner_seat"]
    epoch = profile["owner_epoch"]
    author_id = profile["author_id"]
    head = "0004_l_publish_commit"

    spec.update(
        task_id=caller,
        owner_seat=seat,
        author_id=author_id,
        owner_epoch=epoch,
        base_commit=base,
        task_branch=branch,
        allowed_paths=list(paths),
        actual_dev_head=head,
    )
    if "execution_task_document" in profile:
        spec["execution_task_document"] = profile["execution_task_document"]
    if "execution_task_document_sha256" in profile:
        spec["execution_task_document_sha256"] = profile[
            "execution_task_document_sha256"
        ]

    context.update(
        task_id=caller,
        owner_seat=seat,
        owner_epoch=epoch,
        base_commit=base,
        migration_head=head,
    )
    admission["current_database_head"] = head
    publish()
    baseline = json.loads(Path("BASELINE.json").read_text())
    baseline.update(
        current_task_id=caller,
        base_commit=base,
        author_id=author_id,
        owner_epoch=epoch,
    )
    baseline["task_records"] = {caller: spec}
    Path("BASELINE.json").write_text(json.dumps(baseline))
    monkeypatch.setenv("FERX_TASK_ID", caller)
    return spec, context, admission, calls, baseline


@pytest.mark.parametrize("caller", ["P1-COMMON-M2-01", "P1-F-M2-01"])
def test_m2_caller_admission_accepts_exact_profile(binding, monkeypatch, caller):
    _, _, _, calls, _ = m2_peer_binding(binding, monkeypatch, caller)
    DevRuntimeAdmission()
    assert calls == ["LIVE_RUNTIME"]


@pytest.mark.parametrize("caller", ["P1-COMMON-M2-01", "P1-F-M2-01"])
@pytest.mark.parametrize(
    "fault",
    [
        "wrong_author",
        "wrong_epoch",
        "wrong_seat",
        "wrong_base",
        "wrong_branch",
        "broader_paths",
        "wrong_doc_sha",
        "unbound_admission",
    ],
)
def test_m2_caller_admission_rejects_negative_bindings(
    binding, monkeypatch, caller, fault
):
    spec, context, _admission, _calls, baseline = m2_peer_binding(
        binding, monkeypatch, caller
    )
    if fault == "wrong_author":
        spec["author_id"] = "wrong-author"
    elif fault == "wrong_epoch":
        spec["owner_epoch"] = context["owner_epoch"] = baseline["owner_epoch"] = 99
    elif fault == "wrong_seat":
        spec["owner_seat"] = context["owner_seat"] = "wrong-seat"
    elif fault == "wrong_base":
        spec["base_commit"] = context["base_commit"] = baseline["base_commit"] = (
            "0" * 40
        )
    elif fault == "wrong_branch":
        spec["task_branch"] = "wrong/branch"
    elif fault == "broader_paths":
        spec["allowed_paths"] = ["src"]
    elif fault == "wrong_doc_sha":
        spec["execution_task_document_sha256"] = "0" * 64
    else:
        context["database_admission"] = {"path": "self.json", "sha256": "b" * 64}

    Path("BASELINE.json").write_text(json.dumps(baseline))
    monkeypatch.setenv("FERX_DEV_TASK_CONTEXT", json.dumps(context))
    with pytest.raises(DevAdmissionUnavailable):
        DevRuntimeAdmission()


# SYNTHETIC envelopes exercise the consumer boundary; these grant no DEV access.
L_M2_TASK = "P1-L-M2-01"


@pytest.fixture
def l_m2_binding(binding, monkeypatch):
    spec, context, admission, calls, publish = binding
    spec.update(
        task_id=L_M2_TASK,
        owner_seat="grok-bot",
        author_id="grok-bot",
        role_id="grok-bot",
        owner_epoch=6,
        base_commit="3a6334f4e5fe9ab09ed94c246b670f8c395d22a7",
        task_branch="codex/p1-m2-20261016/grok-bot-l",
        allowed_paths=[
            "src/ferx/modules/instances",
            "contracts/L",
            "docs/modules/L",
            "tests/modules/instances",
        ],
        actual_dev_head="0004_l_publish_commit",
        execution_task_document="docs/派工包/P1-M2开工-20261012/tasks/P1-L-M2-01-T01.md",
        execution_task_document_sha256="a8df566199f352165b89d847b81faad2fa575e4f974e964f9d257b431bf0f49b",
        runtime_source_commit="a" * 40,
    )
    context.update(
        task_id=L_M2_TASK,
        owner_seat="grok-bot",
        owner_epoch=6,
        base_commit=spec["base_commit"],
        migration_head=spec["actual_dev_head"],
    )
    admission["current_database_head"] = spec["actual_dev_head"]
    publish()
    baseline = json.loads(Path("BASELINE.json").read_text())
    baseline.update(
        current_task_id=L_M2_TASK,
        author_id="grok-bot",
        owner_epoch=6,
        base_commit=spec["base_commit"],
        task_records={L_M2_TASK: spec},
    )
    monkeypatch.setenv("FERX_TASK_ID", L_M2_TASK)
    monkeypatch.setenv("FERX_ROLE", "grok-bot")

    def republish():
        Path("BASELINE.json").write_text(json.dumps(baseline))
        monkeypatch.setenv("FERX_DEV_TASK_CONTEXT", json.dumps(context))

    republish()
    return spec, context, admission, calls, baseline, republish


def test_l_m2_exact_current_caller_uses_installed_gate(l_m2_binding):
    _, _, _, calls, _, _ = l_m2_binding
    admission = DevRuntimeAdmission()
    admission.require_current()
    assert calls == ["LIVE_RUNTIME", "LIVE_RUNTIME"]


@pytest.mark.parametrize(
    "fault",
    [
        "author",
        "baseline_author",
        "role",
        "process_role",
        "seat",
        "epoch",
        "bool_epoch",
        "baseline_epoch",
        "base",
        "branch",
        "document",
        "document_sha",
        "scope",
        "head",
        "protected_head",
        "runtime_source",
        "missing_source",
        "source_format",
        "context_task",
        "m1_impersonation",
        "future_e",
        "offline",
        "frozen",
        "self_admission",
    ],
)
def test_l_m2_rejects_wrong_or_historical_binding(l_m2_binding, monkeypatch, fault):
    spec, context, admission, calls, baseline, publish = l_m2_binding
    if fault == "author":
        spec["author_id"] = "grok-build-dev"
    elif fault == "baseline_author":
        baseline["author_id"] = "grok-build-dev"
    elif fault == "role":
        spec["role_id"] = "grok-build-dev"
    elif fault == "process_role":
        monkeypatch.setenv("FERX_ROLE", "codex-dev")
    elif fault == "seat":
        spec["owner_seat"] = context["owner_seat"] = "grok-build"
    elif fault in {"epoch", "bool_epoch"}:
        value = True if fault == "bool_epoch" else 5
        spec["owner_epoch"] = context["owner_epoch"] = baseline["owner_epoch"] = value
    elif fault == "baseline_epoch":
        baseline["owner_epoch"] = 5
    elif fault == "base":
        spec["base_commit"] = context["base_commit"] = baseline["base_commit"] = (
            "0" * 40
        )
    elif fault == "branch":
        spec["task_branch"] = "codex/kickoff-20261006/grok-build/l-m1"
    elif fault == "document":
        spec["execution_task_document"] = "docs/tasks/P1-L-M1-01-T01.md"
    elif fault == "document_sha":
        spec["execution_task_document_sha256"] = "0" * 64
    elif fault == "scope":
        spec["allowed_paths"] = ["src/ferx/modules"]
    elif fault == "head":
        spec["actual_dev_head"] = context["migration_head"] = "0003_b_c_l_runtime"
    elif fault == "protected_head":
        admission["current_database_head"] = "0003_b_c_l_runtime"
    elif fault == "runtime_source":
        spec["runtime_source_commit"] = "b" * 40
    elif fault == "missing_source":
        spec.pop("runtime_source_commit")
    elif fault == "source_format":
        context["source_commit"] = spec["runtime_source_commit"] = "not-a-source"
    elif fault == "context_task":
        context["task_id"] = "P1-L-M1-01"
    elif fault in {"m1_impersonation", "future_e"}:
        task = "P1-L-M1-01" if fault == "m1_impersonation" else "P1-E-M2-01"
        spec["task_id"] = context["task_id"] = baseline["current_task_id"] = task
        baseline["task_records"] = {task: spec}
        monkeypatch.setenv("FERX_TASK_ID", task)
    elif fault == "offline":
        spec["requires_database"] = False
    elif fault == "frozen":
        spec["state"] = "FROZEN"
    else:
        context["database_admission"] = {"path": "self.json", "sha256": "b" * 64}
    publish()
    with pytest.raises(
        DevAdmissionUnavailable, match="current G DEV admission unavailable"
    ):
        DevRuntimeAdmission()
    assert calls == (["LIVE_RUNTIME"] if fault == "protected_head" else [])


@pytest.mark.parametrize(
    "missing_proof",
    ["tenant_switch_rls", "foreign_database_denial", "ddl_denial", "owner_role_denial"],
)
def test_l_m2_does_not_bypass_installed_proof_denials(
    l_m2_binding, monkeypatch, missing_proof
):
    _, _, _, calls, _, _ = l_m2_binding

    def reject(spec, root, *, action):
        calls.append(action)
        assert spec["task_id"] == L_M2_TASK and action == "LIVE_RUNTIME"
        raise ValueError("missing proof: " + missing_proof)

    monkeypatch.setattr(
        dev,
        "_installed_gate",
        lambda: SimpleNamespace(validate_database_admission=reject),
    )
    with pytest.raises(
        DevAdmissionUnavailable, match="current G DEV admission unavailable"
    ):
        DevRuntimeAdmission()
    assert calls == ["LIVE_RUNTIME"]


def test_l_m2_late_context_revoke_revalidates_gate(l_m2_binding, monkeypatch):
    _, _, _, calls, _, _ = l_m2_binding
    admission = DevRuntimeAdmission()

    def revoked(*args, **kwargs):
        calls.append("REVOKED")
        raise ValueError("current protected proof changed")

    monkeypatch.setattr(
        dev,
        "_installed_gate",
        lambda: SimpleNamespace(validate_database_admission=revoked),
    )
    with pytest.raises(DevAdmissionUnavailable):
        admission.require_current()
    assert calls == ["LIVE_RUNTIME", "REVOKED"]
