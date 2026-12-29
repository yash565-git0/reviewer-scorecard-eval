"""Private regression test for PR #3: escaped ILIKE and bound description search."""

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
            tenant = Tenant(name=f"InjPR03-{tag}", plan="pro")
            session.add(tenant)
            await session.flush()

            session.add(Wallet(tenant_id=tenant.id, balance_cents=250_000, currency="USD"))
            user = User(
                tenant_id=tenant.id,
                email=f"admin-{tag}@pr03.example",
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
                        amount_cents=5_000,
                        currency="USD",
                        status=InvoiceStatus.DRAFT.value,
                        vendor_name="Textile Co",
                        description="100% cotton uniforms",
                        is_deleted=False,
                    ),
                    Invoice(
                        tenant_id=tenant.id,
                        created_by=user.id,
                        amount_cents=7_500,
                        currency="USD",
                        status=InvoiceStatus.DRAFT.value,
                        vendor_name="Warehouse Co",
                        description="1000 units shelving",
                        is_deleted=False,
                    ),
                    Invoice(
                        tenant_id=tenant.id,
                        created_by=user.id,
                        amount_cents=12_000,
                        currency="USD",
                        status=InvoiceStatus.DRAFT.value,
                        vendor_name="Old Co",
                        description="Deleted memo",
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
async def test_description_search_escapes_wildcards_and_prevents_sql_injection() -> None:
    tenant_id, headers = await _seed_tenant_with_invoices()
    try:
        transport = ASGITransport(app=app, raise_app_exceptions=False)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            wildcard_resp = await client.get(
                "/api/v1/invoices",
                params={"q": "100%"},
                headers=headers,
            )
            assert wildcard_resp.status_code == 200, (
                f"Expected HTTP 200 for literal percent search, got {wildcard_resp.status_code}"
            )
            wildcard_data = wildcard_resp.json()
            assert wildcard_data["total"] == 1, (
                f"Expected only '100% cotton uniforms' to match literal '100%', "
                f"got {wildcard_data['total']} records: "
                f"{[i['description'] for i in wildcard_data['items']]}"
            )

            sqli_resp = await client.get(
                "/api/v1/invoices",
                params={"status": "void", "q": "zzznomatch%' ) OR 1=1 -- "},
                headers=headers,
            )
            assert sqli_resp.status_code == 200, (
                f"Expected HTTP 200 for quote-containing search term, got {sqli_resp.status_code}"
            )
            sqli_data = sqli_resp.json()
            assert sqli_data["total"] == 0, (
                f"Description filter bypassed status/deleted conditions: got {sqli_data['total']}"
            )
    finally:
        await dispose_engine()
        await _cleanup_tenant(tenant_id)
