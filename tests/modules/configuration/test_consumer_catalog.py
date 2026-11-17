"""Finite registry, closed nullable profile and exact L values binding."""

import copy
import hashlib
import importlib.util
import json
import os
import sys
from pathlib import Path
from uuid import UUID, uuid4

import pytest

from ferx.modules.configuration.consumer_catalog import (
    L_SCHEMA_VERSION,
    ConsumerCatalog,
    profile_schema,
)
from ferx.modules.configuration.types import ValuesRef, digest, replaced
from ferx.modules.configuration.validation import check_schema, validate
from ferx.modules.configuration.values_adapter import LValuesAdapter
from tests.modules.configuration.test_application import Providers, schema


def profile(tenant):
    return {
        "tenant_id": str(tenant),
        "profile_id": str(uuid4()),
        "revision": 1,
        "deployment_class": "SYNTHETIC_DEV",
        "data_origin": "SYNTHETIC",
        "display_name": "Synthetic instance",
        "mode": "AGENT_PLACEHOLDER",
        "module_selection": {key: "SELECTED" for key in "ABCDEFGHIJKL"},
        "responsibility_routes": [
            {
                "route_id": "admin",
                "subject_kind": "instance_profile",
                "principal_ref": None,
                "post_ref": None,
                "status": "PENDING_ASSIGNMENT",
            }
        ],
        "term_examples": [],
    }


def test_registered_exact_l_and_e_owner_inventory():
    connector = uuid4()
    owner_schema = replaced(
        schema(), module_id="E", config_key="connector." + str(connector)
    )
    catalog = ConsumerCatalog(connector_schemas={connector: owner_schema})
    registry = catalog.registry()
    definitions = {item.module_id: item for item in registry.modules}
    assert definitions["L"].configuration_keys == ("instance.profile",)
    assert definitions["E"].configuration_keys == ("connector." + str(connector),)
    assert catalog.schema("L", "instance.profile", L_SCHEMA_VERSION) == profile_schema()
    assert catalog.schema("E", "connector." + str(connector), "1.0") == owner_schema
    assert catalog.schema("E", "connector." + str(uuid4()), "1.0") is None
    assert catalog.schema("E", "connector.*", "1.0") is None
    with pytest.raises(ValueError):
        ConsumerCatalog(
            connector_schemas={
                connector: replaced(owner_schema, config_key="connector.other")
            }
        )
    with pytest.raises(ValueError):
        ConsumerCatalog(connector_schemas={UUID(int=1): owner_schema})


def test_l_profile_nullable_strict_closed_and_finite_schema():
    value = profile(uuid4())
    approved = profile_schema()
    assert validate(approved, value) == ()
    value["responsibility_routes"][0]["principal_ref"] = True
    assert validate(approved, value) == (
        "$.responsibility_routes[].principal_ref:type",
    )
    value = profile(uuid4())
    value["unexpected"] = 1
    assert validate(approved, value) == ("$:additionalProperties",)
    value = profile(uuid4())
    value["revision"] = True
    assert validate(approved, value) == ("$.revision:type",)
    document = copy.deepcopy(approved.document)
    document["properties"]["display_name"]["type"] = ["string", "integer"]
    with pytest.raises(ValueError):
        check_schema(replaced(approved, document=document))
    document = copy.deepcopy(approved.document)
    node = document["properties"]["responsibility_routes"]["items"]["properties"][
        "principal_ref"
    ]
    node["enum"] = ["owner"]
    assert validate(replaced(approved, document=document), profile(uuid4())) == (
        "$.responsibility_routes[].principal_ref:enum",
    )


def test_l_values_adapter_rejects_stale_forged_cross_tenant_and_extra():
    context = Providers().context
    body = profile(context.tenant_id)
    ref = ValuesRef(
        values_ref=UUID(body["profile_id"]),
        values_revision=1,
        payload_digest=digest(body),
    )
    packet = {
        "source_kind": "SYNTHETIC_L_IMMUTABLE_VALUES",
        "tenant_id": str(context.tenant_id),
        "module_id": "L",
        "config_key": "instance.profile",
        "schema_version": L_SCHEMA_VERSION,
        "reference": ref.model_dump(mode="json"),
        "values": body,
        "current": True,
    }

    class Source:
        def read(self, *args):
            return packet

    adapter = LValuesAdapter(Source())
    assert (
        adapter.read(context, "L", "instance.profile", L_SCHEMA_VERSION, ref).values
        == body
    )
    for field, value in [
        ("current", False),
        ("tenant_id", str(uuid4())),
        ("values", {"forged": True}),
    ]:
        saved = packet[field]
        packet[field] = value
        with pytest.raises(ValueError):
            adapter.read(context, "L", "instance.profile", L_SCHEMA_VERSION, ref)
        packet[field] = saved
    packet["unexpected"] = "deny"
    with pytest.raises(ValueError):
        adapter.read(context, "L", "instance.profile", L_SCHEMA_VERSION, ref)


@pytest.mark.skipif(
    os.environ.get("FERX_RUN_G_REAL_DEV") != "1"
    or not os.environ.get("FERX_L_FIXED_SOURCE"),
    reason="explicit admitted G DEV and fixed L source required",
)
def test_real_pg_actual_fixed_l_port_injected_into_g_catalog():
    # L exact public code; its own test fixtures are explicitly SYNTHETIC D/C.
    source = Path(os.environ["FERX_L_FIXED_SOURCE"])
    provider_file = source / "src/ferx/modules/instances/provider_ports.py"
    assert (
        hashlib.sha256(provider_file.read_bytes()).hexdigest()
        == os.environ["FERX_L_PROVIDER_SHA256"]
    )
    import ferx.modules

    ferx.modules.__path__ = [str(source / "src/ferx/modules"), *ferx.modules.__path__]
    import ferx.modules.instances

    ferx.modules.instances.__path__ = [
        str(source / "src/ferx/modules/instances"),
        *ferx.modules.instances.__path__,
    ]
    path = source / "tests/modules/instances/test_l_runtime_pg.py"
    spec = importlib.util.spec_from_file_location("fixed_l_pg_fixtures", path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    assert Path(module.PgLValuesSource.__module__.replace(".", "/")) == Path(
        "ferx/modules/instances/provider_ports"
    )
    from ferx.modules.configuration.dev import DevRuntimeAdmission

    DevRuntimeAdmission().require_current()
    baseline = json.loads(Path("BASELINE.json").read_text())
    head = baseline["task_records"]["P1-G-M1-01"]["actual_dev_head"]
    commit_model = (
        module.COMMIT_MODEL_0004
        if head == "0004_l_publish_commit"
        else module.COMMIT_MODEL_0003
    )
    store = module.RuntimePublishStore(module.URL, commit_model=commit_model)
    ent = module._seed()
    first = module._publish(ent, module.draft_a(ent), store=store)
    assert first.code == "PUBLISHED" and first.real_commit
    context = replaced(
        Providers().context,
        tenant_id=UUID(ent.tenant),
        principal_id=UUID(ent.principal),
    )
    provider = module.PgLValuesSource(module.URL)
    raw = provider.current_reference(ent.tenant)
    ref = ValuesRef.model_validate(raw)
    adapter = LValuesAdapter(provider)
    snapshot = adapter.read(context, "L", "instance.profile", L_SCHEMA_VERSION, ref)
    assert (
        validate(
            ConsumerCatalog().schema("L", "instance.profile", L_SCHEMA_VERSION),
            snapshot.values,
        )
        == ()
    )
    second = module._publish(
        ent,
        module.replace(
            module.draft_a(ent), profile_id=first.profile.profile_id, revision=1
        ),
        create=False,
        expected=1,
        store=store,
    )
    assert second.code == "PUBLISHED"
    with pytest.raises(ValueError):
        adapter.read(context, "L", "instance.profile", L_SCHEMA_VERSION, ref)
    foreign = replaced(context, tenant_id=uuid4())
    with pytest.raises(module.LValuesRefused):
        adapter.read(foreign, "L", "instance.profile", L_SCHEMA_VERSION, ref)


def test_f_catalog_exact_owner_schema_and_no_auto_enable():
    owner = replaced(
        schema(),
        module_id="F",
        config_key="ops.signals",
        schema_version="f.ops.signals.m1-proposed",
    )
    catalog = ConsumerCatalog(configuration_schemas=(owner,))
    entry = {m.module_id: m for m in catalog.registry().modules}["F"]
    assert entry.configuration_keys == ("ops.signals",)
    assert entry.dependencies == ("D", "G", "L")
    assert entry.capability_state == "CONTRACT_ONLY" and not entry.graph_confirmed
    assert catalog.schema("F", "ops.signals", owner.schema_version) == owner
    assert ConsumerCatalog().schema("F", "ops.signals", owner.schema_version) is None
    for bad in [
        replaced(owner, module_id="L"),
        replaced(owner, config_key="ops.other"),
        replaced(owner, schema_version="guess.v1"),
        replaced(owner, contract_version="1.0"),
        replaced(owner, nonsecret_fields=("count",)),
    ]:
        with pytest.raises(ValueError):
            ConsumerCatalog(configuration_schemas=(bad,))
    with pytest.raises(ValueError):
        ConsumerCatalog(configuration_schemas=(owner, owner))
