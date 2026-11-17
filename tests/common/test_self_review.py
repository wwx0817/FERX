"""Synthetic admission metadata counterexamples; no actual role/PG execution."""

import pytest

from scripts import ferx_sandbox as gate
from scripts.ferx_merge import verify_final_persistence
from tests.common.test_evidence import database as database  # noqa: PLC0414
from tests.common.test_evidence import save
from tests.common.test_full_m1_support import (
    final_packet as final_packet,  # noqa: PLC0414
)


@pytest.mark.parametrize("fault", ["missing_owner_proof", "can_set_owner"])
def test_live_admission_must_prove_owner_role_separation(database, fault):
    control, spec, admission, _logs = database
    admission["owner_role"] = "owner_fixture"
    if fault == "can_set_owner":
        admission["can_set_owner"] = True
    else:
        admission.pop("owner_role_denial", None)
    spec["database_admission"] = save(control, "evidence", "admission.json", admission)
    with pytest.raises(ValueError):
        gate.validate_database_admission(spec, control, "LIVE_RUNTIME")


def test_final_exit_status_false_is_not_integer_zero(final_packet):
    control, spec, record, proof = final_packet
    proof["exit_code"] = False
    record["persistence_evidence"] = save(
        control, "evidence", "persistence.json", proof
    )
    with pytest.raises(ValueError):
        verify_final_persistence(record, spec, control)


@pytest.mark.parametrize(
    "fault",
    [
        "owner_role",
        "createdb",
        "createrole",
        "can_set_owner",
        "proof_owner",
        "proof_status",
        "proof_can_set",
        "missing_owner",
    ],
)
def test_owner_admission_boundaries(database, fault):
    control, spec, admission, _logs = database
    gate.validate_database_admission(spec, control, "LIVE_RUNTIME")
    if fault == "owner_role":
        admission["owner_role"] = admission["runtime_role"]
    elif fault in ("createdb", "createrole", "can_set_owner"):
        admission[fault] = True
    elif fault == "missing_owner":
        admission.pop("owner_role")
    else:
        proof = gate.read_bound_evidence(control, admission["owner_role_denial"])
        if fault == "proof_owner":
            proof["owner_role"] = "another_owner"
        elif fault == "proof_status":
            proof["exit_code"] = False
        else:
            proof["can_set_owner"] = True
        admission["owner_role_denial"] = save(
            control, "evidence", "owner_role_denial.json", proof
        )
    spec["database_admission"] = save(control, "evidence", "admission.json", admission)
    with pytest.raises(ValueError):
        gate.validate_database_admission(spec, control, "LIVE_RUNTIME")
