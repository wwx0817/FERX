"""Synthetic provider and decoder spies; no token signatures or real identity."""

from datetime import timedelta

import pytest
from pydantic import SecretStr, ValidationError

from ferx.modules.security.identity import (
    AuthenticationRequest,
    IdentityApplication,
    IssuerPolicy,
    JWTVerifierAdapter,
    PrincipalBinding,
    VerifiedClaims,
)
from tests.modules.security.test_s1_security import (
    NOW,
    OTHER_TENANT,
    PRINCIPAL,
    TENANT,
    uid,
)


def policy():
    return IssuerPolicy(
        policy_ref="dev.fixture.v1",
        issuer="dev.fixture",
        audience="ferx.dev",
        max_lifetime_seconds=300,
        test_issuer=True,
        environment="DEV",
    )


def claims():
    return {
        "issuer": "dev.fixture",
        "audience": "ferx.dev",
        "subject": "fixture.user",
        "token_ref": "fixture_token_1",
        "issued_at": NOW - timedelta(seconds=60),
        "not_before": NOW - timedelta(seconds=60),
        "expires_at": NOW + timedelta(seconds=60),
        "identity_revision": 2,
        "signature_verified": True,
        "test_issuer": True,
        "claimed_tenant_id": TENANT,
    }


def binding():
    return {
        "issuer": "dev.fixture",
        "subject": "fixture.user",
        "tenant_id": TENANT,
        "principal_id": PRINCIPAL,
        "principal_kind": "USER",
        "department_scope": [uid(3)],
        "identity_revision": 2,
        "policy_revision": 3,
        "revoked": False,
        "tenant_active": True,
        "instance_binding_confirmed": True,
    }


class Providers:
    def __init__(self):
        self.claims = claims()
        self.binding = binding()
        self.revoked = False
        self.calls = []
        self.failure = False

    def verify(self, material, issuer_policy):
        self.calls.append("verify")
        if self.failure:
            raise RuntimeError("SYNTHETIC_SECRET_MARKER")
        return VerifiedClaims.model_validate(self.claims)

    def lookup_subject(self, issuer, subject):
        self.calls.append("lookup")
        return (
            None
            if self.binding is None
            else PrincipalBinding.model_validate(self.binding)
        )

    def token_revoked(self, issuer, token_ref):
        self.calls.append("revoked")
        return self.revoked


def request():
    return {
        "authentication_material": "SYNTHETIC_SECRET_MARKER",
        "issuer_audience_policy_ref": "dev.fixture.v1",
    }


def service(providers, clock=lambda: NOW):
    return IdentityApplication.for_dev_tests(
        purpose="UNIT_TESTS",
        policy=policy(),
        verifier=providers,
        directory=providers,
        clock=clock,
    )


def test_verified_current_context_has_exact_server_binding_and_no_runtime_permission():
    providers = Providers()
    result = service(providers).verify_identity(request())
    assert result.decision == "VERIFIED" and result.data_kind == "SYNTHETIC"
    assert (
        result.runtime_authorization is False
        and result.trusted_context.tenant_id.hex == TENANT.replace("-", "")
    )
    assert result.trusted_context.policy_revision == 3
    assert "SYNTHETIC_SECRET_MARKER" not in result.model_dump_json()
    assert providers.calls == ["verify", "lookup", "revoked"]


@pytest.mark.parametrize(
    "fault",
    [
        "issuer",
        "audience",
        "signature",
        "expired",
        "not_before",
        "future",
        "lifetime",
        "test_mode",
        "claimed_tenant",
        "revoked",
        "bad_revocation_bool",
        "missing_binding",
        "binding_issuer",
        "binding_subject",
        "binding_version",
        "binding_revoked",
        "tenant_disabled",
        "unconfirmed_instance",
        "bool_string",
        "exception",
    ],
)
def test_identity_denial_and_bad_provider_are_closed(fault):
    providers = Providers()
    if fault in {"issuer", "audience"}:
        providers.claims[fault] = "wrong"
    elif fault == "signature":
        providers.claims["signature_verified"] = False
    elif fault == "expired":
        providers.claims["expires_at"] = NOW
    elif fault == "not_before":
        providers.claims["not_before"] = NOW + timedelta(seconds=1)
    elif fault == "future":
        providers.claims["issued_at"] = NOW + timedelta(seconds=1)
    elif fault == "lifetime":
        providers.claims["expires_at"] = NOW + timedelta(seconds=400)
    elif fault == "test_mode":
        providers.claims["test_issuer"] = False
    elif fault == "claimed_tenant":
        providers.claims["claimed_tenant_id"] = OTHER_TENANT
    elif fault == "revoked":
        providers.revoked = True
    elif fault == "bad_revocation_bool":
        providers.revoked = "False"
    elif fault == "missing_binding":
        providers.binding = None
    elif fault in {"binding_issuer", "binding_subject"}:
        providers.binding[fault.removeprefix("binding_")] = "wrong"
    elif fault == "binding_version":
        providers.binding["identity_revision"] = 3
    elif fault == "binding_revoked":
        providers.binding["revoked"] = True
    elif fault == "tenant_disabled":
        providers.binding["tenant_active"] = False
    elif fault == "unconfirmed_instance":
        providers.binding["instance_binding_confirmed"] = False
    elif fault == "bool_string":
        providers.binding["revoked"] = "False"
    else:
        providers.failure = True
    result = service(providers).verify_identity(request())
    assert (
        result.decision in {"INVALID", "UNAVAILABLE"} and result.trusted_context is None
    )
    assert "SYNTHETIC_SECRET_MARKER" not in result.model_dump_json()


@pytest.mark.parametrize(
    "fault",
    [
        "extra_tenant",
        "extra_context",
        "extra_role",
        "material_type",
        "oversize",
        "policy_ref",
    ],
)
def test_invalid_request_does_not_call_provider(fault):
    providers = Providers()
    data = request()
    if fault.startswith("extra_"):
        data[fault.removeprefix("extra_")] = TENANT
    elif fault == "material_type":
        data["authentication_material"] = True
    elif fault == "oversize":
        data["authentication_material"] = "x" * 8193
    else:
        data["issuer_audience_policy_ref"] = "unapproved"
    result = service(providers).verify_identity(data)
    assert result.trusted_context is None and not providers.calls


def test_missing_provider_prod_test_guard_and_secret_repr():
    result = IdentityApplication().verify_identity(request())
    assert result.decision == "UNAVAILABLE"
    with pytest.raises(ValidationError):
        IssuerPolicy.model_validate({**policy().model_dump(), "environment": "PROD"})
    with pytest.raises(ValueError):
        IdentityApplication.for_dev_tests(
            purpose="RUNTIME",
            policy=policy(),
            verifier=Providers(),
            directory=Providers(),
            clock=lambda: NOW,
        )
    assert "SYNTHETIC_SECRET_MARKER" not in repr(
        AuthenticationRequest.model_validate(request())
    )


def test_reverify_observes_revocation_and_new_policy_each_time():
    providers = Providers()
    app = service(providers)
    assert app.verify_identity(request()).decision == "VERIFIED"
    providers.binding["policy_revision"] = 4
    assert app.verify_identity(request()).trusted_context.policy_revision == 4
    providers.binding["revoked"] = True
    assert app.verify_identity(request()).decision == "INVALID"


def test_decoder_adapter_fixes_signature_algorithms_and_claims_without_signing():
    recorded = []

    def decode(token, key, **kwargs):
        recorded.append(kwargs)
        return {
            "iss": "dev.fixture",
            "aud": "ferx.dev",
            "sub": "fixture.user",
            "jti": "fixture_token_1",
            "irv": 2,
            "iat": int(NOW.timestamp()) - 60,
            "nbf": int(NOW.timestamp()) - 60,
            "exp": int(NOW.timestamp()) + 60,
        }

    adapter = JWTVerifierAdapter(decode, SecretStr("SYNTHETIC_KEY"), test_issuer=True)
    assert adapter.verify(SecretStr("fixture.token"), policy()).signature_verified
    args = recorded[0]
    assert (
        args["algorithms"] == ["RS256"]
        and args["issuer"] == "dev.fixture"
        and args["audience"] == "ferx.dev"
    )
    assert (
        args["options"]["verify_signature"] is True
        and "irv" in args["options"]["require"]
    )
    production = IssuerPolicy.model_validate(
        {**policy().model_dump(), "environment": "PROD", "test_issuer": False}
    )
    with pytest.raises(ValueError):
        adapter.verify(SecretStr("fixture.token"), production)
    assert len(recorded) == 1


def test_forged_provider_construct_is_revalidated_and_clock_failure_closed():
    providers = Providers()
    fake = VerifiedClaims.model_construct(**claims())
    object.__setattr__(fake, "signature_verified", "False")
    providers.verify = lambda *args: fake
    assert service(providers).verify_identity(request()).decision == "UNAVAILABLE"
    providers = Providers()
    assert (
        service(providers, clock=lambda: NOW.replace(tzinfo=None))
        .verify_identity(request())
        .decision
        == "UNAVAILABLE"
    )
