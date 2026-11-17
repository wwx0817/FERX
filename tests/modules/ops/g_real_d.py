"""REAL_PG_REAL_D_G_PERMISSION harness: G f356 reads with real D identity/permission.

Replaces ``g_peer``'s ``SYNTHETIC_TEST_FIXTURE_G_IDENTITY_PERMISSION`` doubles
for F->G consumer reads. Real parts: self-verified G f35691b1
``ConfigurationApplication.for_admitted_dev`` under G's own
``DevRuntimeAdmission`` for P1-F-M1-01, G ``ConsumerCatalog`` with exactly the
F ``ops.signals`` schema, G ``PostgresUnitOfWork`` (restricted DEV runtime,
head 0004), G ``DIdentityAdapter`` over D c765 ``SecurityApplication``
(RS256), G ``DPermissionAdapter`` over a real D ``BoundConsumer`` whose policy
source is D ``RepositoryPolicySource`` with G's ``PostgresGPermissionResources``
(owner) and G's ``GPermissionVocabulary`` (forced RLS, D tables).
Synthetic parts, always labelled: ``real_d.SYNTHETIC_PARTS`` (test issuer key,
realm, evidence authority, principal/role/grant rows via D's repository) and
the G/F rows from the F test seed (SYNTHETIC_TEST_FIXTURE). Only reads are
exercised: D ALLOW is not a C approval and every G mutation still requires C.
Returns None when any real part is unavailable; callers then report NOT_RUN.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from ferx.modules.ops.consumer_bridge import f_module_definition
from ferx.modules.ops.signals_config import FOpsSignalsValues, f_ops_signals_schema
from tests.modules.ops import peer_self_verified as sv
from tests.modules.ops.real_d import POLICY_REF, Grant, RealD, real_d

SYNTHETIC_PARTS = ("SYNTHETIC_G_D_GRANT_ROWS_VIA_D_REPOSITORY",)
F_NAMESPACE = "g.configuration_namespace.f"
F_MODULE = "g.module.f"


def f_read_grants(tenant_id: str) -> tuple[Grant, ...]:
    """The two exact G grants an F consumer read needs (fields = G vocabulary)."""

    return (
        Grant(
            F_NAMESPACE, tenant_id, "g.read_configuration", ("configuration_version",)
        ),
        Grant(F_MODULE, tenant_id, "g.get_module_state", ("module_state",)),
    )


class _ReadsNeverAudit:
    def append(self, *args: object, **kwargs: object) -> str:
        raise RuntimeError("consumer reads never audit")


@dataclass
class RealGD:
    port: Any  # bound G ConfigurationVersionPort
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
            "types",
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
        definition = mods["types"].ModuleDefinition.model_validate(  # type: ignore[union-attr]
            f_module_definition()
        )
        schema = mods["types"].Schema.model_validate(f_ops_signals_schema())  # type: ignore[union-attr]
        catalog = mods["consumer_catalog"].ConsumerCatalog(  # type: ignore[union-attr]
            modules=(definition,), configuration_schemas=(schema,)
        )
        perm = mods["permission_adapter"]
        vocabulary = perm.GPermissionVocabulary(catalog, (schema,), revision=1)  # type: ignore[union-attr]
        owner = perm.PostgresGPermissionResources(admission, sessions, vocabulary)  # type: ignore[union-attr]
    except Exception:  # noqa: BLE001
        engine.dispose()
        return None
    d = real_d(
        url,
        tenant_id,
        principal_id,
        owner,
        f_read_grants(tenant_id) if grants is None else grants,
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
            values=FOpsSignalsValues(),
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
