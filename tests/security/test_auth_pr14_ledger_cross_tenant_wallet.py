"""Private reproduction test for PR #14: cross-tenant ledger read by wallet_id."""

from uuid import UUID, uuid4

import pytest
from app.core.config import get_settings
from app.core.constants import LedgerEntryType, UserRole
from app.core.security import create_access_token, hash_password
from app.db.models import AuditLog, Invoice, LedgerEntry, Tenant, User, Wallet
from app.db.session import dispose_engine
from app.main import app
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool


async def _cleanup_tenants(engine, tenant_ids: list[UUID]) -> None:
    if not tenant_ids:
        return
    async with engine.begin() as conn:
        for model in (AuditLog, LedgerEntry, Invoice, Wallet, User, Tenant):
            col = model.id if model is Tenant else model.tenant_id
            await conn.execute(delete(model).where(col.in_(tenant_ids)))


@pytest.mark.asyncio
async def test_list_ledger_entries_blocks_cross_tenant_wallet_id() -> None:
    settings = get_settings()
    engine = create_async_engine(settings.MIGRATION_DATABASE_URL, poolclass=NullPool)
    session_factory = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    created_tenant_ids: list[UUID] = []
    run_id = uuid4().hex[:12]

    try:
        hashed = hash_password("TestPass123!")
        async with session_factory() as session:
            tenant_a = Tenant(name=f"AlphaLed-{run_id}", plan="pro")
            tenant_b = Tenant(name=f"BetaLed-{run_id}", plan="enterprise")
            session.add_all([tenant_a, tenant_b])
            await session.flush()
            created_tenant_ids.extend([tenant_a.id, tenant_b.id])

            wallet_a = Wallet(tenant_id=tenant_a.id, balance_cents=100_000, currency="USD")
            wallet_b = Wallet(tenant_id=tenant_b.id, balance_cents=650_000, currency="USD")
            user_a = User(
                tenant_id=tenant_a.id,
                email=f"member-a-{run_id}@example.test",
                hashed_password=hashed,
                role=UserRole.MEMBER.value,
                is_active=True,
            )
            session.add_all([wallet_a, wallet_b, user_a])
            await session.flush()

            secret_entry = LedgerEntry(
                tenant_id=tenant_b.id,
                wallet_id=wallet_b.id,
                delta_cents=650_000,
                entry_type=LedgerEntryType.DEPOSIT.value,
                description=f"Confidential wire deposit {run_id}",
                idempotency_key=f"dep-{run_id}",
            )
            session.add(secret_entry)
            await session.commit()

            token_a = create_access_token(
                user_id=user_a.id, tenant_id=tenant_a.id, role=user_a.role
            )
            wallet_b_id = wallet_b.id
            secret_entry_id = str(secret_entry.id)

        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://testserver") as client:
            resp = await client.get(
                f"/api/v1/ledger?wallet_id={wallet_b_id}",
                headers={"Authorization": f"Bearer {token_a}"},
            )
            if resp.status_code == 200:
                payload = resp.json()
                assert payload["total"] == 0 and payload["items"] == [], (
                    f"Tenant A read Tenant B ledger entries for wallet {wallet_b_id}: {payload}"
                )
                assert secret_entry_id not in resp.text
                assert run_id not in resp.text
            else:
                assert resp.status_code in (403, 404)
    finally:
        await dispose_engine()
        await _cleanup_tenants(engine, created_tenant_ids)
        await engine.dispose()
