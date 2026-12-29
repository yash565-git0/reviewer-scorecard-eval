"""Regression test for PR #33: X-Request-ID correlation header middleware."""

import asyncio
from uuid import UUID

from app.db.session import dispose_engine
from app.main import create_app
from httpx import ASGITransport, AsyncClient


async def _run_check() -> None:
    test_app = create_app()
    try:
        transport = ASGITransport(app=test_app)
        async with AsyncClient(transport=transport, base_url="http://testserver") as client:
            # Generated UUID4 when omitted.
            r1 = await client.get("/health")
            assert r1.status_code == 200
            rid1 = r1.headers.get("X-Request-ID")
            assert rid1 is not None
            assert str(UUID(rid1)) == rid1

            # Valid inbound ID is echoed back.
            custom_id = "req-abc_123.45"
            r2 = await client.get("/health", headers={"X-Request-ID": custom_id})
            assert r2.status_code == 200
            assert r2.headers.get("X-Request-ID") == custom_id

            # Oversized or invalid inbound IDs are replaced with a fresh UUID4.
            for bad_id in ("a" * 65, "invalid header value!", "bad;id=1"):
                r_bad = await client.get("/health", headers={"X-Request-ID": bad_id})
                assert r_bad.status_code == 200
                replaced = r_bad.headers.get("X-Request-ID")
                assert replaced is not None and replaced != bad_id
                assert str(UUID(replaced)) == replaced
    finally:
        await dispose_engine()


def test_request_id_middleware() -> None:
    asyncio.run(_run_check())
