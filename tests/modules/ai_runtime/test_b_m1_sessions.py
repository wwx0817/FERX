"""B-M1-SESSIONS: independent sessions, isolation, and offline-only storage."""

from __future__ import annotations

import json

from tests.modules.ai_runtime.support import build, new_key, presented


def _create(bundle, token="a", **extra):
    body = {"idempotency_key": new_key()}
    body.update(extra)
    return bundle.service.create_session(body, presented=presented(token))


def test_two_sessions_do_not_share_messages() -> None:
    bundle = build()
    first = _create(bundle)
    second = _create(bundle)
    first_id = first["output"]["session_id"]
    second_id = second["output"]["session_id"]
    assert first_id != second_id
    marker = "session-one-only-text"
    appended = bundle.service.append_message(
        {
            "session_id": first_id,
            "idempotency_key": new_key(),
            "expected_revision": 1,
            "source_label": "USER_TEXT",
            "content": marker,
        },
        presented=presented(),
    )
    assert appended["output"]["trust"] == "UNTRUSTED"
    assert appended["output"]["effect"] == "NONE"
    own = bundle.service.list_messages({"session_id": first_id}, presented=presented())
    other = bundle.service.list_messages({"session_id": second_id}, presented=presented())
    assert own["output"]["items"][0]["content"] == marker
    assert other["output"]["session_status"] == "FOUND"
    assert other["output"]["message_status"] == "NO_RECORD"
    assert other["output"]["items"] == []
    assert other["output"]["total_count"] == 0
    assert marker not in json.dumps(other["output"])


def test_other_enterprise_reference_hides_the_session() -> None:
    bundle = build()
    created = _create(bundle)
    session_id = created["output"]["session_id"]
    secret = "do-not-leak-across-enterprise"
    bundle.service.append_message(
        {
            "session_id": session_id,
            "idempotency_key": new_key(),
            "expected_revision": 1,
            "source_label": "EXTERNAL_TEXT",
            "content": secret,
        },
        presented=presented(),
    )
    hidden = bundle.service.get_session(
        {"session_id": session_id}, presented=presented("b")
    )
    encoded = json.dumps(hidden)
    assert hidden["error"]["code"] == "RESOURCE_NOT_VISIBLE"
    assert "output" not in hidden
    assert secret not in encoded
    assert session_id not in encoded
    missing = bundle.service.list_messages(
        {"session_id": "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"},
        presented=presented(),
    )
    assert missing["output"]["items"] is None
    assert missing["output"]["total_count"] is None


def test_replay_keeps_the_first_revision_and_conflict_does_not_overwrite() -> None:
    bundle = build()
    key = new_key()
    created = bundle.service.create_session(
        {"idempotency_key": key, "role_id": "role-1"},
        presented=presented(),
    )
    replay = bundle.service.create_session(
        {"idempotency_key": key, "role_id": "role-1", "enterprise_id": "tenant-a"},
        presented=presented(),
    )
    assert replay["output"]["result_kind"] == "REPLAYED"
    assert replay["output"]["session_id"] == created["output"]["session_id"]
    assert replay["output"]["revision"] == 1
    conflict = bundle.service.create_session(
        {"idempotency_key": key, "role_id": "role-1", "department_id": "dept-1"},
        presented=presented(),
    )
    assert conflict["error"]["code"] == "IDEMPOTENCY_CONFLICT"
    assert len(bundle.repository.unit.sessions) == 1


def test_revoked_permission_does_not_replay_the_body() -> None:
    bundle = build()
    key = new_key()
    created = bundle.service.create_session({"idempotency_key": key}, presented=presented())
    bundle.identity.decisions[("principal-a", "b.session.create")] = "DENY"
    denied = bundle.service.create_session({"idempotency_key": key}, presented=presented())
    assert denied["error"]["code"] == "PERMISSION_DENIED"
    assert "output" not in denied
    assert created["output"]["session_id"] not in json.dumps(denied)


def test_department_without_role_does_not_call_j() -> None:
    bundle = build()
    denied = bundle.service.create_session(
        {"idempotency_key": new_key(), "department_id": "dept-1"},
        presented=presented(),
    )
    assert denied["error"]["code"] == "VALIDATION_FAILED"
    assert denied["error"]["reason"] == "DEPARTMENT_REQUIRES_ROLE"
    assert bundle.roles.calls == 0
    assert bundle.repository.unit.sessions == {}


def test_role_department_mismatch_creates_nothing() -> None:
    bundle = build()
    denied = bundle.service.create_session(
        {
            "idempotency_key": new_key(),
            "role_id": "role-1",
            "department_id": "other-dept",
        },
        presented=presented(),
    )
    assert denied["error"]["code"] == "NO_RECORD"
    assert denied["error"]["reason"] == "ROLE_DEPARTMENT_MISMATCH"
    assert bundle.repository.unit.sessions == {}


def test_memory_store_is_not_a_durable_database() -> None:
    bundle = build()
    created = _create(bundle)
    session_id = created["output"]["session_id"]
    restarted = build()
    again = restarted.service.get_session({"session_id": session_id}, presented=presented())
    assert again["output"]["status"] == "NO_RECORD"
    assert again["output"]["session"] is None


def test_sources_do_not_embed_a_database_engine() -> None:
    from pathlib import Path

    root = Path(__file__).resolve().parents[3] / "src/ferx/modules/ai_runtime"
    text = "\n".join(path.read_text() for path in root.glob("*.py")).lower()
    assert "sqlite" not in text
    assert "create_all" not in text
    assert "sqlalchemy" not in text


def test_denied_caller_cannot_tell_whether_a_foreign_session_exists() -> None:
    bundle = build()
    created = _create(bundle)
    session_id = created["output"]["session_id"]
    bundle.service.append_message(
        {
            "session_id": session_id,
            "idempotency_key": new_key(),
            "expected_revision": 1,
            "source_label": "USER_TEXT",
            "content": "hidden-from-denied-reader",
        },
        presented=presented(),
    )
    bundle.identity.decisions[("principal-b", "b.session.read")] = "DENY"
    foreign = bundle.service.get_session(
        {"session_id": session_id}, presented=presented("b")
    )
    missing = bundle.service.get_session(
        {"session_id": "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"},
        presented=presented("b"),
    )
    assert foreign["error"]["code"] == "PERMISSION_DENIED"
    assert missing["error"]["code"] == "PERMISSION_DENIED"
    assert "hidden-from-denied-reader" not in json.dumps(foreign)
    assert session_id not in json.dumps(foreign)
    bundle.identity.decisions.pop(("principal-b", "b.session.read"))
    allowed = bundle.service.get_session(
        {"session_id": session_id}, presented=presented("b")
    )
    assert allowed["error"]["code"] == "RESOURCE_NOT_VISIBLE"


def test_denied_create_does_not_probe_roles() -> None:
    bundle = build()
    bundle.identity.decisions[("principal-a", "b.session.create")] = "DENY"
    bundle.roles.calls = 0
    known = bundle.service.create_session(
        {"idempotency_key": new_key(), "role_id": "role-1"},
        presented=presented(),
    )
    unknown = bundle.service.create_session(
        {"idempotency_key": new_key(), "role_id": "missing-role"},
        presented=presented(),
    )
    assert known["error"]["code"] == "PERMISSION_DENIED"
    assert unknown["error"]["code"] == "PERMISSION_DENIED"
    assert bundle.roles.calls == 0
    assert bundle.repository.unit.sessions == {}


def test_empty_strings_are_validation_failures() -> None:
    bundle = build()
    approval = bundle.service.create_session(
        {"idempotency_key": new_key(), "approval_ref": ""},
        presented=presented(),
    )
    client = bundle.service.create_session(
        {"idempotency_key": new_key(), "client_session_id": ""},
        presented=presented(),
    )
    assert approval["error"]["code"] == "VALIDATION_FAILED"
    assert approval["error"]["reason"] == "VALIDATION_FAILED"
    assert approval["error"]["field"] == "approval_ref"
    assert client["error"]["reason"] == "VALIDATION_FAILED"
    assert client["error"]["field"] == "client_session_id"
    assert bundle.repository.unit.sessions == {}


def test_understated_body_size_is_still_rejected() -> None:
    bundle = build()
    refused = bundle.service.create_session(
        {"idempotency_key": new_key(), "unused": "x" * (1024 * 1024 + 1)},
        presented=presented(),
        raw_body_size=10,
    )
    assert refused["error"]["code"] == "RESOURCE_LIMIT_EXCEEDED"
    assert bundle.repository.unit.sessions == {}


def test_stale_revision_does_not_append_and_replay_keeps_the_old_revision() -> None:
    bundle = build()
    session_id = _create(bundle)["output"]["session_id"]
    first_key = new_key()
    first = bundle.service.append_message(
        {
            "session_id": session_id,
            "idempotency_key": first_key,
            "expected_revision": 1,
            "source_label": "USER_TEXT",
            "content": "first",
        },
        presented=presented(),
    )
    bundle.service.append_message(
        {
            "session_id": session_id,
            "idempotency_key": new_key(),
            "expected_revision": 2,
            "source_label": "USER_TEXT",
            "content": "second",
        },
        presented=presented(),
    )
    replay = bundle.service.append_message(
        {
            "session_id": session_id,
            "idempotency_key": first_key,
            "expected_revision": 1,
            "source_label": "USER_TEXT",
            "content": "first",
        },
        presented=presented(),
    )
    stale = bundle.service.append_message(
        {
            "session_id": session_id,
            "idempotency_key": new_key(),
            "expected_revision": 1,
            "source_label": "USER_TEXT",
            "content": "should-not-land",
        },
        presented=presented(),
    )
    listed = bundle.service.list_messages(
        {"session_id": session_id}, presented=presented()
    )
    viewed = bundle.service.get_session(
        {"session_id": session_id}, presented=presented()
    )
    assert first["output"]["revision"] == 2
    assert replay["output"]["result_kind"] == "REPLAYED"
    assert replay["output"]["revision"] == 2
    assert stale["error"]["code"] == "STALE_REVISION"
    assert listed["output"]["total_count"] == 2
    assert "should-not-land" not in json.dumps(listed["output"])
    assert viewed["output"]["session"]["revision"] == 3

