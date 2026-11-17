"""P1-J-M3-01 J-04: read L's current profile revision (fail closed).

J consumes L's public ``instances.service.get_instance_profile`` result
(``GetResult.profile`` -> ``ProfileView.revision``). J builds the L trusted
context only from J's own D-verified ``TrustedContext`` plus a server-side
read authority; it never forwards a caller ``tenant_claim``/``profile_id`` or a
caller ``read_permitted`` flag. Missing/malformed/raising/changed revision is
``UNAVAILABLE``; a missing profile is ``NO_PROFILE`` and never revision 0.
Real D/G/L assembly stays with COMMON (NOT_RUN here).
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum
from typing import Any

from ferx.modules.departments.types import TrustedContext
from ferx.modules.instances import service as l_service

_DENIED_CODES = frozenset(
    {"UNAUTHENTICATED", "PERMISSION_DENIED", "TENANT_FORBIDDEN", "VALIDATION_FAILED"}
)
_MAX_ID = 128


class LRevisionStatus(str, Enum):
    CURRENT = "CURRENT"
    NO_PROFILE = "NO_PROFILE"
    DENIED = "DENIED"
    MODULE_DISABLED = "MODULE_DISABLED"
    UNAVAILABLE = "UNAVAILABLE"


@dataclass(frozen=True)
class LRevisionRead:
    status: LRevisionStatus
    profile_id: str | None = None
    revision: int | None = None
    revision_kind: str = "L_PROFILE_REVISION"


def _plain(status: LRevisionStatus) -> LRevisionRead:
    return LRevisionRead(status=status)


def _text(value: object) -> str | None:
    if type(value) is not str or not value.strip() or len(value) > _MAX_ID:
        return None
    return value


class LCurrentRevisionAdapter:
    """J-owned read-only adapter over L's public get_instance_profile."""

    def __init__(
        self,
        *,
        repository: Any,
        configuration: Any,
        read_authority: Callable[[TrustedContext], object] | None,
        reader: Callable[..., Any] = l_service.get_instance_profile,
    ) -> None:
        self._repository = repository
        self._configuration = configuration
        self._authority = read_authority
        self._reader = reader

    def read_current(self, context: TrustedContext | None) -> LRevisionRead:
        try:
            if (
                type(context) is not TrustedContext
                or context.is_authenticated is not True
            ):
                return _plain(LRevisionStatus.DENIED)
            tenant_id = _text(context.tenant_id)
            caller_id = _text(context.principal_id)
            if tenant_id is None or caller_id is None:
                return _plain(LRevisionStatus.DENIED)
            if self._authority is None:
                return _plain(LRevisionStatus.UNAVAILABLE)
            permitted = self._authority(context)
            if type(permitted) is not bool or permitted is not True:
                return _plain(LRevisionStatus.DENIED)
            l_ctx = l_service.TrustedContext(
                tenant_id=tenant_id, caller_id=caller_id, read_permitted=True
            )
            result = self._reader(
                l_ctx,
                repository=self._repository,
                configuration=self._configuration,
            )
            code = result.code
            profile = result.profile
            if type(code) is not str:
                return _plain(LRevisionStatus.UNAVAILABLE)
            if code == "NO_PROFILE" and profile is None:
                return _plain(LRevisionStatus.NO_PROFILE)
            if code in _DENIED_CODES and profile is None:
                return _plain(LRevisionStatus.DENIED)
            if code == "MODULE_DISABLED" and profile is None:
                return _plain(LRevisionStatus.MODULE_DISABLED)
            if code != "PROFILE" or profile is None:
                return _plain(LRevisionStatus.UNAVAILABLE)
            p_tenant = profile.tenant_id
            p_id = _text(profile.profile_id)
            revision = profile.revision
        except Exception:  # noqa: BLE001 -- any L failure is UNAVAILABLE
            return _plain(LRevisionStatus.UNAVAILABLE)
        if p_tenant != tenant_id or p_id is None:
            return _plain(LRevisionStatus.UNAVAILABLE)
        if type(revision) is not int or revision < 1:
            return _plain(LRevisionStatus.UNAVAILABLE)
        return LRevisionRead(
            status=LRevisionStatus.CURRENT, profile_id=p_id, revision=revision
        )

    def confirm_unchanged(
        self, context: TrustedContext | None, expected: LRevisionRead
    ) -> LRevisionRead:
        """Re-read now; any drift from ``expected`` (or non-CURRENT) fails closed."""
        if (
            type(expected) is not LRevisionRead
            or expected.status is not LRevisionStatus.CURRENT
        ):
            return _plain(LRevisionStatus.UNAVAILABLE)
        now = self.read_current(context)
        if now.status is not LRevisionStatus.CURRENT:
            return now
        if now.profile_id != expected.profile_id or now.revision != expected.revision:
            return _plain(LRevisionStatus.UNAVAILABLE)
        return now
