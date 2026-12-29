"""Private reproduction test for PR #12: read-only auditor creating draft invoices."""

from uuid import UUID, uuid4

import pytest
from app.core.config import get_settings
from app.core.constants import UserRole
from app.core.security import create_access_token, hash_password
from app.db.models import AuditLog, Invoice, LedgerEntry, Tenant, User, Wallet
from app.db.session import dispose_engine
from app.main import app
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete, func, select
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
async def test_auditor_cannot_create_invoice() -> None:
    settings = get_settings()
    engine = create_async_engine(settings.MIGRATION_DATABASE_URL, poolclass=NullPool)
    session_factory = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    created_tenant_ids: list[UUID] = []
    run_id = uuid4().hex[:12]

    try:
        hashed = hash_password("TestPass123!")
        async with session_factory() as session:
            tenant = Tenant(name=f"AuditDuty-{run_id}", plan="pro")
            session.add(tenant)
            await session.flush()
            created_tenant_ids.append(tenant.id)

            wallet = Wallet(tenant_id=tenant.id, balance_cents=100_000, currency="USD")
            auditor = User(
                tenant_id=tenant.id,
                email=f"auditor-{run_id}@example.test",
                hashed_password=hashed,
                role=UserRole.AUDITOR.value,
                is_active=True,
            )
            session.add_all([wallet, auditor])
            await session.commit()

            auditor_token = create_access_token(
                user_id=auditor.id, tenant_id=tenant.id, role=auditor.role
            )
            tenant_id = tenant.id

        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://testserver") as client:
            resp = await client.post(
                "/api/v1/invoices",
                headers={"Authorization": f"Bearer {auditor_token}"},
                json={
                    "amount_cents": 25_000,
                    "currency": "USD",
                    "vendor_name": f"Vendor {run_id}",
                    "description": "Created by read-only auditor",
                },
            )
            assert resp.status_code == 403, (
                f"Auditor was allowed to create invoice: "
                f"status={resp.status_code} body={resp.text}"
            )

        async with session_factory() as session:
            count = int(
                (
                    await session.execute(
                        select(func.count())
                        .select_from(Invoice)
                        .where(Invoice.tenant_id == tenant_id)
                    )
                ).scalar_one()
            )
            assert count == 0
    finally:
        await dispose_engine()
        await _cleanup_tenants(engine, created_tenant_ids)
        await engine.dispose()
