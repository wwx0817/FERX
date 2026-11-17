"""Instance profiles for module L.

Product ports do not store rows unless a runtime URL is set and the proposed
tables are installed. SIMULATED_FIXTURE is a local algorithm label, not a C
claim, a D audit, a G sign-off, or a process restart. The runtime store does
not insert that label.
"""

import hashlib
import json
import re
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol, cast

MODULES: tuple[str, ...] = (
    "A",
    "B",
    "C",
    "D",
    "E",
    "F",
    "G",
    "H",
    "I",
    "J",
    "K",
    "L",
)
_SELECTED_A = frozenset({"A", "C", "D", "E", "F", "G", "J", "L"})
_SELECTED_B = frozenset({"A", "C", "D", "E", "F", "G", "L"})
_PROFILE_KEYS = frozenset(
    {
        "tenant_id",
        "profile_id",
        "revision",
        "deployment_class",
        "data_origin",
        "display_name",
        "mode",
        "module_selection",
        "responsibility_routes",
        "term_examples",
    }
)
_FORBIDDEN = frozenset(
    {"password", "token", "secret", "connection_string", "credential"}
)
_ROUTE_KEYS = frozenset(
    {"route_id", "subject_kind", "principal_ref", "post_ref", "status"}
)
_TERM_KEYS = frozenset(
    {"term_id", "source_label", "example_text", "confirmation", "data_origin"}
)
_TOKEN = re.compile(r"[a-z0-9_]{1,64}")
_PROFILE_ORIGINS = frozenset(
    {"SYNTHETIC", "PUBLIC_REFERENCE", "ENTERPRISE_SUPPLIED_UNVERIFIED"}
)
_TERM_ORIGINS = frozenset({"SYNTHETIC", "PUBLIC_REFERENCE"})
_ROUTE_STATUS = frozenset({"ASSIGNED", "PENDING_ASSIGNMENT", "REFERENCE_UNCONFIRMED"})


class _AbsentType:
    pass


ABSENT = _AbsentType()


@dataclass(frozen=True, slots=True)
class TrustedContext:
    tenant_id: str
    caller_id: str
    read_permitted: object = False
    preview_permitted: object = False
    publish_permitted: object = False


@dataclass(frozen=True, slots=True)
class Route:
    route_id: str
    subject_kind: str
    principal_ref: str | None
    post_ref: str | None
    status: str


@dataclass(frozen=True, slots=True)
class TermExample:
    term_id: str
    source_label: str
    example_text: str
    confirmation: str
    data_origin: str


@dataclass(frozen=True, slots=True)
class ProfileDraft:
    tenant_id: str
    profile_id: str | None
    revision: int | None
    deployment_class: str
    data_origin: str
    display_name: str
    mode: str
    module_selection: tuple[tuple[str, str], ...]
    responsibility_routes: tuple[Route, ...]
    term_examples: tuple[TermExample, ...]


@dataclass(frozen=True, slots=True)
class ProfileView:
    tenant_id: str
    profile_id: str
    revision: int
    deployment_class: str
    data_origin: str
    display_name: str
    mode: str
    module_selection: tuple[tuple[str, str], ...]
    routes: tuple[Route, ...]
    terms: tuple[TermExample, ...]
    effective_enablement: str


@dataclass(frozen=True, slots=True)
class StoredProfile:
    view: ProfileView
    payload_hash: str
    canonical_sha256: str


@dataclass(frozen=True, slots=True)
class KeyRecord:
    request_key: str
    payload_hash: str
    state: str
    canonical_sha256: str
    profile: ProfileView
    simulated_approval_marks: int


@dataclass(frozen=True, slots=True)
class GetResult:
    code: str
    profile: ProfileView | None


@dataclass(frozen=True, slots=True)
class PreviewResult:
    code: str
    accepted: bool
    side_effect: str
    revision_assigned: int | None
    approval_consumed: bool


@dataclass(frozen=True, slots=True)
class PublishResult:
    code: str
    request_key: str
    profile: ProfileView | None
    canonical_sha256: str | None
    published_success: bool
    # True only when this refusal left an existing revision in place:
    # stale, target exists, idempotency conflict, or a validation miss
    # after the request was otherwise bound. False when no claim is made:
    # unauthenticated, missing dependency, unknown outcome, permission
    # denial, or TENANT_FORBIDDEN. False is not a statement that it changed.
    revision_unchanged_claimed: bool
    new_revision_created: bool
    c_approval_consumed: bool
    simulated_approval_marks: int
    stored_in_product: bool
    body_given_to_g: bool
    broadcast: bool
    recipients: tuple[str, ...]
    real_commit: bool


@dataclass(frozen=True, slots=True)
class ReloadResult:
    code: str
    real_process_restart: bool
    tenants: tuple[str, ...]


class ProfileRepository(Protocol):
    def available(self) -> bool: ...

    def load(self, tenant_id: str) -> StoredProfile | None: ...

    def lookup_key(self, tenant_id: str, request_key: str) -> KeyRecord | None: ...

    def absence_confirmed(self, tenant_id: str, request_key: str) -> bool: ...

    def commit_simulated(
        self, tenant_id: str, stored: StoredProfile, record: KeyRecord
    ) -> bool: ...

    def tenant_ids(self) -> tuple[str, ...]: ...


class ConfigurationPort(Protocol):
    def available(self) -> bool: ...

    def module_enabled(self) -> object: ...

    def remember_reference(
        self, tenant_id: str, profile_id: str, revision: int
    ) -> None: ...


class ReferencePort(Protocol):
    def available(self) -> bool: ...

    def resolves(self, ref: str) -> object: ...


class UnavailableRepository:
    """Product profile port. Offline admission has no live store."""

    def available(self) -> bool:
        return False

    def load(self, tenant_id: str) -> StoredProfile | None:
        del tenant_id
        return None

    def lookup_key(self, tenant_id: str, request_key: str) -> KeyRecord | None:
        del tenant_id, request_key
        return None

    def absence_confirmed(self, tenant_id: str, request_key: str) -> bool:
        del tenant_id, request_key
        return False

    def commit_simulated(
        self, tenant_id: str, stored: StoredProfile, record: KeyRecord
    ) -> bool:
        del tenant_id, stored, record
        return False

    def tenant_ids(self) -> tuple[str, ...]:
        return ()


class UnavailableConfigurationPort:
    """Product G port. It cannot answer and it keeps no profile body."""

    def available(self) -> bool:
        return False

    def module_enabled(self) -> object:
        return None

    def remember_reference(
        self, tenant_id: str, profile_id: str, revision: int
    ) -> None:
        del tenant_id, profile_id, revision


def product_repository() -> ProfileRepository:
    from ferx.modules.instances.runtime_store import (
        RuntimeProfileRepository,
        runtime_database_url,
    )

    url = runtime_database_url()
    if url is None:
        return UnavailableRepository()
    return RuntimeProfileRepository(url)


def product_configuration() -> ConfigurationPort:
    return UnavailableConfigurationPort()


def profiles_are_seeded() -> bool:
    return False


def loaded_before_publish() -> bool:
    return False


def _selection(selected: frozenset[str]) -> tuple[tuple[str, str], ...]:
    return tuple(
        (name, "SELECTED" if name in selected else "NOT_SELECTED") for name in MODULES
    )


def _route(status: str, principal_ref: str | None) -> Route:
    return Route("instance_admin", "instance_profile", principal_ref, None, status)


def _term(term_id: str, label: str, text: str, origin: str) -> TermExample:
    return TermExample(term_id, label, text, "EXAMPLE_UNCONFIRMED", origin)


def unseeded_examples() -> tuple[ProfileDraft, ProfileDraft]:
    """Contract shapes. Calling this does not load a row."""

    first = ProfileDraft(
        "tenant_synthetic_a",
        None,
        None,
        "SYNTHETIC_DEV",
        "SYNTHETIC",
        "synthetic-enterprise-a",
        "AGENT_PLACEHOLDER",
        _selection(_SELECTED_A),
        (_route("PENDING_ASSIGNMENT", None),),
        (
            _term(
                "sample_term_a", "synthetic-label", "synthetic-term-alpha", "SYNTHETIC"
            ),
        ),
    )
    second = ProfileDraft(
        "tenant_synthetic_b",
        None,
        None,
        "SYNTHETIC_DEV",
        "SYNTHETIC",
        "synthetic-enterprise-b",
        "BOT_PLACEHOLDER",
        _selection(_SELECTED_B),
        (_route("REFERENCE_UNCONFIRMED", "principal_synthetic_b"),),
        (
            _term(
                "sample_term_b",
                "public-marker-label",
                "public-reference-marker",
                "PUBLIC_REFERENCE",
            ),
        ),
    )
    return first, second


def draft_from_view(view: ProfileView) -> ProfileDraft:
    return ProfileDraft(
        view.tenant_id,
        view.profile_id,
        view.revision,
        view.deployment_class,
        view.data_origin,
        view.display_name,
        view.mode,
        view.module_selection,
        view.routes,
        view.terms,
    )


def selected_modules(draft: ProfileDraft) -> tuple[str, ...]:
    return tuple(name for name, value in draft.module_selection if value == "SELECTED")


def _context_code(trusted: TrustedContext | None) -> str | None:
    if trusted is None:
        return "UNAUTHENTICATED"
    if not isinstance(trusted.tenant_id, str) or trusted.tenant_id.strip() == "":
        return "UNAUTHENTICATED"
    if not isinstance(trusted.caller_id, str) or trusted.caller_id.strip() == "":
        return "UNAUTHENTICATED"
    return None


def _tenant(
    trusted: TrustedContext, tenant_claim: object
) -> tuple[str | None, str | None]:
    if tenant_claim is ABSENT:
        return trusted.tenant_id, None
    if not isinstance(tenant_claim, str) or tenant_claim.strip() == "":
        return None, "VALIDATION_FAILED"
    if tenant_claim != trusted.tenant_id:
        return None, "TENANT_FORBIDDEN"
    return tenant_claim, None


def _permission(value: object) -> str | None:
    if type(value) is not bool or value is not True:
        return "PERMISSION_DENIED"
    return None


def _module(configuration: ConfigurationPort | None) -> str | None:
    if configuration is None or not configuration.available():
        return "DEPENDENCY_UNAVAILABLE"
    enabled = configuration.module_enabled()
    if enabled is False:
        return "MODULE_DISABLED"
    if enabled is not True:
        return "DEPENDENCY_UNAVAILABLE"
    return None


def _preview(code: str, *, accepted: bool = False) -> PreviewResult:
    return PreviewResult(code, accepted, "NONE", None, False)


def _hidden(
    code: str, request_key: str = "", *, unchanged: bool = False, marks: int = 0
) -> PublishResult:
    return PublishResult(
        code,
        request_key,
        None,
        None,
        False,
        unchanged,
        False,
        False,
        marks,
        False,
        False,
        False,
        (),
        False,
    )


def _items(value: object) -> tuple[tuple[object, object], ...] | None:
    if not isinstance(value, dict):
        return None
    raw = cast(dict[object, object], value)
    return tuple(raw.items())


def _as_str(value: object) -> str | None:
    if isinstance(value, str):
        return value
    return None


def _optional_text(value: object, limit: int) -> tuple[str | None, str | None]:
    if value is None:
        return None, None
    if not isinstance(value, str) or value == "" or len(value) > limit:
        return None, "VALIDATION_FAILED"
    return value, None


def _required_text(value: object, limit: int, *, token: bool = False) -> str | None:
    if not isinstance(value, str) or value == "" or len(value) > limit:
        return None
    if token and _TOKEN.fullmatch(value) is None:
        return None
    return value


def _module_pairs(value: object) -> tuple[tuple[str, str], ...] | str:
    rows = _items(value)
    if rows is None:
        return "VALIDATION_FAILED"
    pairs: list[tuple[str, str]] = []
    for key, item in rows:
        if (
            not isinstance(key, str)
            or key not in MODULES
            or key.casefold() in _FORBIDDEN
        ):
            return "UNKNOWN_FIELD"
        if not isinstance(item, str):
            return "VALIDATION_FAILED"
        pairs.append((key, item))
    return tuple(pairs)


def _route_from_mapping(value: object) -> tuple[Route | None, str | None]:
    if isinstance(value, Route):
        return value, None
    rows = _items(value)
    if rows is None:
        return None, "VALIDATION_FAILED"
    found: dict[str, object] = {}
    for key, item in rows:
        if (
            not isinstance(key, str)
            or key not in _ROUTE_KEYS
            or key.casefold() in _FORBIDDEN
        ):
            return None, "UNKNOWN_FIELD"
        found[key] = item
    if set(found) != _ROUTE_KEYS:
        return None, "VALIDATION_FAILED"
    route_id = _required_text(found["route_id"], 64, token=True)
    subject = _required_text(found["subject_kind"], 64, token=True)
    status = found["status"]
    if route_id is None or subject is None or not isinstance(status, str):
        return None, "VALIDATION_FAILED"
    if status not in _ROUTE_STATUS:
        return None, "VALIDATION_FAILED"
    principal, principal_error = _optional_text(found["principal_ref"], 128)
    post_ref, post_error = _optional_text(found["post_ref"], 128)
    if principal_error is not None or post_error is not None:
        return None, "VALIDATION_FAILED"
    return Route(route_id, subject, principal, post_ref, status), None


def _term_from_mapping(value: object) -> tuple[TermExample | None, str | None]:
    if isinstance(value, TermExample):
        return value, None
    rows = _items(value)
    if rows is None:
        return None, "VALIDATION_FAILED"
    found: dict[str, object] = {}
    for key, item in rows:
        if (
            not isinstance(key, str)
            or key not in _TERM_KEYS
            or key.casefold() in _FORBIDDEN
        ):
            return None, "UNKNOWN_FIELD"
        found[key] = item
    if set(found) != _TERM_KEYS:
        return None, "VALIDATION_FAILED"
    term_id = _required_text(found["term_id"], 64, token=True)
    label = _required_text(found["source_label"], 80)
    text = _required_text(found["example_text"], 200)
    confirmation = found["confirmation"]
    origin = found["data_origin"]
    if (
        term_id is None
        or label is None
        or text is None
        or not isinstance(confirmation, str)
        or not isinstance(origin, str)
    ):
        return None, "VALIDATION_FAILED"
    return TermExample(term_id, label, text, confirmation, origin), None


def _routes(value: object) -> tuple[tuple[Route, ...] | None, str | None]:
    if not isinstance(value, (list, tuple)):
        return None, "VALIDATION_FAILED"
    rows = cast(list[object] | tuple[object, ...], value)
    built: list[Route] = []
    for item in rows:
        route, error = _route_from_mapping(item)
        if error is not None or route is None:
            return None, error or "VALIDATION_FAILED"
        built.append(route)
    return tuple(built), None


def _terms(value: object) -> tuple[tuple[TermExample, ...] | None, str | None]:
    if not isinstance(value, (list, tuple)):
        return None, "VALIDATION_FAILED"
    rows = cast(list[object] | tuple[object, ...], value)
    built: list[TermExample] = []
    for item in rows:
        term, error = _term_from_mapping(item)
        if error is not None or term is None:
            return None, error or "VALIDATION_FAILED"
        built.append(term)
    return tuple(built), None


def parse_profile(value: object) -> tuple[ProfileDraft | None, str | None]:
    """Build a draft. Unknown keys are refused before any digest."""

    if isinstance(value, ProfileDraft):
        return value, None
    rows = _items(value)
    if rows is None:
        return None, "VALIDATION_FAILED"
    found: dict[str, object] = {}
    for key, item in rows:
        if (
            not isinstance(key, str)
            or key not in _PROFILE_KEYS
            or key.casefold() in _FORBIDDEN
        ):
            return None, "UNKNOWN_FIELD"
        found[key] = item
    if set(found) != _PROFILE_KEYS:
        return None, "VALIDATION_FAILED"
    tenant_id = _as_str(found["tenant_id"])
    display_name = _as_str(found["display_name"])
    deployment = _as_str(found["deployment_class"])
    origin = _as_str(found["data_origin"])
    mode = _as_str(found["mode"])
    if None in {tenant_id, display_name, deployment, origin, mode}:
        return None, "VALIDATION_FAILED"
    profile_id, profile_error = _optional_text(found["profile_id"], 64)
    if profile_error is not None:
        return None, "VALIDATION_FAILED"
    raw_revision = found["revision"]
    if raw_revision is None:
        revision: int | None = None
    elif isinstance(raw_revision, int) and not isinstance(raw_revision, bool):
        revision = raw_revision
    else:
        return None, "VALIDATION_FAILED"
    pairs = _module_pairs(found["module_selection"])
    if isinstance(pairs, str):
        return None, pairs
    routes, route_error = _routes(found["responsibility_routes"])
    if route_error is not None or routes is None:
        return None, route_error or "VALIDATION_FAILED"
    terms, term_error = _terms(found["term_examples"])
    if term_error is not None or terms is None:
        return None, term_error or "VALIDATION_FAILED"
    if (
        tenant_id is None
        or display_name is None
        or deployment is None
        or origin is None
        or mode is None
    ):
        return None, "VALIDATION_FAILED"
    return (
        ProfileDraft(
            tenant_id,
            profile_id,
            revision,
            deployment,
            origin,
            display_name,
            mode,
            pairs,
            routes,
            terms,
        ),
        None,
    )


def _module_code(selection: tuple[tuple[str, str], ...]) -> str | None:
    keys = [key for key, _value in selection]
    if any(key not in MODULES for key in keys):
        return "UNKNOWN_FIELD"
    if len(keys) != len(set(keys)):
        return "VALIDATION_FAILED"
    if any(key not in keys for key in MODULES):
        return "CONFIG_MISSING"
    if any(value not in {"SELECTED", "NOT_SELECTED"} for _key, value in selection):
        return "VALIDATION_FAILED"
    return None


def _route_code(
    route: Route,
    principal_resolver: ReferencePort | None,
    post_resolver: ReferencePort | None,
) -> str | None:
    if (
        _TOKEN.fullmatch(route.route_id) is None
        or _TOKEN.fullmatch(route.subject_kind) is None
    ):
        return "VALIDATION_FAILED"
    if route.status not in _ROUTE_STATUS:
        return "VALIDATION_FAILED"
    if route.principal_ref is not None and (
        route.principal_ref == "" or len(route.principal_ref) > 128
    ):
        return "VALIDATION_FAILED"
    if route.post_ref is not None and (
        route.post_ref == "" or len(route.post_ref) > 128
    ):
        return "VALIDATION_FAILED"
    if route.status == "PENDING_ASSIGNMENT" and route.principal_ref is not None:
        return "VALIDATION_FAILED"
    if route.status == "ASSIGNED":
        principal = route.principal_ref
        if (
            principal is None
            or principal_resolver is None
            or not principal_resolver.available()
        ):
            return "REFERENCE_INVALID"
        if principal_resolver.resolves(principal) is not True:
            return "REFERENCE_INVALID"
    if route.post_ref is not None:
        if post_resolver is None or not post_resolver.available():
            return "DEPENDENCY_UNAVAILABLE"
        if post_resolver.resolves(route.post_ref) is not True:
            return "REFERENCE_INVALID"
    return None


def _term_code(term: TermExample) -> str | None:
    if _TOKEN.fullmatch(term.term_id) is None:
        return "VALIDATION_FAILED"
    if term.source_label == "" or len(term.source_label) > 80:
        return "VALIDATION_FAILED"
    if term.example_text == "" or len(term.example_text) > 200:
        return "VALIDATION_FAILED"
    if term.confirmation != "EXAMPLE_UNCONFIRMED":
        return "VALIDATION_FAILED"
    if term.data_origin not in _TERM_ORIGINS:
        return "VALIDATION_FAILED"
    return None


def _draft_code(
    draft: ProfileDraft,
    tenant_id: str,
    principal_resolver: ReferencePort | None,
    post_resolver: ReferencePort | None,
) -> str | None:
    if draft.tenant_id != tenant_id:
        return "TENANT_FORBIDDEN"
    if draft.deployment_class == "PRODUCTION_CANDIDATE":
        return "PRODUCTION_PROFILE_NOT_IN_P1"
    if draft.deployment_class != "SYNTHETIC_DEV":
        return "VALIDATION_FAILED"
    if draft.data_origin not in _PROFILE_ORIGINS:
        return "VALIDATION_FAILED"
    if draft.mode not in {"AGENT_PLACEHOLDER", "BOT_PLACEHOLDER"}:
        return "VALIDATION_FAILED"
    if draft.display_name == "" or len(draft.display_name) > 80:
        return "VALIDATION_FAILED"
    if isinstance(draft.revision, bool) or (
        draft.revision is not None and draft.revision < 1
    ):
        return "VALIDATION_FAILED"
    module_code = _module_code(draft.module_selection)
    if module_code is not None:
        return module_code
    # M2 REFERENCE: a route or term id names one entry; duplicates are refused.
    route_ids = [route.route_id for route in draft.responsibility_routes]
    if len(route_ids) != len(set(route_ids)):
        return "VALIDATION_FAILED"
    term_ids = [term.term_id for term in draft.term_examples]
    if len(term_ids) != len(set(term_ids)):
        return "VALIDATION_FAILED"
    for route in draft.responsibility_routes:
        route_code = _route_code(route, principal_resolver, post_resolver)
        if route_code is not None:
            return route_code
    for term in draft.term_examples:
        term_code = _term_code(term)
        if term_code is not None:
            return term_code
    return None


def _draft_json(draft: ProfileDraft) -> dict[str, object]:
    routes: list[dict[str, object]] = []
    for route in draft.responsibility_routes:
        routes.append(
            {
                "route_id": route.route_id,
                "subject_kind": route.subject_kind,
                "principal_ref": route.principal_ref,
                "post_ref": route.post_ref,
                "status": route.status,
            }
        )
    terms: list[dict[str, object]] = []
    for term in draft.term_examples:
        terms.append(
            {
                "term_id": term.term_id,
                "source_label": term.source_label,
                "example_text": term.example_text,
                "confirmation": term.confirmation,
                "data_origin": term.data_origin,
            }
        )
    return {
        "tenant_id": draft.tenant_id,
        "profile_id": draft.profile_id,
        "revision": draft.revision,
        "deployment_class": draft.deployment_class,
        "data_origin": draft.data_origin,
        "display_name": draft.display_name,
        "mode": draft.mode,
        "module_selection": dict(draft.module_selection),
        "responsibility_routes": routes,
        "term_examples": terms,
    }


def example_mapping(tenant_id: str) -> dict[str, object]:
    drafts = {item.tenant_id: item for item in unseeded_examples()}
    return _draft_json(drafts[tenant_id])


def _payload_hash(
    tenant_id: str, create: bool, expected_revision: int | None, draft: ProfileDraft
) -> str:
    body: dict[str, object] = {
        "tenant_id": tenant_id,
        "create": create,
        "expected_revision": expected_revision,
        "profile": _draft_json(draft),
    }
    raw = json.dumps(
        body, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _recipients(routes: tuple[Route, ...]) -> tuple[str, ...]:
    return tuple(
        route.principal_ref
        for route in routes
        if route.status == "ASSIGNED" and isinstance(route.principal_ref, str)
    )


def _view(draft: ProfileDraft, profile_id: str, revision: int) -> ProfileView:
    return ProfileView(
        draft.tenant_id,
        profile_id,
        revision,
        draft.deployment_class,
        draft.data_origin,
        draft.display_name,
        draft.mode,
        draft.module_selection,
        draft.responsibility_routes,
        draft.term_examples,
        "NOT_EVALUATED",
    )


def _new_profile_id(factory: Callable[[], str] | None) -> str | None:
    value = str(uuid.uuid4()) if factory is None else factory()
    try:
        parsed = uuid.UUID(value)
    except ValueError:
        return None
    if parsed.version != 4:
        return None
    return str(parsed)


def _replay(record: KeyRecord) -> PublishResult:
    return PublishResult(
        "SIMULATED_COMMIT",
        record.request_key,
        record.profile,
        record.canonical_sha256,
        False,
        False,
        False,
        False,
        record.simulated_approval_marks,
        False,
        False,
        False,
        _recipients(record.profile.routes),
        False,
    )


def get_instance_profile(
    trusted: TrustedContext | None,
    *,
    repository: ProfileRepository | None,
    configuration: ConfigurationPort | None,
    tenant_claim: object = ABSENT,
    profile_id: object = ABSENT,
) -> GetResult:
    """Read the trusted tenant only. A closed port is not an empty profile."""

    if _context_code(trusted) is not None or trusted is None:
        return GetResult("UNAUTHENTICATED", None)
    tenant_id, tenant_code = _tenant(trusted, tenant_claim)
    if tenant_code is not None or tenant_id is None:
        return GetResult(tenant_code or "VALIDATION_FAILED", None)
    requested: str | None = None
    if profile_id is not ABSENT:
        if not isinstance(profile_id, str) or profile_id.strip() == "":
            return GetResult("VALIDATION_FAILED", None)
        requested = profile_id
    permission = _permission(trusted.read_permitted)
    if permission is not None:
        return GetResult(permission, None)
    module_code = _module(configuration)
    if module_code is not None:
        return GetResult(module_code, None)
    if repository is None or not repository.available():
        return GetResult("DEPENDENCY_UNAVAILABLE", None)
    row = repository.load(tenant_id)
    if requested is not None and (row is None or row.view.profile_id != requested):
        return GetResult("TENANT_FORBIDDEN", None)
    if row is None:
        return GetResult("NO_PROFILE", None)
    return GetResult("PROFILE", row.view)


def preview_instance_profile(
    trusted: TrustedContext | None,
    profile: object,
    *,
    configuration: ConfigurationPort | None,
    tenant_claim: object = ABSENT,
    principal_resolver: ReferencePort | None = None,
    post_resolver: ReferencePort | None = None,
) -> PreviewResult:
    """Check a candidate. Preview assigns no revision and consumes no approval."""

    if _context_code(trusted) is not None or trusted is None:
        return _preview("UNAUTHENTICATED")
    tenant_id, tenant_code = _tenant(trusted, tenant_claim)
    if tenant_code is not None or tenant_id is None:
        return _preview(tenant_code or "VALIDATION_FAILED")
    permission = _permission(trusted.preview_permitted)
    if permission is not None:
        return _preview(permission)
    module_code = _module(configuration)
    if module_code is not None:
        return _preview(module_code)
    draft, parsed = parse_profile(profile)
    if parsed is not None or draft is None:
        return _preview(parsed or "VALIDATION_FAILED")
    draft_code = _draft_code(draft, tenant_id, principal_resolver, post_resolver)
    if draft_code is not None:
        return _preview(draft_code)
    return _preview("ACCEPTED", accepted=True)


def _request_key(value: object) -> tuple[str | None, str | None]:
    if not isinstance(value, str) or value.strip() == "":
        return None, "VALIDATION_FAILED"
    return value, None


def _create_flag(value: object) -> tuple[bool | None, str | None]:
    if isinstance(value, bool):
        return value, None
    return None, "VALIDATION_FAILED"


def _expected(value: object, create: bool) -> tuple[int | None, str | None]:
    if value is None and create:
        return None, None
    if (
        isinstance(value, int)
        and not isinstance(value, bool)
        and not create
        and value >= 1
    ):
        return value, None
    return None, "VALIDATION_FAILED"


def _approval(value: object) -> str | None:
    if not isinstance(value, str) or value.strip() == "":
        return "APPROVAL_REJECTED"
    return None


def publish_instance_profile(
    trusted: TrustedContext | None,
    profile: object,
    *,
    repository: ProfileRepository | None,
    configuration: ConfigurationPort | None,
    request_key: object,
    create: object,
    expected_revision: object,
    approval_ref: object,
    tenant_claim: object = ABSENT,
    commit_evidence: object = None,
    profile_id_factory: Callable[[], str] | None = None,
    principal_resolver: ReferencePort | None = None,
    post_resolver: ReferencePort | None = None,
) -> PublishResult:
    """Publish through L. Without admitted evidence the outcome stays unknown."""

    if _context_code(trusted) is not None or trusted is None:
        return _hidden("UNAUTHENTICATED")
    tenant_id, tenant_code = _tenant(trusted, tenant_claim)
    if tenant_code is not None or tenant_id is None:
        return _hidden(tenant_code or "VALIDATION_FAILED")
    permission = _permission(trusted.publish_permitted)
    if permission is not None:
        return _hidden(permission)
    module_code = _module(configuration)
    if module_code is not None:
        return _hidden(module_code)
    if repository is None or not repository.available():
        return _hidden("DEPENDENCY_UNAVAILABLE")
    key, key_code = _request_key(request_key)
    if key_code is not None or key is None:
        return _hidden(key_code or "VALIDATION_FAILED")
    creating, create_code = _create_flag(create)
    if create_code is not None or creating is None:
        return _hidden(create_code or "VALIDATION_FAILED", key, unchanged=True)
    expected, expected_code = _expected(expected_revision, creating)
    if expected_code is not None:
        return _hidden(expected_code, key, unchanged=True)
    draft, parsed = parse_profile(profile)
    if parsed is not None or draft is None:
        return _hidden(parsed or "VALIDATION_FAILED", key, unchanged=True)
    draft_code = _draft_code(draft, tenant_id, principal_resolver, post_resolver)
    if draft_code is not None:
        # Cross-tenant refusal must not claim the other enterprise revision.
        return _hidden(draft_code, key, unchanged=draft_code != "TENANT_FORBIDDEN")
    if creating and (
        draft.profile_id is not None
        or draft.revision is not None
        or expected is not None
    ):
        return _hidden("VALIDATION_FAILED", key, unchanged=True)
    if not creating and draft.revision != expected:
        return _hidden("VALIDATION_FAILED", key, unchanged=True)
    digest = _payload_hash(tenant_id, creating, expected, draft)
    existing = repository.lookup_key(tenant_id, key)
    if existing is not None:
        if existing.state == "PENDING":
            return _hidden("OUTCOME_PENDING", key)
        if existing.state != "SIMULATED_COMMIT":
            return _hidden("OUTCOME_UNKNOWN", key)
        if existing.payload_hash != digest:
            return _hidden("IDEMPOTENCY_CONFLICT", key, unchanged=True)
        return _replay(existing)
    if not repository.absence_confirmed(tenant_id, key):
        return _hidden("NO_RECORD_YET", key)
    if _approval(approval_ref) is not None:
        return _hidden("APPROVAL_REJECTED", key, unchanged=True)
    current = repository.load(tenant_id)
    if creating:
        if current is not None:
            return _hidden("TARGET_EXISTS", key, unchanged=True)
        profile_id: str | None = _new_profile_id(profile_id_factory)
        revision = 1
    else:
        if current is None:
            return _hidden("NO_PROFILE", key, unchanged=True)
        if expected is None or current.view.revision != expected:
            return _hidden("STALE_REVISION", key, unchanged=True)
        if draft.profile_id != current.view.profile_id:
            return _hidden("VALIDATION_FAILED", key, unchanged=True)
        profile_id = current.view.profile_id
        revision = expected + 1
    if profile_id is None:
        return _hidden("VALIDATION_FAILED", key, unchanged=True)
    view = _view(draft, profile_id, revision)
    if commit_evidence != "SIMULATED_FIXTURE":
        return _hidden("OUTCOME_UNKNOWN", key)
    record = KeyRecord(key, digest, "SIMULATED_COMMIT", digest, view, 1)
    if not repository.commit_simulated(
        tenant_id, StoredProfile(view, digest, digest), record
    ):
        return _hidden("OUTCOME_UNKNOWN", key)
    if configuration is not None:
        configuration.remember_reference(tenant_id, profile_id, revision)
    return PublishResult(
        "SIMULATED_COMMIT",
        key,
        view,
        digest,
        False,
        False,
        True,
        False,
        1,
        False,
        False,
        False,
        _recipients(view.routes),
        False,
    )


def reload_profiles(repository: ProfileRepository | None) -> ReloadResult:
    """Read the same port again. This is not a process restart."""

    if repository is None or not repository.available():
        return ReloadResult("DEPENDENCY_UNAVAILABLE", False, ())
    return ReloadResult("FIXTURE_RELOAD", False, repository.tenant_ids())
