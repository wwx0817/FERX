"""F observation of the D identity verifier over D ``BoundConsumer.verify_identity``.

``Providers(d_identity=DIdentityProbe(bound))`` lets the F observer report the
``d.identity_verifier`` dependency from the exact self-verified D c765951b
port instead of the fixed ``NOT_CHECKED``. F imports no D code; the bound
consumer is injected by the composition root. The probe is called only after
the caller's telemetry/diagnostic permission is ALLOW, reads nothing through
the F cursor and widens no grant.

Mapping (D ``IdentityVerification`` shape):

* ``VERIFIED`` (``data_kind`` SYNTHETIC in DEV, ``runtime_authorization``
  False) whose trusted context is the same tenant and principal and is not
  revoked -> ``UP``.
* ``VERIFIED`` for another tenant/principal -> ``UNAVAILABLE`` with
  ``D_IDENTITY_SCOPE_MISMATCH`` (F cannot vouch for this caller).
* ``INVALID`` -> ``DEGRADED`` (verifier answers, the bound identity does not
  verify).
* ``UNAVAILABLE``, an exception or any other shape -> ``UNAVAILABLE``.

Not wired keeps ``NOT_CHECKED`` / ``REQUIRED_CHECK_NOT_RUN``. ``UP`` is an
observation of the D verifier for this caller, not a platform identity or a
runtime authorization. The ref carries no key matching F's secret-word
redaction filter (the probe itself requires D ``runtime_authorization`` False).
"""

from __future__ import annotations

from ferx.modules.ops.consumer_bridge import _uuid4

D_IDENTITY_SOURCE = "D_BOUND_CONSUMER_VERIFY_IDENTITY"
ENTRY = "d.identity_verifier"
_DECISIONS = frozenset({"VERIFIED", "INVALID", "UNAVAILABLE"})

Probe = tuple[str, str | None, dict[str, object]]


def _unavailable(reason: str = "DEPENDENCY_UNAVAILABLE") -> Probe:
    return "UNAVAILABLE", f"{reason}:{ENTRY}", {"source": D_IDENTITY_SOURCE}


class DIdentityProbe:
    def __init__(self, bound: object | None) -> None:
        self._bound = bound

    def __call__(self, tenant_id: str, principal_id: str) -> Probe:
        tenant, principal = _uuid4(tenant_id), _uuid4(principal_id)
        method = getattr(self._bound, "verify_identity", None)
        if tenant is None or principal is None or not callable(method):
            return _unavailable()
        try:
            result = method()
        except Exception:  # noqa: BLE001 -- a D failure is unavailable
            return _unavailable()
        decision = getattr(result, "decision", None)
        data_kind = getattr(result, "data_kind", None)
        if (
            decision not in _DECISIONS
            or data_kind not in ("SYNTHETIC", "NONE")
            or getattr(result, "runtime_authorization", None) is not False
        ):
            return _unavailable()
        ref: dict[str, object] = {
            "source": D_IDENTITY_SOURCE,
            "decision": decision,
            "data_kind": data_kind,
        }
        if decision == "UNAVAILABLE":
            return "UNAVAILABLE", f"DEPENDENCY_UNAVAILABLE:{ENTRY}", ref
        if decision == "INVALID":
            return "DEGRADED", f"IDENTITY_INVALID:{ENTRY}", ref
        context = getattr(result, "trusted_context", None)
        identity = getattr(context, "identity_revision", None)
        policy = getattr(context, "policy_revision", None)
        if (
            data_kind != "SYNTHETIC"
            or _uuid4(str(getattr(context, "tenant_id", ""))) != tenant
            or _uuid4(str(getattr(context, "principal_id", ""))) != principal
            or getattr(context, "revoked", None) is not False
            or type(identity) is not int
            or type(policy) is not int
        ):
            return "UNAVAILABLE", f"D_IDENTITY_SCOPE_MISMATCH:{ENTRY}", ref
        ref["identity_revision"] = identity
        ref["policy_revision"] = policy
        return "UP", None, ref
