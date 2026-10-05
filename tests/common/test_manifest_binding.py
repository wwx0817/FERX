"""Complete real schema shapes; all capability claims here are synthetic inputs."""

import copy
import json
from pathlib import Path

import pytest

from scripts.check_contracts import validate_module_binding

ROOT = Path(__file__).resolve().parents[2]


def fixture_manifest(module="G", state="CONTRACT_ONLY", enabled=False):
    directory = (
        "security"  # stable full-schema seed, independent of target fault inputs
    )
    value = json.loads(
        (ROOT / f"src/ferx/modules/{directory}/manifest.json").read_text()
    )
    value.update(
        module_id=module,
        name="configuration" if module == "G" else "security",
        dependencies=[],
        capability_state=state,
        enabled_by_default=enabled,
    )
    return value


def fixture_contract(module="G", stage="M1", state="CONTRACT_ONLY"):
    # Copy the complete published contract shape, then replace the business
    # content with clearly marked gate metadata. No product behavior is claimed.
    value = copy.deepcopy(json.loads((ROOT / "contracts/D/contract.json").read_text()))
    value.update(
        module_id=module,
        module_name="configuration" if module == "G" else "security",
        milestone=stage,
        task_id=f"P1-{module}-{stage}-01",
        owner_epoch=2,
        requirements=[47, 48] if module == "G" else [33, 34],
        scope=["SYNTHETIC_GATE_METADATA_FIXTURE"],
        operations=[],
        capabilities=[{"id": "fixture_metadata", "state": state, "open_questions": []}],
        acceptance_cases=[],
        open_questions=[],
        fixture_evidence_scope="NOT_PRODUCT_BUSINESS_EVIDENCE",
    )
    return value


@pytest.mark.parametrize(
    "state,enabled",
    [
        ("IMPLEMENTED_REAL", True),
        ("IMPLEMENTED_REAL", False),
        ("IMPLEMENTED_SIMULATED", True),
        ("CONTRACT_ONLY", False),
        ("UNAVAILABLE", False),
    ],
)
def test_full_shape_legal_m1_manifest(state, enabled):
    model = validate_module_binding(
        fixture_manifest(state=state, enabled=enabled), fixture_contract(state=state)
    )
    assert str(model.capability_state) == state
    assert model.enabled_by_default is enabled


@pytest.mark.parametrize(
    "fault",
    [
        "wrong_version",
        "wrong_module",
        "wrong_stage",
        "unknown_field",
        "missing_enable",
        "wrong_enable_type",
        "missing_name",
        "missing_version",
        "missing_dependencies",
        "missing_disabled_behavior",
        "unavailable_enabled",
        "m0_implemented",
        "m0_enabled",
        "no_contract",
        "open_implemented",
        "hidden_implementation",
        "exaggerated_implementation",
        "bad_disabled_result",
        "missing_open_resolution",
    ],
)
def test_full_shape_manifest_binding_rejects_fault(fault):
    manifest = fixture_manifest()
    contract = fixture_contract()
    if fault == "wrong_version":
        manifest["contract_version"] = "wrong-version"
    elif fault == "wrong_module":
        contract["module_id"] = "D"
    elif fault == "wrong_stage":
        contract["milestone"] = "M0"
    elif fault == "unknown_field":
        manifest["enabled"] = False
    elif fault == "missing_enable":
        manifest.pop("enabled_by_default")
    elif fault == "wrong_enable_type":
        manifest["enabled_by_default"] = "false"
    elif fault in {
        "missing_name",
        "missing_version",
        "missing_dependencies",
        "missing_disabled_behavior",
    }:
        manifest.pop(fault.removeprefix("missing_"))
    elif fault == "unavailable_enabled":
        manifest["capability_state"] = contract["capabilities"][0]["state"] = (
            "UNAVAILABLE"
        )
        manifest["enabled_by_default"] = True
    elif fault == "m0_implemented":
        manifest["capability_state"] = "IMPLEMENTED_REAL"
        contract = fixture_contract(stage="M0")
    elif fault == "m0_enabled":
        manifest["enabled_by_default"] = True
        contract = fixture_contract(stage="M0")
    elif fault == "no_contract":
        manifest["capability_state"] = "IMPLEMENTED_REAL"
        contract = None
    elif fault == "open_implemented":
        manifest["capability_state"] = contract["capabilities"][0]["state"] = (
            "IMPLEMENTED_REAL"
        )
        contract["capabilities"][0]["open_questions"] = ["UNRESOLVED"]
    elif fault == "missing_open_resolution":
        manifest["capability_state"] = contract["capabilities"][0]["state"] = (
            "IMPLEMENTED_REAL"
        )
        contract["capabilities"][0].pop("open_questions")
    elif fault == "hidden_implementation":
        contract["capabilities"][0]["state"] = "IMPLEMENTED_REAL"
    elif fault == "exaggerated_implementation":
        manifest["capability_state"] = "IMPLEMENTED_REAL"
    else:
        manifest["disabled_behavior"] = "SIMULATED_SUCCESS"
    with pytest.raises(ValueError):
        validate_module_binding(manifest, contract)
