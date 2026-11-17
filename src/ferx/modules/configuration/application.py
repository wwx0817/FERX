"""G complete offline candidate chain; all actual runtime entrypoints stay closed."""

from collections.abc import Callable
from datetime import UTC, datetime
from typing import Literal
from uuid import UUID, uuid4

from pydantic import ValidationError

from .dev import DevRuntimeAdmission
from .ports import (
    ApprovalParticipant,
    AuditParticipant,
    CatalogPort,
    CommitUnknown,
    IdentityPort,
    PermissionPort,
    Transaction,
    UnitOfWork,
    ValuesPort,
)
from .requests import (
    DescribeRequest,
    ModuleRequest,
    ReadRequest,
    RuntimeRequest,
    SchemaCommand,
    SchemaRequest,
    StageCommand,
    StageRequest,
    StateCommand,
    StateRequest,
    TransitionCommand,
    TransitionRequest,
    ValidateRequest,
)
from .types import (
    AuditInput,
    BoundValidation,
    Configuration,
    Context,
    Credentials,
    Error,
    LimitExceeded,
    ModuleDefinition,
    ModuleState,
    Mutation,
    Operation,
    ParticipantEvidence,
    Permit,
    Receipt,
    Registry,
    RequestRecord,
    Result,
    Schema,
    Timestamp,
    Value,
    ValuesRef,
    ValuesSnapshot,
    Version,
    bounded_json,
    canonical_values_source,
    digest,
    replaced,
)
from .validation import check_schema, validate


class Rejection(Exception):
    def __init__(self, code: str, status: int = 503) -> None:
        self.code, self.status = code, status


class ConfigurationApplication:
    def __init__(self) -> None:
        self._identity: IdentityPort | None = None
        self._admission: DevRuntimeAdmission | None = None
        self._permissions: PermissionPort | None = None
        self._catalog: CatalogPort | None = None
        self._values: ValuesPort | None = None
        self._uow: UnitOfWork | None = None
        self._audit: AuditParticipant | None = None
        self._approval: ApprovalParticipant | None = None
        self._clock: Callable[[], datetime] = lambda: datetime.now(UTC)

    @classmethod
    def for_dev_tests(
        cls,
        *,
        environment: Literal["DEV"],
        purpose: Literal["UNIT_TESTS"],
        identity: IdentityPort,
        permissions: PermissionPort,
        catalog: CatalogPort,
        uow: UnitOfWork,
        audit: AuditParticipant,
        values: ValuesPort | None = None,
        approval: ApprovalParticipant | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> "ConfigurationApplication":
        if environment != "DEV" or purpose != "UNIT_TESTS":
            raise ValueError("explicit synthetic DEV tests only")
        app = cls()
        app._identity, app._permissions, app._catalog = identity, permissions, catalog
        app._uow, app._audit, app._values, app._approval = uow, audit, values, approval
        if clock:
            app._clock = clock
        return app

    @classmethod
    def for_admitted_dev(
        cls,
        *,
        admission: DevRuntimeAdmission,
        identity: IdentityPort,
        permissions: PermissionPort,
        catalog: CatalogPort,
        uow: UnitOfWork,
        audit: AuditParticipant,
        values: ValuesPort | None = None,
        approval: ApprovalParticipant | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> "ConfigurationApplication":
        """Compose only existing admitted DEV; absent C/L paths stay unavailable."""
        from .postgres import PostgresUnitOfWork

        if not isinstance(admission, DevRuntimeAdmission):
            raise TypeError("current G DEV admission required")
        admission.require_current()
        if not isinstance(uow, PostgresUnitOfWork):
            raise TypeError("admitted PostgreSQL unit of work required")
        app = cls()
        app._identity, app._permissions, app._catalog = identity, permissions, catalog
        app._uow = PostgresUnitOfWork(uow._sessions, admission=admission)
        app._audit, app._values, app._approval = audit, values, approval
        app._admission = admission
        app._clock = clock or (lambda: datetime.now(UTC))
        return app

    @staticmethod
    def _request[T: Credentials](model: type[T], raw: object) -> T:
        # External wire inputs are JSON objects, including a total 1MiB bound.
        if not isinstance(raw, dict):
            raise TypeError("JSON object request required")
        try:
            bounded_json(raw)
        except LimitExceeded as error:
            raise Rejection("resource_limit_exceeded", 413) from error
        return model.model_validate(raw)

    def _now(self) -> datetime:
        from pydantic import TypeAdapter

        return TypeAdapter[datetime](Timestamp).validate_python(self._clock())

    def _context(self, request: Credentials) -> Context:
        if self._admission is not None:
            try:
                self._admission.require_current()
            except ValueError as error:
                raise Rejection("dependency_unavailable") from error
        if request.scope_kind != "TENANT":
            raise Rejection("dependency_unavailable")
        if self._identity is None:
            raise Rejection("dependency_unavailable")
        # Credentials are sent only to the identity port. Body/tenant is not a source.
        material = Credentials.model_validate(
            request.model_dump(include=set(Credentials.model_fields))
        )
        context = Context.model_validate(self._identity.verify(material))
        now = self._now()
        if context.revoked or now < context.verified_at or now >= context.expires_at:
            raise Rejection("unauthenticated", 401)
        return context

    def _permit(
        self,
        context: Context,
        operation: Operation,
        target: str,
        body: object,
        fields: tuple[str, ...] = (),
    ) -> Permit:
        if self._permissions is None:
            raise Rejection("dependency_unavailable")
        body_digest = digest(
            {
                "canonical_version": "g.canonical.v1-proposed",
                "tenant_id": str(context.tenant_id),
                "principal_id": str(context.principal_id),
                "operation": operation,
                "target": target,
                "body": body,
            }
        )
        permit = Permit.model_validate(
            self._permissions.authorize(context, operation, target, body_digest, fields)
        )
        if permit.decision == "UNAVAILABLE":
            raise Rejection("dependency_unavailable")
        if permit.decision != "ALLOW" or (
            permit.tenant_id,
            permit.principal_id,
            permit.operation,
            permit.target,
            permit.payload_digest,
            permit.identity_revision,
            permit.policy_revision,
            permit.requested_fields,
        ) != (
            context.tenant_id,
            context.principal_id,
            operation,
            target,
            body_digest,
            context.identity_revision,
            context.policy_revision,
            fields,
        ):
            raise Rejection("permission_denied", 403)
        return permit

    def _registry(self) -> Registry:
        if self._catalog is None:
            raise Rejection("dependency_unavailable")
        return Registry.model_validate(self._catalog.registry())

    def _module(
        self, module_id: str, registry: Registry | None = None
    ) -> ModuleDefinition:
        definition = next(
            (
                x
                for x in (
                    registry if registry is not None else self._registry()
                ).modules
                if x.module_id == module_id
            ),
            None,
        )
        if definition is None:
            raise Rejection("capability_unavailable")
        return definition

    def _schema(
        self, command: SchemaCommand, registry: Registry | None = None
    ) -> Schema:
        if self._catalog is None:
            raise Rejection("dependency_unavailable")
        raw = self._catalog.schema(
            command.module_id, command.config_key, command.schema_version
        )
        if raw is None:
            raise Rejection("config_missing", 409)
        schema = Schema.model_validate(raw)
        if (schema.module_id, schema.config_key, schema.schema_version) != (
            command.module_id,
            command.config_key,
            command.schema_version,
        ):
            raise Rejection("schema_incompatible", 409)
        module = self._module(command.module_id, registry)
        if (
            schema.contract_version != module.contract_version
            or command.config_key not in module.configuration_keys
        ):
            raise Rejection("schema_incompatible", 409)
        try:
            check_schema(schema)
        except ValueError as error:
            raise Rejection("schema_incompatible", 409) from error
        return schema

    def _values_snapshot(
        self,
        context: Context,
        module_id: str,
        config_key: str,
        schema: Schema,
        reference: ValuesRef,
    ) -> ValuesSnapshot:
        if self._values is None:
            raise Rejection("dependency_unavailable")
        snapshot = ValuesSnapshot.model_validate(
            self._values.read(
                context, module_id, config_key, schema.schema_version, reference
            )
        )
        if (
            (
                snapshot.tenant_id,
                snapshot.module_id,
                snapshot.config_key,
                snapshot.schema_version,
                snapshot.reference,
            )
            != (
                context.tenant_id,
                module_id,
                config_key,
                schema.schema_version,
                reference,
            )
            or not snapshot.current
            or digest(snapshot.values) != reference.payload_digest
        ):
            raise Rejection("dependency_unavailable")
        if validate(schema, snapshot.values):
            raise Rejection("validation_failed", 422)
        return canonical_values_source(snapshot)

    def _transaction(self, tx: Transaction, context: Context) -> None:
        if tx.tenant_id != context.tenant_id:
            raise Rejection("dependency_unavailable")

    def _config(
        self,
        tx: Transaction,
        context: Context,
        config_id: object,
        module_id: str,
        config_key: str,
    ) -> Configuration:
        from uuid import UUID

        if not isinstance(config_id, UUID):
            raise Rejection("resource_not_visible", 404)
        raw = tx.repository.configuration(config_id)
        if raw is None:
            raise Rejection("resource_not_visible", 404)
        config = Configuration.model_validate(raw)
        if (
            config.tenant_id,
            config.config_id,
            config.module_id,
            config.config_key,
        ) != (
            context.tenant_id,
            config_id,
            module_id,
            config_key,
        ):
            raise Rejection("resource_not_visible", 404)
        return config

    def _configuration_by_key(
        self, tx: Transaction, context: Context, module_id: str, config_key: str
    ) -> Configuration | None:
        raw = tx.repository.configuration_by_key(module_id, config_key)
        if raw is None:
            return None
        config = Configuration.model_validate(raw)
        if (config.tenant_id, config.module_id, config.config_key) != (
            context.tenant_id,
            module_id,
            config_key,
        ):
            raise Rejection("resource_not_visible", 404)
        return config

    def _lookup_request(
        self, tx: Transaction, context: Context, operation: Mutation, key: object
    ) -> RequestRecord | None:
        if not isinstance(key, UUID):
            raise Rejection("validation_failed", 422)
        raw = tx.repository.request(operation, key)
        if raw is None:
            return None
        record = RequestRecord.model_validate(raw)
        if (record.tenant_id, record.operation, record.request_key) != (
            context.tenant_id,
            operation,
            key,
        ):
            raise Rejection("resource_not_visible", 404)
        return record

    def _version(
        self,
        tx: Transaction,
        context: Context,
        config: Configuration,
        version_id: object,
    ) -> Version:
        from uuid import UUID

        if not isinstance(version_id, UUID):
            raise Rejection("config_missing", 409)
        raw = tx.repository.version(config.config_id, version_id)
        if raw is None:
            raise Rejection("config_missing", 409)
        version = Version.model_validate(raw)
        if (version.tenant_id, version.config_id, version.version_id) != (
            context.tenant_id,
            config.config_id,
            version_id,
        ):
            raise Rejection("resource_not_visible", 404)
        return version

    @staticmethod
    def _target(
        module_id: str, config_key: str | None = None, config_id: object = None
    ) -> str:
        if config_id is not None:
            return "config:" + str(config_id)
        return (
            "module:" + module_id
            if config_key is None
            else "create:" + module_id + ":" + config_key
        )

    @staticmethod
    def _body(request: Value, command: type[Value]) -> object:
        data = request.model_dump(
            mode="json", exclude_unset=True, include=set(command.model_fields)
        )
        data.pop("idempotency_key", None)
        return data

    def _evidence(
        self,
        evidence: ParticipantEvidence,
        tx: Transaction,
        context: Context,
        permit: Permit,
    ) -> None:
        evidence = ParticipantEvidence.model_validate(evidence)
        if not evidence.confirmed or (
            evidence.transaction_id,
            evidence.tenant_id,
            evidence.principal_id,
            evidence.operation,
            evidence.target,
            evidence.payload_digest,
        ) != (
            tx.transaction_id,
            context.tenant_id,
            context.principal_id,
            permit.operation,
            permit.target,
            permit.payload_digest,
        ):
            raise Rejection("dependency_unavailable")

    def _claim(
        self, tx: Transaction, context: Context, permit: Permit, key: object
    ) -> ParticipantEvidence | None:
        from uuid import UUID

        if (
            permit.approval_mode == "NOT_REQUIRED"
            and permit.approval_reason_ref is not None
        ):
            return None
        if (
            permit.approval_mode != "REQUIRED"
            or self._approval is None
            or not isinstance(key, UUID)
        ):
            raise Rejection("approval_required", 409)
        evidence = ParticipantEvidence.model_validate(
            self._approval.claim(tx, context, permit, key)
        )
        self._evidence(evidence, tx, context, permit)
        return evidence

    def _audit_event(
        self,
        tx: Transaction,
        context: Context,
        permit: Permit,
        operation: Mutation,
        before: int | None,
        after: int,
        approval: ParticipantEvidence | None,
        entity_id: UUID | None,
    ) -> ParticipantEvidence:
        if self._audit is None:
            raise Rejection("audit_unavailable")
        event = AuditInput(
            event_id=uuid4(),
            event_type="g.module.state.change"
            if operation == "set_module_state"
            else "g.configuration.change",
            entity_id=entity_id,
            trace_id=context.trace_id,
            correlation_id=context.correlation_id,
            tenant_id=context.tenant_id,
            actor_id=context.principal_id,
            operation=operation,
            target=permit.target,
            payload_digest=permit.payload_digest,
            before_revision=before,
            after_revision=after,
            identity_revision=context.identity_revision,
            policy_revision=context.policy_revision,
            approval_mode="REQUIRED"
            if permit.approval_mode == "REQUIRED"
            else "NOT_REQUIRED",
            approval_reason_ref=permit.approval_reason_ref,
            approval_evidence_ref=approval.evidence_ref if approval else None,
            occurred_at=self._now(),
        )
        try:
            evidence = ParticipantEvidence.model_validate(self._audit.append(tx, event))
            self._evidence(evidence, tx, context, permit)
            return evidence
        except Exception as error:
            raise Rejection("audit_unavailable") from error

    def _validate_record(
        self, tx: Transaction, context: Context, record: RequestRecord
    ) -> None:
        if record.tenant_id != context.tenant_id:
            raise Rejection("resource_not_visible", 404)
        receipt = record.receipt
        if receipt is None:
            return
        if record.operation == "set_module_state":
            if receipt.config_id is not None or receipt.version_id is not None:
                raise Rejection("dependency_unavailable")
            return
        if receipt.config_id is None or receipt.version_id is None:
            raise Rejection("dependency_unavailable")
        raw = tx.repository.configuration(receipt.config_id)
        if raw is None:
            raise Rejection("dependency_unavailable")
        config = Configuration.model_validate(raw)
        if (
            config.tenant_id != context.tenant_id
            or config.config_id != receipt.config_id
            or record.target
            not in (
                self._target(config.module_id, config.config_key),
                self._target(config.module_id, config.config_key, config.config_id),
            )
        ):
            raise Rejection("resource_not_visible", 404)
        self._version(tx, context, config, receipt.version_id)

    def _replay(
        self,
        tx: Transaction,
        context: Context,
        permit: Permit,
        operation: Mutation,
        key: object,
    ) -> RequestRecord | None:
        from uuid import UUID

        if not isinstance(key, UUID):
            raise Rejection("validation_failed", 422)
        raw = self._lookup_request(tx, context, operation, key)
        if raw is None:
            if tx.repository.unresolved(operation, permit.target):
                raise Rejection("result_unknown")
            return None
        record = RequestRecord.model_validate(raw)
        if record.tenant_id != context.tenant_id:
            raise Rejection("resource_not_visible", 404)
        if (record.target, record.payload_digest) != (
            permit.target,
            permit.payload_digest,
        ):
            raise Rejection("idempotency_conflict", 409)
        if record.state in ("PENDING", "UNKNOWN"):
            raise Rejection("result_unknown")
        if record.state == "REJECTED":
            if record.error_code is None or record.error_status is None:
                raise Rejection("dependency_unavailable")
            raise Rejection(record.error_code.lower(), record.error_status)
        self._validate_record(tx, context, record)
        return record

    @staticmethod
    def _revision(expected: int | None, actual: int) -> None:
        if expected is None:
            raise Rejection("precondition_required", 428)
        if expected != actual:
            raise Rejection("revision_conflict", 412)

    def _receipt(
        self,
        tx: Transaction,
        context: Context,
        permit: Permit,
        operation: Mutation,
        key: object,
        before: int | None,
        config: Configuration | None,
        version: Version | None,
        state: ModuleState | None,
        approval: ParticipantEvidence | None,
    ) -> Receipt:
        from uuid import UUID

        if not isinstance(key, UUID):
            raise Rejection("validation_failed", 422)
        revision = (
            state.revision
            if state is not None
            else config.revision
            if config is not None
            else None
        )
        if revision is None:
            raise Rejection("dependency_unavailable")
        audit = self._audit_event(
            tx,
            context,
            permit,
            operation,
            before,
            revision,
            approval,
            config.config_id if config else None,
        )
        receipt = Receipt(
            request_key=key,
            operation=operation,
            target=permit.target,
            config_id=config.config_id if config else None,
            version_id=version.version_id if version else None,
            committed_revision=revision,
            audit_ref=audit.evidence_ref,
            durability="CONFIRMED",
        )
        tx.repository.append_request(
            RequestRecord(
                tenant_id=context.tenant_id,
                operation=operation,
                request_key=key,
                target=permit.target,
                payload_digest=permit.payload_digest,
                state="COMMITTED",
                receipt=receipt,
            )
        )
        if (
            version is not None
            and operation in ("activate_configuration", "rollback_configuration")
            and config is not None
        ):
            tx.repository.append_activation(
                config.config_id, version.version_id, audit.evidence_ref
            )
        return receipt

    def _current(
        self,
        tx: Transaction,
        context: Context,
        target: str,
        config: Configuration | None = None,
        module_id: str | None = None,
    ) -> dict[str, object]:
        if config is not None:
            config = self._config(
                tx, context, config.config_id, config.module_id, config.config_key
            )
            return {
                "current_revision": config.revision,
                "current_effective_version_id": str(config.effective_version_id)
                if config.effective_version_id
                else None,
            }
        if module_id is not None:
            raw = tx.repository.module_state(module_id)
            state = ModuleState.model_validate(raw) if raw is not None else None
            if state and (
                state.tenant_id != context.tenant_id or state.module_id != module_id
            ):
                raise Rejection("resource_not_visible", 404)
            return {
                "current_revision": state.revision if state else None,
                "current_module_state": state.state if state else "DISABLED",
            }
        raise Rejection("dependency_unavailable")

    def _call(
        self, operation: Operation, function: Callable[[], object]
    ) -> Result | Error:
        try:
            return Result.model_validate({"operation": operation, "data": function()})
        except Rejection as error:
            return Error(
                operation=operation,
                code=error.code.upper(),
                status=error.status,
                reason="操作未满足现时可信条件",
                trace_id=uuid4(),
            )
        except TimeoutError:
            return Error(
                operation=operation,
                code="TIMEOUT",
                status=504,
                reason="依赖超时；保留原请求键",
                trace_id=uuid4(),
                retryable=True,
            )
        except CommitUnknown:
            return Error(
                operation=operation,
                code="RESULT_UNKNOWN",
                status=503,
                reason="提交结果未知；保留原请求键恢复",
                trace_id=uuid4(),
            )
        except (TypeError, ValueError, ValidationError):
            return Error(
                operation=operation,
                code="VALIDATION_FAILED",
                status=422,
                reason="输入或可信端口结构不符合候选契约",
                trace_id=uuid4(),
            )
        except Exception as error:  # noqa: BLE001 - closed boundary for injected providers
            # Provider text is intentionally never copied into the public error.
            del error
            return Error(
                operation=operation,
                code="DEPENDENCY_UNAVAILABLE",
                status=503,
                reason="依赖不可用；不返回配置值",
                trace_id=uuid4(),
            )

    def get_schema(self, raw: object) -> Result | Error:
        def work() -> object:
            request = self._request(SchemaRequest, raw)
            context = self._context(request)
            self._permit(
                context,
                "get_schema",
                self._target(request.module_id, request.config_key),
                self._body(request, SchemaCommand),
            )
            return self._schema(request).model_dump(mode="json")

        return self._call("get_schema", work)

    def validate_configuration(self, raw: object) -> Result | Error:
        def work() -> object:
            request = self._request(ValidateRequest, raw)
            context = self._context(request)
            schema = self._schema(request)
            self._permit(
                context,
                "validate_configuration",
                self._target(request.module_id, request.config_key),
                {
                    "schema_version": request.schema_version,
                    "candidate_digest": digest(request.candidate),
                    "reference": request.reference.model_dump(mode="json")
                    if request.reference
                    else None,
                },
            )
            violations = validate(schema, request.candidate)
            if violations:
                return {
                    "decision": "INVALID",
                    "violations": list(violations),
                    "validation_scope": "STRUCTURE_ONLY",
                }
            if request.reference:
                bound = self._values_snapshot(
                    context,
                    request.module_id,
                    request.config_key,
                    schema,
                    request.reference,
                )
                if digest(request.candidate) != bound.reference.payload_digest:
                    raise Rejection("validation_failed", 422)
            bound_receipt = None
            if request.reference:
                bound_receipt = BoundValidation(
                    validation_scope="BOUND_F_SNAPSHOT"
                    if bound.source_kind == "SYNTHETIC_F_IMMUTABLE_VALUES"
                    else "BOUND_L_SNAPSHOT",
                    tenant_id=context.tenant_id,
                    module_id=request.module_id,
                    config_key=request.config_key,
                    schema_version=request.schema_version,
                    contract_version=schema.contract_version,
                    validator_version=schema.validator_version,
                    reference=request.reference,
                    payload_digest=digest(request.candidate),
                )
            return {
                "decision": "VALID",
                "violations": [],
                "validation_scope": bound_receipt.validation_scope
                if bound_receipt
                else "STRUCTURE_ONLY",
                "validation_receipt": bound_receipt.model_dump(mode="json")
                if bound_receipt
                else {
                    "module_id": request.module_id,
                    "config_key": request.config_key,
                    "schema_version": request.schema_version,
                    "validator_version": schema.validator_version,
                    "reference": request.reference.model_dump(mode="json")
                    if request.reference
                    else None,
                    "payload_digest": digest(request.candidate),
                },
            }

        return self._call("validate_configuration", work)

    def stage_configuration(self, raw: object) -> Result | Error:
        def work() -> object:
            request = self._request(StageRequest, raw)
            context = self._context(request)
            if self._uow is None or self._audit is None:
                raise Rejection("dependency_unavailable")
            target = self._target(
                request.module_id, request.config_key, request.config_id
            )
            permit = self._permit(
                context,
                "stage_configuration",
                target,
                self._body(request, StageCommand),
            )
            schema = self._schema(request)
            bound = BoundValidation.model_validate(request.validation_receipt)
            if (
                bound.tenant_id,
                bound.module_id,
                bound.config_key,
                bound.schema_version,
                bound.contract_version,
                bound.validator_version,
                bound.reference,
            ) != (
                context.tenant_id,
                request.module_id,
                request.config_key,
                request.schema_version,
                schema.contract_version,
                schema.validator_version,
                request.reference,
            ):
                raise Rejection("validation_failed", 422)
            self._values_snapshot(
                context,
                request.module_id,
                request.config_key,
                schema,
                request.reference,
            )
            with self._uow.open(context) as tx:
                self._transaction(tx, context)
                tx.repository.lock(
                    "stage_configuration", request.idempotency_key, target
                )
                config = (
                    self._config(
                        tx,
                        context,
                        request.config_id,
                        request.module_id,
                        request.config_key,
                    )
                    if request.config_id
                    else self._configuration_by_key(
                        tx, context, request.module_id, request.config_key
                    )
                )
                if config is not None:
                    config = Configuration.model_validate(config)
                    if config.tenant_id != context.tenant_id:
                        raise Rejection("resource_not_visible", 404)
                old = self._replay(
                    tx, context, permit, "stage_configuration", request.idempotency_key
                )
                if old:
                    return {
                        "receipt": old.receipt.model_dump(mode="json")
                        if old.receipt
                        else None,
                        "replayed": True,
                        **self._current(tx, context, target, config=config),
                    }
                before = config.revision if config else None
                if request.mode == "CREATE_CONFIG":
                    if config:
                        raise Rejection("idempotency_conflict", 409)
                    config = Configuration(
                        tenant_id=context.tenant_id,
                        config_id=uuid4(),
                        module_id=request.module_id,
                        config_key=request.config_key,
                        revision=1,
                        next_version_no=2,
                        effective_version_id=None,
                    )
                    number = 1
                else:
                    if config is None:
                        raise Rejection("resource_not_visible", 404)
                    self._revision(request.expected_revision, config.revision)
                    number = config.next_version_no
                    config = replaced(
                        config, revision=config.revision + 1, next_version_no=number + 1
                    )
                if config and tx.repository.existing_candidate(
                    config.config_id, request.schema_version, request.reference
                ):
                    raise Rejection("idempotency_conflict", 409)
                approval = self._claim(tx, context, permit, request.idempotency_key)
                version = Version(
                    tenant_id=context.tenant_id,
                    config_id=config.config_id,
                    version_id=uuid4(),
                    version_no=number,
                    schema_version=request.schema_version,
                    validator_version=schema.validator_version,
                    reference=request.reference,
                    parent_version_id=config.effective_version_id,
                    rollback_from=None,
                )
                tx.repository.save_configuration(config)
                tx.repository.append_version(version)
                receipt = self._receipt(
                    tx,
                    context,
                    permit,
                    "stage_configuration",
                    request.idempotency_key,
                    before,
                    config,
                    version,
                    None,
                    approval,
                )
                current = self._current(tx, context, target, config=config)
            return {
                "receipt": receipt.model_dump(mode="json"),
                "replayed": False,
                "version_state": "CANDIDATE",
                **current,
            }

        return self._call("stage_configuration", work)

    def _transition(
        self,
        operation: Literal["activate_configuration", "rollback_configuration"],
        raw: object,
    ) -> Result | Error:
        def work() -> object:
            request = self._request(TransitionRequest, raw)
            context = self._context(request)
            if self._uow is None or self._audit is None:
                raise Rejection("dependency_unavailable")
            target = self._target(
                request.module_id, request.config_key, request.config_id
            )
            permit = self._permit(
                context, operation, target, self._body(request, TransitionCommand)
            )
            with self._uow.open(context) as tx:
                self._transaction(tx, context)
                tx.repository.lock(operation, request.idempotency_key, target)
                config = self._config(
                    tx,
                    context,
                    request.config_id,
                    request.module_id,
                    request.config_key,
                )
                version = self._version(tx, context, config, request.version_id)
                registry = self._registry()
                schema = self._schema(
                    SchemaCommand(
                        module_id=request.module_id,
                        config_key=request.config_key,
                        schema_version=version.schema_version,
                    ),
                    registry,
                )
                self._values_snapshot(
                    context,
                    request.module_id,
                    request.config_key,
                    schema,
                    version.reference,
                )
                old = self._replay(
                    tx, context, permit, operation, request.idempotency_key
                )
                if old:
                    current = self._current(tx, context, target, config=config)
                    return {
                        "receipt": old.receipt.model_dump(mode="json")
                        if old.receipt
                        else None,
                        "replayed": True,
                        "replay_state": "APPLIED_CURRENT"
                        if old.receipt
                        and str(old.receipt.version_id)
                        == current["current_effective_version_id"]
                        else "APPLIED_NOT_CURRENT",
                        **current,
                    }
                self._revision(request.expected_revision, config.revision)
                self._enable_conditions(
                    tx,
                    context,
                    self._module(request.module_id, registry),
                    require_configuration=False,
                    registry=registry,
                )
                if (
                    operation == "rollback_configuration"
                    and not tx.repository.was_effective(
                        config.config_id, version.version_id
                    )
                ):
                    raise Rejection("schema_incompatible", 409)
                if (
                    operation == "activate_configuration"
                    and tx.repository.was_effective(
                        config.config_id, version.version_id
                    )
                ):
                    raise Rejection("idempotency_conflict", 409)
                approval = self._claim(tx, context, permit, request.idempotency_key)
                before = config.revision
                if operation == "rollback_configuration":
                    version = replaced(
                        version,
                        version_id=uuid4(),
                        version_no=config.next_version_no,
                        parent_version_id=config.effective_version_id,
                        rollback_from=version.version_id,
                    )
                    tx.repository.append_version(version)
                    config = replaced(
                        config, next_version_no=config.next_version_no + 1
                    )
                config = replaced(
                    config,
                    revision=config.revision + 1,
                    effective_version_id=version.version_id,
                )
                tx.repository.save_configuration(config)
                receipt = self._receipt(
                    tx,
                    context,
                    permit,
                    operation,
                    request.idempotency_key,
                    before,
                    config,
                    version,
                    None,
                    approval,
                )
                current = self._current(tx, context, target, config=config)
            return {
                "receipt": receipt.model_dump(mode="json"),
                "replayed": False,
                **current,
            }

        return self._call(operation, work)

    def activate_configuration(self, raw: object) -> Result | Error:
        return self._transition("activate_configuration", raw)

    def rollback_configuration(self, raw: object) -> Result | Error:
        return self._transition("rollback_configuration", raw)

    def read_configuration_version(self, raw: object) -> Result | Error:
        """Bounded consumer metadata; no values body and no activation operation."""
        from .requests import VersionReadRequest

        def work() -> object:
            request = self._request(VersionReadRequest, raw)
            context = self._context(request)
            target = self._target(request.module_id, request.config_key)
            body = request.model_dump(
                mode="json", exclude=set(Credentials.model_fields)
            )
            self._permit(
                context, "read_configuration", target, body, ("configuration_version",)
            )
            if self._uow is None:
                raise Rejection("dependency_unavailable")
            with self._uow.open(context) as tx:
                self._transaction(tx, context)
                config = self._configuration_by_key(
                    tx, context, request.module_id, request.config_key
                )
                if config is None:
                    raise Rejection("config_missing", 409)
                version = self._version(
                    tx, context, config, config.effective_version_id
                )
                self._schema(
                    SchemaCommand(
                        module_id=request.module_id,
                        config_key=request.config_key,
                        schema_version=version.schema_version,
                    )
                )
                if (
                    request.expected_configuration_revision is not None
                    and request.expected_configuration_revision != config.revision
                    or request.expected_version_id is not None
                    and request.expected_version_id != version.version_id
                ):
                    raise Rejection("revision_conflict", 412)
                state = self._current(tx, context, target, module_id=request.module_id)
                current = self._current(tx, context, target, config=config)
                if current["current_revision"] != config.revision or current[
                    "current_effective_version_id"
                ] != str(version.version_id):
                    raise Rejection("revision_conflict", 412)
                return {
                    "source_kind": "SYNTHETIC_G_CURRENT_CONFIGURATION_VERSION",
                    "tenant_id": str(context.tenant_id),
                    "module_id": config.module_id,
                    "config_key": config.config_key,
                    "config_id": str(config.config_id),
                    "configuration_revision": config.revision,
                    "version_id": str(version.version_id),
                    "version_no": version.version_no,
                    "schema_version": version.schema_version,
                    "validator_version": version.validator_version,
                    "reference": version.reference.model_dump(mode="json"),
                    "module_state": state["current_module_state"],
                    "module_state_revision": state["current_revision"],
                    "is_current": True,
                    "values_verified": False,
                }

        return self._call("read_configuration", work)

    def read_configuration(self, raw: object) -> Result | Error:
        def work() -> object:
            request = self._request(ReadRequest, raw)
            context = self._context(request)
            module_lookup = (
                request.view == "REQUEST_OUTCOME"
                and request.request_operation == "set_module_state"
            )
            target = (
                self._target(request.module_id)
                if module_lookup
                else self._target(
                    request.module_id, request.config_key, request.config_id
                )
            )
            body = request.model_dump(
                mode="json", exclude=set(Credentials.model_fields)
            )
            self._permit(context, "read_configuration", target, body)
            if self._uow is None:
                raise Rejection("dependency_unavailable")
            with self._uow.open(context) as tx:
                self._transaction(tx, context)
                if module_lookup:
                    if request.idempotency_key is None:
                        raise Rejection("validation_failed", 422)
                    raw_record = self._lookup_request(
                        tx, context, "set_module_state", request.idempotency_key
                    )
                    if raw_record is None:
                        return {"state": "NO_RECORD_YET", "proves_not_written": False}
                    module_record = RequestRecord.model_validate(raw_record)
                    self._validate_record(tx, context, module_record)
                    if module_record.target != target:
                        raise Rejection("resource_not_visible", 404)
                    return {
                        "state": module_record.state,
                        "receipt": module_record.receipt.model_dump(mode="json")
                        if module_record.receipt
                        else None,
                        "error_code": module_record.error_code,
                        "error_status": module_record.error_status,
                        **self._current(
                            tx, context, target, module_id=request.module_id
                        ),
                    }
                if request.config_key is None:
                    raise Rejection("validation_failed", 422)
                config = (
                    self._config(
                        tx,
                        context,
                        request.config_id,
                        request.module_id,
                        request.config_key,
                    )
                    if request.config_id
                    else self._configuration_by_key(
                        tx, context, request.module_id, request.config_key
                    )
                )
                if request.view == "REQUEST_OUTCOME":
                    if (
                        request.idempotency_key is None
                        or request.request_operation is None
                    ):
                        raise Rejection("validation_failed", 422)
                    record = self._lookup_request(
                        tx, context, request.request_operation, request.idempotency_key
                    )
                    if record is None:
                        return {"state": "NO_RECORD_YET", "proves_not_written": False}
                    record = RequestRecord.model_validate(record)
                    self._validate_record(tx, context, record)
                    if record.tenant_id != context.tenant_id or record.target != target:
                        raise Rejection("resource_not_visible", 404)
                    return {
                        "state": record.state,
                        "error_code": record.error_code,
                        "error_status": record.error_status,
                        "receipt": record.receipt.model_dump(mode="json")
                        if record.receipt
                        else None,
                        **self._current(tx, context, target, config=config),
                    }
                if config is None:
                    raise Rejection("resource_not_visible", 404)
                version = self._version(
                    tx,
                    context,
                    config,
                    request.version_id
                    if request.view == "VERSION"
                    else config.effective_version_id,
                )
                return {
                    "configuration": config.model_dump(mode="json"),
                    "version": version.model_dump(mode="json"),
                    "is_current": version.version_id == config.effective_version_id,
                }

        return self._call("read_configuration", work)

    def describe_modules(self, raw: object) -> Result | Error:
        def work() -> object:
            request = self._request(DescribeRequest, raw)
            context = self._context(request)
            self._permit(
                context,
                "describe_modules",
                "registry:" + request.registry_version,
                {
                    "module_ids": sorted(request.module_ids),
                    "registry_version": request.registry_version,
                },
            )
            registry = self._registry()
            if registry.registry_version != request.registry_version:
                raise Rejection("revision_conflict", 412)
            result = [
                x.model_dump(mode="json")
                for x in registry.modules
                if not request.module_ids or x.module_id in request.module_ids
            ]
            if request.module_ids and len(result) != len(request.module_ids):
                raise Rejection("capability_unavailable")
            return {"registry_version": registry.registry_version, "modules": result}

        return self._call("describe_modules", work)

    def get_module_state(self, raw: object) -> Result | Error:
        def work() -> object:
            request = self._request(ModuleRequest, raw)
            context = self._context(request)
            self._permit(
                context,
                "get_module_state",
                self._target(request.module_id),
                {
                    "module_id": request.module_id,
                    "request_operation": request.request_operation,
                    "idempotency_key": str(request.idempotency_key)
                    if request.idempotency_key
                    else None,
                },
            )
            definition = self._module(request.module_id)
            if self._uow is None:
                raise Rejection("dependency_unavailable")
            with self._uow.open(context) as tx:
                self._transaction(tx, context)
                current = self._current(
                    tx,
                    context,
                    self._target(request.module_id),
                    module_id=request.module_id,
                )
                outcome: object = None
                if request.idempotency_key:
                    record = self._lookup_request(
                        tx, context, "set_module_state", request.idempotency_key
                    )
                    if record is None:
                        outcome = {
                            "state": "NO_RECORD_YET",
                            "proves_not_written": False,
                        }
                    else:
                        record = RequestRecord.model_validate(record)
                        self._validate_record(tx, context, record)
                        if (
                            record.tenant_id != context.tenant_id
                            or record.target != self._target(request.module_id)
                        ):
                            raise Rejection("resource_not_visible", 404)
                        outcome = {
                            "state": record.state,
                            "receipt": record.receipt.model_dump(mode="json")
                            if record.receipt
                            else None,
                        }
                return {
                    **current,
                    "registration_state": "REGISTERED"
                    if current["current_revision"] is not None
                    else "UNREGISTERED",
                    "state": current["current_module_state"],
                    "module_state_revision": current["current_revision"],
                    "capability_state": definition.capability_state,
                    "request_outcome": outcome,
                }

        return self._call("get_module_state", work)

    def _enable_conditions(
        self,
        tx: Transaction,
        context: Context,
        definition: ModuleDefinition,
        visited: set[str] | None = None,
        require_configuration: bool = True,
        registry: Registry | None = None,
    ) -> None:
        registry = self._registry() if registry is None else registry
        visited = set() if visited is None else visited
        if definition.module_id in visited:
            raise Rejection("dependency_unavailable")
        visited.add(definition.module_id)
        if (
            not definition.graph_confirmed
            or definition.capability_state
            not in ("IMPLEMENTED_REAL", "IMPLEMENTED_SIMULATED")
            or (
                definition.capability_state == "IMPLEMENTED_SIMULATED"
                and definition.environment != "DEV"
            )
        ):
            raise Rejection("capability_unavailable")
        for dep in definition.dependencies:
            raw = tx.repository.module_state(dep)
            state = ModuleState.model_validate(raw) if raw is not None else None
            if (
                state is None
                or state.tenant_id != context.tenant_id
                or state.module_id != dep
                or state.state != "ENABLED"
            ):
                raise Rejection("dependency_unavailable")
            dependent = self._module(dep, registry)
            if state.manifest_version != dependent.manifest_version:
                raise Rejection("revision_conflict", 412)
            self._enable_conditions(
                tx, context, dependent, set(visited), registry=registry
            )
        if not require_configuration:
            return
        for key in definition.configuration_keys:
            raw_config = self._configuration_by_key(
                tx, context, definition.module_id, key
            )
            if raw_config is None:
                raise Rejection("config_missing", 409)
            config = Configuration.model_validate(raw_config)
            if (
                config.tenant_id != context.tenant_id
                or config.module_id != definition.module_id
                or config.config_key != key
            ):
                raise Rejection("resource_not_visible", 404)
            version = self._version(tx, context, config, config.effective_version_id)
            schema = self._schema(
                SchemaCommand(
                    module_id=definition.module_id,
                    config_key=key,
                    schema_version=version.schema_version,
                ),
                registry,
            )
            self._values_snapshot(
                context, definition.module_id, key, schema, version.reference
            )

    def set_module_state(self, raw: object) -> Result | Error:
        def work() -> object:
            request = self._request(StateRequest, raw)
            context = self._context(request)
            if self._uow is None or self._audit is None:
                raise Rejection("dependency_unavailable")
            target = self._target(request.module_id)
            permit = self._permit(
                context, "set_module_state", target, self._body(request, StateCommand)
            )
            registry = self._registry()
            definition = self._module(request.module_id, registry)
            if request.manifest_version != definition.manifest_version:
                raise Rejection("revision_conflict", 412)
            with self._uow.open(context) as tx:
                self._transaction(tx, context)
                tx.repository.lock("set_module_state", request.idempotency_key, target)
                raw_state = tx.repository.module_state(request.module_id)
                state = (
                    ModuleState.model_validate(raw_state)
                    if raw_state is not None
                    else None
                )
                if state is None:
                    raise Rejection("config_missing", 409)
                if (
                    state.tenant_id != context.tenant_id
                    or state.module_id != request.module_id
                ):
                    raise Rejection("resource_not_visible", 404)
                old = self._replay(
                    tx, context, permit, "set_module_state", request.idempotency_key
                )
                if old:
                    current = self._current(
                        tx, context, target, module_id=request.module_id
                    )
                    return {
                        "receipt": old.receipt.model_dump(mode="json")
                        if old.receipt
                        else None,
                        "replayed": True,
                        "replay_state": "APPLIED_CURRENT"
                        if old.receipt
                        and old.receipt.committed_revision
                        == current["current_revision"]
                        else "APPLIED_NOT_CURRENT",
                        **current,
                    }
                self._revision(request.expected_revision, state.revision)
                if request.desired_state == "ENABLED":
                    self._enable_conditions(tx, context, definition, registry=registry)
                approval = self._claim(tx, context, permit, request.idempotency_key)
                new_state = replaced(
                    state,
                    state=request.desired_state,
                    revision=state.revision + 1,
                    manifest_version=definition.manifest_version,
                )
                tx.repository.save_module_state(new_state)
                receipt = self._receipt(
                    tx,
                    context,
                    permit,
                    "set_module_state",
                    request.idempotency_key,
                    state.revision,
                    None,
                    None,
                    new_state,
                    approval,
                )
                current = self._current(
                    tx, context, target, module_id=request.module_id
                )
            return {
                "receipt": receipt.model_dump(mode="json"),
                "replayed": False,
                **current,
            }

        return self._call("set_module_state", work)

    def _runtime(
        self, tx: Transaction, context: Context, request: RuntimeRequest
    ) -> dict[str, object]:
        registry = self._registry()
        definition = self._module(request.module_id, registry)
        raw_state = tx.repository.module_state(request.module_id)
        state = ModuleState.model_validate(raw_state) if raw_state is not None else None
        if state is None or state.state != "ENABLED":
            raise Rejection("module_disabled", 409)
        if state.tenant_id != context.tenant_id or state.module_id != request.module_id:
            raise Rejection("resource_not_visible", 404)
        if state.manifest_version != definition.manifest_version:
            raise Rejection("revision_conflict", 412)
        self._enable_conditions(tx, context, definition, registry=registry)
        raw_config = self._configuration_by_key(
            tx, context, request.module_id, request.config_key
        )
        if raw_config is None:
            raise Rejection("config_missing", 409)
        config = Configuration.model_validate(raw_config)
        if (
            config.tenant_id != context.tenant_id
            or config.module_id != request.module_id
            or config.config_key != request.config_key
        ):
            raise Rejection("resource_not_visible", 404)
        version = self._version(tx, context, config, config.effective_version_id)
        schema = self._schema(
            SchemaCommand(
                module_id=request.module_id,
                config_key=request.config_key,
                schema_version=version.schema_version,
            ),
            registry,
        )
        if not set(request.requested_fields) <= set(schema.nonsecret_fields):
            raise Rejection("permission_denied", 403)
        self._values_snapshot(
            context, request.module_id, request.config_key, schema, version.reference
        )
        snapshot: dict[str, object] = {
            "tenant_id": str(context.tenant_id),
            "module_id": request.module_id,
            "config_key": request.config_key,
            "module_state_revision": state.revision,
            "config_revision": config.revision,
            "effective_version_id": str(version.version_id),
            "schema_version": version.schema_version,
            "manifest_version": definition.manifest_version,
            "registry_version": registry.registry_version,
            "reference": version.reference.model_dump(mode="json"),
        }
        if (
            request.expected_versions is not None
            and request.expected_versions != snapshot
        ):
            raise Rejection("revision_conflict", 412)
        return snapshot

    def resolve_runtime_snapshot(self, raw: object) -> Result | Error:
        def work() -> object:
            request = self._request(RuntimeRequest, raw)
            context = self._context(request)
            self._permit(
                context,
                "resolve_runtime_snapshot",
                self._target(request.module_id, request.config_key),
                {
                    "module_id": request.module_id,
                    "config_key": request.config_key,
                    "requested_fields": sorted(request.requested_fields),
                },
                request.requested_fields,
            )
            if self._uow is None:
                raise Rejection("dependency_unavailable")
            with self._uow.open(context) as tx:
                self._transaction(tx, context)
                return self._runtime(tx, context, request)

        return self._call("resolve_runtime_snapshot", work)

    def dispatch_for_dev_tests(
        self, raw: object, callback: Callable[[dict[str, object]], object]
    ) -> Result | Error:
        return self._dispatch(raw, callback)

    def dispatch_for_admitted_dev(
        self, raw: object, callback: Callable[[dict[str, object]], object]
    ) -> Result | Error:
        """Hold the current PG transaction and OFF gate at the actual consumer call."""
        if self._admission is None:
            return self._call("resolve_runtime_snapshot", self._missing_live_admission)
        return self._dispatch(raw, callback)

    @staticmethod
    def _missing_live_admission() -> object:
        raise Rejection("dependency_unavailable")

    def _dispatch(
        self, raw: object, callback: Callable[[dict[str, object]], object]
    ) -> Result | Error:
        """The gate is the actual call boundary; caller supplies only a synthetic test spy."""

        def work() -> object:
            request = self._request(RuntimeRequest, raw)
            # Always reauthenticate and recheck current permission/versions, no old ALLOW cache.
            context = self._context(request)
            self._permit(
                context,
                "resolve_runtime_snapshot",
                self._target(request.module_id, request.config_key),
                {
                    "module_id": request.module_id,
                    "config_key": request.config_key,
                    "requested_fields": sorted(request.requested_fields),
                },
                request.requested_fields,
            )
            if self._uow is None:
                raise Rejection("dependency_unavailable")
            with self._uow.open(context) as tx:
                self._transaction(tx, context)
                snapshot = self._runtime(tx, context, request)
                # PostgreSQL adapter holds same transaction row locks until dispatch returns.
                return {"snapshot": snapshot, "callback_result": callback(snapshot)}

        return self._call("resolve_runtime_snapshot", work)
