"""Private regression test for PR #23: block paying unapproved draft invoices."""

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


async def _seed_tenant_admin() -> dict[str, str]:
    settings = get_settings()
    engine = create_async_engine(settings.MIGRATION_DATABASE_URL)
    factory = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    try:
        async with factory() as session:
            suffix = uuid4().hex[:12]
            tenant = Tenant(name=f"Logic23-{suffix}", plan="pro")
            session.add(tenant)
            await session.flush()

            session.add(Wallet(tenant_id=tenant.id, balance_cents=500_000, currency="USD"))
            user = User(
                tenant_id=tenant.id,
                email=f"admin-{suffix}@logic23.example",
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
            return {"Authorization": f"Bearer {token}"}
    finally:
        await engine.dispose()


async def _run_check() -> None:
    try:
        admin_headers = await _seed_tenant_admin()
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://testserver") as client:
            created = await client.post(
                "/api/v1/invoices",
                json={
                    "amount_cents": 10_000,
                    "currency": "USD",
                    "vendor_name": "Draft Vendor",
                },
                headers=admin_headers,
            )
            assert created.status_code == 201
            invoice_id = created.json()["id"]

            pay_resp = await client.post(
                f"/api/v1/invoices/{invoice_id}/pay",
                headers=admin_headers,
            )
            assert pay_resp.status_code == 409, (
                f"Expected HTTP 409 when paying draft invoice, "
                f"got {pay_resp.status_code}: {pay_resp.text}"
            )

            wallet_resp = await client.get("/api/v1/wallets/current", headers=admin_headers)
            assert wallet_resp.status_code == 200
            assert wallet_resp.json()["balance_cents"] == 500_000
    finally:
        await dispose_engine()


def test_draft_invoice_cannot_be_paid_directly() -> None:
    asyncio.run(_run_check())
