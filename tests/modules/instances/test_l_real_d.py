"""L over the self-verified D c765951b provider on the real DEV PG (head 0003).

Labels:
- REAL_PG_REAL_D_PROVIDER: real D c765 admission for P1-L-M1-01, real RS256
  verification, real D policy source over the D tables (forced RLS), real
  ``BoundConsumer.decide`` (runtime_authorization=True, RESTRICTED_DEV) and real
  ``BoundConsumer.append`` inside the L publish transaction. Synthetic parts are
  listed in ``real_d.SYNTHETIC_PARTS`` (test issuer key, realm, evidence
  authority, principal/role/grant data written through D's repository).
  C approval stays SYNTHETIC_TEST_FIXTURE_APPROVAL (no complete C delivery);
  these tests use the pinned default PENDING model, still valid on the
  admitted head 0004; the COMMITTED model is in test_l_commit_0004.py.
- OFFLINE_SQL_SHAPE: L's 0004 COMMITTED insert against the self-verified
  COMMON ``0004_l_publish_commit`` source text.
"""

from __future__ import annotations

import ast
import dataclasses
import uuid

import pytest

from ferx.modules.instances.consumer_bridge import (
    L_PROFILE_FIELDS,
    DConsumerPermissionAdapterV2,
)
from ferx.modules.instances.d_consumer import DConsumerAuditAppender
from ferx.modules.instances.d_owner_resource import LProfilePolicyResource
from ferx.modules.instances.provider_ports import PgLValuesSource
from ferx.modules.instances.runtime_publish import (
    _INSERT_COMMITTED,
    COMMIT_MODEL_0004,
    PUBLISH_ACTION,
    READ_ACTION,
    RuntimePublishStore,
    get_profile_runtime,
)
from tests.modules.instances import peer_self_verified as sv
from tests.modules.instances.current_providers import TASK as _CURRENT_TASK
from tests.modules.instances.real_d import Grant, real_d
from tests.modules.instances.test_l_runtime_pg import (
    URL,
    _count,
    _ctx,
    _publish,
    _seed,
    draft_a,
)

TASK = _CURRENT_TASK  # M2: admitted task (FERX_TASK_ID), not M1
needs_pg = pytest.mark.skipif(URL is None, reason="NOT_RUN: no DEV runtime access")


def _real(ent):  # type: ignore[no-untyped-def]
    assert URL is not None
    owner = LProfilePolicyResource(PgLValuesSource(URL).current_reference)
    made = real_d(
        URL,
        ent.tenant,
        ent.principal,
        owner,
        [
            Grant("instance_profile", ent.tenant, PUBLISH_ACTION, L_PROFILE_FIELDS),
            Grant("instance_profile", ent.tenant, READ_ACTION, L_PROFILE_FIELDS),
        ],
    )
    if made is None:
        pytest.skip("NOT_RUN: self-verified D c765 input or L D admission unavailable")
    return made


def _fresh():  # type: ignore[no-untyped-def]
    # _seed's own principals are fixture rows; the real-D principal is new and
    # written by the harness through D's repository.
    return dataclasses.replace(_seed(), principal=str(uuid.uuid4()))


@needs_pg
def test_real_pg_real_d_allow_publish_with_real_d_audit() -> None:
    """REAL_PG_REAL_D_PROVIDER: real D ALLOW (RESTRICTED_DEV, P1-L-M1-01) and
    real D audit row in the same L transaction; first publish of a tenant."""

    ent = _fresh()
    rd = _real(ent)
    try:
        ref = f"l.instance_profile:{ent.tenant}"
        raw = rd.bound.decide(
            PUBLISH_ACTION,
            ref,
            list(L_PROFILE_FIELDS),
            tenant_id=uuid.UUID(ent.tenant),
            principal_id=uuid.UUID(ent.principal),
        )
        assert raw.decision == "ALLOW"
        assert raw.runtime_authorization is True
        assert raw.authorization_scope == "RESTRICTED_DEV"
        assert raw.authorized_task_id == TASK
        assert raw.resource_revision == 1
        permission = DConsumerPermissionAdapterV2(
            rd.bound, L_PROFILE_FIELDS, require_runtime=True, expected_task_id=TASK
        )
        decision = permission.decide(ent.tenant, ent.principal, PUBLISH_ACTION, ref)
        assert decision is not None
        result = _publish(
            ent,
            draft_a(ent),
            permission=permission,
            audit=DConsumerAuditAppender(rd.bound),
            store=RuntimePublishStore(URL),  # type: ignore[arg-type]
        )
        assert result.code == "PUBLISHED", result
        assert result.audit_ref is not None
        uuid.UUID(result.audit_ref)
        assert _count(ent.tenant, "l_instance_profile") == 1
        assert _count(ent.tenant, "d_audit_events") == 1
        assert (
            _count(ent.tenant, "l_publish_request", "AND state = %s", ("PENDING",)) == 1
        )
        read = get_profile_runtime(
            _ctx(ent),
            store=RuntimePublishStore(URL),  # type: ignore[arg-type]
            permission=DConsumerPermissionAdapterV2(
                rd.bound, L_PROFILE_FIELDS, require_runtime=True, expected_task_id=TASK
            ),
        )
        assert read.code == "PROFILE", read
    finally:
        rd.dispose()


@needs_pg
def test_real_pg_real_d_revoked_role_and_wrong_tenant_deny_without_writes() -> None:
    """REAL_PG_REAL_D_PROVIDER: real D DENY after a real role revoke and for a
    foreign tenant; L refuses before any L/D row."""

    ent = _fresh()
    rd = _real(ent)
    try:
        permission = DConsumerPermissionAdapterV2(
            rd.bound, L_PROFILE_FIELDS, require_runtime=True, expected_task_id=TASK
        )
        other = str(uuid.uuid4())
        assert (
            permission.decide(
                other, ent.principal, PUBLISH_ACTION, f"l.instance_profile:{other}"
            )
            is None
        )
        rd.revoke_role()
        raw = rd.bound.decide(
            PUBLISH_ACTION,
            f"l.instance_profile:{ent.tenant}",
            list(L_PROFILE_FIELDS),
        )
        assert raw.decision != "ALLOW"
        result = _publish(
            ent,
            draft_a(ent),
            permission=permission,
            audit=DConsumerAuditAppender(rd.bound),
            store=RuntimePublishStore(URL),  # type: ignore[arg-type]
        )
        assert result.code != "PUBLISHED"
        for table in ("l_instance_profile", "l_publish_request", "d_audit_events"):
            assert _count(ent.tenant, table) == 0, table
    finally:
        rd.dispose()


def _assigned(source: str, names: tuple[str, ...]) -> dict[str, object]:
    tree = ast.parse(source)
    scope: dict[str, object] = {}
    for node in tree.body:
        if (
            isinstance(node, ast.Assign)
            and len(node.targets) == 1
            and isinstance(node.targets[0], ast.Name)
            and node.targets[0].id in names
        ):
            expr = ast.Expression(node.value)
            scope[node.targets[0].id] = eval(
                compile(expr, "<0004>", "eval"), {"__builtins__": {}}, dict(scope)
            )
    return scope


def test_offline_sql_shape_l_committed_insert_matches_common_0004() -> None:
    """OFFLINE_SQL_SHAPE: self-verified COMMON 63a7 0004 permits exactly L's
    same-transaction COMMITTED INSERT (executed on REAL_PG_0004 in
    test_l_commit_0004.py)."""

    source = sv.source_text("COMMON_0004")
    if source is None:
        pytest.skip("NOT_RUN: self-verified COMMON 63a7 0004 input unavailable")
    values = _assigned(
        source,
        ("revision", "down_revision", "TENANT", "UPGRADE_SQL", "DOWNGRADE_SQL"),
    )
    assert values["revision"] == "0004_l_publish_commit"
    assert values["down_revision"] == "0003_b_c_l_runtime"
    upgrade = str(values["UPGRADE_SQL"])
    assert upgrade.startswith(
        "ALTER POLICY l_publish_request_tenant ON public.l_publish_request"
    )
    assert "state IN ('PENDING','UNKNOWN','COMMITTED')" in upgrade
    assert str(values["TENANT"]) in upgrade
    for word in ("GRANT", "CREATE TABLE", "DROP", "UPDATE", "DELETE"):
        assert word not in upgrade.upper()
    assert "COMMITTED" not in str(values["DOWNGRADE_SQL"])
    insert = _INSERT_COMMITTED
    assert insert.startswith("INSERT INTO public.l_publish_request (tenant_id,")
    assert "'COMMITTED'" in insert
    for column in ("profile_id", "revision", "canonical_sha256", "payload_hash"):
        assert column in insert
    assert "UPDATE" not in insert.upper() and "ON CONFLICT" not in insert.upper()
    assert COMMIT_MODEL_0004 == "COMMITTED_ROW_0004_PENDING_INSTALL"
