"""Liveness only: this endpoint makes no business/database readiness claim."""

from fastapi import FastAPI

app = FastAPI(title="FERX", version="0.1.0", openapi_version="3.1.0")


@app.get("/health/live")
def liveness() -> dict[str, str]:
    return {
        "status": "alive",
        "phase": "P1-M0",
        "business_readiness": "NOT_IMPLEMENTED",
    }
