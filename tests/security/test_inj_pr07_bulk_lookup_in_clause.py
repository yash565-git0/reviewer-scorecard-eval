"""Private regression test for PR #7: typed UUID validation and bound IN clause."""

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
            tenant = Tenant(name=f"InjPR07-{tag}", plan="pro")
            session.add(tenant)
            await session.flush()

            session.add(Wallet(tenant_id=tenant.id, balance_cents=150_000, currency="USD"))
            user = User(
                tenant_id=tenant.id,
                email=f"admin-{tag}@pr07.example",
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
                        amount_cents=11_000,
                        currency="USD",
                        status=InvoiceStatus.DRAFT.value,
                        vendor_name="Batch Vendor A",
                        description="Active invoice",
                        is_deleted=False,
                    ),
                    Invoice(
                        tenant_id=tenant.id,
                        created_by=user.id,
                        amount_cents=22_000,
                        currency="USD",
                        status=InvoiceStatus.DRAFT.value,
                        vendor_name="Batch Vendor B",
                        description="Deleted invoice",
                        is_deleted=True,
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
async def test_bulk_lookup_rejects_non_uuid_sql_injection_payloads() -> None:
    tenant_id, headers = await _seed_tenant_with_invoices()
    try:
        transport = ASGITransport(app=app, raise_app_exceptions=False)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            payload = ["00000000-0000-0000-0000-000000000000') OR true -- "]
            resp = await client.post(
                "/api/v1/invoices/bulk-lookup",
                json={"invoice_ids": payload},
                headers=headers,
            )
            assert resp.status_code == 422, (
                f"Expected HTTP 422 for non-UUID invoice_ids payload, "
                f"got {resp.status_code}: {resp.text}"
            )
    finally:
        await dispose_engine()
        await _cleanup_tenant(tenant_id)
