"""Private regression test for PR #2: strict allowlist for invoice sorting."""

from __future__ import annotations

import os
from uuid import UUID, uuid4

import pytest
from app.core.constants import InvoiceStatus, UserRole
from app.core.security import create_access_token, hash_password
from app.db.models import Invoice, Tenant, User, Wallet
from app.db.session import dispose_engine
from app.main import app
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

MIGRATION_DB_URL = os.getenv(
    "MIGRATION_DATABASE_URL",
    "postgresql+asyncpg://postgres:postgres@localhost:5432/ledgerflow",
)


async def _seed_tenant_with_invoices() -> tuple[UUID, dict[str, str]]:
    engine = create_async_engine(MIGRATION_DB_URL)
    factory = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    tag = uuid4().hex[:10]
    try:
        async with factory() as session:
            tenant = Tenant(name=f"InjPR02-{tag}", plan="pro")
            session.add(tenant)
            await session.flush()

            session.add(Wallet(tenant_id=tenant.id, balance_cents=250_000, currency="USD"))
            user = User(
                tenant_id=tenant.id,
                email=f"admin-{tag}@pr02.example",
                hashed_password=hash_password("Password123!"),
                role=UserRole.ADMIN.value,
                is_active=True,
            )
            session.add(user)
            await session.flush()

            session.add_all(
                [
                    Invoice(
                        tenant_id=tenant.id,
                        created_by=user.id,
                        amount_cents=100,
                        currency="USD",
                        status=InvoiceStatus.DRAFT.value,
                        vendor_name="Zebra Corp",
                        description="Low amount invoice",
                    ),
                    Invoice(
                        tenant_id=tenant.id,
                        created_by=user.id,
                        amount_cents=9_999,
                        currency="USD",
                        status=InvoiceStatus.DRAFT.value,
                        vendor_name="Alpha Corp",
                        description="High amount invoice",
                    ),
                ]
            )
            await session.commit()
            token = create_access_token(
                user_id=user.id,
                tenant_id=tenant.id,
                role=user.role,
            )
            return tenant.id, {"Authorization": f"Bearer {token}"}
    finally:
        await engine.dispose()


async def _cleanup_tenant(tenant_id: UUID) -> None:
    engine = create_async_engine(MIGRATION_DB_URL)
    try:
        async with engine.begin() as conn:
            for table in (
                "audit_logs",
                "ledger_entries",
                "invoices",
                "wallets",
                "users",
            ):
                await conn.execute(
                    text(f"DELETE FROM {table} WHERE tenant_id = :tid"),
                    {"tid": tenant_id},
                )
            await conn.execute(
                text("DELETE FROM tenants WHERE id = :tid"),
                {"tid": tenant_id},
            )
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_invoice_dynamic_sorting_rejects_sql_expressions() -> None:
    tenant_id, headers = await _seed_tenant_with_invoices()
    try:
        transport = ASGITransport(app=app, raise_app_exceptions=False)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            resp = await client.get(
                "/api/v1/invoices",
                params={
                    "sort_by": "CASE WHEN amount_cents > 5000 THEN 0 ELSE 1 END",
                    "sort_order": "asc",
                },
                headers=headers,
            )
            assert resp.status_code in (400, 422), (
                f"Expected HTTP 400/422 for non-allowlisted sort_by expression, "
                f"got {resp.status_code}: {resp.text}"
            )

            order_resp = await client.get(
                "/api/v1/invoices",
                params={
                    "sort_by": "created_at",
                    "sort_order": "desc, amount_cents asc",
                },
                headers=headers,
            )
            assert order_resp.status_code in (400, 422), (
                f"Expected HTTP 400/422 for injected sort_order expression, "
                f"got {order_resp.status_code}: {order_resp.text}"
            )
    finally:
        await dispose_engine()
        await _cleanup_tenant(tenant_id)
