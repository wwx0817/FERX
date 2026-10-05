import json
from pathlib import Path

import pytest

from ferx.bootstrap.registry import load_registry
from scripts.check_contracts import validate_registry

MODULES = Path(__file__).parents[1] / "src/ferx/modules"


def test_exact_approved_modules_declare_honest_stage_capabilities() -> None:
    registry = validate_registry(MODULES.parents[2])
    assert set(registry) == set("ABCDEFGHIJKL")


@pytest.mark.parametrize("dependencies", [["A"], ["Z"]])
def test_invalid_dependency_graph_is_rejected(
    tmp_path: Path, dependencies: list[str]
) -> None:
    for source in MODULES.glob("*/manifest.json"):
        destination = tmp_path / source.parent.name
        destination.mkdir()
        source_data = json.loads(source.read_text())
        # Graph-only synthetic input does not assume the product remains M0.
        data = {
            "module_id": source_data["module_id"],
            "name": source.parent.name,
            "version": "synthetic-graph-fixture",
            "contract_version": "synthetic-graph-fixture",
            "dependencies": [],
            "capability_state": "CONTRACT_ONLY",
            "enabled_by_default": False,
            "disabled_behavior": "UNAVAILABLE",
        }
        if data["module_id"] == "A":
            data["dependencies"] = dependencies
        (destination / "manifest.json").write_text(json.dumps(data))
    with pytest.raises(ValueError, match="Cyclic|Unknown"):
        load_registry(tmp_path)
