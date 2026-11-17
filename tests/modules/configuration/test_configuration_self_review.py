"""Self-review: faulted scoped repository and schema/SQL boundary."""

import sqlite3
from uuid import UUID, uuid4

import pytest
from sqlalchemy import CheckConstraint

from ferx.modules.configuration.models import RequestModel
from ferx.modules.configuration.types import Error, Schema
from ferx.modules.configuration.validation import validate
from tests.modules.configuration.test_application import (
    Repo,
    service,
    stage_request,
    successful,
    transition,
)


def test_requested_config_id_must_match_repository_record(monkeypatch):
    app, providers, store = service()
    receipt = successful(app.stage_configuration(stage_request(providers)))["receipt"]
    wrong_requested = str(uuid4())
    original = Repo.configuration
    monkeypatch.setattr(
        Repo,
        "configuration",
        lambda self, key: (
            original(self, UUID(receipt["config_id"]))
            if str(key) == wrong_requested
            else original(self, key)
        ),
    )
    before = len(store.audit_events)
    result = app.activate_configuration(transition(receipt, config_id=wrong_requested))
    assert isinstance(result, Error), result
    assert len(store.audit_events) == before


def test_request_check_rejects_missing_rejected_status_offline_sql_semantics():
    checks = [
        str(c.sqltext)
        for c in RequestModel.__table__.constraints
        if isinstance(c, CheckConstraint)
    ]
    # SQLite has the same CHECK NULL/UNKNOWN truth rule; this is not a PostgreSQL/RLS test.
    connection = sqlite3.connect(":memory:")
    connection.execute(
        "CREATE TABLE probe(state TEXT NOT NULL,receipt TEXT,audit_ref TEXT,error_code TEXT,error_status INTEGER,"
        + ",".join("CHECK(" + c + ")" for c in checks)
        + ")"
    )
    try:
        connection.execute(
            "INSERT INTO probe(state,error_code,error_status) VALUES ('REJECTED','PERMISSION_DENIED',NULL)"
        )
    except sqlite3.IntegrityError:
        pass
    else:
        raise AssertionError(
            "REJECTED without error_status satisfied candidate SQL CHECK"
        )
    finally:
        connection.close()


def test_object_enum_does_not_equal_nested_bool_to_integer():
    schema = Schema(
        module_id="A",
        config_key="settings",
        schema_version="1.0",
        contract_version="0.1.0-proposed",
        validator_version="g.schema.subset.v1-proposed",
        nonsecret_fields=["count"],
        document={
            "type": "object",
            "properties": {"count": {"type": "integer"}},
            "additionalProperties": False,
            "enum": [{"count": True}],
        },
    )
    assert validate(schema, {"count": 1}) == ("$:enum",)


@pytest.mark.parametrize("fault", ["key", "operation"])
def test_request_lookup_checks_original_key_and_operation(monkeypatch, fault):
    app, providers, store = service()
    req = stage_request(providers)
    successful(app.stage_configuration(req))
    original = Repo.request

    def corrupt(self, operation, key):
        record = original(self, operation, key)
        if record is None:
            return None
        from ferx.modules.configuration.types import replaced

        if fault == "key":
            wrong = uuid4()
            return replaced(
                record,
                request_key=wrong,
                receipt=replaced(record.receipt, request_key=wrong),
            )
        return replaced(
            record,
            operation="activate_configuration",
            receipt=replaced(record.receipt, operation="activate_configuration"),
        )

    monkeypatch.setattr(Repo, "request", corrupt)
    before = len(store.audit_events)
    assert (
        isinstance(app.stage_configuration(req), Error)
        and len(store.audit_events) == before
    )


@pytest.mark.parametrize("fault", ["module_id", "config_key", "tenant_id"])
def test_natural_key_lookup_revalidates_its_scope(monkeypatch, fault):
    from ferx.modules.configuration.types import Configuration
    from tests.modules.configuration.test_application import OTHER, TENANT

    app, providers, store = service()
    wrong = {
        "tenant_id": TENANT,
        "config_id": uuid4(),
        "module_id": "A",
        "config_key": "settings",
        "revision": 1,
        "next_version_no": 2,
        "effective_version_id": None,
    }
    wrong[fault] = (
        OTHER if fault == "tenant_id" else "B" if fault == "module_id" else "other_key"
    )
    monkeypatch.setattr(
        Repo, "configuration_by_key", lambda *args: Configuration.model_validate(wrong)
    )
    result = app.stage_configuration(stage_request(providers))
    assert isinstance(result, Error) and result.code == "RESOURCE_NOT_VISIBLE"
    assert not store.requests and not store.audit_events


@pytest.mark.parametrize(
    "candidate,enum,expected",
    [
        ([True], [1], False),
        ([1], [True], False),
        ({"a": [True]}, {"a": [1]}, False),
        ({"a": 1, "b": 2}, {"b": 2.0, "a": 1.0}, True),
        ([1, 2], [2, 1], False),
        ([1, 2], [1.0, 2.0], True),
    ],
)
def test_json_enum_equality_preserves_structure_and_bool(candidate, enum, expected):
    from ferx.modules.configuration.validation import _json_equal

    assert _json_equal(candidate, enum) is expected


@pytest.mark.parametrize(
    "state,code,status,receipt,audit,accepted",
    [
        ("REJECTED", "DENIED", None, None, None, False),
        ("REJECTED", "DENIED", 403, None, None, True),
        ("REJECTED", "DENIED", 399, None, None, False),
        ("PENDING", None, None, None, None, True),
        ("UNKNOWN", None, None, None, None, True),
        ("COMMITTED", None, None, "receipt", "audit", True),
        ("COMMITTED", None, None, None, "audit", False),
        ("UNKNOWN", "DENIED", 403, None, None, False),
    ],
)
def test_candidate_sql_request_state_truth_matrix(
    state, code, status, receipt, audit, accepted
):
    checks = [
        str(c.sqltext)
        for c in RequestModel.__table__.constraints
        if isinstance(c, CheckConstraint)
    ]
    connection = sqlite3.connect(":memory:")
    connection.execute(
        "CREATE TABLE probe(state TEXT NOT NULL,receipt TEXT,audit_ref TEXT,error_code TEXT,error_status INTEGER,"
        + ",".join("CHECK(" + c + ")" for c in checks)
        + ")"
    )
    try:
        connection.execute(
            "INSERT INTO probe VALUES (?,?,?,?,?)",
            (state, receipt, audit, code, status),
        )
    except sqlite3.IntegrityError:
        assert not accepted
    else:
        assert accepted
    finally:
        connection.close()
