import asyncio

from httpx import ASGITransport, AsyncClient

from apps.api.main import app


def test_liveness_does_not_claim_business_readiness() -> None:
    async def request():
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            return await client.get("/health/live")

    response = asyncio.run(request())
    assert response.status_code == 200
    assert response.json()["business_readiness"] == "NOT_IMPLEMENTED"
