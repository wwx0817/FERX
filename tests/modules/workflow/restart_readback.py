"""Before/after readback for C approval, claim, consume, and unknown.

The coordinator restarts the database between the two steps. This file does not
restart anything and does not print the database URL.

    python tests/modules/workflow/restart_readback.py before /tmp/c-restart.json
    python tests/modules/workflow/restart_readback.py after /tmp/c-restart.json
"""

from __future__ import annotations

import hashlib
import json
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID, uuid4

import psycopg

from ferx.modules.workflow.gateway import RecordOnlyGateway
from tests.modules.workflow.d_setup import given_principal

_ACCESS = Path(__file__).resolve().parents[3] / "DELIVERY/DEV_RUNTIME_ACCESS/runtime-access.json"
_PARAM = "ab" * 32


def _raw_url() -> str:
    return json.loads(_ACCESS.read_text())["database_url"]


def _url() -> str:
    return _raw_url().replace("postgresql+psycopg://", "postgresql://", 1)


def _postmaster() -> str:
    with psycopg.connect(_url()) as conn:
        row = conn.execute("select pg_postmaster_start_time()").fetchone()
    if row is None:
        raise RuntimeError("postmaster time missing")
    return row[0].isoformat()


def _digest(record: dict[str, str]) -> str:
    body = json.dumps(record, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(body.encode()).hexdigest()


def _issue(gate: RecordOnlyGateway, tenant: UUID, owner: UUID, operation: UUID) -> str:
    issued = gate.issue_record_approval(
        tenant_id=tenant,
        task_id=uuid4(),
        operation_id=operation,
        approval_id=uuid4(),
        owner_principal_id=owner,
        expires_at=datetime.now(UTC) + timedelta(minutes=30),
        idempotency_key=uuid4(),
        target_ref="order-9",
        param_digest=_PARAM,
        quantity=1,
        revision=2,
    )
    return issued.bound_digest


def before(path: Path) -> None:
    gate = RecordOnlyGateway(_raw_url())
    tenant = uuid4()
    owner = uuid4()
    given_principal(tenant, owner)
    consumed = uuid4()
    unknown = uuid4()
    consumed_digest = _issue(gate, tenant, owner, consumed)
    unknown_digest = _issue(gate, tenant, owner, unknown)
    expires = datetime.now(UTC) + timedelta(minutes=20)
    now = datetime.now(UTC)
    for operation, digest in ((consumed, consumed_digest), (unknown, unknown_digest)):
        approval = gate._store.read_operation(tenant_id=tenant, operation_id=operation)
        if approval is None:
            raise SystemExit("approval missing")
        claim_id = uuid4()
        intent_id = uuid4()
        gate.claim(
            tenant_id=tenant,
            operation_id=operation,
            approval_id=approval["approval_id"],
            claim_id=claim_id,
            intent_id=intent_id,
            holder_id="holder-1",
            lease_epoch=1,
            lease_expires_at=expires,
            now=now,
            expected_revision=2,
        )
        if operation == consumed:
            state = gate.consume(
                tenant_id=tenant,
                operation_id=operation,
                claim_proof_id=claim_id,
                intent_id=intent_id,
                holder_id="holder-1",
                lease_epoch=1,
                target_ref="order-9",
                bound_digest=digest,
                now=now,
            )
            if state != "SIMULATED_RECORDED":
                raise SystemExit("consume did not record")
        else:
            gate.mark_unknown(tenant_id=tenant, operation_id=operation, holder_id="holder-1")
    record = {
        "tenant_id": str(tenant),
        "consumed_operation_id": str(consumed),
        "consumed_bound_digest": consumed_digest,
        "unknown_operation_id": str(unknown),
        "unknown_bound_digest": unknown_digest,
    }
    record["record_digest"] = _digest(record)
    record["postmaster_before"] = _postmaster()
    path.write_text(json.dumps(record, indent=2) + "\n")
    print("phase before")
    print("postmaster", record["postmaster_before"])
    print("record_digest", record["record_digest"])
    print("consumed", record["consumed_operation_id"])
    print("unknown", record["unknown_operation_id"])


def after(path: Path) -> None:
    record = json.loads(path.read_text())
    gate = RecordOnlyGateway(_raw_url())
    tenant = UUID(record["tenant_id"])
    consumed = gate.read_cycle(tenant_id=tenant, operation_id=UUID(record["consumed_operation_id"]))
    unknown = gate.read_cycle(tenant_id=tenant, operation_id=UUID(record["unknown_operation_id"]))
    if consumed is None or consumed.state != "SIMULATED_RECORDED" or consumed.claim_state != "CONSUMED":
        raise SystemExit("consumed operation missing")
    if consumed.bound_digest != record["consumed_bound_digest"]:
        raise SystemExit("consumed digest mismatch")
    if unknown is None or unknown.state != "UNKNOWN" or unknown.intent_state != "UNKNOWN":
        raise SystemExit("unknown operation missing")
    if unknown.bound_digest != record["unknown_bound_digest"]:
        raise SystemExit("unknown digest mismatch")
    check = {key: record[key] for key in record if key not in {"record_digest", "postmaster_before", "postmaster_after"}}
    digest = _digest(check)
    if digest != record["record_digest"]:
        raise SystemExit("record digest mismatch")
    print("phase after")
    print("postmaster", _postmaster())
    print("record_digest", digest)
    print("consumed", consumed.state)
    print("unknown", unknown.state)


def main() -> None:
    if len(sys.argv) != 3 or sys.argv[1] not in {"before", "after"}:
        raise SystemExit("usage: restart_readback.py before|after <ids.json>")
    path = Path(sys.argv[2])
    if sys.argv[1] == "before":
        before(path)
    else:
        after(path)


if __name__ == "__main__":
    main()
