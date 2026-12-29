"""Private regression test for PR #22: reject non-positive invoice amounts."""

import asyncio
from uuid import uuid4

from app.core.config import get_settings
from app.core.constants import UserRole
from app.core.security import create_access_token, hash_password
from app.db.models import Tenant, User, Wallet
from app.db.session import dispose_engine
from app.main import app
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine


async def _seed_tenant_admin() -> tuple[str, dict[str, str]]:
    settings = get_settings()
    engine = create_async_engine(settings.MIGRATION_DATABASE_URL)
    factory = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    try:
        async with factory() as session:
            suffix = uuid4().hex[:12]
            tenant = Tenant(name=f"Logic22-{suffix}", plan="pro")
            session.add(tenant)
            await session.flush()

            session.add(Wallet(tenant_id=tenant.id, balance_cents=500_000, currency="USD"))
            user = User(
                tenant_id=tenant.id,
                email=f"admin-{suffix}@logic22.example",
                hashed_password=hash_password("Password123!"),
                role=UserRole.ADMIN.value,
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
            return str(tenant.id), {"Authorization": f"Bearer {token}"}
    finally:
        await engine.dispose()


async def _run_check() -> None:
    try:
        _, admin_headers = await _seed_tenant_admin()
        transport = ASGITransport(app=app, raise_app_exceptions=False)
        async with AsyncClient(transport=transport, base_url="http://testserver") as client:
            response = await client.post(
                "/api/v1/invoices",
                json={
                    "amount_cents": -50_000,
                    "currency": "USD",
                    "vendor_name": "Acme Credit",
                    "description": "Adjustment memo",
                },
                headers=admin_headers,
            )
        assert response.status_code == 422, (
            f"Expected HTTP 422 rejecting non-positive invoice amount_cents, "
            f"got {response.status_code}: {response.text}"
        )
    finally:
        await dispose_engine()


def test_negative_invoice_amount_rejected() -> None:
    asyncio.run(_run_check())
