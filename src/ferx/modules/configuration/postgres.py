"""PostgreSQL G candidate adapter. No create_all, URL, DDL or in-memory store."""

import hashlib
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from uuid import UUID, uuid4

from sqlalchemy import CursorResult, func, select, update
from sqlalchemy.orm import Session

from .dev import DevRuntimeAdmission
from .models import ActivationModel, ConfigModel, RequestModel, StateModel, VersionModel
from .ports import CommitUnknown, Repository
from .types import (
    Configuration,
    Context,
    ModuleState,
    RequestRecord,
    ValuesRef,
    Version,
)


class PostgresRepository:
    def __init__(self, session: Session, tenant_id: UUID) -> None:
        self.session, self.tenant_id = session, tenant_id

    def _tenant(self, value: UUID) -> None:
        if value != self.tenant_id:
            raise ValueError("repository tenant mismatch")

    def lock(self, operation: str, key: UUID, target: str) -> None:
        # Different operations on one target share one target lock.
        for value in (
            f"target:{self.tenant_id}:{target}",
            f"request:{self.tenant_id}:{operation}:{key}",
        ):
            number = int.from_bytes(
                hashlib.sha256(value.encode()).digest()[:8], signed=True
            )
            self.session.execute(select(func.pg_advisory_xact_lock(number)))

    @staticmethod
    def _config(row: ConfigModel | None) -> Configuration | None:
        return (
            None
            if row is None
            else Configuration.model_validate(
                {key: getattr(row, key) for key in Configuration.model_fields}
            )
        )

    def configuration(self, config_id: UUID) -> Configuration | None:
        return self._config(
            self.session.scalar(
                select(ConfigModel)
                .where(
                    ConfigModel.tenant_id == self.tenant_id,
                    ConfigModel.config_id == config_id,
                )
                .with_for_update()
            )
        )

    def configuration_by_key(
        self, module_id: str, config_key: str
    ) -> Configuration | None:
        return self._config(
            self.session.scalar(
                select(ConfigModel)
                .where(
                    ConfigModel.tenant_id == self.tenant_id,
                    ConfigModel.module_id == module_id,
                    ConfigModel.config_key == config_key,
                )
                .with_for_update()
            )
        )

    def save_configuration(self, record: Configuration) -> None:
        record = Configuration.model_validate(record)
        self._tenant(record.tenant_id)
        fields = {key: getattr(record, key) for key in Configuration.model_fields}
        if record.revision == 1:
            self.session.add(ConfigModel(**fields))
        else:
            result = self.session.execute(
                update(ConfigModel)
                .where(
                    ConfigModel.tenant_id == self.tenant_id,
                    ConfigModel.config_id == record.config_id,
                    ConfigModel.revision == record.revision - 1,
                )
                .values(**fields)
            )
            if not isinstance(result, CursorResult) or result.rowcount != 1:
                raise ValueError("configuration CAS conflict")
        self.session.flush()

    def version(self, config_id: UUID, version_id: UUID) -> Version | None:
        row = self.session.scalar(
            select(VersionModel).where(
                VersionModel.tenant_id == self.tenant_id,
                VersionModel.config_id == config_id,
                VersionModel.version_id == version_id,
            )
        )
        return (
            None
            if row is None
            else Version.model_validate(
                {key: getattr(row, key) for key in Version.model_fields}
            )
        )

    def existing_candidate(
        self, config_id: UUID, schema_version: str, reference: ValuesRef
    ) -> bool:
        return (
            self.session.scalar(
                select(VersionModel.version_id)
                .where(
                    VersionModel.tenant_id == self.tenant_id,
                    VersionModel.config_id == config_id,
                    VersionModel.schema_version == schema_version,
                    VersionModel.values_ref == reference.values_ref,
                    VersionModel.values_revision == reference.values_revision,
                    VersionModel.payload_digest == reference.payload_digest,
                    VersionModel.rollback_from.is_(None),
                )
                .limit(1)
            )
            is not None
        )

    def append_version(self, record: Version) -> None:
        record = Version.model_validate(record)
        self._tenant(record.tenant_id)
        fields = {key: getattr(record, key) for key in Version.model_fields}
        fields["reference"] = record.reference.model_dump(mode="json")
        self.session.add(
            VersionModel(
                **fields,
                values_ref=record.reference.values_ref,
                values_revision=record.reference.values_revision,
                payload_digest=record.reference.payload_digest,
            )
        )
        self.session.flush()

    def was_effective(self, config_id: UUID, version_id: UUID) -> bool:
        return (
            self.session.scalar(
                select(ActivationModel.version_id).where(
                    ActivationModel.tenant_id == self.tenant_id,
                    ActivationModel.config_id == config_id,
                    ActivationModel.version_id == version_id,
                )
            )
            is not None
        )

    def append_activation(
        self, config_id: UUID, version_id: UUID, audit_ref: UUID
    ) -> None:
        self.session.add(
            ActivationModel(
                tenant_id=self.tenant_id,
                config_id=config_id,
                version_id=version_id,
                audit_ref=audit_ref,
            )
        )
        self.session.flush()

    def module_state(self, module_id: str) -> ModuleState | None:
        row = self.session.scalar(
            select(StateModel)
            .where(
                StateModel.tenant_id == self.tenant_id,
                StateModel.module_id == module_id,
            )
            .with_for_update()
        )
        return (
            None
            if row is None
            else ModuleState.model_validate(
                {key: getattr(row, key) for key in ModuleState.model_fields}
            )
        )

    def save_module_state(self, record: ModuleState) -> None:
        record = ModuleState.model_validate(record)
        self._tenant(record.tenant_id)
        fields = {key: getattr(record, key) for key in ModuleState.model_fields}
        if record.revision == 1:
            # Initial rows require approved public bootstrap with audit; app does not use this branch.
            self.session.add(StateModel(**fields))
        else:
            result = self.session.execute(
                update(StateModel)
                .where(
                    StateModel.tenant_id == self.tenant_id,
                    StateModel.module_id == record.module_id,
                    StateModel.revision == record.revision - 1,
                )
                .values(**fields)
            )
            if not isinstance(result, CursorResult) or result.rowcount != 1:
                raise ValueError("module state CAS conflict")
        self.session.flush()

    def request(self, operation: str, key: UUID) -> RequestRecord | None:
        # Immutable ledger has SELECT/INSERT privileges. The transaction's original
        # request-key advisory lock serializes writers without an UPDATE row lock.
        row = self.session.scalar(
            select(RequestModel).where(
                RequestModel.tenant_id == self.tenant_id,
                RequestModel.operation == operation,
                RequestModel.request_key == key,
            )
        )
        return (
            None
            if row is None
            else RequestRecord.model_validate(
                {key: getattr(row, key) for key in RequestRecord.model_fields}
            )
        )

    def unresolved(self, operation: str, target: str) -> bool:
        # Unknown target blocks all new operations, not just the original action.
        return (
            self.session.scalar(
                select(RequestModel.request_key)
                .where(
                    RequestModel.tenant_id == self.tenant_id,
                    RequestModel.target == target,
                    RequestModel.state.in_(["PENDING", "UNKNOWN"]),
                )
                .limit(1)
            )
            is not None
        )

    def append_request(self, record: RequestRecord) -> None:
        record = RequestRecord.model_validate(record)
        self._tenant(record.tenant_id)
        fields = {key: getattr(record, key) for key in RequestRecord.model_fields}
        fields["receipt"] = (
            record.receipt.model_dump(mode="json") if record.receipt else None
        )
        self.session.add(
            RequestModel(
                **fields, audit_ref=record.receipt.audit_ref if record.receipt else None
            )
        )
        self.session.flush()


class PostgresTransaction:
    def __init__(self, session: Session, tenant_id: UUID) -> None:
        self.tenant_id, self.transaction_id = tenant_id, uuid4()
        self.repository: Repository = PostgresRepository(session, tenant_id)
        self.participant_session: object = session


class PostgresUnitOfWork:
    def __init__(
        self,
        sessions: Callable[[], Session],
        *,
        admission: DevRuntimeAdmission | None = None,
    ) -> None:
        self._sessions = sessions
        self._admission = admission

    @contextmanager
    def open(self, context: Context) -> Iterator[PostgresTransaction]:
        context = Context.model_validate(context)
        session = self._sessions()
        completed = False
        try:
            if session.get_bind().dialect.name != "postgresql":
                raise ValueError("G requires PostgreSQL")
            try:
                with session.begin():
                    if self._admission is not None:
                        self._admission.verify_session(session)
                    session.execute(
                        select(
                            func.set_config(
                                "ferx.tenant_id", str(context.tenant_id), True
                            )
                        )
                    )
                    # P1 bounded control transactions serialize within one tenant.
                    # This also gives config/state/dependency row locks a common order.
                    gate = int.from_bytes(
                        hashlib.sha256(
                            f"g-control:{context.tenant_id}".encode()
                        ).digest()[:8],
                        signed=True,
                    )
                    session.execute(select(func.pg_advisory_xact_lock(gate)))
                    yield PostgresTransaction(session, context.tenant_id)
                    completed = True
            except Exception as error:
                if completed:
                    raise CommitUnknown("recover original key") from error
                raise
        finally:
            session.close()
