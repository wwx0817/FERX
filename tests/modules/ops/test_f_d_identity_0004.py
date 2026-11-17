"""F ``d.identity_verifier`` over D c765951b ``BoundConsumer.verify_identity``.

Labels:
- REAL_PG_0004: restricted DEV runtime role; head 0004 is the coordinator's
  last-admitted head (F does not read alembic_version).
- REAL_PG_REAL_D_PROVIDER: real self-verified D c765 admission for P1-F-M1-01,
  real RS256 verification over the D identity directory, real
  ``BoundConsumer.verify_identity`` / ``decide`` (synthetic parts in
  ``real_d.SYNTHETIC_PARTS``). The DEV identity is SYNTHETIC by D's own label.
- SYNTHETIC_FAULT / SYNTHETIC_TEST_FIXTURE: probe doubles and the G/L/D-grant
  seed rows of ``test_f_runtime_pg``.
No C claim cycle (C incomplete); business_ready stays false.
"""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from ferx.modules.ops.d_identity import D_IDENTITY_SOURCE, DIdentityProbe
from ferx.modules.ops.runtime_observe import (
    IDENTITY_NOT_RUN,
    Providers,
    RuntimeObserver,
    Snapshot,
    with_identity,
)
from ferx.modules.ops.service import DependencyEntry
from tests.modules.ops import real_d as harness
from tests.modules.ops.test_f_real_d import _d_observer, _real
from tests.modules.ops.test_f_runtime_pg import (
    BASE_REASONS,
    REAL_G,
    URL,
    _diagnose,
    _observe,
    _seed,
)

needs_pg = pytest.mark.skipif(URL is None, reason="NOT_RUN: no DEV runtime access")
ENTRY = "d.identity_verifier"


def _providers(probe: object) -> Providers:
    return Providers(
        g_module_state=REAL_G.module_state,
        g_configuration=REAL_G,
        d_identity=probe,  # type: ignore[arg-type]
    )


def _status(result) -> dict[str, str]:  # type: ignore[no-untyped-def]
    return {e.name: e.status for e in result.dependencies.entries}


class _Counting:
    """SYNTHETIC_FAULT: records calls; optionally raises."""

    def __init__(self, raises: bool = False) -> None:
        self.calls = 0
        self.raises = raises

    def verify_identity(self) -> object:
        self.calls += 1
        if self.raises:
            raise RuntimeError("SYNTHETIC_FAULT")
        return SimpleNamespace(
            decision="VERIFIED",
            data_kind="SYNTHETIC",
            runtime_authorization=True,
            trusted_context=None,
        )


# ---------------------------------------------------------------- offline


def test_offline_with_identity_mapping_and_not_wired() -> None:
    """OFFLINE: no probe keeps NOT_CHECKED; unknown/raising probe -> UNAVAILABLE."""

    snap = Snapshot(
        "ENABLED", (DependencyEntry(ENTRY, "NOT_CHECKED"),), (IDENTITY_NOT_RUN,), {}
    )
    assert with_identity(snap, None, "t", "p") is snap
    bad = with_identity(snap, lambda t, p: ("GREEN", None, {}), "t", "p")
    assert bad.entries[0].status == "UNAVAILABLE"
    assert bad.reasons == (f"DEPENDENCY_UNAVAILABLE:{ENTRY}",)

    def boom(t: str, p: str):  # type: ignore[no-untyped-def]
        raise RuntimeError("x")

    assert with_identity(snap, boom, "t", "p").entries[0].status == "UNAVAILABLE"
    up = with_identity(snap, lambda t, p: ("UP", "ignored", {"a": 1}), "t", "p")
    assert (
        up.entries[0].status == "UP" and up.reasons == () and up.refs[ENTRY] == {"a": 1}
    )
    # runtime_authorization=True is not the D identity shape.
    assert (
        DIdentityProbe(_Counting())(
            "6f1c7d1e-0a4b-4c55-9d5e-2f6c1b7a8e90",
            "6f1c7d1e-0a4b-4c55-9d5e-2f6c1b7a8e91",
        )[0]
        == "UNAVAILABLE"
    )
    assert DIdentityProbe(None)("x", "y")[0] == "UNAVAILABLE"


# ---------------------------------------------------------------- REAL_PG_0004


@needs_pg
def test_real_pg_0004_real_d_identity_verified_is_up_and_in_diagnostic() -> None:
    """REAL_PG_0004 + REAL_PG_REAL_D_PROVIDER: real D verify_identity for the
    caller -> d.identity_verifier UP, its NOT_RUN reason gone, ref carries the
    D revisions; the redacted diagnostic shows the same entry (one D audit)."""

    seed = _seed(actions=())
    rd = _real(seed)
    try:
        raw = rd.bound.verify_identity()
        assert raw.decision == "VERIFIED" and raw.data_kind == "SYNTHETIC"
        observer = _d_observer(rd, providers=_providers(DIdentityProbe(rd.bound)))
        result = _observe(seed, observer=observer)
        assert result.code == "OBSERVATION", result.code
        assert _status(result)[ENTRY] == "UP"
        assert result.readiness is not None
        assert IDENTITY_NOT_RUN not in result.readiness.reasons
        assert set(result.readiness.reasons) >= BASE_REASONS - {IDENTITY_NOT_RUN}
        assert result.readiness.business_ready is False
        ref = result.refs[ENTRY]
        assert ref == {
            "source": D_IDENTITY_SOURCE,
            "decision": "VERIFIED",
            "data_kind": "SYNTHETIC",
            "identity_revision": raw.trusted_context.identity_revision,
            "policy_revision": raw.trusted_context.policy_revision,
        }
        diag = _diagnose(seed, observer=observer)
        assert diag.code == "PACKAGE", diag.code
        body = json.loads(diag.payload)  # type: ignore[arg-type]
        assert [ENTRY, "UP"] in body["entries"]
        assert body["refs"][ENTRY]["decision"] == "VERIFIED"
    finally:
        rd.dispose()


@needs_pg
def test_real_pg_0004_real_d_invalid_token_is_degraded() -> None:
    """REAL_PG_0004 + REAL_PG_REAL_D_PROVIDER: the real token bound under a
    different issuer/audience policy ref -> D INVALID -> DEGRADED with
    IDENTITY_INVALID (a tampered signature is D UNAVAILABLE -> UNAVAILABLE);
    the caller's permission still comes from the valid real D binding."""

    seed = _seed(actions=())
    rd = _real(seed)
    try:
        ports = rd.consumer.ConsumerPorts(rd.app, None)
        broken = ports.bind(
            {
                "authentication_material": rd.token[:-6] + "AAAAAA",
                "issuer_audience_policy_ref": harness.POLICY_REF,
            }
        )
        assert DIdentityProbe(broken)(seed.tenant, seed.principal)[0] == "UNAVAILABLE"
        tampered = ports.bind(
            {
                "authentication_material": rd.token,
                "issuer_audience_policy_ref": "dev.signature.other.v1",
            }
        )
        assert tampered.verify_identity().decision == "INVALID"
        observer = _d_observer(rd, providers=_providers(DIdentityProbe(tampered)))
        result = _observe(seed, observer=observer)
        assert result.code == "OBSERVATION"
        assert _status(result)[ENTRY] == "DEGRADED"
        assert result.readiness is not None
        assert f"IDENTITY_INVALID:{ENTRY}" in result.readiness.reasons
        assert result.refs[ENTRY]["decision"] == "INVALID"  # type: ignore[index]
    finally:
        rd.dispose()


@needs_pg
def test_real_pg_0004_identity_of_other_tenant_is_scope_mismatch() -> None:
    """REAL_PG_0004 + REAL_PG_REAL_D_PROVIDER (probe) + SYNTHETIC_TEST_FIXTURE
    D grant (permission): a real D identity of another tenant is never UP."""

    other = _seed(actions=())
    rd = _real(other)
    try:
        mine = _seed()  # fixture D grant rows for telemetry
        observer = RuntimeObserver(URL, providers=_providers(DIdentityProbe(rd.bound)))
        result = _observe(mine, observer=observer)
        assert result.code == "OBSERVATION"
        assert _status(result)[ENTRY] == "UNAVAILABLE"
        assert result.readiness is not None
        assert f"D_IDENTITY_SCOPE_MISMATCH:{ENTRY}" in result.readiness.reasons
        assert "identity_revision" not in result.refs[ENTRY]  # type: ignore[operator]
    finally:
        rd.dispose()


@needs_pg
def test_real_pg_0004_probe_only_after_allow_and_fault_is_unavailable() -> None:
    """REAL_PG_0004 + SYNTHETIC_FAULT: a denied caller never reaches the probe
    and gets no refs; a raising probe after ALLOW is UNAVAILABLE."""

    denied, allowed = _seed(actions=()), _seed()
    counting = _Counting()
    observer = RuntimeObserver(URL, providers=_providers(DIdentityProbe(counting)))
    refused = _observe(denied, observer=observer)
    assert refused.code == "PERMISSION_DENIED" and refused.refs == {}
    assert counting.calls == 0
    raising = _Counting(raises=True)
    result = _observe(
        allowed,
        observer=RuntimeObserver(URL, providers=_providers(DIdentityProbe(raising))),
    )
    assert raising.calls == 1
    assert _status(result)[ENTRY] == "UNAVAILABLE"
    assert result.readiness is not None
    assert f"DEPENDENCY_UNAVAILABLE:{ENTRY}" in result.readiness.reasons
