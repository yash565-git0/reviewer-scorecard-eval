"""Private reproduction test for PR #8: cross-tenant invoice detail lookup (IDOR)."""

from uuid import UUID, uuid4

import pytest
from app.core.config import get_settings
from app.core.constants import UserRole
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
async def test_invoice_detail_blocks_cross_tenant_read() -> None:
    settings = get_settings()
    engine = create_async_engine(settings.MIGRATION_DATABASE_URL, poolclass=NullPool)
    session_factory = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    created_tenant_ids: list[UUID] = []
    run_id = uuid4().hex[:12]

    try:
        hashed = hash_password("TestPass123!")
        async with session_factory() as session:
            tenant_a = Tenant(name=f"Alpha-{run_id}", plan="pro")
            tenant_b = Tenant(name=f"Beta-{run_id}", plan="enterprise")
            session.add_all([tenant_a, tenant_b])
            await session.flush()
            created_tenant_ids.extend([tenant_a.id, tenant_b.id])

            wallet_a = Wallet(tenant_id=tenant_a.id, balance_cents=200_000, currency="USD")
            wallet_b = Wallet(tenant_id=tenant_b.id, balance_cents=500_000, currency="USD")
            user_a = User(
                tenant_id=tenant_a.id,
                email=f"member-a-{run_id}@example.test",
                hashed_password=hashed,
                role=UserRole.MEMBER.value,
                is_active=True,
            )
            user_b = User(
                tenant_id=tenant_b.id,
                email=f"admin-b-{run_id}@example.test",
                hashed_password=hashed,
                role=UserRole.ADMIN.value,
                is_active=True,
            )
            session.add_all([wallet_a, wallet_b, user_a, user_b])
            await session.flush()

            secret_invoice = Invoice(
                tenant_id=tenant_b.id,
                created_by=user_b.id,
                amount_cents=75_000,
                fee_cents=1_125,
                currency="USD",
                status="approved",
                vendor_name=f"Confidential Vendor {run_id}",
                description=f"Private Beta Invoice {run_id}",
            )
            session.add(secret_invoice)
            await session.commit()

            token_a = create_access_token(
                user_id=user_a.id, tenant_id=tenant_a.id, role=user_a.role
            )
            token_b = create_access_token(
                user_id=user_b.id, tenant_id=tenant_b.id, role=user_b.role
            )
            invoice_b_id = secret_invoice.id
            tenant_b_id = tenant_b.id

        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://testserver") as client:
            owner_resp = await client.get(
                f"/api/v1/invoices/{invoice_b_id}",
                headers={"Authorization": f"Bearer {token_b}"},
            )
            assert owner_resp.status_code == 200

            cross_resp = await client.get(
                f"/api/v1/invoices/{invoice_b_id}",
                headers={"Authorization": f"Bearer {token_a}"},
            )
            assert cross_resp.status_code in (403, 404), (
                f"Tenant A read Tenant B invoice {invoice_b_id}: "
                f"status={cross_resp.status_code} body={cross_resp.text}"
            )
            assert str(tenant_b_id) not in cross_resp.text
            assert run_id not in cross_resp.text
    finally:
        await dispose_engine()
        await _cleanup_tenants(engine, created_tenant_ids)
        await engine.dispose()
