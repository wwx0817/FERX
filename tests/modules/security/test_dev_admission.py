"""Admission binding denials; no private connection or database access."""

import json
from types import SimpleNamespace

import pytest

from ferx.modules.security import dev
from ferx.modules.security.dev import DevAdmissionUnavailable, DevRuntimeAdmission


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
        context["task_id"] = "P1-G-M1-01"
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
    monkeypatch.setenv("FERX_TASK_ID", "P1-G-M1-01")
    with pytest.raises(DevAdmissionUnavailable):
        admission.require_current()
    assert calls == ["LIVE_RUNTIME"]


@pytest.mark.parametrize("caller", ["P1-G-M1-01", "P1-COMMON-M1-01"])
def test_d_provider_accepts_only_exact_already_registered_caller(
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
            "d_principals",
            "d_roles",
            "d_principal_roles",
            "d_grants",
            "d_security_requests",
            "d_audit_events",
            "d_change_records",
        ]
    ]
    if fault == "missing_forced_rls":
        rows[0] = ("d_principals", True, False, "ferx_business_owner")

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
