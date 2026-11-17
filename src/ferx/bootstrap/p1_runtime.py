"""Bounded P1 PostgreSQL assembly. Importing this module performs no I/O.

Execution permits are readonly coordinator action records, not milestone approvals.
MIGRATION/VERIFY permit candidate DEV validation; RUNTIME additionally uses the
installed public admission gate. No token verification or missing provider is faked.
"""

from __future__ import annotations

import hashlib
import importlib
import json
import re
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal, Protocol, cast
from uuid import UUID, uuid4

from psycopg import Error as PsycopgError
from sqlalchemy import Engine, create_engine, event, text
from sqlalchemy.engine import URL, Connection, make_url
from sqlalchemy.exc import ArgumentError, SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

TASK_ID = "P1-COMMON-M1-01"
BASE_COMMIT = "13918626cf6b3db9b9184e28742d760cd52cee11"
HEAD = "0004_l_publish_commit"
ADMITTED_HEADS = {"0003_b_c_l_runtime", HEAD}
DATABASE = "ferx_business_dev"
OWNER = "ferx_business_owner"
RUNTIME = "ferx_business_runtime"
MIGRATION_ROLE_GUARD_SQL = "DO $ferx$\nBEGIN\n IF current_database() <> 'ferx_business_dev'\n    OR current_user <> 'ferx_business_owner'\n    OR session_user <> 'ferx_business_owner'\n    OR current_setting('server_version_num')::int / 10000 <> 17\n    OR NOT EXISTS (SELECT 1 FROM pg_catalog.pg_roles WHERE rolname = current_user\n                   AND NOT rolsuper AND NOT rolbypassrls AND NOT rolcreatedb AND NOT rolcreaterole)\n    OR NOT EXISTS (SELECT 1 FROM pg_catalog.pg_roles WHERE rolname = 'ferx_business_runtime'\n                   AND NOT rolsuper AND NOT rolbypassrls AND NOT rolcreatedb AND NOT rolcreaterole\n                   AND NOT rolinherit)\n    OR pg_catalog.pg_has_role('ferx_business_runtime', 'ferx_business_owner', 'MEMBER')\n THEN RAISE EXCEPTION 'FERX migration role/database/version not admitted';\n END IF;\nEND;\n$ferx$;"
Purpose = Literal["MIGRATION", "VERIFY", "RUNTIME"]
TABLE_PRIVILEGES = {
    "d_principals": ("SELECT", "INSERT", "UPDATE"),
    "d_roles": ("SELECT", "INSERT", "UPDATE"),
    "d_principal_roles": ("SELECT", "INSERT", "UPDATE", "DELETE"),
    "d_grants": ("SELECT", "INSERT", "UPDATE", "DELETE"),
    "d_security_requests": ("SELECT", "INSERT"),
    "d_audit_events": ("SELECT", "INSERT"),
    "d_change_records": ("SELECT", "INSERT"),
    "g_configurations": ("SELECT", "INSERT", "UPDATE"),
    "g_versions": ("SELECT", "INSERT"),
    "g_module_states": ("SELECT", "INSERT", "UPDATE"),
    "g_requests": ("SELECT", "INSERT"),
    "g_activation_history": ("SELECT", "INSERT"),
}
TABLE_PRIVILEGES.update(
    {
        "b_session": ("SELECT", "INSERT"),
        "b_message": ("SELECT", "INSERT"),
        "b_run": ("SELECT", "INSERT"),
        "b_idempotency": ("SELECT", "INSERT"),
        "c_task": ("SELECT", "INSERT"),
        "c_operation": ("SELECT", "INSERT"),
        "c_approval": ("SELECT", "INSERT"),
        "c_claim": ("SELECT", "INSERT"),
        "c_idempotency": ("SELECT", "INSERT"),
        "l_instance_profile_revision": ("SELECT", "INSERT"),
        "l_instance_profile": ("SELECT", "INSERT"),
        "l_instance_route": ("SELECT", "INSERT"),
        "l_instance_term_example": ("SELECT", "INSERT"),
        "l_publish_request": ("SELECT", "INSERT"),
    }
)
COLUMN_UPDATES: dict[str, tuple[str, ...]] = {
    "b_session": ("revision", "audit_ref"),
    "b_run": ("run_status", "audit_ref"),
    "c_task": ("state", "audit_ref"),
    "c_operation": (
        "state",
        "target_ref",
        "action",
        "param_digest",
        "quantity",
        "revision",
        "bound_digest",
        "approval_id",
        "approval_state",
        "approval_expires_at",
        "claim_proof_id",
        "claim_state",
        "holder_id",
        "lease_epoch",
        "lease_expires_at",
        "intent_id",
        "intent_state",
        "handling",
        "readback_state",
        "not_sent_evidence_ref",
        "audit_ref",
    ),
    "c_approval": ("state", "audit_ref"),
    "c_claim": ("state", "intent_state", "audit_ref"),
    "l_instance_profile": ("revision", "canonical_sha256"),
}

# Exact current author provider bytes; this binding is not a milestone approval.
FIXED_PROVIDER_FILES: dict[str, str] = {
    "ferx/modules/security/README.md": "745412a538ba5a1c30e2a02f08ebe6e7552350605d4bfc183a4b75cab5563400",
    "ferx/modules/security/__init__.py": "c0d3fdc9b323e629f592cb899b06a8d5b38dd2f94c7d7882bf07ab05221fa6ad",
    "ferx/modules/security/application.py": "8c35ffb174bde88ebbd1d5b504fa6073f31b267be8ab4856c35cf5b67c817a34",
    "ferx/modules/security/consumer_ports.py": "898a2659c36b8ab6bc2b1a74943124770457a5a9f2e8feb5d147f72084f19f7b",
    "ferx/modules/security/dev.py": "c4b9e485c04302dc353099b4c7bf53953bcd47d24063d0a0c820c0fa1abfbc58",
    "ferx/modules/security/identity.py": "8ca45d168e9baaa5ab075cf2c6f9eeadb43c2d39dc47182c0b5070868d29e4b6",
    "ferx/modules/security/identity_directory.py": "0e1a9369c35bd74e006f799b4c1ce1f3e120cc674946370d3aae4b03aea5c66c",
    "ferx/modules/security/management.py": "253371806354be08f15ddfe10f999002bf7d4a41e14249d03ae6e712af894be4",
    "ferx/modules/security/manifest.json": "dc87d9bd868f8d454d7352cc5dc35904c5d8605c9b7971909ce935abf873f124",
    "ferx/modules/security/models.py": "a90fecdf745929ba8d4533fca98bf6527d9a3b06d411776d0d827e6d4a933a85",
    "ferx/modules/security/policy.py": "14dc3e07788d4907389f474119b41b847ff1a038e882e5ced8ddaf39ebf6145e",
    "ferx/modules/security/policy_source.py": "4420b3d42df9f5f1d25cb19c603f599bf80ef588666a8bdb4fa3f7d99e79c64b",
    "ferx/modules/security/ports.py": "eb3171b83b0f3facd282a6ca7a16348a30a35971fef0db0ebf3b05daea342576",
    "ferx/modules/security/postgres.py": "75274f9334b377c0b5f63edc4fdcf1b70c62925d5a5bfead7946cdc43f4eded3",
    "ferx/modules/security/references.py": "6a7398661675bc6f451594b49b127124ffba74e771a101ca97876bcc497f835b",
    "ferx/modules/security/repository.py": "f8f44cd20baca2a02c5c3ffe2b8b00110a9aed326fe16343b302dd80737f1d1d",
    "ferx/modules/security/service.py": "5179b556219372b5d2654ed53ff00db948a3bf772c19fc5889c251cb99264055",
    "ferx/modules/security/types.py": "1152383ae4f9ce120cd90dedae7c0623c523d6cc129fbc212ac198e61fd459cf",
    "ferx/modules/configuration/README.md": "94c441f60943a71837f5105de991de9d90b4d81987cfdffae731d172de46a592",
    "ferx/modules/configuration/__init__.py": "5c4915f72ceb16e7dc83cd6e5d7c2650c229bcae811c7c41094087c7f2c14176",
    "ferx/modules/configuration/application.py": "004e212260ab309c73e992902ae67a6582884cb3774936ea571bd0af832f520b",
    "ferx/modules/configuration/consumer_catalog.py": "8c4b11d79e45bb5c73fe0443b57f0f6f4d4d97393b051d4dde4ff82786f42721",
    "ferx/modules/configuration/consumer_ports.py": "710374aa35d2cf72f143ca1c19a55b2d0cf14e84a0c0cd20821e179f694f5621",
    "ferx/modules/configuration/dev.py": "e80c08fcb9d23539c361def7c4cf20c1566832b29e81a621068356c141d1be4b",
    "ferx/modules/configuration/identity_adapter.py": "c68b7e4d6718250bc14b87a05437e472e76ba0d13453112636e47212996a117e",
    "ferx/modules/configuration/manifest.json": "220a68c37abfc5464401a72c426d2b4a5bafa6af80c591ae8a50d4ec0bf02f62",
    "ferx/modules/configuration/models.py": "eca1cb8c2dedbfb7280d51913cda8ea40dd8255c3718245c4a800bb324687d2e",
    "ferx/modules/configuration/permission_adapter.py": "5d397bb75ef6077b99108beff19a8614bc7e237e1f4a64bb6914e1b26b3c0162",
    "ferx/modules/configuration/ports.py": "f9ea19936ed09b52e4f1b067a525d281388319ff264361a18ddaee8d7ed32d20",
    "ferx/modules/configuration/postgres.py": "c42a8e3ae8c26ce54ad0bdc23776d7bb701fb9d51ab1cbc046033082aa51a0aa",
    "ferx/modules/configuration/requests.py": "898274faa257796cc13441cf31166d4016b25c37b878da76c9f759684dfe9836",
    "ferx/modules/configuration/types.py": "efaa1bbf390f04d2731b2f0f5e6b65544771bde2322ce9d3fdc2b3ae5cbc6fa1",
    "ferx/modules/configuration/validation.py": "f431bcff828ea9839590c12238652add4dd6e8d398d34050637227235524197c",
    "ferx/modules/configuration/values_adapter.py": "0a6af3b1585933dd5695c57439fa5b9b4032e062577c8b85546032b7b7e93ec4",
}
FIXED_READONLY_FILES: dict[str, dict[str, str]] = {
    "L": {
        "ferx/modules/instances/README.md": "8d7c2388c82ba93ca99fd8a6cb9151b491a980f4036cb5423b5590b272f0d5f8",
        "ferx/modules/instances/__init__.py": "e8bd72f36ead4a07f1e43e737760d7399ba549d03d7f66a99d11365ff74b3b55",
        "ferx/modules/instances/c_gateway.py": "3c0f4d291c40ac0d0a81b2c800944541c6339c21c6e279a39465588fdbef818e",
        "ferx/modules/instances/commit_0004.py": "9d5176d6b17c0b7d2047e94710dc08938536d6c5f1e413c3528861e8aea13416",
        "ferx/modules/instances/consumer_bridge.py": "61c7ea9baad07ee04d1930052af1e78496f3f0e36a0f1c7d0d0683fccd691e7b",
        "ferx/modules/instances/d_owner_resource.py": "22fc26a4fc6c114986123610b0ba4e35627ff2cb886ea4838bbed4b14312c95d",
        "ferx/modules/instances/d_consumer.py": "fe01d31014028226c8f2464e5183aaff26bb1223c199e7b23694e461a9111384",
        "ferx/modules/instances/manifest.json": "3de16642786d5eb9731570c933abd2687286f885f1c3d89b2ac47c779f9c19cb",
        "ferx/modules/instances/provider_ports.py": "03794a09a5c7502426332de6f7e865d6d6ffd08e61b99cbeea3782e8b2670835",
        "ferx/modules/instances/runtime_publish.py": "66cb36f5aa2233c1eeeff9c6bfd02aa66f56a824aa36197e1f756b62388eda01",
        "ferx/modules/instances/runtime_store.py": "81e81bf26f3ab8d30af34f39ccaeac096367d7ea8787f0e7fcb7fff5057ba29f",
        "ferx/modules/instances/service.py": "ca29dc52e80d21b038e91d674757570cf81d04149cd3bbb8c5fafb677c2a0a47",
    },
    "F": {
        "ferx/modules/ops/__init__.py": "d586ac3da86bd1acb9fb7aaa54a32b2e673ff03cb5a8c7386503fa3704d46d65",
        "ferx/modules/ops/signals_config.py": "e4c7b98a5c47025f24a0adff1af96e36be64db86831e8122c4daa58d084ed5b6",
    },
    "A": {
        "ferx/modules/data/README.md": "30497feabe619e317b7d9ec8b7de56a22e7304dd70c821135504c4b41fbedeff",
        "ferx/modules/data/__init__.py": "bf067b2dab8e738bc5118e5881fbe58d22c77cbb82145e8037f763c3ccb8e70d",
        "ferx/modules/data/manifest.json": "70f02acdc9d729b2a8bca2291e918b9a3e1d9ea354e9a572cf5972d90b3cb5b4",
        "ferx/modules/data/models.py": "6ced65c6d4e7b2f482f15d5881b86753c6ccd36f72d74d26d5df2c4cae9fc31c",
        "ferx/modules/data/repository.py": "be4ca0b0ec1728ceffdc78521d0ed4778d48d95af3b681bf4426a460e7d15ca3",
        "ferx/modules/data/service.py": "0c3a9cc640ca127c98392c36d30bc37e8bd39d347b62467c8927c58b3929d85d",
        "ferx/modules/data/types.py": "550cbce564d3775aaabe9fcfdc561dc9a118042f3d3a8aef29ddae555fecaae6",
        "ferx/modules/data/validation.py": "ee96f07979ac266cdbb171965ef5f1ac303976e355a4e9fa09b43068c51dd4a3",
    },
}
FIXED_READONLY_FILES["C"] = {
    "ferx/modules/workflow/README.md": "b5d4431db181d3f63b0d2275a28b7a355749844a5c3a16d9c59847fb7e14ad0f",
    "ferx/modules/workflow/__init__.py": "e12b807b288f2f1ff45b0aec9f4caf0fcc4d9ab56f175c0b4b1c4957d5747479",
    "ferx/modules/workflow/errors.py": "550323524961f4f3b8fbd2da7cd03581ea659491febf7afbf2b89deb23fb7c88",
    "ferx/modules/workflow/gateway.py": "dddb2126bf43082854feb854235dfcead7be6a850763603e0ec4199104957d0b",
    "ferx/modules/workflow/manifest.json": "f5f6a489a2685b2c696c2a2e0c7610369ef7eccbfc029f9a59fcf7c50aded02a",
    "ferx/modules/workflow/memory.py": "b70b25f2013593ceac54acf8ff0d771123465b92b89bd6f499ba7354c9034ef8",
    "ferx/modules/workflow/ports.py": "84b849e3779ee9c879036da25a28de114a2647b43efb4b0b8d94a7917312eb54",
    "ferx/modules/workflow/postgres.py": "1a2922ecb36372e531f57b37fcace8206b67e9c6800fc7612d7734b3a299b2c4",
    "ferx/modules/workflow/rules.py": "2e99fe0cf8e897f48292db292339a3cd558edc71c9359fc951712ce526e056f7",
    "ferx/modules/workflow/service.py": "b3a55029a05c4d84b0c7d230badabad6e700bba3f4288c50d93191f12ebca9b3",
}
PROVIDER_SOURCES = {
    "C": "0689a5eaeb68eb2eef697390b6d570ad60e78820",
    "D": "8b4e83c823b99c07e433fdedd4c88154a6fa4e71",
    "G": "77e79a2e027f38495b886ae99d72263b4498ccf6",
    "L": "f6cb621f0624846d9712a8518bec53a40f2f0611",
    "A": "2babba7226540ed2ea1f81648200019287a8a8b9",
    "F": "6e4881b8138b360d60235c66c4d3d2c38e13d704",
}


class RuntimeUnavailable(RuntimeError):
    """No safe admitted action/provider exists."""


class CommitUncertain(RuntimeError):
    """Recover the original operation and request key; never blind retry."""


class CommittedCleanupFailed(RuntimeUnavailable):
    """Commit acknowledged; recover its receipt by the original request key."""

    commit_confirmed = True


@dataclass(frozen=True)
class ExecutionPermit:
    source_commit: str
    purpose: Purpose
    allow_downgrade: bool = False


def public_task_binding(
    task_spec: Mapping[str, object], source_commit: str, evidence_root: Path
) -> dict[str, object]:
    """Legacy M1 stays fixed; M2 requires the protected current registration."""
    if task_spec.get("milestone") == "M2":
        from scripts.ferx_sandbox import (
            validate_m2_task_scope,
            validate_prerequisites,
        )

        if (
            task_spec.get("task_id") != "P1-COMMON-M2-01"
            or task_spec.get("module") != "COMMON"
            or task_spec.get("task_kind") != "PUBLIC_RUNTIME"
            or task_spec.get("owner_seat") != "codex"
            or task_spec.get("m2_gate_ready") is not True
            or task_spec.get("runtime_source_commit") != source_commit
        ):
            raise RuntimeUnavailable("M2 public runtime is not accurately registered")
        spec = dict(task_spec)
        try:
            validate_m2_task_scope(
                spec,
                {
                    "seat": spec.get("owner_seat"),
                    "owner_epoch": spec.get("owner_epoch"),
                    "author_id": spec.get("author_id"),
                    "role_id": spec.get("role_id"),
                },
                evidence_root,
            )
            validate_prerequisites(spec, evidence_root)
        except (OSError, ValueError, KeyError, TypeError):
            raise RuntimeUnavailable("M2 current registration is unavailable") from None
        return {
            key: task_spec[key]
            for key in (
                "task_id",
                "owner_seat",
                "owner_epoch",
                "base_commit",
                "task_branch",
                "author_id",
                "role_id",
                "execution_task_document_sha256",
            )
        }
    if task_spec.get("milestone", "M1") != "M1":
        raise RuntimeUnavailable("unknown public runtime stage")
    return {
        "task_id": TASK_ID,
        "owner_seat": "codex",
        "owner_epoch": 2,
        "base_commit": BASE_COMMIT,
    }


def load_execution_permit(
    path: Path,
    digest: str,
    task_spec: Mapping[str, object],
    source_commit: str,
    purpose: Purpose,
    evidence_root: Path,
) -> ExecutionPermit:
    """Read an explicit coordinator DEV action before connecting.

    The caller supplies the digest through its trusted readonly deployment
    configuration. A document claiming permission is not an access credential.
    MIGRATION/VERIFY are coordinator operations for obtaining initial evidence;
    they do not grant a DB=NONE author LIVE_RUNTIME.
    """
    if purpose not in {"MIGRATION", "VERIFY", "RUNTIME"}:
        raise RuntimeUnavailable("unknown execution purpose")
    if not isinstance(source_commit, str) or not re.fullmatch(
        r"[0-9a-f]{40}", source_commit
    ):
        raise RuntimeUnavailable("missing fixed source")
    try:
        raw = path.read_bytes()
        if not re.fullmatch(r"[0-9a-f]{64}", digest):
            raise ValueError()
        if hashlib.sha256(raw).hexdigest() != digest:
            raise ValueError()
        record = json.loads(raw)
    except (OSError, ValueError):
        raise RuntimeUnavailable("execution permit missing or changed") from None
    if not isinstance(record, dict):
        raise RuntimeUnavailable("invalid execution permit")
    binding = public_task_binding(task_spec, source_commit, evidence_root)
    expected = {
        "schema": "FERX-PUBLIC-DEV-EXECUTION-v1",
        "publisher": "FIRST_COORDINATOR",
        "decision": "APPROVED_DEV_EXECUTION",
        **binding,
        "source_commit": source_commit,
        "execution_task_document_sha256": task_spec.get(
            "execution_task_document_sha256"
        ),
        "environment": "DEV",
        "engine": "PostgreSQL17",
        "database": DATABASE,
        "owner_role": OWNER,
        "runtime_role": RUNTIME,
        "migration_head": HEAD,
        "purpose": purpose,
    }
    if any(record.get(k) != v for k, v in expected.items()):
        raise RuntimeUnavailable("execution permit binding mismatch")
    if type(record.get("owner_epoch")) is not int:
        raise RuntimeUnavailable("invalid execution epoch")
    if (
        any(
            type(task_spec.get(k)) is not type(v) or task_spec.get(k) != v
            for k, v in binding.items()
        )
        or type(task_spec.get("owner_epoch")) is not int
        or task_spec.get("state") != "READY"
        or task_spec.get("approved_migration_head") != HEAD
        or not isinstance(expected["execution_task_document_sha256"], str)
        or not re.fullmatch(
            r"[0-9a-f]{64}", str(expected["execution_task_document_sha256"])
        )
    ):
        raise RuntimeUnavailable("task is not accurately ready")
    if purpose == "RUNTIME":
        # Reuse the installed admission and raw-log binding gate, not a new
        # bool-only interpretation of database applicability.
        from scripts.ferx_sandbox import validate_database_admission

        try:
            validate_database_admission(
                dict(task_spec), evidence_root, action="LIVE_RUNTIME"
            )
        except (OSError, ValueError, KeyError):
            raise RuntimeUnavailable("live database is not admitted") from None
    allow = record.get("allow_downgrade", False)
    if type(allow) is not bool or (allow and record.get("disposable") is not True):
        raise RuntimeUnavailable("destructive action is not admitted")
    return ExecutionPermit(source_commit, purpose, allow)


def load_admitted_runtime(
    task_spec: Mapping[str, object], source_commit: str, evidence_root: Path
) -> ExecutionPermit:
    """Use the existing exact-task live admission, without a second action approval.

    Candidate MIGRATION/VERIFY still require their coordinator action records.
    This grants only the already admitted restricted runtime, never owner/DDL.
    Identity and fixed providers remain mandatory at application composition.
    """
    binding = public_task_binding(task_spec, source_commit, evidence_root)
    expected = {
        **binding,
        "state": "READY",
        "requires_database": True,
        "actual_dev_head": task_spec.get("actual_dev_head"),
    }
    if (
        any(task_spec.get(k) != v for k, v in expected.items())
        or task_spec.get("actual_dev_head") not in ADMITTED_HEADS
        or task_spec.get("approved_migration_head")
        not in {task_spec.get("actual_dev_head"), HEAD}
        or type(task_spec.get("owner_epoch")) is not int
        or task_spec.get("requires_database") is not True
        or not isinstance(source_commit, str)
        or not re.fullmatch(r"[0-9a-f]{40}", source_commit)
    ):
        raise RuntimeUnavailable("task is not accurately admitted for runtime")
    from scripts.ferx_sandbox import read_bound_evidence, validate_database_admission

    try:
        validate_database_admission(
            dict(task_spec), evidence_root, action="LIVE_RUNTIME"
        )
        reference = task_spec.get("database_admission")
        if not isinstance(reference, dict):
            raise TypeError()
        admission = read_bound_evidence(evidence_root, reference)
        if any(
            admission.get(k) != v
            for k, v in {
                "publisher": "FIRST_COORDINATOR",
                "decision": "APPROVED_RESTRICTED_DEV_ACCESS",
                "database": DATABASE,
                "runtime_role": RUNTIME,
                "owner_role": OWNER,
                "current_database_head": task_spec.get("actual_dev_head"),
            }.items()
        ):
            raise ValueError()
    except (OSError, ValueError, KeyError, TypeError):
        raise RuntimeUnavailable("live database is not accurately admitted") from None
    return ExecutionPermit(source_commit, "RUNTIME")


@dataclass(frozen=True)
class MigrationHeadObservation:
    """Last coordinator-verified head; never a fresh query or execution permit."""

    version_num: str
    verified_at_utc: str
    evidence_sha256: str
    checked_at_utc: str
    evidence_age_seconds: int
    observation_kind: Literal["COORDINATOR_VERIFIED_ADMISSION"] = (
        "COORDINATOR_VERIFIED_ADMISSION"
    )
    live_database_query: Literal[False] = False
    runtime_authorization: Literal[False] = False


class MigrationObservationPort:
    """Readonly evidence projection for F, without access to alembic_version.

    The composition owner injects a reader of its protected current task record
    and the installed readonly evidence root. Request JSON is not a task reader.
    Each read revalidates the existing gate/raw logs and current binding. The
    timestamp identifies the original verification, not today's physical head.
    """

    def __init__(
        self,
        task_spec_reader: Callable[[], Mapping[str, object]],
        evidence_root: Path,
    ) -> None:
        self._task_spec_reader = task_spec_reader
        self._evidence_root = evidence_root

    def read(self) -> MigrationHeadObservation:
        from datetime import UTC, datetime

        from scripts.ferx_sandbox import (
            read_bound_evidence,
            validate_database_admission,
        )

        try:
            # Snapshot only public task metadata. This port never accepts a
            # connection URL, runtime-access file or query callback.
            spec = json.loads(json.dumps(dict(self._task_spec_reader())))
            if (
                spec.get("state") != "READY"
                or spec.get("requires_database") is not True
                or type(spec.get("owner_epoch")) is not int
            ):
                raise ValueError()
            reference = spec.get("database_admission")
            if (
                not isinstance(reference, dict)
                or not isinstance(reference.get("sha256"), str)
                or not re.fullmatch(r"[0-9a-f]{64}", reference["sha256"])
            ):
                raise ValueError()
            validate_database_admission(
                spec, self._evidence_root, action="LIVE_RUNTIME"
            )
            record = read_bound_evidence(self._evidence_root, reference)
            head = record.get("current_database_head")
            if (
                record.get("publisher") != "FIRST_COORDINATOR"
                or record.get("decision") != "APPROVED_RESTRICTED_DEV_ACCESS"
                or record.get("environment") != "DEV"
                or record.get("engine") != "PostgreSQL17"
                or record.get("database") != DATABASE
                or record.get("runtime_role") != RUNTIME
                or record.get("owner_role") != OWNER
                or type(record.get("owner_epoch")) is not int
                or any(
                    record.get(key) != spec.get(key)
                    for key in ("task_id", "owner_epoch", "base_commit")
                )
                or not isinstance(head, str)
                or not re.fullmatch(r"[0-9]{4}_[a-z][a-z0-9_]{0,57}", head)
                or spec.get("actual_dev_head") != head
                or head not in ADMITTED_HEADS
                or spec.get("approved_migration_head") not in {head, HEAD}
            ):
                raise ValueError()
            stamp = record.get("created_at_utc")
            if not isinstance(stamp, str):
                raise TypeError()
            verified = datetime.fromisoformat(stamp)
            now = datetime.now(UTC)
            if (
                verified.tzinfo is None
                or verified.utcoffset() != UTC.utcoffset(verified)
                or verified > now
            ):
                raise ValueError()
            # Re-read both endpoints after validation. A concurrent task or
            # evidence replacement must not yield the previous observation.
            if (
                dict(self._task_spec_reader()) != spec
                or read_bound_evidence(self._evidence_root, reference) != record
            ):
                raise ValueError()
            validate_database_admission(
                spec, self._evidence_root, action="LIVE_RUNTIME"
            )
            return MigrationHeadObservation(
                version_num=head,
                verified_at_utc=verified.isoformat(),
                evidence_sha256=reference["sha256"],
                checked_at_utc=now.isoformat(),
                evidence_age_seconds=int((now - verified).total_seconds()),
            )
        except (OSError, ValueError, KeyError, TypeError, RuntimeError):
            raise RuntimeUnavailable(
                "verified migration observation is unavailable"
            ) from None


def bound_url(value: str | URL, permit: ExecutionPermit, *, owner: bool) -> URL:
    """Reject other roles, databases, drivers, sockets and URL option injection."""
    if owner and permit.purpose != "MIGRATION":
        raise RuntimeUnavailable("owner is only for approved migrations")
    if not owner and permit.purpose not in {"VERIFY", "RUNTIME"}:
        raise RuntimeUnavailable("runtime role is not allowed for migration")
    try:
        url = make_url(value)
    except (ArgumentError, TypeError, ValueError):
        raise RuntimeUnavailable("invalid connection settings") from None
    if (
        url.drivername != "postgresql+psycopg"
        or url.username != (OWNER if owner else RUNTIME)
        or not url.password
        or url.database != DATABASE
        or url.host not in {"localhost", "127.0.0.1"}
        or url.port != 15433
        or url.query
    ):
        raise RuntimeUnavailable("connection is outside admitted DEV scope")
    return url


def runtime_engine(value: str | URL, permit: ExecutionPermit) -> Engine:
    url = bound_url(value, permit, owner=False)
    engine = create_engine(
        url,
        hide_parameters=True,
        echo=False,
        pool_size=5,
        max_overflow=0,
        pool_pre_ping=True,
    )
    event.listen(engine, "checkout", _clear_checkout)
    event.listen(engine, "reset", _clear_return)
    return engine


def _clear_session_state(dbapi_connection: Any) -> None:
    # SET LOCAL resets to the pre-transaction value, which could itself be a
    # stale session-level tenant. Reset outside the business transaction too.
    dbapi_connection.rollback()
    previous = dbapi_connection.autocommit
    try:
        dbapi_connection.autocommit = True
        with dbapi_connection.cursor() as cursor:
            cursor.execute("RESET ROLE")
            cursor.execute("RESET ALL")
    finally:
        dbapi_connection.autocommit = previous


def _clear_checkout(dbapi_connection: Any, record: Any, proxy: Any) -> None:
    try:
        _clear_session_state(dbapi_connection)
    except (PsycopgError, SQLAlchemyError, ValueError, TypeError, AttributeError):
        raise RuntimeUnavailable("pooled connection reset failed") from None


def _clear_return(dbapi_connection: Any, record: Any, state: Any) -> None:
    if not state.terminate_only:
        _clear_session_state(dbapi_connection)


def verify_runtime_connection(connection: Connection | Session) -> None:
    """Check actual role/PG/schema on every transaction, before tenant data."""
    result = connection.execute(
        text("""
        SELECT current_database() = 'ferx_business_dev'
          AND current_user = 'ferx_business_runtime'
          AND session_user = 'ferx_business_runtime'
          AND current_setting('server_version_num')::int / 10000 = 17
          AND NOT r.rolsuper AND NOT r.rolbypassrls
          AND NOT r.rolcreatedb AND NOT r.rolcreaterole AND NOT r.rolinherit
          AND NOT pg_catalog.pg_has_role(current_user, 'ferx_business_owner', 'MEMBER')
          AND NOT pg_catalog.has_schema_privilege(current_user, 'public', 'CREATE')
          AND NOT pg_catalog.has_database_privilege(current_user, current_database(), 'TEMP')
          AND NOT EXISTS (
            SELECT 1 FROM pg_catalog.pg_class c
              JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
            WHERE n.nspname = 'public' AND c.relowner = r.oid
          )
        FROM pg_catalog.pg_roles r WHERE r.rolname = current_user
    """)
    ).scalar_one()
    if result is not True:
        raise RuntimeUnavailable("actual restricted DEV role does not match")


def verify_business_schema(session: Session) -> None:
    names = tuple(TABLE_PRIVILEGES)
    # Bind data, never interpolate table names from request material.
    result = session.execute(
        text("""
        SELECT count(*) = :expected_count AND bool_and(c.relrowsecurity AND c.relforcerowsecurity)
          AND bool_and(owner.rolname = 'ferx_business_owner')
        FROM pg_catalog.pg_class c
          JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
          JOIN pg_catalog.pg_roles owner ON owner.oid = c.relowner
        WHERE n.nspname = 'public' AND c.relname = ANY(:names)
          AND c.relkind = 'r'
    """),
        {"names": list(names), "expected_count": len(names)},
    ).scalar_one()
    if result is not True:
        raise RuntimeUnavailable("public business schema or RLS is not installed")
    for name, privileges in TABLE_PRIVILEGES.items():
        for privilege in (
            "SELECT",
            "INSERT",
            "UPDATE",
            "DELETE",
            "TRUNCATE",
            "REFERENCES",
            "TRIGGER",
        ):
            granted = session.execute(
                text(
                    "SELECT pg_catalog.has_table_privilege(current_user, :table, :privilege)"
                ),
                {"table": "public." + name, "privilege": privilege},
            ).scalar_one()
            if granted is not (privilege in privileges):
                raise RuntimeUnavailable("public table privileges differ")
    for name, expected_columns in COLUMN_UPDATES.items():
        rows = session.execute(
            text("""
            SELECT a.attname, pg_catalog.has_column_privilege(
                current_user, c.oid, a.attnum, 'UPDATE')
            FROM pg_catalog.pg_attribute a
            JOIN pg_catalog.pg_class c ON c.oid = a.attrelid
            JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
            WHERE n.nspname = 'public' AND c.relname = :name
              AND a.attnum > 0 AND NOT a.attisdropped
            """),
            {"name": name},
        ).all()
        granted_columns = {column for column, granted in rows if granted is True}
        if granted_columns != set(expected_columns):
            raise RuntimeUnavailable("public column update privileges differ")
    # The runtime is deliberately not granted SELECT on alembic_version.
    # Head is bound in the coordinator permit; its migration proof is checked
    # by the public gate rather than granting access to an owner control table.


@dataclass(frozen=True)
class AuthenticatedTenant:
    tenant_id: UUID
    principal_id: UUID


class IdentityVerifier(Protocol):
    def verify(self, material: object) -> AuthenticatedTenant: ...


RepositoryFactory = Callable[[Session, UUID], object]


@dataclass(frozen=True)
class ProviderFactories:
    security: RepositoryFactory
    configuration: RepositoryFactory | None = None


def _fixed_modules(source_root: Path, pins: Mapping[str, str]) -> dict[str, Any]:
    """Never load unavailable or different provider source as approved bytecode."""
    for relative, digest in pins.items():
        try:
            data = (source_root / relative).read_bytes()
        except OSError:
            raise RuntimeUnavailable("fixed provider is not installed") from None
        if hashlib.sha256(data).hexdigest() != digest:
            raise RuntimeUnavailable("fixed provider bytes differ")
    if not pins:
        raise RuntimeUnavailable("provider binding is missing")
    # An adapter can hold cached models/types from a different source tree.
    # Check every bound Python module, including transitive imports and packages.
    modules: dict[str, Any] = {}
    for relative in pins:
        if not relative.endswith(".py"):
            continue
        name = relative.removesuffix(".py").replace("/", ".")
        name = name.removesuffix(".__init__")
        try:
            module = importlib.import_module(name)
        except ImportError:
            raise RuntimeUnavailable(
                "fixed provider dependency is unavailable"
            ) from None
        expected = source_root / relative
        module_file = getattr(module, "__file__", None)
        if (
            not isinstance(module_file, str)
            or Path(module_file).resolve() != expected.resolve()
        ):
            raise RuntimeUnavailable("provider import resolved outside fixed source")
        modules[name] = module
    return modules


def fixed_provider_modules(source_root: Path) -> dict[str, Any]:
    return _fixed_modules(source_root, FIXED_PROVIDER_FILES)


def fixed_readonly_modules(
    source_root: Path, group: Literal["A", "L", "F", "C"]
) -> dict[str, Any]:
    return _fixed_modules(source_root, FIXED_READONLY_FILES[group])


def fixed_l_values(source_root: Path, value: str | URL) -> Any:
    modules = fixed_readonly_modules(source_root, "L")
    return modules["ferx.modules.instances.provider_ports"].PgLValuesSource(
        value.render_as_string(hide_password=False) if isinstance(value, URL) else value
    )


def fixed_provider_factories(source_root: Path) -> ProviderFactories:
    modules = fixed_provider_modules(source_root)
    d = modules["ferx.modules.security.postgres"]
    g = modules["ferx.modules.configuration.postgres"]
    return ProviderFactories(
        cast(RepositoryFactory, d.PostgresSecurityRepository),
        cast(RepositoryFactory, g.PostgresRepository),
    )


@dataclass(frozen=True)
class SharedTransaction:
    tenant_id: UUID
    transaction_id: UUID
    security_repository: object
    repository: object | None  # G absent means its path is closed
    participant_session: Session = field(repr=False)

    def require_participant(self, session: object, tenant_id: UUID) -> None:
        if session is not self.participant_session or tenant_id != self.tenant_id:
            raise RuntimeUnavailable("participant is outside the shared transaction")
        if not self.participant_session.in_transaction():
            raise RuntimeUnavailable("shared transaction has ended")


class P1Runtime:
    """One session/transaction for D audit and G changes; no business defaults."""

    def __init__(
        self,
        permit: ExecutionPermit,
        sessions: Callable[[], Session],
        identity: IdentityVerifier | None,
        providers: ProviderFactories | None,
        commit_unknown: Callable[[], Exception] | None = None,
        *,
        current: M2RuntimeBinding | None = None,
        configuration_admission: Any = None,
    ) -> None:
        if permit.purpose != "RUNTIME":
            raise RuntimeUnavailable(
                "candidate verification is not application admission"
            )
        self._sessions, self._identity, self._providers = sessions, identity, providers
        self._current = current
        self._configuration_admission = configuration_admission
        self._unknown = commit_unknown or (
            lambda: CommitUncertain("recover original operation and request key")
        )

    @classmethod
    def from_url(
        cls,
        value: str | URL,
        permit: ExecutionPermit,
        identity: IdentityVerifier | None,
        source_root: Path,
    ) -> P1Runtime:
        if permit.purpose != "RUNTIME" or identity is None:
            raise RuntimeUnavailable("identity or runtime admission is unavailable")
        providers = fixed_provider_factories(source_root)
        engine = runtime_engine(value, permit)
        return cls(
            permit,
            sessionmaker(bind=engine, expire_on_commit=False),
            identity,
            providers,
        )

    @classmethod
    def from_m2_url(
        cls,
        value: str | URL,
        permit: ExecutionPermit,
        identity_application: Any,
        source_root: Path,
        task_spec_reader: Callable[[], Mapping[str, object]],
        evidence_root: Path,
        *,
        require_configuration: bool = False,
    ) -> P1Runtime:
        """Compose D independently; G is loaded only for a requested G path."""
        current = M2RuntimeBinding(permit, task_spec_reader, evidence_root)
        modules = fixed_m2_modules(source_root, "D")
        identity = M2IdentityVerifier(identity_application, source_root, current)
        configuration: RepositoryFactory | None = None
        g_admission: Any = None
        if require_configuration:
            g = fixed_m2_modules(source_root, "G")
            try:
                g_admission = g["ferx.modules.configuration.dev"].DevRuntimeAdmission()
            except ValueError:
                raise RuntimeUnavailable("G COMMON-M2 caller is not admitted") from None
            configuration = g["ferx.modules.configuration.postgres"].PostgresRepository
        providers = ProviderFactories(
            modules["ferx.modules.security.postgres"].PostgresSecurityRepository,
            configuration,
        )
        engine = runtime_engine(value, permit)
        factory = sessionmaker(bind=engine, expire_on_commit=False)

        def sessions() -> Session:
            current.require_current()
            if g_admission is not None:
                g_admission.require_current()
            return factory()

        return cls(
            permit,
            sessions,
            identity,
            providers,
            current=current,
            configuration_admission=g_admission,
        )

    def original_outcome(
        self,
        material: object,
        request_key: UUID,
        reader: Callable[[SharedTransaction, UUID], object],
    ) -> object:
        """Delegate one original-key read to its owner; never resend or infer approval."""
        if (
            self._current is None
            or type(request_key) is not UUID
            or request_key.int == 0
        ):
            raise RuntimeUnavailable("current M2 original request key required")
        if not callable(reader):
            raise RuntimeUnavailable("original outcome owner is unavailable")
        with self.transaction(material) as transaction:
            return reader(transaction, request_key)

    @contextmanager
    def transaction(self, material: object) -> Iterator[SharedTransaction]:
        # Verify trusted identity before opening a session; bare request tenant
        # IDs, L/C substitutes and missing maintained verifier never activate.
        if self._identity is None or self._providers is None:
            raise RuntimeUnavailable("identity or fixed provider is unavailable")
        if self._current is None and self._providers.configuration is None:
            raise RuntimeUnavailable("M1 fixed configuration provider required")
        if self._current is not None:
            self._current.require_current()
        identity = self._identity.verify(material)
        if (
            type(identity) is not AuthenticatedTenant
            or type(identity.tenant_id) is not UUID
            or type(identity.principal_id) is not UUID
            or identity.tenant_id.int == 0
            or identity.principal_id.int == 0
        ):
            raise RuntimeUnavailable("trusted tenant identity is invalid")
        session = self._sessions()
        completed = False
        commit_acknowledged = False
        failure: BaseException | None = None
        try:
            if session.get_bind().dialect.name != "postgresql":
                raise RuntimeUnavailable("P1 requires PostgreSQL")
            with session.begin():
                verify_runtime_connection(session)
                session.execute(
                    text("SET LOCAL search_path TO pg_catalog, public, pg_temp")
                )
                session.execute(text("SET LOCAL statement_timeout = '10s'"))
                session.execute(text("SET LOCAL lock_timeout = '5s'"))
                verify_business_schema(session)
                session.execute(
                    text(
                        "SELECT pg_catalog.set_config('ferx.tenant_id', :tenant, true)"
                    ),
                    {"tenant": str(identity.tenant_id)},
                )
                d = self._providers.security(session, identity.tenant_id)
                g = (
                    None
                    if self._providers.configuration is None
                    else self._providers.configuration(session, identity.tenant_id)
                )
                for repository in (d, g):
                    if repository is None:
                        continue
                    if (
                        getattr(repository, "session", None) is not session
                        or getattr(repository, "tenant_id", None) != identity.tenant_id
                    ):
                        raise RuntimeUnavailable(
                            "repository is outside the shared session"
                        )

                def recheck() -> None:
                    if self._current is None:
                        return
                    self._current.require_current()
                    if self._configuration_admission is not None:
                        try:
                            self._configuration_admission.verify_session(session)
                        except ValueError:
                            raise RuntimeUnavailable(
                                "current G owning connection is unavailable"
                            ) from None
                    verify = getattr(self._identity, "verify_in_transaction", None)
                    if not callable(verify) or verify(material, session) != identity:
                        raise RuntimeUnavailable("owning transaction identity changed")

                recheck()
                yield SharedTransaction(identity.tenant_id, uuid4(), d, g, session)
                recheck()
                session.flush()
                recheck()
                completed = True
            commit_acknowledged = True
        except SQLAlchemyError:
            failure = (
                self._unknown()
                if completed
                else RuntimeUnavailable("database transaction failed and rolled back")
            )
            raise failure from None
        except BaseException as error:
            failure = error
            if completed and isinstance(error, Exception):
                failure = self._unknown()
                raise failure from None
            raise
        finally:
            try:
                session.close()
            except (PsycopgError, SQLAlchemyError):
                # Preserve the business/commit outcome even when cleanup also
                # fails. Never expose driver details or retry a committed write.
                if failure is not None:
                    failure.add_note(
                        "Session cleanup also failed; original outcome is preserved."
                    )
                elif commit_acknowledged:
                    raise CommittedCleanupFailed(
                        "transaction committed; connection cleanup failed; "
                        "recover original operation and request key"
                    ) from None
                else:
                    raise RuntimeUnavailable("connection cleanup failed") from None


@dataclass(frozen=True)
class AdmittedDevApplications:
    """Actual fixed DEV applications; injected authority ports are not certified."""

    identity: Any
    security: Any
    configuration: Any
    audit: Any
    sessions: Callable[[], Session] = field(repr=False)
    engine: Engine = field(repr=False)
    security_ports: Any = None
    configuration_ports: Any = None
    object_references: Any = None
    runtime_current: M2RuntimeBinding | None = field(default=None, repr=False)


class CRecordOnlyLApproval:
    """L approval port over exact C public same-transaction record consumption.

    One whole L profile is quantity=1. C binds action/target/raw parameter hash/
    quantity/target revision into its own digest; L's raw hash is never passed
    off as that C digest. An already approved, claimed C operation is required.
    This creates no approval/claim or runtime authority.
    """

    consumes_in_transaction = True

    def __init__(
        self,
        source_root: Path,
        gateway: Any,
        *,
        current: M2RuntimeBinding | None = None,
    ) -> None:
        self._current = current
        if current is not None:
            current.require_c_approval()
        modules = (
            fixed_readonly_modules(source_root, "C")
            if current is None
            else fixed_m2_modules(source_root, "C")
        )
        l = fixed_readonly_modules(source_root, "L")
        owner = modules["ferx.modules.workflow.gateway"]
        if type(gateway) is not owner.RecordOnlyGateway:
            raise RuntimeUnavailable("actual fixed C same-transaction gateway required")
        self._gateway = gateway
        self._binding_digest = modules["ferx.modules.workflow.rules"].binding_digest
        self._proof_type = l["ferx.modules.instances.runtime_publish"].ClaimProof
        self._fence = l["ferx.modules.instances.runtime_publish"].PgCApprovalFence()

    def available(self) -> bool:
        return True

    def source(self) -> str:
        return "C_RECORD_ONLY_FIXED_SAME_TRANSACTION"

    def verify_in_transaction(
        self,
        cursor: Any,
        tenant_id: str,
        proof: Any,
        target_ref: str,
        bound_digest: str,
    ) -> bool:
        if self._current is not None:
            self._current.require_c_approval()
        if type(proof) is not self._proof_type:
            return False
        parts = target_ref.split(":")
        if len(parts) != 4 or parts[0] != "l.instance_profile" or parts[1] != tenant_id:
            return False
        try:
            if str(UUID(parts[1])) != tenant_id or str(UUID(parts[2])) != parts[2]:
                return False
            revision = int(parts[3])
            if (
                revision < 1
                or str(revision) != parts[3]
                or not re.fullmatch(r"[0-9a-f]{64}", bound_digest)
            ):
                return False
        except (ValueError, TypeError):
            return False
        digest = self._binding_digest(
            target_ref=target_ref,
            action="record",
            param_digest=bound_digest,
            quantity=1,
            revision=revision,
        )
        # C alone verifies approval expiry, exact lease/holder/proof/intent and
        # persists consumption inside the caller's transaction. Never select
        # or mutate its private tables or use its separate-transaction consume.
        if not self._fence.verify_in_transaction(
            cursor, tenant_id, proof, target_ref, digest
        ):
            return False
        try:
            if self._current is not None:
                self._current.require_c_approval()
            result = self._gateway.consume_in_transaction(
                cursor,
                tenant_id=tenant_id,
                operation_id=proof.operation_id,
                claim_proof_id=proof.claim_proof_id,
                holder_id=proof.holder_id,
                lease_epoch=proof.lease_epoch,
                target_ref=target_ref,
                bound_digest=digest,
            )
            if self._current is not None:
                self._current.require_c_approval()
        except Exception:  # noqa: BLE001 -- peer refusal must roll back its caller transaction
            raise PsycopgError("current C transaction consumption refused") from None
        return isinstance(result, str) and result == "SIMULATED_RECORDED"


def fixed_c_record_gateway(
    source_root: Path,
    value: str | URL,
    permit: ExecutionPermit,
    *,
    current: M2RuntimeBinding | None = None,
) -> Any:
    """Server composition input; gateway construction issues no approval."""
    if permit.purpose != "RUNTIME":
        raise RuntimeUnavailable("C gateway requires restricted runtime")
    if current is not None:
        if current._permit != permit:
            raise RuntimeUnavailable("C gateway runtime binding differs")
        current.require_c_approval()
    modules = (
        fixed_readonly_modules(source_root, "C")
        if current is None
        else fixed_m2_modules(source_root, "C")
    )
    url = bound_url(value, permit, owner=False)
    gateway = modules["ferx.modules.workflow.gateway"].RecordOnlyGateway(
        url.render_as_string(hide_password=False)
    )
    if current is not None:
        current.require_c_approval()
    return gateway


@dataclass(frozen=True)
class LPublishInputs:
    """Credential-bound L inputs; C approval is still supplied by its owner."""

    trusted_context: Any
    store: Any
    permission: Any
    audit: Any
    request_outcome: Callable[[object], Any]


def admitted_l_publish_inputs(
    source_root: Path,
    applications: AdmittedDevApplications,
    credentials: object,
    permit: ExecutionPermit,
    task_spec_reader: Callable[[], Mapping[str, object]],
    evidence_root: Path,
    *,
    current: M2RuntimeBinding | None = None,
) -> LPublishInputs:
    """Bind fixed L COMMITTED writes to current COMMON/D/G restricted DEV.

    Admission is rechecked before each L connection. Identity comes from D;
    namespace grants, C claims and G enablement are never manufactured here.
    The protected task reader is a server composition input, not request JSON.
    """
    import os

    if current is not None and (
        current._permit != permit
        or applications.runtime_current is not current
        or current._root != evidence_root
        or current._reader is not task_spec_reader
    ):
        raise RuntimeUnavailable("L applications differ from current M2 binding")
    d_g = _application_provider_modules(source_root, current)
    l = fixed_readonly_modules(source_root, "L")
    d_class = d_g["ferx.modules.security.consumer_ports"].ConsumerPorts
    g_class = d_g["ferx.modules.configuration.consumer_ports"].ConfigurationVersionPort
    if (
        type(applications.security_ports) is not d_class
        or type(applications.configuration_ports) is not g_class
        or permit.purpose != "RUNTIME"
    ):
        raise RuntimeUnavailable("actual credential-bound D/G runtime ports required")

    def require_current() -> None:
        if current is not None:
            current.require_current()
            return
        try:
            spec = dict(task_spec_reader())
            context_record = json.loads(os.environ["FERX_DEV_TASK_CONTEXT"])
            if (
                spec.get("actual_dev_head") != HEAD
                or context_record.get("task_id") != TASK_ID
                or context_record.get("base_commit") != BASE_COMMIT
                or context_record.get("source_commit") != permit.source_commit
                or load_admitted_runtime(spec, permit.source_commit, evidence_root)
                != permit
            ):
                raise ValueError()
        except (OSError, ValueError, KeyError, TypeError, RuntimeUnavailable):
            raise RuntimeUnavailable(
                "current 0004 L write admission unavailable"
            ) from None

    require_current()
    bound_d = applications.security_ports.bind(credentials)

    def verify_l_identity() -> Any:
        try:
            return bound_d.verify_identity()
        except Exception:  # peer identity errors may contain credentials
            if current is None:
                raise
            raise RuntimeUnavailable("current D identity unavailable for L") from None

    verified = verify_l_identity()
    context = verified.trusted_context
    if verified.decision != "VERIFIED" or context is None:
        raise RuntimeUnavailable("current D identity required for L")
    bound_g = applications.configuration_ports.bind(credentials)
    require_current()
    bridge = l["ferx.modules.instances.consumer_bridge"]
    owner = l["ferx.modules.instances.runtime_publish"]
    url = bound_url(applications.engine.url, permit, owner=False)
    connection_url = url.render_as_string(hide_password=False)

    def connect(value: str) -> Any:
        try:
            require_current()
            if value != connection_url:
                raise RuntimeUnavailable("L connection differs from admitted runtime")
            connection = owner._default_connect(value)
        except (RuntimeUnavailable, PsycopgError):
            raise l["ferx.modules.instances.runtime_store"].StoreUnreadable(
                "current admitted L store unavailable"
            ) from None
        try:
            _clear_session_state(connection)
            with connection.transaction(), connection.cursor() as cursor:
                cursor.execute(
                    "SELECT current_database(),current_user,session_user,"
                    "current_setting('server_version_num')::int / 10000"
                )
                if cursor.fetchone() != (DATABASE, RUNTIME, RUNTIME, 17):
                    raise RuntimeUnavailable("L actual connection binding mismatch")
            require_current()
            return connection
        except (
            PsycopgError,
            RuntimeUnavailable,
            ValueError,
            TypeError,
            AttributeError,
        ):
            connection.close()
            raise l["ferx.modules.instances.runtime_store"].StoreUnreadable(
                "current admitted L store unavailable"
            ) from None

    committed = l["ferx.modules.instances.commit_0004"]
    g_state = bridge.GModuleState(bound_g, str(context.tenant_id))
    store = committed.committed_store(
        connection_url,
        g_state,
        g_switched=True,
        connector=connect,
    )
    permission = bridge.DConsumerPermissionAdapterV2(
        bound_d,
        bridge.L_PROFILE_FIELDS,
        require_runtime=True,
        expected_task_id="P1-COMMON-M2-01" if current is not None else TASK_ID,
    )
    trusted_type = l["ferx.modules.instances.service"].TrustedContext

    def request_outcome(request_key: object) -> Any:
        # Original-key recovery remains a read. Recheck current identity and
        # admission; never infer a retry, C approval or success from UNKNOWN.
        if current is not None and (
            type(request_key) is not UUID or request_key.int == 0
        ):
            raise RuntimeUnavailable("L current original UUID key required")
        require_current()
        identity = verify_l_identity()
        current_context = identity.trusted_context
        trusted = None
        if (
            identity.decision == "VERIFIED"
            and current_context is not None
            and current_context.tenant_id == context.tenant_id
            and current_context.principal_id == context.principal_id
        ):
            trusted = trusted_type(
                str(current_context.tenant_id), str(current_context.principal_id)
            )
        result = committed.request_outcome(
            trusted,
            str(request_key) if current is not None else request_key,
            store=store,
            permission=permission,
        )
        if current is not None:
            require_current()
            reread = verify_l_identity()
            observed = reread.trusted_context
            if (
                reread.decision != "VERIFIED"
                or observed is None
                or observed.tenant_id != context.tenant_id
                or observed.principal_id != context.principal_id
                or observed.identity_revision != context.identity_revision
                or observed.policy_revision != context.policy_revision
            ):
                raise RuntimeUnavailable("current D identity changed during L readback")
            if getattr(result, "code", None) in {
                "COMMITTED",
                "UNKNOWN",
                "PENDING",
                "ABSENT",
            }:
                decision = permission.decide(
                    str(context.tenant_id),
                    str(context.principal_id),
                    committed.READ_ACTION,
                    f"l.instance_profile:{context.tenant_id}",
                )
                if (
                    decision is None
                    or g_state(str(context.tenant_id), "L") != "ENABLED"
                ):
                    raise RuntimeUnavailable("current L readback authority unavailable")
            require_current()
        return result

    require_current()
    return LPublishInputs(
        trusted_type(str(context.tenant_id), str(context.principal_id)),
        store,
        permission,
        l["ferx.modules.instances.d_consumer"].DConsumerAuditAppender(bound_d),
        request_outcome,
    )


@dataclass(frozen=True)
class FSignalsInputs:
    """Exact F owner inputs; synthetic DEV values do not activate a module."""

    schema: Any
    reference: Any
    values: Any


def fixed_f_signals(
    source_root: Path, *, current: M2RuntimeBinding | None = None
) -> FSignalsInputs:
    modules = fixed_readonly_modules(source_root, "F")
    owner = modules["ferx.modules.ops.signals_config"]
    types = _application_provider_modules(source_root, current)[
        "ferx.modules.configuration.types"
    ]
    return FSignalsInputs(
        types.Schema.model_validate(owner.f_ops_signals_schema()),
        types.ValuesRef.model_validate(owner.f_ops_signals_values_ref()),
        owner.FOpsSignalsValues(),
    )


class ConsumerValues:
    """Route only exact owner keys; keep other installed values ports."""

    def __init__(self, fallback: Any, l_values: Any, f_values: Any) -> None:
        self._fallback = fallback
        self._l = l_values
        self._f = f_values

    def read(
        self,
        context: Any,
        module_id: str,
        config_key: str,
        schema_version: str,
        reference: Any,
    ) -> Any:
        if module_id == "F":
            if (config_key, schema_version) != (
                "ops.signals",
                "f.ops.signals.m1-proposed",
            ) or self._f is None:
                raise LookupError("fixed F values unavailable")
            provider = self._f
        elif (module_id, config_key) == ("L", "instance.profile"):
            if self._l is None:
                raise LookupError("fixed L values unavailable")
            provider = self._l
        else:
            provider = self._fallback
        if provider is None:
            raise LookupError("values provider unavailable")
        return provider.read(context, module_id, config_key, schema_version, reference)


class RegisteredConsumerCatalog:
    """Augment finite G registrations; retain owner schemas for other keys."""

    def __init__(
        self,
        source_root: Path,
        owner: Any,
        connector_schemas: Mapping[UUID, Any] | None = None,
        configuration_schemas: tuple[Any, ...] = (),
        *,
        current: M2RuntimeBinding | None = None,
    ) -> None:
        modules = _application_provider_modules(source_root, current)
        self._types = modules["ferx.modules.configuration.types"]
        original = self._types.Registry.model_validate(owner.registry())
        self._owner = owner
        self._catalog = modules[
            "ferx.modules.configuration.consumer_catalog"
        ].ConsumerCatalog(
            modules=original.modules,
            connector_schemas=connector_schemas,
            configuration_schemas=configuration_schemas,
        )

    def registry(self) -> Any:
        return self._catalog.registry()

    def schema(self, module_id: str, config_key: str, version: str) -> Any:
        fixed = self._catalog.schema(module_id, config_key, version)
        if fixed is not None:
            return fixed
        definition = next(
            (item for item in self.registry().modules if item.module_id == module_id),
            None,
        )
        if definition is None or config_key not in definition.configuration_keys:
            return None
        # The L profile's canonical shape cannot be replaced with an old schema.
        if module_id == "L" and config_key == "instance.profile":
            return None
        raw = self._owner.schema(module_id, config_key, version)
        if raw is None:
            return None
        schema = self._types.Schema.model_validate(raw)
        if (schema.module_id, schema.config_key, schema.schema_version) != (
            module_id,
            config_key,
            version,
        ):
            raise RuntimeUnavailable("owner schema binding differs")
        return schema


@dataclass(frozen=True)
class AssetReference:
    """Bounded A metadata observation; no asset body or execution permission."""

    object_ref: str
    tenant_id: UUID
    asset_id: UUID
    revision: int
    provider_source: str = PROVIDER_SOURCES["A"]
    runtime_authorization: Literal[False] = False


class AssetReferencePort:
    """Server-installed fixed A public lookup, bound to actual D credentials."""

    def __init__(
        self,
        source_root: Path,
        service: Any,
        security_ports: Any,
        configuration_ports: Any,
        l_values: Any,
    ) -> None:
        modules = fixed_readonly_modules(source_root, "A")
        if type(service) is not modules["ferx.modules.data.service"].DataModuleService:
            raise RuntimeUnavailable("actual fixed A public service required")
        self._service, self._security, self._configuration, self._values = (
            service,
            security_ports,
            configuration_ports,
            l_values,
        )
        self._context_type = modules["ferx.modules.data.types"].TrustedContext

    def bind(self, credentials: object) -> BoundAssetReferences:
        return BoundAssetReferences(
            self,
            self._security.bind(credentials),
            self._configuration.bind(credentials),
        )


class BoundAssetReferences:
    def __init__(
        self, owner: AssetReferencePort, security: Any, configuration: Any
    ) -> None:
        self._owner, self._security, self._configuration = (
            owner,
            security,
            configuration,
        )

    def resolve(
        self,
        object_ref: str,
        *,
        tenant_id: UUID | None = None,
        expected_revision: int | None = None,
    ) -> AssetReference:
        try:
            identifier = UUID(object_ref)
            if identifier.version != 4 or object_ref != str(identifier):
                raise ValueError("canonical A UUIDv4 reference required")
            if expected_revision is not None and (
                type(expected_revision) is not int or expected_revision < 1
            ):
                raise ValueError("strict expected A revision required")
            verified = self._security.verify_identity()
            context = verified.trusted_context
            if (
                verified.decision != "VERIFIED"
                or context is None
                or (tenant_id is not None and tenant_id != context.tenant_id)
            ):
                raise ValueError("current D tenant identity required")
            permit = self._security.decide(
                "a.asset.read",
                object_ref,
                ("asset_id", "revision"),
                tenant_id=context.tenant_id,
                principal_id=context.principal_id,
            )
            if (
                permit.decision != "ALLOW"
                or permit.runtime_authorization is not True
                or permit.tenant_id != context.tenant_id
                or permit.principal_id != context.principal_id
                or not {"asset_id", "revision"} <= set(permit.allowed_fields)
            ):
                raise ValueError("current admitted D asset permission required")
            for module_id in ("A", "L"):
                state = self._configuration.module_state(module_id)
                if getattr(state, "data", {}).get("state") != "ENABLED":
                    raise ValueError("current module disabled or unavailable")
            version = self._configuration.read("L", "instance.profile")
            metadata = getattr(version, "data", {})
            if (
                metadata.get("tenant_id") != str(context.tenant_id)
                or metadata.get("is_current") is not True
            ):
                raise ValueError("current tenant profile version required")
            snapshot = self._owner._values.read(
                context,
                "L",
                "instance.profile",
                metadata["schema_version"],
                metadata["reference"],
            )
            # L's public port rehashes and checks the current immutable pointer.
            if snapshot.get("current") is not True or snapshot.get("tenant_id") != str(
                context.tenant_id
            ):
                raise ValueError("current tenant L values required")
            if snapshot["values"]["module_selection"]["A"] != "SELECTED":
                raise ValueError("A is outside the current instance profile")
            a_context = self._owner._context_type(
                tenant_id=str(context.tenant_id), principal_id=str(context.principal_id)
            )
            record, error = self._owner._service.get_asset(
                str(context.tenant_id), str(identifier), a_context
            )
            if (
                error is not None
                or record is None
                or record.asset_id != str(identifier)
                or record.tenant_id != str(context.tenant_id)
                or type(record.revision) is not int
                or record.revision < 1
                or expected_revision is not None
                and expected_revision != record.revision
            ):
                raise ValueError("A reference or revision unavailable")
            current = self._security.verify_identity()
            now = current.trusted_context
            if (
                current.decision != "VERIFIED"
                or now is None
                or (
                    now.tenant_id,
                    now.principal_id,
                    now.identity_revision,
                    now.policy_revision,
                )
                != (
                    context.tenant_id,
                    context.principal_id,
                    context.identity_revision,
                    context.policy_revision,
                )
                or self._owner._values.current_reference(str(context.tenant_id))
                != metadata["reference"]
            ):
                raise ValueError("identity or immutable profile changed during lookup")
            final_permit = self._security.decide(
                "a.asset.read",
                object_ref,
                ("asset_id", "revision"),
                tenant_id=context.tenant_id,
                principal_id=context.principal_id,
            )
            if (
                final_permit.decision != "ALLOW"
                or final_permit.runtime_authorization is not True
                or final_permit.tenant_id != context.tenant_id
                or final_permit.principal_id != context.principal_id
                or not {"asset_id", "revision"} <= set(final_permit.allowed_fields)
            ):
                raise ValueError("D asset permission changed during lookup")
            for module_id in ("A", "L"):
                if (
                    getattr(
                        self._configuration.module_state(module_id), "data", {}
                    ).get("state")
                    != "ENABLED"
                ):
                    raise ValueError("module state changed during lookup")
            final_version = getattr(
                self._configuration.read("L", "instance.profile"), "data", {}
            )
            if (
                any(
                    final_version.get(key) != metadata.get(key)
                    for key in (
                        "tenant_id",
                        "version_id",
                        "configuration_revision",
                        "reference",
                    )
                )
                or final_version.get("is_current") is not True
            ):
                raise ValueError("G profile pointer changed during lookup")
            return AssetReference(
                object_ref, context.tenant_id, identifier, record.revision
            )
        except Exception:  # noqa: BLE001 -- close and sanitize arbitrary owner-port failure
            raise RuntimeUnavailable("current A object reference unavailable") from None

    def current_revision(self, object_ref: str) -> str:
        """E adapter observation; caller still performs its C/D/G execution gates."""
        return str(self.resolve(object_ref).revision)


class ConfigurationAuditParticipant:
    """Append fixed D audit through G's actual active participant session."""

    def __init__(
        self,
        source_root: Path,
        admission: Any,
        *,
        current: M2RuntimeBinding | None = None,
    ) -> None:
        self._root, self._admission, self._current = source_root, admission, current
        self._modules = _application_provider_modules(source_root, current)

    def append(self, transaction: Any, event: Any) -> Any:
        self._admission.require_current()
        modules = _application_provider_modules(self._root, self._current)
        g = modules["ferx.modules.configuration.types"]
        d = modules["ferx.modules.security.management"]
        postgres = modules["ferx.modules.security.postgres"]
        session = transaction.participant_session
        if (
            type(event) is not g.AuditInput
            or not isinstance(session, Session)
            or not session.in_transaction()
            or type(transaction.transaction_id) is not UUID
            or transaction.transaction_id.int == 0
            or transaction.tenant_id != event.tenant_id
            or getattr(transaction.repository, "session", None) is not session
            or getattr(transaction.repository, "tenant_id", None) != event.tenant_id
        ):
            raise RuntimeUnavailable("audit participant is outside G transaction")
        session = cast(Session, session)
        if self._current is not None:
            self._admission.verify_session(session)
        current = session.execute(
            text("SELECT current_setting('ferx.tenant_id', true)")
        ).scalar_one()
        if current != str(event.tenant_id):
            raise RuntimeUnavailable("audit tenant differs from active transaction")
        verify_runtime_connection(session)
        # The exact canonical G metadata includes target, original parameter
        # digest, identity/policy revisions and C evidence when present. D's
        # bounded payload stores its digest; G's request binds the audit receipt.
        record_event = d.AuditEvent(
            event_id=event.event_id,
            event_type=event.event_type,
            tenant_id=event.tenant_id,
            entity_id=event.entity_id,
            occurred_at=event.occurred_at,
            schema_version="d.audit.v1-proposed",
            trace_id=event.trace_id,
            correlation_id=event.correlation_id,
            actor_id=event.actor_id,
            action=event.operation,
            result="RECORDED",
            payload=d.AuditPayload(
                parameter_digest=d.canonical_digest(event.model_dump(mode="json")),
                before_digest=None
                if event.before_revision is None
                else d.canonical_digest({"revision": event.before_revision}),
                after_digest=d.canonical_digest({"revision": event.after_revision}),
                reason_ref=event.approval_reason_ref,
            ),
        )
        audit_ref = uuid4()
        postgres.PostgresSecurityRepository(session, event.tenant_id).add_audit(
            d.AuditRecord(
                audit_ref=audit_ref,
                event=record_event,
                payload_digest=d.canonical_digest(record_event.model_dump(mode="json")),
            )
        )
        if self._current is not None:
            self._current.require_current()
        return g.ParticipantEvidence(
            source_kind="SYNTHETIC_SAME_TRANSACTION",
            transaction_id=transaction.transaction_id,
            tenant_id=event.tenant_id,
            principal_id=event.actor_id,
            operation=event.operation,
            target=event.target,
            payload_digest=event.payload_digest,
            evidence_ref=audit_ref,
            confirmed=True,
        )


def admitted_dev_applications(
    value: str | URL,
    permit: ExecutionPermit,
    source_root: Path,
    *,
    issuer_policy: Any,
    public_key: Any,
    realm: Any,
    revocations: Any,
    permissions: Any,
    catalog: Any,
    values: Any = None,
    approval: Any = None,
    policies: Any = None,
    management: Any = None,
    evidence: Any = None,
    references: Any = None,
    clock: Any = None,
    consumer_resources: Any = None,
    resource_owners: Any = None,
    vocabulary: Any = None,
    l_values: Any = None,
    f_values: Any = None,
    connector_schemas: Mapping[UUID, Any] | None = None,
    configuration_schemas: tuple[Any, ...] = (),
    asset_service: Any = None,
    g_permission_credentials: Any = None,
    current: M2RuntimeBinding | None = None,
) -> AdmittedDevApplications:
    """Compose the existing COMMON DEV lane with exact new D/G applications.

    Public inputs contain credentials only. Realm/revocation/permission/catalog
    ports are server deployment inputs, never request body claims. Missing C
    claim, L values or D management authority remain closed in their owner.
    """
    import os

    if permit.purpose != "RUNTIME" or any(
        port is None for port in (realm, revocations, catalog)
    ):
        raise RuntimeUnavailable("admitted identity/authority providers required")
    if (permissions is None) == (g_permission_credentials is None):
        raise RuntimeUnavailable("one explicit G permission source required")
    if current is not None and current._permit != permit:
        raise RuntimeUnavailable("application M2 runtime binding differs")
    modules = _application_provider_modules(source_root, current)
    if f_values is not None:
        owned_f = fixed_f_signals(source_root, current=current)
        if type(f_values) is not type(owned_f.values):
            raise RuntimeUnavailable("actual fixed F public values source required")
        types = modules["ferx.modules.configuration.types"]
        schemas = tuple(types.Schema.model_validate(s) for s in configuration_schemas)
        for schema in schemas:
            if schema.module_id == "F" and schema != owned_f.schema:
                raise RuntimeUnavailable("F schema differs from fixed owner")
        configuration_schemas = (
            schemas if owned_f.schema in schemas else (*schemas, owned_f.schema)
        )
    catalog = RegisteredConsumerCatalog(
        source_root,
        catalog,
        connector_schemas,
        configuration_schemas,
        current=current,
    )
    l_adapter = None
    if l_values is not None:
        l_modules = fixed_readonly_modules(source_root, "L")
        if (
            type(l_values)
            is not l_modules["ferx.modules.instances.provider_ports"].PgLValuesSource
        ):
            raise RuntimeUnavailable("actual fixed L public values source required")
        l_adapter = modules["ferx.modules.configuration.values_adapter"].LValuesAdapter(
            l_values
        )
    if l_values is not None or f_values is not None:
        values = ConsumerValues(values, l_adapter, f_values)
    d_dev = modules["ferx.modules.security.dev"]
    g_dev = modules["ferx.modules.configuration.dev"]
    d_admission, g_admission = (
        d_dev.DevRuntimeAdmission(),
        g_dev.DevRuntimeAdmission(),
    )
    try:
        context = json.loads(os.environ["FERX_DEV_TASK_CONTEXT"])
    except (KeyError, ValueError):
        raise RuntimeUnavailable("current COMMON context is unavailable") from None
    if current is None:
        if (
            context.get("task_id") != TASK_ID
            or context.get("source_commit") != permit.source_commit
            or context.get("base_commit") != BASE_COMMIT
        ):
            raise RuntimeUnavailable("application permit differs from current source")
    else:
        current.require_current()
    engine = runtime_engine(value, permit)
    factory = sessionmaker(bind=engine, expire_on_commit=False)

    def sessions() -> Session:
        if current is not None:
            current.require_current()
        d_admission.require_current()
        g_admission.require_current()
        session = factory()
        try:
            with session.begin():
                verify_runtime_connection(session)
                verify_business_schema(session)
                if current is not None:
                    d_admission.verify_session(session)
                    g_admission.verify_session(session)
                    current.require_current()
            if current is not None:
                current.require_current()
            return session
        except BaseException:
            session.close()
            raise

    try:
        identity = modules[
            "ferx.modules.security.identity"
        ].IdentityApplication.for_admitted_dev(
            admission=d_admission,
            policy=issuer_policy,
            public_key=public_key,
            directory=modules[
                "ferx.modules.security.identity_directory"
            ].PostgresIdentityDirectory(sessions, realm, revocations),
        )
        if (resource_owners is None) != (vocabulary is None):
            raise RuntimeUnavailable(
                "resource owners and vocabulary must be jointly bound"
            )
        if resource_owners is not None:
            if policies is not None:
                raise RuntimeUnavailable("only one current D policy source")
            policies = modules[
                "ferx.modules.security.policy_source"
            ].RepositoryPolicySource.for_admitted_dev(
                d_admission,
                modules["ferx.modules.security.postgres"].PostgresSecurityUnitOfWork(
                    sessions
                ),
                resource_owners,
                vocabulary,
            )
        security = modules[
            "ferx.modules.security.application"
        ].SecurityApplication.for_admitted_dev(
            admission=d_admission,
            identity=identity,
            uow=modules["ferx.modules.security.postgres"].PostgresSecurityUnitOfWork(
                sessions
            ),
            policies=policies,
            management=management,
            evidence=evidence,
            references=references,
            clock=clock,
        )
        d_ports = modules["ferx.modules.security.consumer_ports"].ConsumerPorts(
            security, consumer_resources
        )
        if g_permission_credentials is not None:
            permissions = modules[
                "ferx.modules.configuration.permission_adapter"
            ].DPermissionAdapter(g_admission, d_ports.bind(g_permission_credentials))
        audit = ConfigurationAuditParticipant(source_root, g_admission, current=current)
        configuration = modules[
            "ferx.modules.configuration.application"
        ].ConfigurationApplication.for_admitted_dev(
            admission=g_admission,
            identity=modules[
                "ferx.modules.configuration.identity_adapter"
            ].DIdentityAdapter(identity),
            permissions=permissions,
            catalog=catalog,
            values=values,
            uow=modules["ferx.modules.configuration.postgres"].PostgresUnitOfWork(
                sessions
            ),
            audit=audit,
            approval=approval,
            clock=clock,
        )
        g_ports = modules[
            "ferx.modules.configuration.consumer_ports"
        ].ConfigurationVersionPort(configuration)
        objects = None
        if asset_service is not None:
            if l_values is None:
                raise RuntimeUnavailable("A reference requires current fixed L values")
            objects = AssetReferencePort(
                source_root, asset_service, d_ports, g_ports, l_values
            )
        if current is not None:
            current.require_current()
        return AdmittedDevApplications(
            identity,
            security,
            configuration,
            audit,
            sessions,
            engine,
            d_ports,
            g_ports,
            objects,
            current,
        )
    except BaseException:
        engine.dispose()
        raise


class GAndLPolicyMetadata:
    """Exact fixed owner ports and vocabularies; no identity, grants or approval."""

    def __init__(
        self,
        source_root: Path,
        sessions: Callable[[], Session],
        catalog: Any,
        schemas: tuple[Any, ...],
        l_values: Any,
        *,
        revision: int,
        current: M2RuntimeBinding | None = None,
    ) -> None:
        self._current = current
        modules = _application_provider_modules(source_root, current)
        l_modules = fixed_readonly_modules(source_root, "L")
        if (
            type(l_values)
            is not l_modules["ferx.modules.instances.provider_ports"].PgLValuesSource
        ):
            raise RuntimeUnavailable(
                "actual fixed L values required for owner metadata"
            )
        g = modules["ferx.modules.configuration.permission_adapter"]
        self._g_vocabulary = g.GPermissionVocabulary(
            catalog, schemas, revision=revision
        )
        self._g = g.PostgresGPermissionResources(
            modules["ferx.modules.configuration.dev"].DevRuntimeAdmission(),
            sessions,
            self._g_vocabulary,
        )
        self._l = l_modules[
            "ferx.modules.instances.d_owner_resource"
        ].LProfilePolicyResource(l_values.current_reference)
        self._d_vocabulary = modules[
            "ferx.modules.security.consumer_ports"
        ].P1ConsumerVocabulary()
        self._snapshot = modules[
            "ferx.modules.security.policy_source"
        ].VocabularySnapshot
        self.read_actions()

    def read_actions(self) -> Any:
        if self._current is not None:
            self._current.require_current()
        g = self._g_vocabulary.read_actions()
        d = self._d_vocabulary.read_actions()
        if g["revision"] != d.revision:
            raise RuntimeUnavailable("owner vocabulary revisions disagree")
        result = self._snapshot.model_validate(
            {
                "revision": d.revision,
                "actions": [*d.actions, *g["actions"]],
            }
        )
        if self._current is not None:
            self._current.require_current()
        return result

    def resolve_reference(
        self,
        tenant_id: UUID,
        context: Any,
        resource_ref: str,
    ) -> Any:
        if self._current is not None:
            self._current.require_current()
        if resource_ref.startswith("l.instance_profile:"):
            result = self._l.resolve_reference(tenant_id, context, resource_ref)
        elif resource_ref.startswith(("config:", "create:", "module:", "registry:")):
            result = self._g.resolve_reference(tenant_id, context, resource_ref)
        else:
            result = None
        if self._current is not None:
            self._current.require_current()
        return result

    def resolve(self, tenant_id: UUID, reference: Any) -> Any:
        if self._current is not None:
            self._current.require_current()
        kind = getattr(reference, "object_type", None)
        if kind == "instance_profile":
            result = self._l.resolve(tenant_id, reference)
        elif isinstance(kind, str) and kind.startswith("g."):
            result = self._g.resolve(tenant_id, reference)
        else:
            result = None
        if self._current is not None:
            self._current.require_current()
        return result


# M2 input sources are exact byte selections, not approvals or runtime grants.
M2_PROVIDER_SOURCES = {
    "D": "95023c99b94441ef9853deb1d31663ef188ce423",
    "C": "0a1561805cb9234bbee6e01cfd77a3ff733bf5e1",
    "G": "4ca5400c9c724b9849a04c0d1019525644558a65",
    "F": "964d0321b562590b270a2b5d90953d91c559f854",
}
M2_FIXED_PROVIDER_FILES: dict[str, dict[str, str]] = {
    "D": {
        "ferx/modules/security/management.py": "253371806354be08f15ddfe10f999002bf7d4a41e14249d03ae6e712af894be4",
        "ferx/modules/security/types.py": "1152383ae4f9ce120cd90dedae7c0623c523d6cc129fbc212ac198e61fd459cf",
        "ferx/modules/security/dev.py": "b01d9e47c3b08bda74bd299a4b1f10fc73219e870e965f1ac59a8260ee88b688",
        "ferx/modules/security/models.py": "a90fecdf745929ba8d4533fca98bf6527d9a3b06d411776d0d827e6d4a933a85",
        "ferx/modules/security/service.py": "5179b556219372b5d2654ed53ff00db948a3bf772c19fc5889c251cb99264055",
        "ferx/modules/security/README.md": "745412a538ba5a1c30e2a02f08ebe6e7552350605d4bfc183a4b75cab5563400",
        "ferx/modules/security/ports.py": "eb3171b83b0f3facd282a6ca7a16348a30a35971fef0db0ebf3b05daea342576",
        "ferx/modules/security/identity.py": "aa1671d89910d827c6d277e50cc2fb9c248afc68b0cc29701b29a6a431f97f42",
        "ferx/modules/security/repository.py": "f8f44cd20baca2a02c5c3ffe2b8b00110a9aed326fe16343b302dd80737f1d1d",
        "ferx/modules/security/identity_directory.py": "f7b0983fb35af6d786e55f345a00e48a31c16aabe21ac6a525b2df2ccfe047cc",
        "ferx/modules/security/consumer_ports.py": "c1e6de555c21f8e52fab0bb03fcde03ce0dce18b27fa82d1815e1769d218a7a1",
        "ferx/modules/security/references.py": "6a7398661675bc6f451594b49b127124ffba74e771a101ca97876bcc497f835b",
        "ferx/modules/security/application.py": "0ed3be828d1da861ac8a655ed1a51d1d33391d656ac376d44823088d901ffc18",
        "ferx/modules/security/postgres.py": "75274f9334b377c0b5f63edc4fdcf1b70c62925d5a5bfead7946cdc43f4eded3",
        "ferx/modules/security/policy_source.py": "4420b3d42df9f5f1d25cb19c603f599bf80ef588666a8bdb4fa3f7d99e79c64b",
        "ferx/modules/security/manifest.json": "dc87d9bd868f8d454d7352cc5dc35904c5d8605c9b7971909ce935abf873f124",
        "ferx/modules/security/policy.py": "14dc3e07788d4907389f474119b41b847ff1a038e882e5ced8ddaf39ebf6145e",
        "ferx/modules/security/__init__.py": "c0d3fdc9b323e629f592cb899b06a8d5b38dd2f94c7d7882bf07ab05221fa6ad",
    },
    "C": {
        "ferx/modules/workflow/README.md": "b5d4431db181d3f63b0d2275a28b7a355749844a5c3a16d9c59847fb7e14ad0f",
        "ferx/modules/workflow/__init__.py": "e12b807b288f2f1ff45b0aec9f4caf0fcc4d9ab56f175c0b4b1c4957d5747479",
        "ferx/modules/workflow/errors.py": "550323524961f4f3b8fbd2da7cd03581ea659491febf7afbf2b89deb23fb7c88",
        "ferx/modules/workflow/gateway.py": "f885058db61eb9a2d04ce203c8f594d164ef637d4ec592b5311fc73711453e52",
        "ferx/modules/workflow/manifest.json": "f5f6a489a2685b2c696c2a2e0c7610369ef7eccbfc029f9a59fcf7c50aded02a",
        "ferx/modules/workflow/memory.py": "b70b25f2013593ceac54acf8ff0d771123465b92b89bd6f499ba7354c9034ef8",
        "ferx/modules/workflow/ports.py": "84b849e3779ee9c879036da25a28de114a2647b43efb4b0b8d94a7917312eb54",
        "ferx/modules/workflow/postgres.py": "7b0eeafada6b31aaaa1126c43f267b48b4bdf0af7bf829aeee5ea11a4643dcb5",
        "ferx/modules/workflow/rules.py": "2e99fe0cf8e897f48292db292339a3cd558edc71c9359fc951712ce526e056f7",
        "ferx/modules/workflow/service.py": "de412928ef136473797294eda1146e23c397ebd067df6cbf62c4e98859422a47",
    },
    "G": {
        "ferx/modules/configuration/README.md": "94c441f60943a71837f5105de991de9d90b4d81987cfdffae731d172de46a592",
        "ferx/modules/configuration/__init__.py": "5c4915f72ceb16e7dc83cd6e5d7c2650c229bcae811c7c41094087c7f2c14176",
        "ferx/modules/configuration/application.py": "004e212260ab309c73e992902ae67a6582884cb3774936ea571bd0af832f520b",
        "ferx/modules/configuration/consumer_catalog.py": "8c4b11d79e45bb5c73fe0443b57f0f6f4d4d97393b051d4dde4ff82786f42721",
        "ferx/modules/configuration/consumer_ports.py": "710374aa35d2cf72f143ca1c19a55b2d0cf14e84a0c0cd20821e179f694f5621",
        "ferx/modules/configuration/dev.py": "dd3a13c6c33ca3fa523b9a67d39f8fbd66924286426a1e894eec9a70f98154bc",
        "ferx/modules/configuration/identity_adapter.py": "c68b7e4d6718250bc14b87a05437e472e76ba0d13453112636e47212996a117e",
        "ferx/modules/configuration/manifest.json": "220a68c37abfc5464401a72c426d2b4a5bafa6af80c591ae8a50d4ec0bf02f62",
        "ferx/modules/configuration/models.py": "eca1cb8c2dedbfb7280d51913cda8ea40dd8255c3718245c4a800bb324687d2e",
        "ferx/modules/configuration/permission_adapter.py": "5d397bb75ef6077b99108beff19a8614bc7e237e1f4a64bb6914e1b26b3c0162",
        "ferx/modules/configuration/ports.py": "f9ea19936ed09b52e4f1b067a525d281388319ff264361a18ddaee8d7ed32d20",
        "ferx/modules/configuration/postgres.py": "c42a8e3ae8c26ce54ad0bdc23776d7bb701fb9d51ab1cbc046033082aa51a0aa",
        "ferx/modules/configuration/requests.py": "898274faa257796cc13441cf31166d4016b25c37b878da76c9f759684dfe9836",
        "ferx/modules/configuration/types.py": "efaa1bbf390f04d2731b2f0f5e6b65544771bde2322ce9d3fdc2b3ae5cbc6fa1",
        "ferx/modules/configuration/validation.py": "f431bcff828ea9839590c12238652add4dd6e8d398d34050637227235524197c",
        "ferx/modules/configuration/values_adapter.py": "0a6af3b1585933dd5695c57439fa5b9b4032e062577c8b85546032b7b7e93ec4",
    },
    "F": {
        "ferx/modules/ops/README.md": "e4dc21572f74a6bb491a1acaf2732d825bb551e2cb7abf5830c50fbdd49da98a",
        "ferx/modules/ops/__init__.py": "d586ac3da86bd1acb9fb7aaa54a32b2e673ff03cb5a8c7386503fa3704d46d65",
        "ferx/modules/ops/c_cycle.py": "d400c2fd4eed00ae7209bc034da53aa733e77aee79bdf188dd57637574ca264c",
        "ferx/modules/ops/consumer_bridge.py": "b64abbdcc827a2b2d696764765171c27326fa81100ef0eb47579a16170b41bb4",
        "ferx/modules/ops/d_consumer.py": "209e55e2d70829084958a37cdd0fabe09fed0bb52424f51da0e8bbf6e7c7d1db",
        "ferx/modules/ops/d_decision.py": "cb341fc9791a5de1c442f4383a1b63f37baafeab412a2763825eb5490a9f44fa",
        "ferx/modules/ops/d_identity.py": "cc237ab4386c64c4d4e49afbc099d7b586850665d1ac3095cebd7c0284b2390b",
        "ferx/modules/ops/installed_chain.py": "03e7efd0c80a3727a12a012a6e3d1884edd0de9802ad8d5e7e4446735877f0c1",
        "ferx/modules/ops/manifest.json": "3d4d2134dd7413e1386824766f3f01edb68d9d420584d0fc3afadfb311478c90",
        "ferx/modules/ops/runtime_observe.py": "66a7c995655e3a789deaca107d48c4e719d43ba884f6b3fe7bae84951383250d",
        "ferx/modules/ops/service.py": "6153e86f6955b838b543db1fe972e5a1df9c2185e2a53e8278c0f0280ce63842",
        "ferx/modules/ops/signals_config.py": "e4c7b98a5c47025f24a0adff1af96e36be64db86831e8122c4daa58d084ed5b6",
    },
}


def fixed_m2_modules(
    source_root: Path, group: Literal["D", "C", "G", "F"]
) -> dict[str, Any]:
    """Require the whole selected package and its actual import origins.

    REFERENCE is a readonly preparation input. This function never installs it,
    changes sys.path, replaces cached modules, or treats a peer source as approved.
    """
    return _fixed_modules(source_root, M2_FIXED_PROVIDER_FILES[group])


def _application_provider_modules(
    source_root: Path, current: M2RuntimeBinding | None
) -> dict[str, Any]:
    """Select exact D/G for explicit M2; legacy callers retain M1 selection."""
    if current is None:
        return fixed_provider_modules(source_root)
    current.require_current()
    modules = {
        **fixed_m2_modules(source_root, "D"),
        **fixed_m2_modules(source_root, "G"),
    }
    current.require_current()
    return modules


class M2RuntimeBinding:
    """Fresh protected COMMON task and physical DEV evidence at every boundary."""

    def __init__(
        self,
        permit: ExecutionPermit,
        task_spec_reader: Callable[[], Mapping[str, object]],
        evidence_root: Path,
    ) -> None:
        if permit.purpose != "RUNTIME" or not callable(task_spec_reader):
            raise RuntimeUnavailable("M2 runtime registration required")
        self._permit = permit
        self._reader = task_spec_reader
        self._root = evidence_root
        self._expected: dict[str, object] | None = None
        self.require_current()

    def require_current(self) -> None:
        import os

        try:
            spec = json.loads(json.dumps(dict(self._reader())))
            if (
                spec.get("task_id") != "P1-COMMON-M2-01"
                or spec.get("module") != "COMMON"
                or spec.get("task_kind") != "PUBLIC_RUNTIME"
                or spec.get("milestone") != "M2"
                or spec.get("actual_dev_head") != HEAD
            ):
                raise ValueError()
            binding = public_task_binding(spec, self._permit.source_commit, self._root)
            if (
                load_admitted_runtime(spec, self._permit.source_commit, self._root)
                != self._permit
            ):
                raise ValueError()
            context = json.loads(os.environ["FERX_DEV_TASK_CONTEXT"])
            expected = {**binding, "source_commit": self._permit.source_commit}
            if not isinstance(context, dict) or any(
                type(context.get(key)) is not type(value) or context.get(key) != value
                for key, value in expected.items()
            ):
                raise ValueError()
            if self._expected is not None and expected != self._expected:
                raise ValueError()
            self._expected = expected
        except (OSError, ValueError, KeyError, TypeError, RuntimeUnavailable):
            raise RuntimeUnavailable(
                "current M2 COMMON runtime is unavailable"
            ) from None

    def require_c_approval(self) -> None:
        """C installation enables composition; the operation still needs C authority."""
        from scripts.ferx_sandbox import read_bound_record

        try:
            self.require_current()
            spec = json.loads(json.dumps(dict(self._reader())))
            approvals = spec.get("prerequisite_approvals")
            if not isinstance(approvals, dict):
                raise TypeError()
            reference = approvals.get("P1-C-M2-01")
            if (
                not isinstance(reference, dict)
                or reference.get("source_commit") != M2_PROVIDER_SOURCES["C"]
            ):
                raise ValueError()
            record = read_bound_record(
                self._root, reference, "reviews", "record_sha256"
            )
            if any(
                record.get(key) != value
                for key, value in {
                    "task_id": "P1-C-M2-01",
                    "phase": "P1",
                    "milestone": "M2",
                    "module": "C",
                    "decision": "APPROVED",
                    "source_commit": M2_PROVIDER_SOURCES["C"],
                }.items()
            ):
                raise ValueError()
            self.require_current()
            if (
                dict(self._reader()) != spec
                or read_bound_record(self._root, reference, "reviews", "record_sha256")
                != record
            ):
                raise ValueError()
        except (OSError, ValueError, KeyError, TypeError, RuntimeUnavailable):
            raise RuntimeUnavailable(
                "current approved C composition unavailable"
            ) from None


class M2IdentityVerifier:
    """Use exact admitted D identity, including the owning transaction reread."""

    def __init__(
        self, identity: Any, source_root: Path, current: M2RuntimeBinding
    ) -> None:
        self._identity, self._root, self._current = identity, source_root, current
        self._owner()

    def _owner(self) -> Any:
        self._current.require_current()
        owner = fixed_m2_modules(self._root, "D")["ferx.modules.security.identity"]
        if (
            type(self._identity) is not owner.IdentityApplication
            or getattr(self._identity, "_admission", None) is None
        ):
            raise RuntimeUnavailable("actual admitted D identity required")
        return self._identity

    def _verify(self, material: object, session: Session | None) -> AuthenticatedTenant:
        try:
            result = self._owner().verify_identity(material, session=session)
            context = result.trusted_context
            if (
                result.decision != "VERIFIED"
                or context is None
                or type(context.tenant_id) is not UUID
                or type(context.principal_id) is not UUID
                or context.tenant_id.int == 0
                or context.principal_id.int == 0
            ):
                raise ValueError()
            return AuthenticatedTenant(context.tenant_id, context.principal_id)
        except Exception:  # noqa: BLE001 -- peer failures contain no driver/token details
            raise RuntimeUnavailable("current D identity is unavailable") from None

    def verify(self, material: object) -> AuthenticatedTenant:
        return self._verify(material, None)

    def verify_in_transaction(
        self, material: object, session: Session
    ) -> AuthenticatedTenant:
        return self._verify(material, session)


# The F operator observation is an additional protected input, never a request
# body restore flag or a grant to connect to an isolated target.
RESTORED_TARGET_SCHEMA = "FERX-COMMON-M2-RESTORED-TARGET-v1"
RESTORED_TARGET_ASSETS = ("B", "C", "D", "G", "L", "AUDIT", "CONFIG")


@dataclass(frozen=True)
class FRestoreInputs:
    """Current public C/G/L wiring; physical restoration stays with the operator."""

    inspect: Callable[..., Any]
    preflight: Callable[..., FRecoveryPreflight]


@dataclass(frozen=True)
class FRecoveryPreflight:
    """Current owner observations; never permission or proof of a restore."""

    tenant_id: UUID
    operation_id: UUID
    original_key: UUID
    runtime_source: str
    manifest_digest: str
    authority: Any
    consumer: Any
    backup_written: bool = False
    restore_performed: bool = False
    resend: bool = False


@dataclass(frozen=True)
class _FCurrentModuleState:
    state: str
    module_id: str
    tenant_id: str


def admitted_f_restore_inputs(
    source_root: Path,
    applications: AdmittedDevApplications,
    credentials: object,
    permit: ExecutionPermit,
    task_spec_reader: Callable[[], Mapping[str, object]],
    evidence_root: Path,
    *,
    operation_id: UUID,
    original_key: UUID,
    current: M2RuntimeBinding,
) -> FRestoreInputs:
    """Bind F's public post-restore check to current COMMON, D, C, G and L.

    This creates no C operation, approval, lease or L publication. The operator
    must publish a hash-bound target observation in the captured task. Its
    seven target readbacks are separate from the current-authority DEV reads.
    Missing target proof leaves F's inspection NOT_RUN without provider calls.
    """
    if (
        permit.purpose != "RUNTIME"
        or current._permit != permit
        or applications.runtime_current is not current
        or current._reader is not task_spec_reader
        or current._root != evidence_root
        or type(operation_id) is not UUID
        or operation_id.int == 0
        or type(original_key) is not UUID
        or original_key.int == 0
    ):
        raise RuntimeUnavailable("F applications differ from current M2 binding")
    current.require_current()
    modules = _application_provider_modules(source_root, current)
    owner = fixed_m2_modules(source_root, "F")["ferx.modules.ops.service"]
    try:
        g_credentials = modules[
            "ferx.modules.configuration.types"
        ].Credentials.model_validate(credentials)
    except (ValueError, TypeError):
        raise RuntimeUnavailable("current F credential pair unavailable") from None
    # D accepts only its own credential pair, not G's extra scope_kind field.
    d_credentials = {
        "authentication_material": g_credentials.authentication_material,
        "issuer_audience_policy_ref": g_credentials.issuer_audience_policy_ref,
    }
    l_inputs = admitted_l_publish_inputs(
        source_root,
        applications,
        d_credentials,
        permit,
        task_spec_reader,
        evidence_root,
        current=current,
    )
    gateway = fixed_c_record_gateway(
        source_root, applications.engine.url, permit, current=current
    )
    bound_d = applications.security_ports.bind(d_credentials)

    def identity() -> Any:
        try:
            current.require_current()
            result = bound_d.verify_identity()
            context = result.trusted_context
            if result.decision != "VERIFIED" or context is None:
                raise ValueError()
            current.require_current()
            return context
        except Exception:  # noqa: BLE001 -- identity failures may contain credentials
            raise RuntimeUnavailable("current D identity unavailable for F") from None

    initial = identity()
    expected_identity = tuple(
        getattr(initial, name)
        for name in (
            "tenant_id",
            "principal_id",
            "identity_revision",
            "policy_revision",
        )
    )

    def guard() -> None:
        current.require_c_approval()
        observed = identity()
        if (
            tuple(
                getattr(observed, name)
                for name in (
                    "tenant_id",
                    "principal_id",
                    "identity_revision",
                    "policy_revision",
                )
            )
            != expected_identity
        ):
            raise RuntimeUnavailable("current D identity changed during F inspection")

    def current_owners() -> tuple[Any, Any, Callable[..., Any], Callable[[], None]]:
        read_failed = False

        def guarded(call: Callable[[], Any]) -> Any:
            nonlocal read_failed
            if read_failed:
                raise RuntimeUnavailable("current F owner read unavailable")
            try:
                guard()
                value = call()
                guard()
                return value
            except Exception:  # noqa: BLE001 -- owner failures may contain credentials
                read_failed = True
                raise RuntimeUnavailable("current F owner read unavailable") from None

        class CurrentC:
            def read_cycle(self, *, tenant_id: UUID, operation_id: UUID) -> Any:
                if tenant_id != initial.tenant_id or operation_id != bound_operation:
                    raise RuntimeUnavailable("F C operation binding differs")
                return guarded(
                    lambda: gateway.read_cycle(
                        tenant_id=tenant_id, operation_id=operation_id
                    )
                )

        class CurrentG:
            def bind(self, supplied: object) -> Any:
                if supplied is not g_credentials:
                    raise RuntimeUnavailable("F G credential binding differs")
                bound = guarded(lambda: applications.configuration_ports.bind(supplied))

                class State:
                    def module_state(self, module_id: object) -> Any:
                        if module_id != "F":
                            raise RuntimeUnavailable("F G module binding differs")
                        return guarded(lambda: bound.module_state("F"))

                return State()

        bound_operation = operation_id

        def read_original(
            trusted: Any, key: object, *, store: Any, permission: Any
        ) -> Any:
            if (
                trusted is not l_inputs.trusted_context
                or store is not l_inputs.store
                or permission is not l_inputs.permission
                or type(key) is not UUID
                or key != original_key
            ):
                raise RuntimeUnavailable("F L original-key binding differs")
            return guarded(lambda: l_inputs.request_outcome(original_key))

        def finish() -> None:
            # Owners can turn a callback exception into UNKNOWN. A failed
            # current read must still hide all results at the COMMON boundary.
            if read_failed:
                raise RuntimeUnavailable("current F owner read unavailable")
            guard()

        return CurrentC(), CurrentG(), read_original, finish

    def preflight(
        *, manifest_digest: str, scope_kind: str = "ENTERPRISE"
    ) -> FRecoveryPreflight:
        """Read C/G/L before any restore; no target observation is required."""
        guard()
        if (
            type(manifest_digest) is not str
            or re.fullmatch(r"[0-9a-f]{64}", manifest_digest) is None
            or scope_kind != "ENTERPRISE"
        ):
            raise RuntimeUnavailable("F preflight scope or manifest differs")
        c_reader, g_port, l_read, finish = current_owners()

        class GReader:
            def module_state(self, module_id: object) -> _FCurrentModuleState:
                result = g_port.bind(g_credentials).module_state(module_id)
                data = getattr(result, "data", None)
                # G get_module_state identifies its tenant via the credential-
                # bound request and repository, and omits IDs in Result.data.
                # Optional explicit IDs must still agree with that same call.
                if (
                    getattr(result, "operation", None) != "get_module_state"
                    or not isinstance(data, Mapping)
                    or data.get("registration_state") != "REGISTERED"
                    or ("operation" in data and data["operation"] != "get_module_state")
                ):
                    raise RuntimeUnavailable("current G state unavailable for F")
                state = data.get("state")
                module = data.get("module_id", "F")
                tenant = data.get("tenant_id", initial.tenant_id)
                if (
                    state not in {"ENABLED", "DISABLED"}
                    or module != "F"
                    or str(tenant) != str(initial.tenant_id)
                ):
                    raise RuntimeUnavailable("current G state unavailable for F")
                return _FCurrentModuleState(state, module, str(tenant))

        port = owner.RecoveryFieldPort(
            c_reader,
            GReader(),
            lambda key: l_read(
                l_inputs.trusted_context,
                key,
                store=l_inputs.store,
                permission=l_inputs.permission,
            ),
            tenant_id=initial.tenant_id,
            operation_id=operation_id,
            module_id="F",
            original_key=original_key,
        )
        tenant = str(initial.tenant_id)
        first = port.read_current(tenant_id=tenant, scope_kind=scope_kind)
        finish()
        # Preserve the F owner's refusal; it must not acquire a consumer.
        quiet = (
            isinstance(first, owner.AuthorityObservation)
            and first.readable is True
            and first.approval_state == "CONSUMED"
            and first.lease_state in {"ABSENT", "CONSUMED", "EXPIRED"}
            and first.config_state == "OFF"
            and first.source_kind == "CURRENT_BINDING"
            and first.tenant_id == tenant
            and first.scope_kind == scope_kind
        )
        consumer = None
        if quiet:
            consumer = port.consider(
                tenant_id=tenant,
                scope_kind=scope_kind,
                phase="t1",
                digest=manifest_digest,
            )
            finish()
            later = port.read_current(tenant_id=tenant, scope_kind=scope_kind)
            finish()
            if first != later:
                raise RuntimeUnavailable("current C/G changed during F preflight")
        finish()
        return FRecoveryPreflight(
            initial.tenant_id,
            operation_id,
            original_key,
            permit.source_commit,
            manifest_digest,
            first,
            consumer,
        )

    def inspect(
        *,
        source: Any,
        target: Any,
        manifest_digest: str,
        expected_digest: str,
        scope_kind: str = "ENTERPRISE",
    ) -> Any:
        guard()
        observed = _f_restored_target_observation(
            owner,
            source,
            target,
            manifest_digest,
            expected_digest,
            scope_kind,
            initial.tenant_id,
            operation_id,
            original_key,
            current,
        )
        c_reader, g_port, l_read, finish = current_owners()

        result = owner.plan_public_restore_check(
            source=source,
            target=target,
            manifest_digest=manifest_digest,
            expected_digest=expected_digest,
            restore_claimed=observed,
            scope_kind=scope_kind,
            phase="t2",
            tenant_id=initial.tenant_id,
            operation_id=operation_id,
            module_id="F",
            original_key=original_key,
            g_credentials=g_credentials,
            c_gateway=c_reader,
            g_port=g_port,
            l_request_outcome=l_read,
            l_trusted=l_inputs.trusted_context,
            l_store=l_inputs.store,
            l_permission=l_inputs.permission,
        )
        finish()
        # A proof removed/changed during an owner call cannot release a result.
        if observed and not _f_restored_target_observation(
            owner,
            source,
            target,
            manifest_digest,
            expected_digest,
            scope_kind,
            initial.tenant_id,
            operation_id,
            original_key,
            current,
        ):
            raise RuntimeUnavailable("current restored target observation unavailable")
        return result

    guard()
    return FRestoreInputs(inspect, preflight)


def _f_restored_target_observation(
    owner: Any,
    source: Any,
    target: Any,
    manifest_digest: str,
    expected_digest: str,
    scope_kind: str,
    tenant_id: UUID,
    operation_id: UUID,
    original_key: UUID,
    current: M2RuntimeBinding,
) -> bool:
    from scripts.ferx_sandbox import read_bound_record

    current.require_current()
    before = json.loads(json.dumps(dict(current._reader())))
    reference = before.get("restored_target_observation")
    if reference is None:
        return False
    try:
        if (
            type(source) is not owner.PhysicalEndpoint
            or type(target) is not owner.PhysicalEndpoint
            or source.original_dev is not False
            or target.original_dev is not False
            or any(
                not isinstance(getattr(endpoint, field), str)
                or not getattr(endpoint, field)
                or getattr(endpoint, field) != getattr(endpoint, field).strip()
                for endpoint in (source, target)
                for field in (
                    "instance_id",
                    "volume_id",
                    "endpoint_id",
                    "database_name",
                )
            )
            or any(
                getattr(source, field) == getattr(target, field)
                for field in ("instance_id", "volume_id", "endpoint_id")
            )
            or not re.fullmatch(r"[0-9a-f]{64}", manifest_digest)
            or manifest_digest != expected_digest
        ):
            raise ValueError()
        endpoint_fields = (
            "instance_id",
            "volume_id",
            "endpoint_id",
            "database_name",
            "original_dev",
        )
        expected = {
            "schema": RESTORED_TARGET_SCHEMA,
            "publisher": "FIRST_COORDINATOR",
            "decision": "OBSERVED_POST_RESTORE_TARGET",
            "task_id": before["task_id"],
            "owner_epoch": before["owner_epoch"],
            "base_commit": before["base_commit"],
            "source_commit": current._permit.source_commit,
            "execution_task_document_sha256": before["execution_task_document_sha256"],
            "source_endpoint": {k: getattr(source, k) for k in endpoint_fields},
            "target_endpoint": {k: getattr(target, k) for k in endpoint_fields},
            "manifest_sha256": manifest_digest,
            "scope_kind": scope_kind,
            "tenant_id": str(tenant_id),
            "operation_id": str(operation_id),
            "module_id": "F",
            "original_request_key": str(original_key),
            "restore_performed": True,
        }
        record = read_bound_record(current._root, reference, "evidence")
        if any(
            type(record.get(k)) is not type(v) or record.get(k) != v
            for k, v in expected.items()
        ):
            raise ValueError()
        refs = record.get("asset_readbacks")
        if not isinstance(refs, dict) or set(refs) != set(RESTORED_TARGET_ASSETS):
            raise ValueError()
        for asset in RESTORED_TARGET_ASSETS:
            checked = read_bound_record(current._root, refs[asset], "evidence")
            if (
                any(
                    type(checked.get(k)) is not type(v) or checked.get(k) != v
                    for k, v in expected.items()
                )
                or checked.get("owner") != asset
                or checked.get("result") != "PASS"
                or checked.get("actual_role") != RUNTIME
                or checked.get("actual_head") != HEAD
            ):
                raise ValueError()
        current.require_current()
        if (
            dict(current._reader()) != before
            or read_bound_record(current._root, reference, "evidence") != record
        ):
            raise ValueError()
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        raise RuntimeUnavailable(
            "current restored target observation unavailable"
        ) from None
    return True
