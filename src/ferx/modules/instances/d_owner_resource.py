"""L owner-side resource port for the D policy source (D c765 vocabulary).

D ``RepositoryPolicySource`` asks the owning module to ``resolve`` a
``ResourceRef`` it is about to authorize, and D ``ConsumerPorts`` asks it to
``resolve_reference`` the caller's string reference. For L both name the
tenant profile namespace: object_type ``instance_profile``, object_id = tenant
UUID, namespace metadata revision 1 (not the profile CAS revision), visible
fields = the D vocabulary L field set. The namespace exists for an admitted
tenant independently of a profile row (first publish binds); an unreadable L
store is no binding, so D answers DENY/UNAVAILABLE, never ALLOW.

New file so the COMMON 63a7 pins of the ten existing L sources stay exact.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping

from ferx.modules.instances.consumer_bridge import (
    L_PROFILE_FIELDS,
    PROFILE_OBJECT_TYPE,
    PROFILE_RESOURCE_PREFIX,
    LProfileResolver,
    _uuid4,
)


def _field(reference: object, name: str) -> object:
    if isinstance(reference, Mapping):
        return reference.get(name)
    return getattr(reference, name, None)


class LProfilePolicyResource:
    """``resolve`` + ``resolve_reference`` for ``instance_profile`` namespaces."""

    def __init__(self, current_reference: Callable[[str], object]) -> None:
        self._resolver = LProfileResolver(current_reference)

    def resolve_reference(
        self, tenant_id: object, context: object, resource_ref: str
    ) -> dict[str, object] | None:
        return self._resolver.resolve_reference(tenant_id, context, resource_ref)

    def resolve(self, tenant_id: object, reference: object) -> dict[str, object] | None:
        tenant = _uuid4(tenant_id)
        if tenant is None or _field(reference, "object_type") != PROFILE_OBJECT_TYPE:
            return None
        if _uuid4(_field(reference, "object_id")) != tenant:
            return None
        binding = self._resolver.resolve_reference(
            tenant, None, PROFILE_RESOURCE_PREFIX + tenant
        )
        if binding is None:
            return None
        return {
            "resource_ref": {"object_type": PROFILE_OBJECT_TYPE, "object_id": tenant},
            "owner_tenant_id": tenant,
            "owner_department_id": None,
            "resource_revision": binding["resource_revision"],
            "visible": True,
            "visible_fields": L_PROFILE_FIELDS,
        }
