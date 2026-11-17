"""REAL_PG_REAL_G_PROVIDER harness over the self-verified G f35691b1 input.

Offline/legacy only: REAL_PG F->G reads now use ``g_real_d`` (real D
permission through G ``DPermissionAdapter``); these doubles remain for the
offline G validation tests and the older regression case.

Real parts: G f356 code (acd3 bytes + permission_adapter) (hash-verified, private alias), G's own
``ConsumerCatalog`` with exactly the F-owned ``ops.signals`` schema from
``ferx.modules.ops.signals_config``, G's PostgreSQL unit of work on the
restricted DEV runtime role (head 0003) and G ``ConfigurationVersionPort``.
Synthetic parts, always labelled: G identity/permission doubles
(``SYNTHETIC_TEST_FIXTURE_G_IDENTITY_PERMISSION``; G's DEV admission is for G
tasks only), so every G answer stays ``runtime_authorization=False``.
Returns None when the verified input is unavailable; callers report NOT_RUN.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

from ferx.modules.ops.consumer_bridge import f_module_definition
from ferx.modules.ops.signals_config import FOpsSignalsValues, f_ops_signals_schema
from tests.modules.ops import peer_self_verified as sv

SYNTHETIC_PARTS = ("SYNTHETIC_TEST_FIXTURE_G_IDENTITY_PERMISSION",)


def _doubles(tenant: uuid.UUID, principal: uuid.UUID) -> tuple[object, object]:
    class Identity:
        def verify(self, material: object) -> dict[str, object]:
            del material
            now = datetime.now(UTC)
            return {
                "source_kind": "SYNTHETIC_D_VERIFIED",
                "tenant_id": tenant,
                "principal_id": principal,
                "principal_kind": "USER",
                "department_scope": (),
                "trace_id": uuid.uuid4(),
                "correlation_id": uuid.uuid4(),
                "identity_revision": 1,
                "policy_revision": 1,
                "verified_at": now - timedelta(seconds=30),
                "expires_at": now + timedelta(minutes=10),
                "revoked": False,
            }

    class Permissions:
        def authorize(
            self,
            context: object,
            operation: str,
            target: str,
            body_digest: str,
            fields: tuple[str, ...],
        ) -> dict[str, object]:
            return {
                "decision": "ALLOW",
                "source_kind": "SYNTHETIC_D_CURRENT_PERMISSION",
                "tenant_id": getattr(context, "tenant_id", None),
                "principal_id": getattr(context, "principal_id", None),
                "operation": operation,
                "target": target,
                "payload_digest": body_digest,
                "identity_revision": getattr(context, "identity_revision", None),
                "policy_revision": getattr(context, "policy_revision", None),
                "requested_fields": tuple(fields),
                "approval_mode": "NOT_REQUIRED",
            }

    return Identity(), Permissions()


class _NoAudit:
    def append(self, *args: object, **kwargs: object) -> str:
        raise RuntimeError("SYNTHETIC: consumer reads never audit")


def g_app(sessions: object, tenant_id: str, principal_id: str) -> object | None:
    """G f356 application with the F schema and the F values port."""

    if sv.load("G") is None:
        return None
    application = sv.submodule("G", "application")
    catalog = sv.submodule("G", "consumer_catalog")
    types = sv.submodule("G", "types")
    postgres = sv.submodule("G", "postgres")
    if None in (application, catalog, types, postgres):
        return None
    identity, permissions = _doubles(uuid.UUID(tenant_id), uuid.UUID(principal_id))
    definition = types.ModuleDefinition.model_validate(f_module_definition())  # type: ignore[union-attr]
    return application.ConfigurationApplication.for_dev_tests(  # type: ignore[union-attr]
        environment="DEV",
        purpose="UNIT_TESTS",
        identity=identity,
        permissions=permissions,
        catalog=catalog.ConsumerCatalog(  # type: ignore[union-attr]
            modules=(definition,),
            configuration_schemas=(f_ops_signals_schema(),),
        ),
        uow=postgres.PostgresUnitOfWork(sessions),  # type: ignore[union-attr]
        audit=_NoAudit(),
        values=FOpsSignalsValues(),
    )


CREDENTIALS = {
    "authentication_material": "synthetic-test-material",
    "issuer_audience_policy_ref": "synthetic.test.issuer",
}


def real_g_peer_port(
    url: str, tenant_id: str, principal_id: str
) -> tuple[object, object] | None:
    """(bound ``ConfigurationVersionPort``, engine) or None."""

    if sv.load("G") is None:
        return None
    ports = sv.submodule("G", "consumer_ports")
    if ports is None:
        return None
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    engine = create_engine(url, pool_pre_ping=True)
    app = g_app(sessionmaker(bind=engine), tenant_id, principal_id)
    if app is None:
        engine.dispose()
        return None
    bound = ports.ConfigurationVersionPort(app).bind(CREDENTIALS)  # type: ignore[union-attr]
    return bound, engine
