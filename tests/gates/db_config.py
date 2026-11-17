"""Database configuration helper for global gates tests.

Loads credentials safely from environment variable or DELIVERY/DEV_RUNTIME_ACCESS/runtime-access.json.
Eliminates hardcoded plaintext credentials in test scripts.
"""

from __future__ import annotations

import json
import os
from pathlib import Path


def get_runtime_db_url() -> str:
    """Resolve PostgreSQL connection URL for ferx_business_runtime."""
    env_url = os.environ.get("FERX_DATABASE_URL") or os.environ.get("FERX_RUNTIME_DATABASE_URL")
    if env_url:
        return env_url

    access_file = Path(__file__).resolve().parents[2] / "DELIVERY/DEV_RUNTIME_ACCESS/runtime-access.json"
    if access_file.exists():
        data = json.loads(access_file.read_text(encoding="utf-8"))
        raw_url = str(data.get("database_url", ""))
        return raw_url.replace("postgresql+psycopg://", "postgresql://", 1)

    raise RuntimeError(
        "Database credentials not configured. Please set FERX_DATABASE_URL or provide "
        "DELIVERY/DEV_RUNTIME_ACCESS/runtime-access.json."
    )
