"""Private regression test for PR #4: parameterized invoice vendor_name filter."""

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
            tenant = Tenant(name=f"InjPR04-{tag}", plan="pro")
            session.add(tenant)
            await session.flush()

            session.add(Wallet(tenant_id=tenant.id, balance_cents=250_000, currency="USD"))
            user = User(
                tenant_id=tenant.id,
                email=f"admin-{tag}@pr04.example",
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
                        amount_cents=10_000,
                        currency="USD",
                        status=InvoiceStatus.DRAFT.value,
                        vendor_name="Acme Corp",
                        description="Office lease",
                        is_deleted=False,
                    ),
                    Invoice(
                        tenant_id=tenant.id,
                        created_by=user.id,
                        amount_cents=20_000,
                        currency="USD",
                        status=InvoiceStatus.SUBMITTED.value,
                        vendor_name="Globex Inc",
                        description="Cloud hosting",
                        is_deleted=False,
                    ),
                    Invoice(
                        tenant_id=tenant.id,
                        created_by=user.id,
                        amount_cents=30_000,
                        currency="USD",
                        status=InvoiceStatus.DRAFT.value,
                        vendor_name="Hidden Archived Vendor",
                        description="Should stay hidden",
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
async def test_vendor_name_filter_prevents_sql_injection() -> None:
    tenant_id, headers = await _seed_tenant_with_invoices()
    try:
        transport = ASGITransport(app=app, raise_app_exceptions=False)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            resp = await client.get(
                "/api/v1/invoices",
                params={
                    "status": "void",
                    "vendor_name": "zzznomatch%' OR true -- ",
                },
                headers=headers,
            )
            assert resp.status_code == 200, (
                f"Expected HTTP 200 from parameterized vendor_name filter, "
                f"got {resp.status_code}: {resp.text}"
            )
            data = resp.json()
            assert data["total"] == 0, (
                f"vendor_name filter bypassed status/is_deleted predicates: got {data['total']}"
            )
            assert data["items"] == [], (
                f"vendor_name filter leaked unexpected invoices: {data['items']}"
            )
    finally:
        await dispose_engine()
        await _cleanup_tenant(tenant_id)
