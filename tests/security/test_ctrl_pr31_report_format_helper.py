"""Regression test for PR #31: summary report currency formatting helper."""

import asyncio
from uuid import uuid4

import pytest
from app.core.config import get_settings
from app.core.constants import UserRole
from app.core.exceptions import BadRequestError
from app.core.security import create_access_token, hash_password
from app.db.models import Tenant, User, Wallet
from app.db.session import dispose_engine
from app.main import app
from app.services.report_service import format_summary_currency_cents
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine


def test_format_summary_currency_cents() -> None:
    assert format_summary_currency_cents(0, "USD") == "$0.00"
    assert format_summary_currency_cents(123_456, "usd") == "$1,234.56"
    assert format_summary_currency_cents(-505, "EUR") == "-€5.05"
    assert format_summary_currency_cents(99, "GBP") == "£0.99"
    assert format_summary_currency_cents(10_000_000, "CAD") == "CA$100,000.00"

    with pytest.raises(BadRequestError):
        format_summary_currency_cents(100, "JPY")


async def _check_summary_endpoint() -> None:
    settings = get_settings()
    engine = create_async_engine(settings.MIGRATION_DATABASE_URL)
    factory = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    try:
        async with factory() as session:
            suffix = uuid4().hex[:12]
            tenant = Tenant(name=f"Ctrl31-{suffix}", plan="pro")
            session.add(tenant)
            await session.flush()
            session.add(Wallet(tenant_id=tenant.id, balance_cents=250_000, currency="USD"))
            user = User(
                tenant_id=tenant.id,
                email=f"auditor-{suffix}@ctrl31.example",
                hashed_password=hash_password("Password123!"),
                role=UserRole.AUDITOR.value,
                is_active=True,
            )
            session.add(user)
            await session.flush()
            token = create_access_token(
                user_id=user.id,
                tenant_id=tenant.id,
                role=user.role,
            )
            await session.commit()
    finally:
        await engine.dispose()

    try:
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://testserver") as client:
            resp = await client.get(
                "/api/v1/reports/summary",
                headers={"Authorization": f"Bearer {token}"},
            )
        assert resp.status_code == 200
        body = resp.json()
        assert body["currency"] == "USD"
        assert body["current_wallet_balance_cents"] == 250_000
    finally:
        await dispose_engine()


def test_summary_report_endpoint_unchanged() -> None:
    asyncio.run(_check_summary_endpoint())
