"""REAL_PG_REAL_D_PROVIDER harness over the self-verified D c765951b input.

Real parts: D c765 code (hash-verified, private alias), D ``DevRuntimeAdmission``
for this exact E/F/L task (installed gate + signed task context), D's
PostgreSQL unit of work/repository/forced RLS on the restricted DEV runtime
role (head 0003), PyJWT RS256 verification, D ``RepositoryPolicySource`` with
D's ``P1ConsumerVocabulary``, D ``BoundConsumer.decide``/``append``.

Synthetic parts, always labelled: the RS256 test issuer key pair
(``SYNTHETIC_RS256_TEST_ISSUER``), realm binding and token-revocation answers
(``SYNTHETIC_REALM``), the evidence authority used by ``append``
(``SYNTHETIC_EVIDENCE_AUTHORITY``), and the principal/role/grant rows, which are
synthetic data written through D's own repository (no real management/C
approval). Nothing here is product wiring or a D/coordinator approval.
Returns None when any real part is unavailable; callers then report NOT_RUN.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from tests.modules.instances import peer_self_verified as sv

SYNTHETIC_PARTS = (
    "SYNTHETIC_RS256_TEST_ISSUER",
    "SYNTHETIC_REALM",
    "SYNTHETIC_EVIDENCE_AUTHORITY",
    "SYNTHETIC_PRINCIPAL_ROLE_GRANT_DATA_VIA_D_REPOSITORY",
)
ISSUER = "ferx.synthetic.dev"
AUDIENCE = "ferx.dev"
POLICY_REF = "dev.signature.fixture.v1"


@dataclass(frozen=True)
class Grant:
    object_type: str
    object_id: str
    action: str
    fields: tuple[str, ...]
    resource_revision: int = 1


@dataclass
class RealD:
    bound: Any
    consumer: Any
    app: Any
    uow: Any
    engine: Any
    ctx: Any
    role_id: uuid.UUID
    tenant: str
    principal: str
    token: str
    management: Any

    def revoke_role(self) -> None:
        """Real D repository revoke of the synthetic role (policy revision kept)."""

        with self.uow.open(self.ctx) as tx:
            current = tx.repository.get_role(self.role_id)
            tx.repository.save_role(
                self.management.copy_validated(
                    current, revision=current.revision + 1, revoked=True, grants=[]
                )
            )

    def dispose(self) -> None:
        self.engine.dispose()


def real_d(
    url: str,
    tenant_id: str,
    principal_id: str,
    owner: object,
    grants: Iterable[Grant],
    vocabulary: object | None = None,
) -> RealD | None:
    """``vocabulary`` defaults to D's ``P1ConsumerVocabulary``; the G harness
    passes G's owner-published ``GPermissionVocabulary`` (g_real_d)."""
    try:
        import jwt
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric import rsa
        from pydantic import SecretStr
        from sqlalchemy import create_engine
        from sqlalchemy.orm import sessionmaker
    except ImportError:
        return None
    mods = {
        name: sv.submodule("D", name)
        for name in (
            "dev",
            "application",
            "identity",
            "identity_directory",
            "management",
            "policy_source",
            "postgres",
            "consumer_ports",
            "types",
        )
    }
    if any(m is None for m in mods.values()):
        return None
    dev, application, identity = mods["dev"], mods["application"], mods["identity"]
    directory_mod, management = mods["identity_directory"], mods["management"]
    policy_source, postgres = mods["policy_source"], mods["postgres"]
    consumer, types = mods["consumer_ports"], mods["types"]
    try:
        admission = dev.DevRuntimeAdmission()  # type: ignore[union-attr]
    except Exception:  # noqa: BLE001 -- absent admission is NOT_RUN
        return None
    engine = create_engine(url, pool_pre_ping=True)
    try:
        sessions = sessionmaker(engine, expire_on_commit=False)
        uow = postgres.PostgresSecurityUnitOfWork(sessions)  # type: ignore[union-attr]
        tenant, actor = uuid.UUID(tenant_id), uuid.UUID(principal_id)
        role_id = uuid.uuid4()
        subject = "synthetic.efl." + actor.hex
        now = datetime.now(UTC)

        def context(
            scope: list[uuid.UUID], ident: int, policy_rev: int, kind: str = "USER"
        ) -> Any:
            return types.IdentityContext(  # type: ignore[union-attr]
                trace_id=uuid.uuid4(),
                tenant_id=tenant,
                principal_id=actor,
                principal_kind=kind,
                department_scope=scope,
                verified_at=now,
                expires_at=now + timedelta(minutes=10),
                identity_revision=ident,
                policy_revision=policy_rev,
                revoked=False,
            )

        # An existing (module fixture) principal keeps its revisions and is
        # bound to the synthetic issuer subject; otherwise D's own order:
        # principal, then role + grants, then the role binding.
        with uow.open(context([], 1, 1)) as tx:
            existing = tx.repository.get_principal(actor)
        if existing is None:
            ident, policy_rev, scope, kind = 2, 3, [uuid.uuid4()], "USER"
        else:
            ident, policy_rev = existing.identity_revision, existing.policy_revision
            scope = list(existing.department_scope)
            kind = existing.principal_kind
        ctx = context(scope, ident, policy_rev, kind)
        exact = [
            types.ExactGrant(  # type: ignore[union-attr]
                principal_id=actor,
                vocabulary_revision=1,
                tenant_id=tenant,
                department_id=None,
                resource_ref={"object_type": g.object_type, "object_id": g.object_id},
                action=g.action,
                fields=list(g.fields),
                identity_revision=ident,
                policy_revision=policy_rev,
                resource_revision=g.resource_revision,
            )
            for g in grants
        ]
        with uow.open(ctx) as tx:
            if existing is None:
                tx.repository.save_principal(
                    management.PrincipalRecord(  # type: ignore[union-attr]
                        tenant_id=tenant,
                        principal_id=actor,
                        create_ref=subject,
                        principal_kind="USER",
                        issuer=ISSUER,
                        subject=subject,
                        department_scope=scope,
                        role_ids=[],
                        revision=1,
                        identity_revision=ident,
                        policy_revision=policy_rev,
                        revoked=False,
                    )
                )
            tx.repository.save_role(
                management.RoleRecord(  # type: ignore[union-attr]
                    tenant_id=tenant,
                    role_id=role_id,
                    create_ref="synthetic.efl.role." + role_id.hex,
                    revision=1,
                    revoked=False,
                    grants=exact,
                )
            )
            current = tx.repository.get_principal(actor)
            tx.repository.save_principal(
                management.copy_validated(  # type: ignore[union-attr]
                    current,
                    revision=current.revision + 1,
                    issuer=ISSUER,
                    subject=subject,
                    role_ids=[*current.role_ids, role_id],
                )
            )
        private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        public = (
            private.public_key()
            .public_bytes(
                serialization.Encoding.PEM,
                serialization.PublicFormat.SubjectPublicKeyInfo,
            )
            .decode()
        )
        policy = identity.IssuerPolicy(  # type: ignore[union-attr]
            policy_ref=POLICY_REF,
            issuer=ISSUER,
            audience=AUDIENCE,
            max_lifetime_seconds=300,
            test_issuer=True,
            environment="DEV",
        )

        class SyntheticRealm:
            def read_binding(self, issuer: str, requested: str) -> object:
                if issuer != ISSUER or requested != subject:
                    return None
                return directory_mod.TrustedRealmBinding(  # type: ignore[union-attr]
                    tenant_id=tenant,
                    tenant_active=True,
                    instance_binding_confirmed=True,
                )

            def token_revoked(self, issuer: str, token_ref: str) -> bool:
                del issuer, token_ref
                return False

        realm = SyntheticRealm()
        directory = directory_mod.PostgresIdentityDirectory(  # type: ignore[union-attr]
            sessions, realm, realm, admission=admission
        )
        verifier = identity.IdentityApplication.for_admitted_dev(  # type: ignore[union-attr]
            admission=admission,
            policy=policy,
            public_key=SecretStr(public),
            directory=directory,
        )

        class SyntheticEvidenceAuthority:
            def authorize_evidence(
                self, context: Any, operation: str, entity: object, digest: str
            ) -> object:
                return application.EvidencePermit.model_validate(  # type: ignore[union-attr]
                    {
                        "decision": "ALLOW",
                        "data_kind": "SYNTHETIC",
                        "tenant_id": context.tenant_id,
                        "principal_id": context.principal_id,
                        "operation": operation,
                        "entity_id": entity,
                        "payload_digest": digest,
                        "identity_revision": context.identity_revision,
                        "policy_revision": context.policy_revision,
                        "object_binding_verified": True,
                        "approval_reference_verified": True,
                    }
                )

            def authorize_evidence_in_transaction(
                self,
                transaction: object,
                context: Any,
                operation: str,
                entity: object,
                digest: str,
            ) -> object:
                # SYNTHETIC test authority bound to the current D transaction
                # protocol (approved D 95023c9 application.py:666-668). It never
                # opens its own transaction and only answers inside the caller's
                # live one; the permit stays bound to the current identity/policy
                # revisions, tenant, principal, operation, object and digest, so
                # D still rejects late revocation or any binding mismatch and a
                # D audit failure still rolls the whole L transaction back.
                if transaction is None:
                    return application.EvidencePermit.model_validate(  # type: ignore[union-attr]
                        {
                            "decision": "UNAVAILABLE",
                            "data_kind": "SYNTHETIC",
                            "tenant_id": context.tenant_id,
                            "principal_id": context.principal_id,
                            "operation": operation,
                            "entity_id": entity,
                            "payload_digest": digest,
                            "identity_revision": context.identity_revision,
                            "policy_revision": context.policy_revision,
                            "object_binding_verified": False,
                            "approval_reference_verified": False,
                        }
                    )
                return self.authorize_evidence(context, operation, entity, digest)

        app = application.SecurityApplication.for_admitted_dev(  # type: ignore[union-attr]
            admission=admission,
            identity=verifier,
            uow=uow,
            policies=policy_source.RepositoryPolicySource.for_admitted_dev(  # type: ignore[union-attr]
                admission,
                uow,
                owner,
                vocabulary or consumer.P1ConsumerVocabulary(),  # type: ignore[union-attr]
            ),
            evidence=SyntheticEvidenceAuthority(),
        )
        issued = int(datetime.now(UTC).timestamp()) - 2
        token = jwt.encode(
            {
                "iss": ISSUER,
                "aud": AUDIENCE,
                "sub": subject,
                "iat": issued,
                "nbf": issued,
                "exp": issued + 240,
                "jti": "synthetic." + uuid.uuid4().hex,
                "irv": ident,
            },
            private,
            algorithm="RS256",
        )
        bound = consumer.ConsumerPorts(app, owner).bind(  # type: ignore[union-attr]
            {"authentication_material": token, "issuer_audience_policy_ref": POLICY_REF}
        )
    except Exception:  # noqa: BLE001 -- any unavailable real part is NOT_RUN
        engine.dispose()
        return None
    return RealD(
        bound=bound,
        consumer=consumer,
        app=app,
        uow=uow,
        engine=engine,
        ctx=ctx,
        role_id=role_id,
        tenant=tenant_id,
        principal=principal_id,
        token=token,
        management=management,
    )
