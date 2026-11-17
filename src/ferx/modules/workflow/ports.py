"""Ports C calls. None of these open a database or a connector."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Protocol


@dataclass(frozen=True)
class TrustedContext:
    tenant_id: str
    principal_id: str
    service_identity: bool = False
    test_identity: bool = False


@dataclass(frozen=True)
class VerifyResult:
    status: str
    context: TrustedContext | None = None


@dataclass(frozen=True)
class EnterpriseProfile:
    present: bool
    production: bool = False


@dataclass
class TaskRecord:
    task_id: str
    tenant_id: str
    owner_principal_id: str
    flow_key: str
    state: str


@dataclass
class OperationRecord:
    operation_id: str
    tenant_id: str
    task_id: str
    state: str
    target_ref: str
    action: str
    param_digest: str
    quantity: int
    revision: int
    bound_digest: str
    origin_idempotency_key: str
    approval_id: str | None = None
    approval_state: str = "PENDING"
    approval_expires_at: str | None = None
    approval_reusable: bool = False
    claim_proof_id: str | None = None
    claim_state: str = "UNCLAIMED"
    holder_id: str | None = None
    lease_epoch: int | None = None
    lease_expires_at: str | None = None
    intent_id: str | None = None
    intent_state: str = "ABSENT"
    handling: str | None = None
    submit_output: dict[str, object] | None = None


@dataclass
class IdempotencyRecord:
    tenant_id: str
    operation: str
    key: str
    payload_hash: str
    kind: str
    output: dict[str, object] | None = None
    error_code: str | None = None
    error_reason: str | None = None


@dataclass
class MemoryUnit:
    tasks: dict[str, TaskRecord] = field(default_factory=dict)
    operations: dict[str, OperationRecord] = field(default_factory=dict)
    idempotency: dict[tuple[str, str, str], IdempotencyRecord] = field(default_factory=dict)


class IdentityPort(Protocol):
    def verify(self, presented: dict[str, object] | None) -> VerifyResult: ...

    def authorize(self, *, tenant_id: str, principal_id: str, action: str) -> str: ...


class ModuleGatePort(Protocol):
    def module_enabled(self, module_id: str) -> bool | None: ...


class ProfilePort(Protocol):
    def load(self, tenant_id: str) -> EnterpriseProfile | None: ...


class AuditPort(Protocol):
    def append(self, event: dict[str, str]) -> bool: ...


class ClockPort(Protocol):
    def now(self) -> datetime: ...


class TargetRevisionPort(Protocol):
    def current(self, tenant_id: str, target_ref: str) -> int | None: ...


class ReadbackPort(Protocol):
    def read(self, operation_id: str) -> str | None: ...


class EvidencePort(Protocol):
    def proves_not_sent(self, evidence_ref: str) -> bool: ...


class SubmitPolicy(Protocol):
    def outcome(self, operation: str) -> str: ...
