"""Durable outbound intent is owned by C; E only reads it.

C (Cursor, author declaration on 0689a5e, relayed by Codex 03:28 CST
10-10): the durable intent is ``c_claim`` plus the same ``c_operation``
``intent_id`` / ``intent_state``, written in C's claim transaction. E reads it
before the send point, never updates C rows and keeps no second intent
ledger; D owns identity/permission/audit, not the intent.

STATIC_BOUNDARY: E product SQL never writes a ``c_*`` table.
REAL_PG: full C rows of a seeded operation (SYNTHETIC_TEST_FIXTURE, C 0689a5e
is not a complete fixed delivery) are byte-identical before and after an E
write, reconcile and dry run with no C port injected.
"""

from __future__ import annotations

import pathlib
import re

from ferx.modules.integration.runtime_pg import (
    ExplicitSyntheticAdapter,
    dry_run_runtime,
    reconcile_runtime,
    write_runtime,
)
from tests.modules.integration.test_e_runtime_pg import (
    World,
    _conn,
    _seed,
    _store,
    needs_pg,
)

_PRODUCT = pathlib.Path(__file__).resolve().parents[3] / "src/ferx/modules/integration"
_WRITE_C = re.compile(
    r"\b(INSERT\s+INTO|UPDATE|DELETE\s+FROM|MERGE\s+INTO|TRUNCATE)\s+(public\.)?c_",
    re.IGNORECASE,
)


def test_static_boundary_e_product_sql_never_writes_c_tables() -> None:
    files = sorted(_PRODUCT.glob("*.py"))
    assert files
    for path in files:
        assert not _WRITE_C.search(path.read_text()), path.name
    text = (_PRODUCT / "runtime_pg.py").read_text()
    # E reads both C intent columns before the send point.
    assert "o.intent_state" in text and "c.intent_state" in text


def _c_rows(w: World) -> list[tuple[object, ...]]:
    with _conn() as conn, conn.transaction():
        cur = conn.cursor()
        cur.execute("SELECT set_config('ferx.tenant_id', %s, true)", (w.tenant,))
        rows: list[tuple[object, ...]] = []
        for table in ("c_operation", "c_claim", "c_approval"):
            rows += cur.execute(
                f"SELECT '{table}', row_to_json(t)::text FROM public.{table} t "
                "ORDER BY 2"
            ).fetchall()
    return rows


@needs_pg
def test_real_pg_e_reads_c_intent_and_leaves_c_rows_unchanged() -> None:
    w = _seed()
    before = _c_rows(w)
    assert any('"intent_state"' in str(r[1]) for r in before)
    adapter = ExplicitSyntheticAdapter()
    result = write_runtime(w.trusted, w.intent(), adapter, store=_store())
    assert result.code == "SIMULATED_READBACK"
    assert result.c_transition == "NOT_PERFORMED_C_PORT_MISSING"
    rec = reconcile_runtime(
        w.trusted,
        connector_id=w.connector,
        object_ref=w.object_ref,
        operation_id=w.operation,
        idempotency_key=w.key,
        adapter=adapter,
        store=_store(),
    )
    assert rec.code == "SIMULATED_READBACK"
    dry_run_runtime(w.trusted, w.intent(), adapter, store=_store())
    assert adapter.sends == [w.operation]
    assert _c_rows(w) == before
