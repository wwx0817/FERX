"""C rows survive a new database connection. This is not a migration."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID, uuid4

import pytest

from ferx.modules.workflow.postgres import GateRefusal, PostgresWorkflow
from tests.modules.workflow.d_setup import given_principal

_ACCESS = Path(__file__).resolve().parents[3] / "DELIVERY/DEV_RUNTIME_ACCESS/runtime-access.json"
_TENANT = UUID("11111111-1111-4111-8111-111111111111")
_OWNER = UUID("33333333-3333-4333-8333-333333333333")
_TASK = UUID("22222222-2222-4222-8222-222222222222")
_OPERATION = UUID("44444444-4444-4444-8444-444444444444")
_APPROVAL = UUID("55555555-5555-4555-8555-555555555555")
_CLAIM = UUID("66666666-6666-4666-8666-666666666666")
_INTENT = UUID("77777777-7777-4777-8777-777777777777")


def _store() -> PostgresWorkflow:
    raw = json.loads(_ACCESS.read_text())
    return PostgresWorkflow(raw["database_url"])


def test_task_is_visible_to_a_new_connection() -> None:
    if not _ACCESS.is_file():
        pytest.fail("runtime access file is missing")
    writer = _store()
    given_principal(_TENANT, _OWNER)
    writer.create_task(tenant_id=_TENANT, task_id=_TASK, owner_principal_id=_OWNER)
    found = _store().read_task(tenant_id=_TENANT, task_id=_TASK)
    assert found is not None
    assert found["state"] == "OPEN"
    assert found["flow_key"] == "fixed.record-only"


def test_repeating_create_task_does_not_add_another_audit() -> None:
    store = _store()
    given_principal(_TENANT, _OWNER)
    task_id = uuid4()
    store.create_task(tenant_id=_TENANT, task_id=task_id, owner_principal_id=_OWNER)
    before = store.audit_count(tenant_id=_TENANT)
    store.create_task(tenant_id=_TENANT, task_id=task_id, owner_principal_id=_OWNER)
    found = store.read_task(tenant_id=_TENANT, task_id=task_id)
    assert found is not None and found["state"] == "OPEN"
    assert store.audit_count(tenant_id=_TENANT) == before


def test_claim_and_intent_commit_together_and_are_reread() -> None:
    writer = _store()
    given_principal(_TENANT, _OWNER)
    operation_id = uuid4()
    approval_id = uuid4()
    claim_id = uuid4()
    writer.claim(
        tenant_id=_TENANT,
        task_id=_TASK,
        operation_id=operation_id,
        approval_id=approval_id,
        claim_id=claim_id,
        intent_id=uuid4(),
        holder_id="holder-1",
        lease_epoch=1,
        lease_expires_at=datetime(2026, 10, 9, 2, 0, tzinfo=UTC),
        owner_principal_id=_OWNER,
        target_ref="order-9",
        param_digest="ab" * 32,
        quantity=3,
        revision=4,
    )
    stored = _store().read_operation(tenant_id=_TENANT, operation_id=operation_id)
    assert stored is not None
    assert stored["target_ref"] == "order-9"
    assert stored["quantity"] == 3
    assert stored["revision"] == 4
    found = _store().read_claim(tenant_id=_TENANT, claim_id=claim_id)
    assert found is not None
    assert found["state"] == "CLAIMED"
    assert found["intent_state"] == "PERSISTED"
    assert found["external_request_sent"] is False


def test_other_tenant_cannot_read_the_task() -> None:
    other = UUID("99999999-9999-4999-8999-999999999999")
    assert _store().read_task(tenant_id=other, task_id=_TASK) is None


def test_task_without_an_audit_event_is_not_kept() -> None:
    fresh = UUID("88888888-8888-4888-8888-888888888888")
    assert _store().task_without_audit_does_not_remain(
        tenant_id=_TENANT, task_id=fresh, owner_principal_id=_OWNER
    )


def test_disabled_module_and_missing_profile_do_not_create_a_task() -> None:
    store = _store()
    disabled = uuid4()
    task_id = uuid4()
    store.mark_module_disabled(tenant_id=disabled)
    with pytest.raises(GateRefusal) as closed:
        store.refuse_closed_task(
            tenant_id=disabled, task_id=task_id, owner_principal_id=uuid4()
        )
    assert closed.value.code == "MODULE_DISABLED"
    assert store.read_task(tenant_id=disabled, task_id=task_id) is None
    missing = uuid4()
    missing_task = uuid4()
    with pytest.raises(GateRefusal) as absent:
        store.refuse_closed_task(
            tenant_id=missing, task_id=missing_task, owner_principal_id=uuid4()
        )
    assert absent.value.code == "CONFIG_MISSING"
    assert _store().read_task(tenant_id=missing, task_id=missing_task) is None


def test_sources_do_not_create_a_database() -> None:
    root = Path(__file__).resolve().parents[3] / "src/ferx/modules/workflow"
    text = "\n".join(path.read_text() for path in root.glob("*.py")).lower()
    assert "create_all" not in text
    assert "sqlite" not in text
    assert "create table" not in text
