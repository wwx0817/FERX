"""E M2 QUALITY: the machine-readable contract is exact for the M2 layer.

Closes DS E-M2-CONTRACT-ENVELOPE-01 (current author/epoch/base/task) and
E-M2-CONTRACT-CODE-01 (every code the M2 layer emits is declared). STATIC."""

from __future__ import annotations

import ast
import json
import pathlib

_ROOT = pathlib.Path(__file__).resolve().parents[3]
_CONTRACT = json.loads((_ROOT / "contracts/E/contract.json").read_text("utf-8"))
_M2 = ast.parse((_ROOT / "src/ferx/modules/integration/m2.py").read_text("utf-8"))
_CALLS = {"_Refuse", "RuntimeWrite", "_hidden", "refused", "answer"}


def _const(node: ast.AST | None) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    return None


def _emitted() -> tuple[set[str], set[str]]:
    codes: set[str] = set()
    details: set[str] = set()
    for fn in ast.walk(_M2):
        if not isinstance(fn, ast.FunctionDef):
            continue
        for node in ast.walk(fn):
            if isinstance(node, ast.Call):
                name = getattr(node.func, "id", None) or getattr(
                    node.func, "attr", None
                )
                if name in _CALLS and node.args:
                    code = _const(node.args[0])
                    if code is not None:
                        codes.add(code)
                    if len(node.args) > 1 and (d := _const(node.args[1])) is not None:
                        details.add(d)
            elif isinstance(node, ast.Return) and (v := _const(node.value)):
                (details if fn.name == "c_fence" else codes).add(v)
            elif isinstance(node, ast.Assign):
                names = [getattr(t, "id", None) for t in node.targets]
                if "detail" in names and (v := _const(node.value)):
                    details.add(v)
                if isinstance(node.value, ast.Tuple) and node.value.elts:
                    first = _const(node.value.elts[0])
                    if (
                        first is not None
                        and first.isupper()
                        and "code" in str([ast.unparse(t) for t in node.targets])
                    ):
                        codes.add(first)
    return codes, details


def test_envelope_names_current_author_task_and_base() -> None:
    assert _CONTRACT["author_id"] == "grok-bot"
    assert _CONTRACT["owner_epoch"] == 6
    assert _CONTRACT["base_commit"] == "84164dcaa4a8c89e6137fa7ef7b14c038b009e8c"
    ext = _CONTRACT["m2_extension"]
    assert (ext["milestone"], ext["task_id"], ext["status"]) == (
        "M2",
        "P1-E-M2-01",
        "PROPOSED",
    )
    assert (ext["author_id"], ext["owner_epoch"], ext["base_commit"]) == (
        "grok-bot",
        6,
        "84164dcaa4a8c89e6137fa7ef7b14c038b009e8c",
    )
    assert ext["t01_sha256"] == (
        "56075e3182569b4e45e85c642fed72c139867bd8bbd17e0260ef771b650c5654"
    )


def test_old_m1_envelope_is_kept_only_as_provenance() -> None:
    base = _CONTRACT["base_envelope"]
    assert (base["author_id"], base["owner_epoch"], base["task_id"]) == (
        "antigravity-efl",
        4,
        "P1-E-M1-01",
    )
    assert "antigravity-efl" not in json.dumps(
        {k: v for k, v in _CONTRACT.items() if k != "base_envelope"},
        ensure_ascii=False,
    )


def test_public_surface_unchanged() -> None:
    assert _CONTRACT["contract_version"] == "0.1.0-proposed"
    assert _CONTRACT["status"] == "DRAFT"
    assert {c["state"] for c in _CONTRACT["capabilities"]} <= {
        "CONTRACT_ONLY",
        "UNAVAILABLE",
    }
    assert len(_CONTRACT["operations"]) == 8


def test_every_emitted_code_and_detail_is_declared() -> None:
    declared = {
        c["code"]: set(c["details"]) for c in _CONTRACT["m2_extension"]["result_codes"]
    }
    all_details = set().union(*declared.values())
    codes, details = _emitted()
    assert "AUDIT_UNAVAILABLE" in codes
    assert codes - declared.keys() == set()
    assert details - all_details == set()
    assert "SUCCEEDED" not in declared


def test_audit_unavailable_declared_on_public_write_and_reconcile() -> None:
    by_name = {op["name"]: op for op in _CONTRACT["operations"]}
    for name, reasons in (
        ("write_external", {"AUDIT_NOT_WIRED", "TRAIL_UNREADABLE", "ATTEMPT_NOT_SENT"}),
        ("reconcile_external", {"AUDIT_NOT_WIRED", "TRAIL_UNREADABLE"}),
    ):
        found = [e for e in by_name[name]["errors"] if e["code"] == "AUDIT_UNAVAILABLE"]
        assert len(found) == 1
        assert set(found[0]["reasons"]) == reasons
