"""Fixed P1 flow rules. These are not a customer SOP catalogue."""

from __future__ import annotations

import hashlib
import json

CANON = "c-canon-0.1-proposed"
FLOWS: dict[str, frozenset[str]] = {"fixed.record-only": frozenset({"record"})}
LEASE_SECONDS = 900


def binding_digest(
    *,
    target_ref: str,
    action: str,
    param_digest: str,
    quantity: int,
    revision: int,
) -> str:
    payload = {
        "action": action,
        "canon": CANON,
        "param_digest": param_digest,
        "quantity": quantity,
        "revision": revision,
        "target_ref": target_ref,
    }
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode()).hexdigest()
