import json
from pathlib import Path

import pytest

from ferx.bootstrap.registry import load_registry

MODULES = Path(__file__).parents[1] / "src/ferx/modules"


def test_exact_approved_modules_declare_no_implemented_business() -> None:
    registry = load_registry(MODULES)
    assert set(registry) == set("ABCDEFGHIJKL")
    assert all(m.capability_state == "CONTRACT_ONLY" for m in registry.values())


@pytest.mark.parametrize("dependencies", [["A"], ["Z"]])
def test_invalid_dependency_graph_is_rejected(
    tmp_path: Path, dependencies: list[str]
) -> None:
    for source in MODULES.glob("*/manifest.json"):
        destination = tmp_path / source.parent.name
        destination.mkdir()
        data = json.loads(source.read_text())
        if data["module_id"] == "A":
            data["dependencies"] = dependencies
        (destination / "manifest.json").write_text(json.dumps(data))
    with pytest.raises(ValueError, match="Cyclic|Unknown"):
        load_registry(tmp_path)
