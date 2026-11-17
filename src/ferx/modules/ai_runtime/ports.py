"""Ports B owns or calls. None of these open a database connection."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol


@dataclass(frozen=True)
class TrustedContext:
    tenant_id: str
    principal_id: str


@dataclass(frozen=True)
class VerifyResult:
    status: str
    context: TrustedContext | None = None


@dataclass(frozen=True)
class EnterpriseProfile:
    present: bool
    module_b_selected: bool
    mode: str | None


@dataclass(frozen=True)
class RoleResolution:
    status: str
    department_id: str | None = None
    is_active: bool = False


@dataclass
class SessionRecord:
    session_id: str
    tenant_id: str
    principal_id: str
    role_id: str | None
    department_id: str | None
    binding_scope: str | None
    mode_at_creation: str
    revision: int
    created_seq: int


@dataclass(frozen=True)
class MessageRecord:
    message_id: str
    tenant_id: str
    session_id: str
    source_label: str
    content: str
    trust: str
    effect: str
    revision_after: int


@dataclass(frozen=True)
class RunRecord:
    run_id: str
    tenant_id: str
    session_id: str
    revision_after: int
    run_status: str
    output_origin: str
    data_origin: str
    model_connection: str
    completion_text: None
    versions: dict[str, object]
    usage: dict[str, object]
    cost: dict[str, object]
    ambiguity_status: str
    supervisor_status: str
    review_status: str
    feedback_ref: None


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
    """Offline unit of work. Durable PostgreSQL is a separate, unapplied proposal."""

    sessions: dict[str, SessionRecord] = field(default_factory=dict)
    messages: list[MessageRecord] = field(default_factory=list)
    runs: dict[str, RunRecord] = field(default_factory=dict)
    idempotency: dict[tuple[str, str, str], IdempotencyRecord] = field(
        default_factory=dict
    )
    sequence: int = 0


class IdentityPort(Protocol):
    def verify(self, presented: MappingIdentity | None) -> VerifyResult: ...

    def authorize(self, *, tenant_id: str, principal_id: str, action: str) -> str: ...


class ModuleGatePort(Protocol):
    def module_enabled(self, module_id: str) -> bool | None: ...


class ProfilePort(Protocol):
    def load(self, tenant_id: str) -> EnterpriseProfile | None: ...


class RolePort(Protocol):
    def resolve_role_department(
        self, *, tenant_id: str, role_id: str, department_id: str | None
    ) -> RoleResolution: ...


class AuditPort(Protocol):
    def append(self, event: dict[str, str]) -> bool: ...


class SimulationPolicy(Protocol):
    def directive(self, operation: str) -> str: ...


MappingIdentity = dict[str, object]
