"""GK-03 two synthetic enterprises and the denial matrix."""

import json
from dataclasses import replace
from pathlib import Path

import pytest

from ferx.modules.instances import service
from ferx.modules.instances.service import (
    KeyRecord,
    ProfileDraft,
    StoredProfile,
    TrustedContext,
    draft_from_view,
    example_mapping,
    get_instance_profile,
    loaded_before_publish,
    preview_instance_profile,
    product_configuration,
    product_repository,
    profiles_are_seeded,
    publish_instance_profile,
    reload_profiles,
    selected_modules,
    unseeded_examples,
)


class FixtureRepo:
    """Test double. This dict is not the product store."""

    def __init__(self) -> None:
        self.rows: dict[str, StoredProfile] = {}
        self.keys: dict[tuple[str, str], KeyRecord] = {}
        self.confirm_absence = True
        self.writes = 0

    def available(self) -> bool:
        return True

    def load(self, tenant_id: str) -> StoredProfile | None:
        return self.rows.get(tenant_id)

    def lookup_key(self, tenant_id: str, request_key: str) -> KeyRecord | None:
        return self.keys.get((tenant_id, request_key))

    def absence_confirmed(self, tenant_id: str, request_key: str) -> bool:
        del tenant_id, request_key
        return self.confirm_absence

    def commit_simulated(
        self, tenant_id: str, stored: StoredProfile, record: KeyRecord
    ) -> bool:
        if (tenant_id, record.request_key) in self.keys:
            return False
        self.rows[tenant_id] = stored
        self.keys[(tenant_id, record.request_key)] = record
        self.writes += 1
        return True

    def tenant_ids(self) -> tuple[str, ...]:
        return tuple(sorted(self.rows))


class FixtureG:
    """Fixture switch. A bool here is not a G sign-off."""

    def __init__(self, enabled: object = True) -> None:
        self.enabled = enabled
        self.refs: list[tuple[str, str, int]] = []

    def available(self) -> bool:
        return True

    def module_enabled(self) -> object:
        return self.enabled

    def remember_reference(
        self, tenant_id: str, profile_id: str, revision: int
    ) -> None:
        self.refs.append((tenant_id, profile_id, revision))


def _trusted(tenant: str, **kwargs: object) -> TrustedContext:
    values: dict[str, object] = {
        "tenant_id": tenant,
        "caller_id": "caller-1",
        "read_permitted": True,
        "preview_permitted": True,
        "publish_permitted": True,
    }
    values.update(kwargs)
    return TrustedContext(**values)  # type: ignore[arg-type]


def _publish(repo: FixtureRepo, gate: FixtureG, draft: ProfileDraft, **kwargs: object):
    values: dict[str, object] = {
        "trusted": _trusted(draft.tenant_id),
        "profile": draft,
        "repository": repo,
        "configuration": gate,
        "request_key": "key-1",
        "create": True,
        "expected_revision": None,
        "approval_ref": "c-1",
        "commit_evidence": "SIMULATED_FIXTURE",
    }
    values.update(kwargs)
    return publish_instance_profile(**values)  # type: ignore[arg-type]


@pytest.mark.parametrize("case", ["instances"], ids=["L-M1-INSTANCES"])
def test_l_m1_instances(case: str) -> None:
    assert case == "instances"
    assert profiles_are_seeded() is False
    assert loaded_before_publish() is False
    first, second = unseeded_examples()
    assert first.mode == "AGENT_PLACEHOLDER"
    assert second.mode == "BOT_PLACEHOLDER"
    assert "J" in selected_modules(first)
    assert "J" not in selected_modules(second)
    assert first.responsibility_routes[0].status == "PENDING_ASSIGNMENT"
    assert first.responsibility_routes[0].principal_ref is None
    assert second.responsibility_routes[0].status == "REFERENCE_UNCONFIRMED"
    assert second.responsibility_routes[0].principal_ref == "principal_synthetic_b"
    assert first.term_examples[0].data_origin == "SYNTHETIC"
    assert second.term_examples[0].data_origin == "PUBLIC_REFERENCE"
    assert len(first.module_selection) == 12
    assert len(second.module_selection) == 12
    repo = FixtureRepo()
    gate = FixtureG()
    empty = get_instance_profile(
        _trusted(first.tenant_id), repository=repo, configuration=gate
    )
    assert empty.code == "NO_PROFILE"
    assert empty.profile is None
    preview = preview_instance_profile(
        _trusted(first.tenant_id), first, configuration=gate
    )
    assert preview.code == "ACCEPTED"
    assert preview.accepted is True
    assert preview.side_effect == "NONE"
    assert preview.revision_assigned is None
    assert preview.approval_consumed is False
    assert repo.writes == 0
    assert (
        get_instance_profile(
            _trusted(first.tenant_id), repository=repo, configuration=gate
        ).code
        == "NO_PROFILE"
    )
    published_a = _publish(repo, gate, first, request_key="key-a")
    published_b = _publish(repo, gate, second, request_key="key-b")
    assert published_a.profile is not None
    assert published_b.profile is not None
    assert published_a.code == "SIMULATED_COMMIT"
    assert published_a.published_success is False
    assert published_a.real_commit is False
    assert published_a.stored_in_product is False
    assert published_a.body_given_to_g is False
    assert published_a.c_approval_consumed is False
    assert published_a.profile.revision == 1
    assert published_a.profile.effective_enablement == "NOT_EVALUATED"
    assert published_a.broadcast is False
    assert published_a.recipients == ()
    assert published_b.broadcast is False
    assert published_b.recipients == ()
    got_a = get_instance_profile(
        _trusted(first.tenant_id), repository=repo, configuration=gate
    )
    got_b = get_instance_profile(
        _trusted(second.tenant_id), repository=repo, configuration=gate
    )
    assert got_a.profile is not None
    assert got_b.profile is not None
    assert got_a.profile.mode == "AGENT_PLACEHOLDER"
    assert got_b.profile.mode == "BOT_PLACEHOLDER"
    assert "sample_term_b" not in repr(got_a.profile)
    assert "synthetic-enterprise-b" not in repr(got_a.profile)
    assert got_a.profile.routes[0].status == "PENDING_ASSIGNMENT"
    assert got_a.profile.routes[0].principal_ref is None
    assert got_b.profile.routes[0].principal_ref == "principal_synthetic_b"
    blob = repr(gate.refs)
    assert "synthetic-enterprise-a" not in blob
    assert "sample_term_a" not in blob
    assert "public-reference-marker" not in blob
    assert len(gate.refs) == 2
    reloaded = reload_profiles(repo)
    assert reloaded.code == "FIXTURE_RELOAD"
    assert reloaded.real_process_restart is False
    assert reloaded.tenants == ("tenant_synthetic_a", "tenant_synthetic_b")
    assert reload_profiles(FixtureRepo()).tenants == ()
    closed = reload_profiles(product_repository())
    assert closed.code == "DEPENDENCY_UNAVAILABLE"
    assert closed.real_process_restart is False
    replay = _publish(repo, gate, first, request_key="key-a", approval_ref=None)
    assert replay.code == "SIMULATED_COMMIT"
    assert replay.new_revision_created is False
    assert replay.simulated_approval_marks == 1
    assert replay.profile is not None
    assert replay.profile.revision == 1
    assert repo.writes == 2
    manifest = json.loads(
        Path(service.__file__).with_name("manifest.json").read_text(encoding="utf-8")
    )
    assert manifest["capability_state"] == "CONTRACT_ONLY"
    assert manifest["enabled_by_default"] is False
    assert manifest["dependencies"] == []


@pytest.mark.parametrize("case", ["denial"], ids=["L-M1-DENIAL"])
def test_l_m1_denial(case: str) -> None:
    assert case == "denial"
    first, second = unseeded_examples()
    repo = FixtureRepo()
    gate = FixtureG()
    denied = _publish(
        repo,
        gate,
        second,
        trusted=_trusted(first.tenant_id),
        request_key="key-foreign",
    )
    assert denied.code == "TENANT_FORBIDDEN"
    assert denied.revision_unchanged_claimed is False
    assert denied.profile is None
    assert "sample_term_b" not in repr(denied)
    assert "synthetic-enterprise-b" not in repr(denied)
    assert repo.writes == 0
    published = _publish(repo, gate, first, request_key="key-a")
    other = _publish(repo, gate, second, request_key="key-b")
    assert published.profile is not None
    assert other.profile is not None
    foreign = get_instance_profile(
        _trusted(first.tenant_id),
        repository=repo,
        configuration=gate,
        profile_id=other.profile.profile_id,
    )
    assert foreign.code == "TENANT_FORBIDDEN"
    assert foreign.profile is None
    assert "sample_term_b" not in repr(foreign)
    unread = _publish(
        repo,
        gate,
        first,
        trusted=_trusted(first.tenant_id, publish_permitted=False, read_permitted=True),
        request_key="key-read-only",
    )
    assert unread.code == "PERMISSION_DENIED"
    assert unread.revision_unchanged_claimed is False
    assert unread.profile is None
    string_true = _publish(
        repo,
        gate,
        first,
        trusted=_trusted(first.tenant_id, publish_permitted="True"),
        request_key="key-string",
    )
    assert string_true.code == "PERMISSION_DENIED"
    invalid_claim = get_instance_profile(
        _trusted(first.tenant_id),
        repository=repo,
        configuration=gate,
        tenant_claim=None,
    )
    assert invalid_claim.code == "VALIDATION_FAILED"
    blank_id = get_instance_profile(
        _trusted(first.tenant_id),
        repository=repo,
        configuration=gate,
        profile_id="",
    )
    assert blank_id.code == "VALIDATION_FAILED"
    disabled = _publish(
        FixtureRepo(),
        FixtureG(False),
        first,
        request_key="key-off",
    )
    assert disabled.code == "MODULE_DISABLED"
    assert "synthetic-enterprise-a" not in repr(disabled)
    missing_port = _publish(
        FixtureRepo(),
        product_configuration(),  # type: ignore[arg-type]
        first,
        request_key="key-port",
    )
    assert missing_port.code == "DEPENDENCY_UNAVAILABLE"
    product = publish_instance_profile(
        _trusted(first.tenant_id),
        first,
        repository=product_repository(),
        configuration=gate,
        request_key="key-product",
        create=True,
        expected_revision=None,
        approval_ref="c-1",
        commit_evidence="SIMULATED_FIXTURE",
    )
    assert product.code == "DEPENDENCY_UNAVAILABLE"
    assert product.stored_in_product is False
    mapping = example_mapping(first.tenant_id)
    selection = dict(mapping["module_selection"])  # type: ignore[arg-type]
    selection.pop("K")
    mapping["module_selection"] = selection
    missing_key = _publish(
        FixtureRepo(), FixtureG(), first, profile=mapping, request_key="key-k"
    )
    assert missing_key.code == "CONFIG_MISSING"
    unknown = example_mapping(first.tenant_id)
    unknown["factory_note"] = "x"
    assert (
        _publish(FixtureRepo(), FixtureG(), first, profile=unknown).code
        == "UNKNOWN_FIELD"
    )
    secret = example_mapping(first.tenant_id)
    secret["password"] = "x"
    assert (
        _publish(FixtureRepo(), FixtureG(), first, profile=secret).code
        == "UNKNOWN_FIELD"
    )
    production = replace(first, deployment_class="PRODUCTION_CANDIDATE")
    assert (
        _publish(FixtureRepo(), FixtureG(), production).code
        == "PRODUCTION_PROFILE_NOT_IN_P1"
    )
    confirmed = replace(
        first,
        term_examples=(replace(first.term_examples[0], confirmation="CONFIRMED"),),
    )
    assert _publish(FixtureRepo(), FixtureG(), confirmed).code == "VALIDATION_FAILED"
    fresh = FixtureRepo()
    fresh_gate = FixtureG()
    unknown_outcome = _publish(fresh, fresh_gate, first, commit_evidence=None)
    assert unknown_outcome.code == "OUTCOME_UNKNOWN"
    assert unknown_outcome.published_success is False
    assert unknown_outcome.revision_unchanged_claimed is False
    assert fresh.writes == 0
    assert fresh_gate.refs == []
    no_approval = _publish(FixtureRepo(), FixtureG(), first, approval_ref=None)
    assert no_approval.code == "APPROVAL_REJECTED"
    absent = FixtureRepo()
    absent.confirm_absence = False
    assert _publish(absent, FixtureG(), first).code == "NO_RECORD_YET"
    assert absent.writes == 0
    held = repo.keys[(first.tenant_id, "key-a")]
    repo.keys[(first.tenant_id, "key-a")] = replace(held, state="UNKNOWN")
    again = _publish(repo, gate, first, request_key="key-a")
    assert again.code == "OUTCOME_UNKNOWN"
    assert again.request_key == "key-a"
    assert again.new_revision_created is False
    idem = FixtureRepo()
    idem_gate = FixtureG()
    original = _publish(idem, idem_gate, first, request_key="key-1")
    assert original.profile is not None
    clash = _publish(
        idem,
        idem_gate,
        replace(first, display_name="other-label"),
        request_key="key-1",
    )
    assert clash.code == "IDEMPOTENCY_CONFLICT"
    assert clash.new_revision_created is False
    assert idem.writes == 1
    exists = _publish(idem, idem_gate, first, request_key="key-2")
    assert exists.code == "TARGET_EXISTS"
    assert idem.writes == 1
    life = FixtureRepo()
    life_gate = FixtureG()
    created = _publish(life, life_gate, first, request_key="key-create")
    assert created.profile is not None
    base = draft_from_view(created.profile)
    updated = _publish(
        life,
        life_gate,
        base,
        request_key="key-update",
        create=False,
        expected_revision=1,
        approval_ref="c-2",
    )
    assert updated.profile is not None
    assert updated.profile.revision == 2
    assert updated.published_success is False
    stale = _publish(
        life,
        life_gate,
        base,
        request_key="key-stale",
        create=False,
        expected_revision=1,
        approval_ref="c-3",
    )
    assert stale.code == "STALE_REVISION"
    assert stale.revision_unchanged_claimed is True
    assert stale.profile is None
    stored = life.load(first.tenant_id)
    assert stored is not None
    assert stored.view.revision == 2
    replay_update = _publish(
        life,
        life_gate,
        base,
        request_key="key-update",
        create=False,
        expected_revision=1,
        approval_ref=None,
    )
    assert replay_update.code == "SIMULATED_COMMIT"
    assert replay_update.new_revision_created is False
    assert replay_update.c_approval_consumed is False
    assert replay_update.profile is not None
    assert replay_update.profile.revision == 2
