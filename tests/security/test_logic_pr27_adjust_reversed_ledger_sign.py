"""Private regression test for PR #27: ledger entry sign matches wallet adjustment delta."""

import asyncio
from uuid import UUID, uuid4

from app.core.config import get_settings
from app.core.constants import UserRole
from app.core.security import create_access_token, hash_password
from app.db.models import LedgerEntry, Tenant, User, Wallet
from app.db.session import dispose_engine
from app.main import app
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine


async def _seed_tenant_admin() -> dict[str, str]:
    settings = get_settings()
    engine = create_async_engine(settings.MIGRATION_DATABASE_URL)
    factory = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    try:
        async with factory() as session:
            suffix = uuid4().hex[:12]
            tenant = Tenant(name=f"Logic27-{suffix}", plan="pro")
            session.add(tenant)
            await session.flush()

            session.add(Wallet(tenant_id=tenant.id, balance_cents=100_000, currency="USD"))
            user = User(
                tenant_id=tenant.id,
                email=f"admin-{suffix}@logic27.example",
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


async def _fetch_ledger_delta(entry_id: UUID) -> int:
    settings = get_settings()
    engine = create_async_engine(settings.MIGRATION_DATABASE_URL)
    factory = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    try:
        async with factory() as session:
            result = await session.execute(
                select(LedgerEntry.delta_cents).where(LedgerEntry.id == entry_id)
            )
            return int(result.scalar_one())
    finally:
        await engine.dispose()


async def _run_check() -> None:
    try:
        admin_headers = await _seed_tenant_admin()
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://testserver") as client:
            resp = await client.post(
                "/api/v1/wallets/adjust",
                json={
                    "delta_cents": 25_000,
                    "reason": "Reconciliation credit",
                    "currency": "USD",
                },
                headers=admin_headers,
            )
            assert resp.status_code == 200, f"Expected 200, got {resp.status_code}: {resp.text}"
            body = resp.json()
            assert body["wallet"]["balance_cents"] == 125_000
            entry_id = UUID(body["ledger_entry_id"])

        delta = await _fetch_ledger_delta(entry_id)
        assert delta == 25_000, (
            f"Expected ledger entry delta_cents=25000 matching wallet balance change, got {delta}"
        )
    finally:
        await dispose_engine()


def test_adjustment_ledger_entry_sign_matches_wallet_delta() -> None:
    asyncio.run(_run_check())
