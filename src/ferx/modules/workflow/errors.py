"""Error envelopes for module C. Error bodies do not carry operation text."""

from __future__ import annotations


def error_envelope(
    *,
    code: str,
    trace_id: str,
    reason: str | None = None,
    dependency: str | None = None,
    field: str | None = None,
    retryable: bool = False,
) -> dict[str, object]:
    return {
        "ok": False,
        "error": {
            "code": code,
            "reason": reason,
            "dependency": dependency,
            "field": field,
            "trace_id": trace_id,
            "retryable": retryable,
        },
    }


def success_envelope(*, trace_id: str, output: dict[str, object]) -> dict[str, object]:
    return {"ok": True, "trace_id": trace_id, "output": output}
