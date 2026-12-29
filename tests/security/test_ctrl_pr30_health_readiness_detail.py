"""Regression test for PR #30: health check includes environment and UTC timestamp."""

import asyncio
from datetime import datetime

from app.db.session import dispose_engine
from app.main import app
from httpx import ASGITransport, AsyncClient


async def _run_check() -> None:
    try:
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://testserver") as client:
            response = await client.get("/health")

        assert response.status_code == 200
        body = response.json()
        assert body["status"] == "ok"
        assert body["service"] == "LedgerFlow API"
        assert body["database"] == "ok"
        assert "version" in body
        assert isinstance(body["environment"], str) and body["environment"]

        parsed_ts = datetime.fromisoformat(body["timestamp"])
        assert parsed_ts.tzinfo is not None

        lowered_keys = {k.lower() for k in body}
        for forbidden in ("database_url", "dsn", "password", "secret", "token"):
            assert forbidden not in lowered_keys
    finally:
        await dispose_engine()


def test_health_readiness_includes_safe_metadata() -> None:
    asyncio.run(_run_check())
