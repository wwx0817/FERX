"""Shared offline fixtures. They are not a database."""

from __future__ import annotations

from dataclasses import dataclass, field

from ferx.modules.ai_runtime.memory import InMemoryAiRepository
from ferx.modules.ai_runtime.ports import (
    EnterpriseProfile,
    RoleResolution,
    TrustedContext,
    VerifyResult,
)
from ferx.modules.ai_runtime.service import AiRuntimeService
from ferx.modules.ai_runtime.simulation import RECORDED, ConstantSimulation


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
class ScriptedRoles:
    rows: dict[tuple[str, str], RoleResolution] = field(default_factory=dict)
    calls: int = 0

    def resolve_role_department(
        self, *, tenant_id: str, role_id: str, department_id: str | None
    ) -> RoleResolution:
        del department_id
        self.calls += 1
        return self.rows.get((tenant_id, role_id), RoleResolution(status="NO_RECORD"))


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
class Bundle:
    service: AiRuntimeService
    repository: InMemoryAiRepository
    identity: ScriptedIdentity
    gate: ScriptedGate
    profiles: ScriptedProfiles
    roles: ScriptedRoles
    audit: RecordingAudit


def build(
    *,
    mode: str = "AGENT_PLACEHOLDER",
    directive: str = RECORDED,
    operations: set[str] | None = None,
    selected: bool = True,
    present: bool = True,
    enabled: bool | None = True,
    audit_ok: bool = True,
) -> Bundle:
    tenant = TrustedContext(tenant_id="tenant-a", principal_id="principal-a")
    other = TrustedContext(tenant_id="tenant-b", principal_id="principal-b")
    identity = ScriptedIdentity(tokens={"a": tenant, "b": other})
    gate = ScriptedGate(enabled=enabled)
    profiles = ScriptedProfiles(
        EnterpriseProfile(present=present, module_b_selected=selected, mode=mode)
    )
    roles = ScriptedRoles(
        rows={
            ("tenant-a", "role-1"): RoleResolution(
                status="FOUND", department_id="dept-1", is_active=True
            )
        }
    )
    audit = RecordingAudit(ok=audit_ok)
    repository = InMemoryAiRepository()
    service = AiRuntimeService(
        repository,
        identity=identity,
        gate=gate,
        profiles=profiles,
        roles=roles,
        audit=audit,
        simulation=ConstantSimulation(directive, operations),
    )
    return Bundle(service, repository, identity, gate, profiles, roles, audit)


def presented(token: str = "a") -> dict[str, object]:
    return {"token": token}


def new_key() -> str:
    import uuid

    return str(uuid.uuid4())
