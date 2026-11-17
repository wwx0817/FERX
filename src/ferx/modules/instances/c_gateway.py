"""L adapter for the C record-only gateway (prepared, not product wiring).

Shape mirrors Cursor's local, NOT fixed-delivered commit 08d78a0
(``ferx.modules.workflow.gateway.RecordOnlyGateway``). L imports no C code:
the composition root would inject a gateway object. Until C ships a fixed
delivery that consumes inside the caller's transaction, this adapter reports
itself unavailable and product wiring stays ``MissingApprovalProvider``.

Rules:
- The read-only ``PgCApprovalFence`` must pass first (target_ref, bound_digest,
  holder, lease, intent, not-sent) inside the L transaction.
- Only then may C consume, and only through a same-transaction consumer
  (``consume_in_transaction``). 08d78a0 ``consume`` opens its own connection,
  so an L rollback could leave C consumed (or the reverse); it is not used.
- L never updates C rows. A caller-supplied proof is never trusted alone.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Protocol

from ferx.modules.instances.runtime_publish import (
    ClaimProof,
    PgCApprovalFence,
    _Cursor,
)

GATEWAY_SOURCE = "C_RECORD_ONLY_GATEWAY_ADAPTER"
GATEWAY_INCOMPATIBLE = "C_GATEWAY_NO_SAME_TRANSACTION_CONSUME"
CONSUMED = "SIMULATED_RECORDED"

# Interface findings against 08d78a0 (documented in M1-interface-gaps.md).
KNOWN_MISMATCHES: tuple[str, ...] = (
    "ISSUE_TARGET_REF_FIXED_TARGET_1",
    "ISSUE_DIGESTS_QUANTITY_REVISION_FIXED",
    "CONSUME_OWN_TRANSACTION_NOT_CALLER_TRANSACTION",
    "CONSUME_NOT_BOUND_TO_CLAIM_PROOF_OR_LEASE_EPOCH",
    "GATEWAY_CLAIM_SKIPS_APPROVAL_EXPIRY_AND_REVISION_CHECK",
    "ISSUE_INSERTS_D_PRINCIPALS_ROW",
)


class CRecordOnlyGateway(Protocol):
    """Subset of 08d78a0 RecordOnlyGateway used by L (structural only)."""

    def consume(
        self, *, tenant_id: object, operation_id: object, holder_id: str, now: object
    ) -> str: ...

    def read_cycle(
        self, *, tenant_id: object, operation_id: object
    ) -> object | None: ...


class CSameTransactionConsumer(Protocol):
    """What L needs from C (GAP-L-C-01 item 3). Not present in 08d78a0."""

    def consume_in_transaction(
        self,
        cursor: _Cursor,
        *,
        tenant_id: str,
        operation_id: str,
        claim_proof_id: str,
        holder_id: str,
        lease_epoch: int,
        target_ref: str,
        bound_digest: str,
    ) -> str: ...


def _same_transaction_consumer(gateway: object) -> Callable[..., object] | None:
    method = getattr(gateway, "consume_in_transaction", None)
    return method if callable(method) else None


class GatewayApprovalAdapter:
    """L ApprovalPort over an injected C gateway. Fails closed."""

    consumes_in_transaction = True

    def __init__(self, gateway: object, fence: PgCApprovalFence | None = None) -> None:
        self._gateway = gateway
        self._fence = fence or PgCApprovalFence()

    def incompatibility(self) -> str | None:
        if _same_transaction_consumer(self._gateway) is None:
            return GATEWAY_INCOMPATIBLE
        return None

    def available(self) -> bool:
        return self.incompatibility() is None

    def source(self) -> str:
        return GATEWAY_SOURCE

    def verify_in_transaction(
        self,
        cursor: _Cursor,
        tenant_id: str,
        proof: ClaimProof,
        target_ref: str,
        bound_digest: str,
    ) -> bool:
        consume = _same_transaction_consumer(self._gateway)
        if consume is None or not isinstance(proof, ClaimProof):
            return False
        if not self._fence.verify_in_transaction(
            cursor, tenant_id, proof, target_ref, bound_digest
        ):
            return False
        result = consume(
            cursor,
            tenant_id=tenant_id,
            operation_id=proof.operation_id,
            claim_proof_id=proof.claim_proof_id,
            holder_id=proof.holder_id,
            lease_epoch=proof.lease_epoch,
            target_ref=target_ref,
            bound_digest=bound_digest,
        )
        return result == CONSUMED
