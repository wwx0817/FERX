"""Actual G PG staging/activation rows; SYNTHETIC owner values and D/C policy.

This never bootstraps peer tenants or invents real effective configuration.
F uses the exact self-verified owner Schema/ValuesRef; D/C and deployment graph remain explicit SYNTHETIC fixtures.
"""

import os
from uuid import UUID, uuid4

import pytest

from ferx.modules.configuration.consumer_catalog import ConsumerCatalog, profile_schema
from ferx.modules.configuration.consumer_ports import ConfigurationVersionPort
from ferx.modules.configuration.types import Schema, ValuesRef, ValuesSnapshot, replaced
from tests.modules.configuration import test_application as unit
from tests.modules.configuration import test_configuration_real_dev as real_tests
from tests.modules.configuration.test_consumer_catalog import profile
from tests.modules.configuration.test_owner_f_values import owner_f

admitted_g = real_tests.admitted_g
pg = real_tests.pg


@pytest.mark.skipif(
    os.environ.get("FERX_RUN_G_REAL_DEV") != "1",
    reason="actual restricted DEV required",
)
@pytest.mark.parametrize(
    "module,key", [("L", "instance.profile"), ("F", "ops.signals")]
)
def test_real_g_consumer_rows_use_public_stage_activate_and_original_request(
    admitted_g, module, key
):
    app, p, _, request, _, uow = admitted_g
    if module == "L":
        body = profile(p.context.tenant_id)
        schema = profile_schema()
    else:
        f = owner_f()
        body = f.f_ops_signals_values()
        schema = Schema.model_validate(f.f_ops_signals_schema())
        app._values = f.FOpsSignalsValues()
    catalog = ConsumerCatalog(configuration_schemas=(schema,) if module == "F" else ())
    app._catalog = catalog
    ref = (
        ValuesRef.model_validate(f.f_ops_signals_values_ref())
        if module == "F"
        else p.add_values(body, p.context.tenant_id)
    )
    p.snapshots[ref.values_ref] = ValuesSnapshot(
        source_kind="SYNTHETIC_L_IMMUTABLE_VALUES",
        tenant_id=p.context.tenant_id,
        module_id=module,
        config_key=key,
        schema_version=schema.schema_version,
        reference=ref,
        values=body,
        current=True,
    )
    cred = {
        k: request()[k]
        for k in ("authentication_material", "issuer_audience_policy_ref")
    }
    validated = unit.successful(
        app.validate_configuration(
            {
                **cred,
                "module_id": module,
                "config_key": key,
                "schema_version": schema.schema_version,
                "candidate": body,
                "reference": ref.model_dump(mode="json"),
            }
        )
    )
    assert validated["validation_scope"] == (
        "BOUND_F_SNAPSHOT" if module == "F" else "BOUND_L_SNAPSHOT"
    )
    req = {
        **cred,
        "module_id": module,
        "config_key": key,
        "schema_version": schema.schema_version,
        "mode": "CREATE_CONFIG",
        "reference": ref.model_dump(mode="json"),
        "validation_receipt": validated["validation_receipt"],
        "idempotency_key": str(uuid4()),
    }
    staged = unit.successful(app.stage_configuration(req))
    assert staged["version_state"] == "CANDIDATE"
    assert unit.successful(app.stage_configuration(req))["replayed"] is True
    receipt = staged["receipt"]
    with uow.open(p.context) as tx:
        config = tx.repository.configuration(UUID(receipt["config_id"]))
        assert config.effective_version_id is None
        assert (
            tx.repository.version(
                config.config_id, UUID(receipt["version_id"])
            ).reference
            == ref
        )
    # Registering a catalog does not grant a capability or auto-enable.
    blocked = app.activate_configuration(
        {**unit.transition(receipt, module_id=module, config_key=key), **cred}
    )
    unit.rejected(blocked, "CAPABILITY_UNAVAILABLE")
    # Explicit deployment graph fixture, not peer author approval.
    p.definitions = [
        {
            **m.model_dump(mode="json"),
            "capability_state": "IMPLEMENTED_SIMULATED",
            "graph_confirmed": True,
            "dependencies": [],
        }
        for m in catalog.registry().modules
    ]
    p.schemas[(module, key, schema.schema_version)] = schema
    app._catalog = p
    activated = unit.successful(
        app.activate_configuration(
            {**unit.transition(receipt, module_id=module, config_key=key), **cred}
        )
    )
    bound = ConfigurationVersionPort(app).bind(cred)
    observed = unit.successful(bound.read(module, key))
    assert observed["version_id"] == receipt["version_id"]
    assert observed["reference"] == ref.model_dump(mode="json")
    assert observed["is_current"] and observed["values_verified"] is False
    assert (
        activated["receipt"]["committed_revision"] == observed["configuration_revision"]
    )
    p.context = replaced(p.context, tenant_id=uuid4())
    unit.rejected(bound.read(module, key), "DEPENDENCY_UNAVAILABLE")
