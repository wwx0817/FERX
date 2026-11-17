"""G public version metadata; real PG marked, fixture policy is synthetic."""

import os
from uuid import uuid4

import pytest

from ferx.modules.configuration.application import ConfigurationApplication
from ferx.modules.configuration.consumer_ports import ConfigurationVersionPort
from ferx.modules.configuration.types import replaced
from tests.modules.configuration import test_application as unit
from tests.modules.configuration import test_configuration_real_dev as real_tests

pg = real_tests.pg


def test_version_port_reads_exact_key_without_private_config_id():
    app, providers, _ = unit.service()
    unit.configured(app, providers)
    bound = ConfigurationVersionPort(app).bind(unit.credentials())
    packet = unit.successful(bound.read("A", "settings"))
    assert packet["module_state"] == "DISABLED"
    assert packet["is_current"] is True and packet["values_verified"] is False
    assert packet["reference"] == providers.reference.model_dump(mode="json")
    assert "values" not in packet and unit.MARKER not in str(packet)
    unit.rejected(
        bound.read("A", "settings", expected_configuration_revision=1),
        "REVISION_CONFLICT",
    )
    unit.rejected(
        bound.read("A", "settings", expected_version_id=uuid4()), "REVISION_CONFLICT"
    )
    unit.rejected(
        bound.read("A", "settings", expected_configuration_revision=True),
        "VALIDATION_FAILED",
    )
    unit.rejected(bound.read("A", "missing"), "CONFIG_MISSING")
    providers.denied = True
    unit.rejected(bound.read("A", "settings"), "PERMISSION_DENIED")


def test_version_port_current_schema_and_tenant_fail_closed():
    app, providers, _ = unit.service()
    unit.configured(app, providers)
    bound = ConfigurationVersionPort(app).bind(unit.credentials())
    providers.schemas.clear()
    unit.rejected(bound.read("A", "settings"), "CONFIG_MISSING")
    providers.context = replaced(providers.context, tenant_id=unit.OTHER)
    unit.rejected(bound.read("A", "settings"), "CONFIG_MISSING")
    closed = ConfigurationVersionPort(ConfigurationApplication()).bind(
        unit.credentials()
    )
    unit.rejected(closed.read("A", "settings"), "DEPENDENCY_UNAVAILABLE")


@pytest.mark.skipif(
    os.environ.get("FERX_RUN_G_REAL_DEV") != "1",
    reason="explicit restricted DEV required",
)
def test_real_version_port_current_pg_pointer_and_cross_tenant(pg):
    _, _, uow, providers = pg
    config, version = real_tests.seed_repository(uow, providers)
    providers.schemas = {
        ("A", config.config_key, version.schema_version): replaced(
            unit.schema(), config_key=config.config_key
        )
    }
    providers.definitions[0]["configuration_keys"] = [config.config_key]
    app = real_tests.application(uow, providers)
    bound = ConfigurationVersionPort(app).bind(unit.credentials())
    packet = unit.successful(bound.read("A", config.config_key))
    assert packet["config_id"] == str(config.config_id)
    assert packet["version_id"] == str(version.version_id)
    assert packet["configuration_revision"] == 2
    with uow.open(providers.context) as tx:
        tx.repository.save_configuration(replaced(config, revision=3))
    unit.rejected(
        bound.read("A", config.config_key, expected_configuration_revision=2),
        "REVISION_CONFLICT",
    )
    providers.context = replaced(providers.context, tenant_id=uuid4())
    unit.rejected(bound.read("A", config.config_key), "CONFIG_MISSING")
