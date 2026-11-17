"""REAL_PG_REAL_D_G_PERMISSION harness: G f356 consumer reads for E via real D.

Replaces the ``SYNTHETIC_TEST_FIXTURE_G_IDENTITY_PERMISSION`` doubles of
``peer_providers.real_g_port`` on the E runtime path. Real parts:
self-verified G f35691b1 ``ConfigurationApplication.for_admitted_dev`` under
G's ``DevRuntimeAdmission`` for P1-E-M1-01, G ``ConsumerCatalog`` with the E
connector schemas, G ``PostgresUnitOfWork`` (restricted DEV runtime, head
0004), G ``DIdentityAdapter`` over D c765 (RS256), G ``DPermissionAdapter`` over
a real D ``BoundConsumer`` whose policy source is D ``RepositoryPolicySource``
+ G ``PostgresGPermissionResources`` + G ``GPermissionVocabulary``.
Synthetic parts: ``real_d.SYNTHETIC_PARTS`` and ``SYNTHETIC_PARTS`` below (the
G reader is a separate synthetic principal of the same tenant). Only reads
are exercised; D ALLOW is not a C approval. Returns None when any real part
is unavailable; callers then report NOT_RUN.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from tests.modules.integration import peer_self_verified as sv
from tests.modules.integration.real_d import POLICY_REF, Grant, RealD, real_d

SYNTHETIC_PARTS = (
    "SYNTHETIC_G_D_GRANT_ROWS_VIA_D_REPOSITORY",
    "SYNTHETIC_SEPARATE_G_READER_PRINCIPAL",
)
E_NAMESPACE = "g.configuration_namespace.e"
E_MODULE = "g.module.e"


def e_read_grants(tenant_id: str) -> tuple[Grant, ...]:
    return (
        Grant(E_MODULE, tenant_id, "g.get_module_state", ("module_state",)),
        Grant(
            E_NAMESPACE, tenant_id, "g.read_configuration", ("configuration_version",)
        ),
    )


class _ReadsNeverAudit:
    def append(self, *args: object, **kwargs: object) -> str:
        raise RuntimeError("consumer reads never audit")


@dataclass
class RealGD:
    port: Any
    app: Any
    d: RealD
    owner: Any
    engine: Any

    def dispose(self) -> None:
        self.d.dispose()
        self.engine.dispose()


def real_g_d(
    url: str,
    tenant_id: str,
    principal_id: str,
    *,
    connector_schemas: Any = None,
    grants: Iterable[Grant] | None = None,
) -> RealGD | None:
    mods = {
        n: sv.submodule("G", n)
        for n in (
            "application",
            "consumer_catalog",
            "consumer_ports",
            "dev",
            "identity_adapter",
            "permission_adapter",
            "postgres",
        )
    }
    if any(m is None for m in mods.values()):
        return None
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    try:
        admission = mods["dev"].DevRuntimeAdmission()  # type: ignore[union-attr]
    except Exception:  # noqa: BLE001 -- absent G admission for this task is NOT_RUN
        return None
    engine = create_engine(url, pool_pre_ping=True)
    try:
        sessions = sessionmaker(engine, expire_on_commit=False)
        catalog = mods["consumer_catalog"].ConsumerCatalog(  # type: ignore[union-attr]
            connector_schemas=connector_schemas
        )
        registry = catalog.registry()
        e_keys = next(
            (m.configuration_keys for m in registry.modules if m.module_id == "E"), ()
        )
        schemas = tuple(
            s
            for s in (
                catalog.schema("E", key, version)
                for key in e_keys
                for version in {
                    v.get("schema_version")
                    for v in (connector_schemas or {}).values()
                    if isinstance(v, dict)
                }
                if isinstance(version, str)
            )
            if s is not None
        )
        perm = mods["permission_adapter"]
        vocabulary = perm.GPermissionVocabulary(catalog, schemas, revision=1)  # type: ignore[union-attr]
        owner = perm.PostgresGPermissionResources(admission, sessions, vocabulary)  # type: ignore[union-attr]
    except Exception:  # noqa: BLE001
        engine.dispose()
        return None
    d = real_d(
        url,
        tenant_id,
        principal_id,
        owner,
        e_read_grants(tenant_id) if grants is None else grants,
        vocabulary=vocabulary,
    )
    if d is None:
        engine.dispose()
        return None
    try:
        app = mods["application"].ConfigurationApplication.for_admitted_dev(  # type: ignore[union-attr]
            admission=admission,
            identity=mods["identity_adapter"].DIdentityAdapter(d.app),  # type: ignore[union-attr]
            permissions=perm.DPermissionAdapter(admission, d.bound),  # type: ignore[union-attr]
            catalog=catalog,
            uow=mods["postgres"].PostgresUnitOfWork(sessions),  # type: ignore[union-attr]
            audit=_ReadsNeverAudit(),
        )
        port = (
            mods["consumer_ports"]
            .ConfigurationVersionPort(app)
            .bind(  # type: ignore[union-attr]
                {
                    "authentication_material": d.token,
                    "issuer_audience_policy_ref": POLICY_REF,
                }
            )
        )
    except Exception:  # noqa: BLE001
        d.dispose()
        engine.dispose()
        return None
    return RealGD(port=port, app=app, d=d, owner=owner, engine=engine)
