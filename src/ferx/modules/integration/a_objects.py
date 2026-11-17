"""E consumer of A's approved read-only asset lookup (object reference + revision).

Input: A source 2babba72 (Gemini, APPROVED, main 27910043), admitted to Bot as a
verified read-only input (VERIFIED-PEER-INPUTS-20261009). E imports no A code;
everything here is structural. A is an original-M1 fixture/read-only capability
(no database): it never authorizes an E write, never replaces the D grant check
or the C claim fence, and is not a real external action.

When an ``AObjectRevisionPort`` is injected, an E write/dry-run object reference
must be ``a.asset:<uuidv4>``; the current revision is A's asset revision
(``a-r<n>``) instead of the synthetic adapter's. Without a port the product
path is unchanged (GAP-E-A-01 default).
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass

A_OBJECT_PREFIX = "a.asset:"
_UUID4 = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$"
)

A_OK = "A_OBJECT_OK"
A_REF_INVALID = "A_REF_INVALID"
A_NOT_VISIBLE = "A_OBJECT_NOT_VISIBLE"
A_DENIED = "A_PERMISSION_DENIED"
A_UNAVAILABLE = "A_DEPENDENCY_UNAVAILABLE"


@dataclass(frozen=True, slots=True)
class AObject:
    code: str
    asset_id: str | None = None
    revision: str | None = None


def a_object_ref(asset_id: str) -> str:
    return f"{A_OBJECT_PREFIX}{asset_id}"


def a_revision(revision: int) -> str:
    return f"a-r{revision}"


def _asset_id(object_ref: object) -> str | None:
    if type(object_ref) is not str or not object_ref.startswith(A_OBJECT_PREFIX):
        return None
    candidate = object_ref[len(A_OBJECT_PREFIX) :]
    return candidate if _UUID4.fullmatch(candidate) else None


class AObjectRevisionPort:
    """Wrap A ``DataModuleService.get_asset(enterprise_id, asset_id, context)``.

    ``context_factory(tenant_id, principal_id)`` builds A's TrustedContext; it
    is supplied by the composition root (E does not construct A types). Every
    failure is closed: A's RESOURCE_NOT_VISIBLE stays concealed, DENY is
    PERMISSION_DENIED, and anything else (missing port, exception, malformed
    record, tenant mismatch) is DEPENDENCY_UNAVAILABLE / NOT_VISIBLE.
    """

    def __init__(
        self,
        reader: object | None,
        context_factory: Callable[[str, str], object] | None,
    ) -> None:
        self._reader = reader
        self._context = context_factory

    def available(self) -> bool:
        return callable(getattr(self._reader, "get_asset", None)) and callable(
            self._context
        )

    def resolve(self, tenant_id: str, principal_id: str, object_ref: str) -> AObject:
        asset_id = _asset_id(object_ref)
        if asset_id is None:
            return AObject(A_REF_INVALID)
        method = getattr(self._reader, "get_asset", None)
        if not callable(method) or not callable(self._context):
            return AObject(A_UNAVAILABLE)
        try:
            context = self._context(tenant_id, principal_id)
            found = method(tenant_id, asset_id, context)
        except Exception:  # noqa: BLE001 -- an A failure is never a revision
            return AObject(A_UNAVAILABLE)
        if not isinstance(found, tuple) or len(found) != 2:
            return AObject(A_UNAVAILABLE)
        record, error = found
        if error is not None:
            code = str(getattr(error, "code", ""))
            if code == "RESOURCE_NOT_VISIBLE":
                return AObject(A_NOT_VISIBLE)
            if code == "PERMISSION_DENIED":
                return AObject(A_DENIED)
            return AObject(A_UNAVAILABLE)
        revision = getattr(record, "revision", None)
        if (
            record is None
            or getattr(record, "asset_id", None) != asset_id
            or getattr(record, "tenant_id", None) != tenant_id
            or type(revision) is not int
            or revision < 1
        ):
            return AObject(A_NOT_VISIBLE)
        return AObject(A_OK, asset_id, a_revision(revision))
