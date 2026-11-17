"""Offline identity application. No issuer, key fetch, token minting or signing."""

from collections.abc import Callable
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Annotated, Literal, Protocol, cast
from uuid import uuid4

from pydantic import (
    Field,
    SecretStr,
    StrictBool,
    TypeAdapter,
    ValidationError,
    field_validator,
    model_validator,
)

from .dev import DevRuntimeAdmission
from .types import (
    IdentityContext,
    Ids,
    InternalId,
    Revision,
    SecurityFailure,
    UtcTime,
    ValueModel,
)

if TYPE_CHECKING:
    from psycopg import Cursor
    from sqlalchemy.orm import Session

    from .identity_directory import PostgresIdentityDirectory


class AuthenticationRequest(ValueModel):
    authentication_material: SecretStr
    issuer_audience_policy_ref: Annotated[str, Field(min_length=1, max_length=128)]

    @field_validator("authentication_material", mode="before")
    @classmethod
    def bounded_material(cls, value: object) -> SecretStr:
        if isinstance(value, SecretStr):
            value = value.get_secret_value()
        if type(value) is not str or not 1 <= len(value) <= 8192:
            raise ValueError("bounded authentication material required")
        return SecretStr(value)


class IssuerPolicy(ValueModel):
    policy_ref: Annotated[str, Field(min_length=1, max_length=128)]
    issuer: Annotated[str, Field(min_length=1, max_length=256)]
    audience: Annotated[str, Field(min_length=1, max_length=256)]
    max_lifetime_seconds: Annotated[int, Field(strict=True, gt=0, le=86400)]
    test_issuer: StrictBool
    environment: Literal["DEV", "PROD"]

    @model_validator(mode="after")
    def no_test_production(self) -> "IssuerPolicy":
        if self.environment == "PROD" and self.test_issuer:
            raise ValueError("test issuer prohibited in PROD")
        return self


class VerifiedClaims(ValueModel):
    """Only returned by an injected verifier, never constructed from a request."""

    issuer: Annotated[str, Field(min_length=1, max_length=256)]
    audience: Annotated[str, Field(min_length=1, max_length=256)]
    subject: Annotated[str, Field(min_length=1, max_length=128)]
    token_ref: Annotated[str, Field(min_length=1, max_length=128)]
    issued_at: UtcTime
    not_before: UtcTime
    expires_at: UtcTime
    signature_verified: StrictBool
    test_issuer: StrictBool
    identity_revision: Revision
    claimed_tenant_id: InternalId | None = None


class PrincipalBinding(ValueModel):
    issuer: Annotated[str, Field(min_length=1, max_length=256)]
    subject: Annotated[str, Field(min_length=1, max_length=128)]
    tenant_id: InternalId
    principal_id: InternalId
    principal_kind: Literal["USER", "SERVICE"]
    department_scope: Ids
    identity_revision: Revision
    policy_revision: Revision
    revoked: StrictBool
    tenant_active: StrictBool
    instance_binding_confirmed: StrictBool


class TokenVerifier(Protocol):
    def verify(self, material: SecretStr, policy: IssuerPolicy) -> VerifiedClaims: ...


class IdentityDirectory(Protocol):
    def lookup_subject(self, issuer: str, subject: str) -> PrincipalBinding | None: ...
    def token_revoked(self, issuer: str, token_ref: str) -> bool: ...


class IdentityVerification(ValueModel):
    decision: Literal["VERIFIED", "INVALID", "UNAVAILABLE"]
    data_kind: Literal["SYNTHETIC", "NONE"]
    runtime_authorization: Literal[False] = False
    trace_id: InternalId
    trusted_context: IdentityContext | None = None
    error: SecurityFailure | None = None

    @model_validator(mode="after")
    def consistent(self) -> "IdentityVerification":
        if self.decision == "VERIFIED":
            if (
                self.data_kind != "SYNTHETIC"
                or self.trusted_context is None
                or self.error
            ):
                raise ValueError("verified synthetic context required")
        elif self.error is None or self.trusted_context is not None:
            raise ValueError("failed identity cannot expose a context")
        return self


class IdentityApplication:
    def __init__(self) -> None:
        self._verifier: TokenVerifier | None = None
        self._directory: IdentityDirectory | None = None
        self._policy: IssuerPolicy | None = None
        self._admission: DevRuntimeAdmission | None = None
        self._clock: Callable[[], datetime] = lambda: datetime.now(UTC)

    @classmethod
    def for_dev_tests(
        cls,
        *,
        purpose: str,
        policy: IssuerPolicy,
        verifier: TokenVerifier,
        directory: IdentityDirectory,
        clock: Callable[[], datetime],
    ) -> "IdentityApplication":
        policy = IssuerPolicy.model_validate(policy)
        if (
            policy.environment != "DEV"
            or policy.test_issuer is not True
            or type(purpose) is not str
            or purpose != "UNIT_TESTS"
        ):
            raise ValueError("offline identity fixtures require explicit DEV tests")
        service = cls()
        service._policy, service._verifier, service._directory, service._clock = (
            policy,
            verifier,
            directory,
            clock,
        )
        return service

    @classmethod
    def for_admitted_dev(
        cls,
        *,
        admission: DevRuntimeAdmission,
        policy: IssuerPolicy,
        public_key: SecretStr,
        directory: "PostgresIdentityDirectory",
        clock: Callable[[], datetime] | None = None,
    ) -> "IdentityApplication":
        """Compose the admitted DEV verifier; missing real realm ports stay closed.

        The key and policy are deployment inputs, never token-selected. This does
        not certify a supplied L/revocation provider or permit PROD/test identities.
        """
        from importlib.metadata import version

        import jwt
        from cryptography.hazmat.primitives.asymmetric.rsa import RSAPublicKey
        from cryptography.hazmat.primitives.serialization import load_pem_public_key

        from .identity_directory import PostgresIdentityDirectory

        if not isinstance(admission, DevRuntimeAdmission):
            raise TypeError("current D DEV admission required")
        admission.require_current()
        policy = IssuerPolicy.model_validate(policy)
        if policy.environment != "DEV" or policy.test_issuer is not True:
            raise ValueError("admitted synthetic DEV issuer required")
        if (
            not isinstance(directory, PostgresIdentityDirectory)
            or directory._realms is None
            or directory._revocations is None
            or version("PyJWT") != "2.15.1"
            or version("cryptography") != "50.0.2"
        ):
            raise ValueError("admitted identity dependencies required")
        # Reject private keys, other algorithms and oversized deployment inputs.
        key_bytes = public_key.get_secret_value().encode()
        if not 1 <= len(key_bytes) <= 8192:
            raise ValueError("bounded public key required")
        key = load_pem_public_key(key_bytes)
        if not isinstance(key, RSAPublicKey) or key.key_size < 2048:
            raise ValueError("RS256 public key required")
        service = cls()
        service._policy = policy
        service._directory = PostgresIdentityDirectory(
            directory._sessions,
            directory._realms,
            directory._revocations,
            admission=admission,
        )
        service._verifier = JWTVerifierAdapter(
            cast(LockedJWTDecoder, jwt.decode), public_key, test_issuer=True
        )
        service._clock = clock or (lambda: datetime.now(UTC))
        service._admission = admission
        return service

    def verify_identity(
        self,
        request: object,
        *,
        session: "Session | None" = None,
        cursor: "Cursor[tuple[object, ...]] | None" = None,
    ) -> IdentityVerification:
        trace = uuid4()

        def reject(
            code: Literal[
                "VALIDATION_FAILED", "IDENTITY_INVALID", "DEPENDENCY_UNAVAILABLE"
            ],
        ) -> IdentityVerification:
            return IdentityVerification(
                decision="UNAVAILABLE"
                if code == "DEPENDENCY_UNAVAILABLE"
                else "INVALID",
                data_kind="NONE",
                trace_id=trace,
                error=SecurityFailure(code=code, trace_id=trace),
            )

        try:
            if self._admission is not None:
                self._admission.require_current()
        except ValueError:
            return reject("DEPENDENCY_UNAVAILABLE")
        try:
            parsed = AuthenticationRequest.model_validate(request)
        except (ValidationError, ValueError, TypeError):
            return reject("VALIDATION_FAILED")
        if self._verifier is None or self._directory is None or self._policy is None:
            return reject("DEPENDENCY_UNAVAILABLE")
        policy = self._policy
        if parsed.issuer_audience_policy_ref != policy.policy_ref:
            return reject("IDENTITY_INVALID")
        try:
            claims = VerifiedClaims.model_validate(
                self._verifier.verify(parsed.authentication_material, policy)
            )
            now = TypeAdapter[datetime](UtcTime).validate_python(self._clock())
            if (
                claims.signature_verified is not True
                or claims.issuer != policy.issuer
                or claims.audience != policy.audience
                or claims.test_issuer != policy.test_issuer
                or not claims.issued_at <= now
                or not claims.not_before <= now < claims.expires_at
                or not 0
                < (claims.expires_at - claims.issued_at).total_seconds()
                <= policy.max_lifetime_seconds
            ):
                return reject("IDENTITY_INVALID")
            if session is not None or cursor is not None:
                from .identity_directory import PostgresIdentityDirectory

                if not isinstance(self._directory, PostgresIdentityDirectory) or (
                    session is not None and cursor is not None
                ):
                    return reject("DEPENDENCY_UNAVAILABLE")
                if session is not None:
                    binding = self._directory.lookup_subject_in_session(
                        session, claims.issuer, claims.subject
                    )
                else:
                    assert cursor is not None
                    binding = self._directory.lookup_subject_in_cursor(
                        cursor, claims.issuer, claims.subject
                    )
            else:
                binding = self._directory.lookup_subject(claims.issuer, claims.subject)
            if binding is None:
                return reject("IDENTITY_INVALID")
            binding = PrincipalBinding.model_validate(binding)
            revoked = self._directory.token_revoked(claims.issuer, claims.token_ref)
            if type(revoked) is not bool:
                return reject("DEPENDENCY_UNAVAILABLE")
            if (
                revoked
                or binding.revoked
                or not binding.tenant_active
                or not binding.instance_binding_confirmed
                or binding.issuer != claims.issuer
                or binding.subject != claims.subject
                or binding.identity_revision != claims.identity_revision
                or (
                    claims.claimed_tenant_id is not None
                    and claims.claimed_tenant_id != binding.tenant_id
                )
            ):
                return reject("IDENTITY_INVALID")
            context = IdentityContext(
                trace_id=trace,
                tenant_id=binding.tenant_id,
                principal_id=binding.principal_id,
                principal_kind=binding.principal_kind,
                department_scope=binding.department_scope,
                verified_at=now,
                expires_at=claims.expires_at,
                identity_revision=binding.identity_revision,
                policy_revision=binding.policy_revision,
                revoked=False,
            )
            return IdentityVerification(
                decision="VERIFIED",
                data_kind="SYNTHETIC",
                trace_id=trace,
                trusted_context=context,
            )
        except Exception:  # noqa: BLE001 -- verifier boundary, no secret logging/retry
            return reject("DEPENDENCY_UNAVAILABLE")


class LockedJWTDecoder(Protocol):
    """Public composition supplies admitted PyJWT.decode; no network JWK lookup."""

    def __call__(
        self,
        token: str,
        key: str,
        *,
        algorithms: list[str],
        issuer: str,
        audience: str,
        options: dict[str, object],
    ) -> dict[str, object]: ...


class JWTVerifierAdapter:
    """Adapter code only. Library/key/provider admission remains OPEN-D-01.

    Decoder and trusted key are server dependencies, never token-controlled.
    Tests use a spy, proving arguments, not signatures. No imports/install of JWT.
    """

    def __init__(
        self, decoder: LockedJWTDecoder, key: SecretStr, *, test_issuer: bool
    ) -> None:
        if type(test_issuer) is not bool:
            raise ValueError("issuer mode must be bool")
        self._decoder, self._key, self._test_issuer = decoder, key, test_issuer

    def verify(self, material: SecretStr, policy: IssuerPolicy) -> VerifiedClaims:
        if policy.environment == "PROD" and self._test_issuer:
            raise ValueError("test issuer prohibited in PROD")
        data = self._decoder(
            material.get_secret_value(),
            self._key.get_secret_value(),
            algorithms=["RS256"],
            issuer=policy.issuer,
            audience=policy.audience,
            options={
                "require": ["iss", "aud", "sub", "iat", "nbf", "exp", "jti", "irv"],
                "verify_signature": True,
                "verify_exp": True,
                "verify_iat": True,
                "verify_nbf": True,
                "verify_aud": True,
                "verify_iss": True,
                "strict_aud": True,
            },
        )

        def timestamp(name: str) -> datetime:
            value = data[name]
            if type(value) is not int:
                raise ValueError("numeric date must be integer")
            return datetime.fromtimestamp(value, UTC)

        return VerifiedClaims.model_validate(
            {
                "issuer": data["iss"],
                "audience": data["aud"],
                "subject": data["sub"],
                "token_ref": data["jti"],
                "issued_at": timestamp("iat"),
                "not_before": timestamp("nbf"),
                "expires_at": timestamp("exp"),
                "identity_revision": data["irv"],
                "signature_verified": True,
                "test_issuer": self._test_issuer,
            }
        )
