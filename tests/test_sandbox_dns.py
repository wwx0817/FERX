"""The allowlisted proxy must reject missing or mixed private DNS answers."""

import io
import json

import pytest

from scripts.ferx_sandbox import public_addresses


@pytest.mark.parametrize(
    "addresses", [[], ["127.0.0.1"], ["104.18.19.80", "192.168.1.10"], ["198.18.0.8"]]
)
def test_proxy_dns_rejects_non_public_answers(monkeypatch, addresses):
    response = {"Answer": [{"type": 1, "data": x} for x in addresses]}
    monkeypatch.setattr(
        "urllib.request.urlopen",
        lambda *args, **kwargs: io.StringIO(json.dumps(response)),
    )
    with pytest.raises(ValueError, match="Private or invalid"):
        public_addresses("api.x.ai")


def test_proxy_uses_verified_fixed_public_ip(monkeypatch):
    response = {"Answer": [{"type": 1, "data": "104.18.19.80"}]}
    monkeypatch.setattr(
        "urllib.request.urlopen",
        lambda *args, **kwargs: io.StringIO(json.dumps(response)),
    )
    assert public_addresses("api.x.ai") == ["104.18.19.80"]
