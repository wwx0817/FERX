"""L-M2 offline boundary cases (grok-bot/e6). Fixture doubles only; not real PG."""

from dataclasses import replace

import pytest

from ferx.modules.instances.service import (
    MODULES,
    ProfileDraft,
    ProfileView,
    PublishResult,
    Route,
    get_instance_profile,
    preview_instance_profile,
    unseeded_examples,
)
from tests.modules.instances.test_l_m1_gk03 import (
    FixtureG,
    FixtureRepo,
    _publish,
    _trusted,
)

A, B = unseeded_examples()


class Resolver:
    def __init__(self, known: set[str], up: bool = True) -> None:
        self.known = known
        self.up = up

    def available(self) -> bool:
        return self.up

    def resolves(self, ref: str) -> object:
        return ref in self.known


def _created(
    repo: FixtureRepo, gate: FixtureG, draft: ProfileDraft = A, key: str = "k-create"
) -> PublishResult:
    out = _publish(repo, gate, draft, request_key=key)
    assert out.code == "SIMULATED_COMMIT"
    return out


# CONFIG
@pytest.mark.parametrize("draft", [A, B])
def test_m2_config_missing_module_rejected(draft: ProfileDraft) -> None:
    bad = replace(draft, module_selection=draft.module_selection[1:])
    repo, gate = FixtureRepo(), FixtureG()
    assert _publish(repo, gate, bad).code == "CONFIG_MISSING"
    assert repo.writes == 0


@pytest.mark.parametrize("enabled", [False, None, "true", 1])
def test_m2_config_default_deny(enabled: object) -> None:
    repo = FixtureRepo()
    out = _publish(repo, FixtureG(enabled), A)
    assert out.code in {"MODULE_DISABLED", "DEPENDENCY_UNAVAILABLE"}
    assert repo.writes == 0 and out.published_success is False


def test_m2_config_illegal_selection_value() -> None:
    sel = tuple((k, "MAYBE" if k == "A" else v) for k, v in A.module_selection)
    assert (
        _publish(FixtureRepo(), FixtureG(), replace(A, module_selection=sel)).code
        == "VALIDATION_FAILED"
    )
    assert len(MODULES) == 12


# REFERENCE
def test_m2_reference_wrong_tenant_draft() -> None:
    out = _publish(FixtureRepo(), FixtureG(), B, trusted=_trusted(A.tenant_id))
    assert out.code == "TENANT_FORBIDDEN" and out.revision_unchanged_claimed is False


def test_m2_reference_assigned_principal_must_resolve() -> None:
    route = Route("route_x", "owner", "principal_unknown", None, "ASSIGNED")
    d = replace(A, responsibility_routes=(route,))
    out = _publish(FixtureRepo(), FixtureG(), d, principal_resolver=Resolver({"p_ok"}))
    assert out.code == "REFERENCE_INVALID"


def test_m2_reference_post_unavailable_is_not_success() -> None:
    route = Route("route_x", "owner", None, "post_1", "PENDING_ASSIGNMENT")
    d = replace(A, responsibility_routes=(route,))
    assert (
        _publish(
            FixtureRepo(), FixtureG(), d, post_resolver=Resolver(set(), up=False)
        ).code
        == "DEPENDENCY_UNAVAILABLE"
    )
    assert (
        _publish(FixtureRepo(), FixtureG(), d, post_resolver=Resolver({"post_2"})).code
        == "REFERENCE_INVALID"
    )


def test_m2_reference_duplicate_route_and_term_ids() -> None:
    r = A.responsibility_routes[0]
    t = A.term_examples[0]
    for d in (
        replace(A, responsibility_routes=(r, r)),
        replace(A, term_examples=(t, t)),
    ):
        res = preview_instance_profile(
            _trusted(A.tenant_id), d, configuration=FixtureG()
        )
        assert res.code == "VALIDATION_FAILED" and res.accepted is False


def test_m2_reference_foreign_profile_id_read_hidden() -> None:
    repo, gate = FixtureRepo(), FixtureG()
    b = _created(repo, gate, B, "kb")
    got = get_instance_profile(
        _trusted(A.tenant_id),
        repository=repo,
        configuration=gate,
        profile_id=_v(b.profile).profile_id,
    )
    assert got.code == "TENANT_FORBIDDEN" and got.profile is None


# VERSION
def test_m2_version_cas_and_immutable() -> None:
    repo, gate = FixtureRepo(), FixtureG()
    v1 = _v(_created(repo, gate).profile)
    upd = replace(A, profile_id=v1.profile_id, revision=1, display_name="renamed")
    ok = _publish(repo, gate, upd, request_key="k2", create=False, expected_revision=1)
    assert _v(ok.profile).revision == 2 and v1.display_name == A.display_name
    stale = _publish(
        repo, gate, upd, request_key="k3", create=False, expected_revision=1
    )
    assert stale.code == "STALE_REVISION" and stale.revision_unchanged_claimed
    with pytest.raises(AttributeError):
        _v(ok.profile).revision = 9  # type: ignore[misc,unused-ignore]


def test_m2_version_failed_conversion_keeps_revision() -> None:
    repo, gate = FixtureRepo(), FixtureG()
    v1 = _v(_created(repo, gate).profile)
    bad = replace(A, profile_id=v1.profile_id, revision=1, mode="UNKNOWN_MODE")
    out = _publish(repo, gate, bad, request_key="k2", create=False, expected_revision=1)
    assert out.code == "VALIDATION_FAILED"
    stored = repo.load(A.tenant_id)
    assert stored is not None and stored.view == v1 and repo.writes == 1


# PUBLISH
def test_m2_publish_replay_and_conflict_no_duplicate() -> None:
    repo, gate = FixtureRepo(), FixtureG()
    first = _created(repo, gate)
    again = _publish(repo, gate, A, request_key="k-create")
    assert again.code == "SIMULATED_COMMIT" and again.new_revision_created is False
    assert again.profile == first.profile and repo.writes == 1 and len(gate.refs) == 1
    other = replace(A, display_name="different")
    assert (
        _publish(repo, gate, other, request_key="k-create").code
        == "IDEMPOTENCY_CONFLICT"
    )
    assert _publish(repo, gate, A, request_key="k-other").code == "TARGET_EXISTS"
    assert repo.writes == 1


def test_m2_publish_missing_approval_rejected() -> None:
    repo = FixtureRepo()
    assert _publish(repo, FixtureG(), A, approval_ref=" ").code == "APPROVAL_REJECTED"
    assert repo.writes == 0


# TENANT
def test_m2_tenant_two_instances_isolated() -> None:
    repo, gate = FixtureRepo(), FixtureG()
    _created(repo, gate, A, "same-key")
    _created(repo, gate, B, "same-key")
    ga = get_instance_profile(
        _trusted(A.tenant_id), repository=repo, configuration=gate
    )
    gb = get_instance_profile(
        _trusted(B.tenant_id), repository=repo, configuration=gate
    )
    assert (
        _v(ga.profile).tenant_id == A.tenant_id
        and _v(gb.profile).tenant_id == B.tenant_id
    )
    assert (
        _v(ga.profile).terms != _v(gb.profile).terms
        and _v(ga.profile).routes != _v(gb.profile).routes
    )
    claim = get_instance_profile(
        _trusted(A.tenant_id),
        repository=repo,
        configuration=gate,
        tenant_claim=B.tenant_id,
    )
    assert claim.code == "TENANT_FORBIDDEN" and claim.profile is None


# RECOVERY
def test_m2_recovery_unknown_does_not_resend() -> None:
    repo, gate = FixtureRepo(), FixtureG()
    out = _publish(repo, gate, A, commit_evidence=None)
    assert (
        out.code == "OUTCOME_UNKNOWN"
        and repo.writes == 0
        and out.request_key == "key-1"
    )
    repo.confirm_absence = False
    assert _publish(repo, gate, A).code == "NO_RECORD_YET" and repo.writes == 0


def test_m2_recovery_pending_key_kept() -> None:
    repo, gate = FixtureRepo(), FixtureG()
    first = _created(repo, gate)
    rec = repo.keys[(A.tenant_id, "k-create")]
    repo.keys[(A.tenant_id, "k-create")] = replace(rec, state="PENDING")
    assert _publish(repo, gate, A, request_key="k-create").code == "OUTCOME_PENDING"
    repo.keys[(A.tenant_id, "k-create")] = rec
    assert (
        _v(_publish(repo, gate, A, request_key="k-create").profile).profile_id
        == _v(first.profile).profile_id
    )


def _v(value: object) -> ProfileView:
    assert isinstance(value, ProfileView)
    return value
