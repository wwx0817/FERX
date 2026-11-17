"""Offline fixtures for module C. They are not a database."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from ferx.modules.workflow.memory import InMemoryWorkflow
from ferx.modules.workflow.ports import EnterpriseProfile, TrustedContext, VerifyResult
from ferx.modules.workflow.rules import binding_digest
from ferx.modules.workflow.service import WorkflowService


@dataclass
class ScriptedIdentity:
    tokens: dict[str, TrustedContext]
    decisions: dict[tuple[str, str], str] = field(default_factory=dict)
    available: bool = True

    def verify(self, presented: dict[str, object] | None) -> VerifyResult:
        if not self.available:
            return VerifyResult(status="UNAVAILABLE")
        if not presented or not isinstance(presented.get("token"), str):
            return VerifyResult(status="UNAUTHENTICATED")
        context = self.tokens.get(presented["token"])
        if context is None:
            return VerifyResult(status="UNAUTHENTICATED")
        return VerifyResult(status="AUTHENTICATED", context=context)

    def authorize(self, *, tenant_id: str, principal_id: str, action: str) -> str:
        del tenant_id
        if not self.available:
            return "UNAVAILABLE"
        return self.decisions.get((principal_id, action), "ALLOW")


@dataclass
class ScriptedGate:
    enabled: bool | None = True

    def module_enabled(self, module_id: str) -> bool | None:
        del module_id
        return self.enabled


@dataclass
class ScriptedProfiles:
    profile: EnterpriseProfile | None = None

    def load(self, tenant_id: str) -> EnterpriseProfile | None:
        del tenant_id
        return self.profile


@dataclass
class RecordingAudit:
    ok: bool = True
    events: list[dict[str, str]] = field(default_factory=list)

    def append(self, event: dict[str, str]) -> bool:
        if not self.ok:
            return False
        self.events.append(dict(event))
        return True


@dataclass
class ManualClock:
    moment: datetime = datetime(2026, 10, 8, 0, 0, tzinfo=UTC)

    def now(self) -> datetime:
        return self.moment

    def advance(self, seconds: int) -> None:
        self.moment += timedelta(seconds=seconds)


@dataclass
class FixedReadback:
    value: str | None = None

    def read(self, operation_id: str) -> str | None:
        del operation_id
        return self.value


@dataclass
class FixedEvidence:
    accepted: set[str] = field(default_factory=set)

    def proves_not_sent(self, evidence_ref: str) -> bool:
        return evidence_ref in self.accepted


@dataclass
class ScriptedRevisions:
    values: dict[tuple[str, str], int] = field(default_factory=dict)

    def current(self, tenant_id: str, target_ref: str) -> int | None:
        return self.values.get((tenant_id, target_ref))


@dataclass
class FixedSubmit:
    value: str = "RECORDED"

    def outcome(self, operation: str) -> str:
        del operation
        return self.value


@dataclass
class Bundle:
    service: WorkflowService
    repository: InMemoryWorkflow
    identity: ScriptedIdentity
    clock: ManualClock
    readback: FixedReadback
    evidence: FixedEvidence
    submit: FixedSubmit
    audit: RecordingAudit
    revisions: ScriptedRevisions


def build(
    *,
    enabled: bool | None = True,
    present: bool = True,
    production: bool = False,
    audit_ok: bool = True,
    submit: str = "RECORDED",
) -> Bundle:
    identity = ScriptedIdentity(
        tokens={
            "a": TrustedContext(tenant_id="tenant-a", principal_id="principal-a"),
            "b": TrustedContext(tenant_id="tenant-b", principal_id="principal-b"),
            "svc": TrustedContext(
                tenant_id="tenant-a", principal_id="service-a", service_identity=True
            ),
            "test": TrustedContext(
                tenant_id="tenant-a", principal_id="tester", test_identity=True
            ),
        }
    )
    clock = ManualClock()
    readback = FixedReadback()
    evidence = FixedEvidence()
    policy = FixedSubmit(submit)
    audit = RecordingAudit(ok=audit_ok)
    revisions = ScriptedRevisions()
    repository = InMemoryWorkflow()
    service = WorkflowService(
        repository,
        identity=identity,
        gate=ScriptedGate(enabled),
        profiles=ScriptedProfiles(EnterpriseProfile(present=present, production=production)),
        audit=audit,
        clock=clock,
        readback=readback,
        evidence=evidence,
        submit_policy=policy,
        revisions=revisions,
    )
    return Bundle(
        service, repository, identity, clock, readback, evidence, policy, audit, revisions
    )


def presented(token: str = "a") -> dict[str, object]:
    return {"token": token}


def new_key() -> str:
    return str(uuid.uuid4())


def digest(revision: int = 1, quantity: int = 2, target: str = "target-1") -> str:
    return binding_digest(
        target_ref=target,
        action="record",
        param_digest="digest-1",
        quantity=quantity,
        revision=revision,
    )
