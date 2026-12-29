"""Private regression test for PR #6: parameterized summary report aggregation."""

from __future__ import annotations

import os
from uuid import UUID, uuid4

import pytest
from app.core.constants import InvoiceStatus, UserRole
from app.core.security import hash_password
from app.db.models import Invoice, Tenant, User, Wallet
from app.db.session import dispose_engine, get_session_factory, set_tenant_context
from app.services.report_service import get_summary_report
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

MIGRATION_DB_URL = os.getenv(
    "MIGRATION_DATABASE_URL",
    "postgresql+asyncpg://postgres:postgres@localhost:5432/ledgerflow",
)


async def _seed_tenant_with_invoices() -> UUID:
    engine = create_async_engine(MIGRATION_DB_URL)
    factory = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    tag = uuid4().hex[:10]
    try:
        async with factory() as session:
            tenant = Tenant(name=f"InjPR06-{tag}", plan="pro")
            session.add(tenant)
            await session.flush()

            session.add(Wallet(tenant_id=tenant.id, balance_cents=150_000, currency="USD"))
            user = User(
                tenant_id=tenant.id,
                email=f"admin-{tag}@pr06.example",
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
                        amount_cents=12_000,
                        currency="USD",
                        status=InvoiceStatus.DRAFT.value,
                        vendor_name="Report Vendor A",
                        description="Visible invoice",
                        is_deleted=False,
                    ),
                    Invoice(
                        tenant_id=tenant.id,
                        created_by=user.id,
                        amount_cents=25_000,
                        currency="USD",
                        status=InvoiceStatus.DRAFT.value,
                        vendor_name="Report Vendor B",
                        description="Deleted invoice",
                        is_deleted=True,
                    ),
                ]
            )
            await session.commit()
            return tenant.id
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
async def test_summary_report_prevents_sql_injection() -> None:
    tenant_id = await _seed_tenant_with_invoices()
    try:
        session_factory = get_session_factory()
        async with session_factory() as session:
            await set_tenant_context(session, tenant_id)
            report = await get_summary_report(
                session,
                tenant_id=tenant_id,
                currency="ZZZ' OR true OR currency='X",
            )
            assert report.total_invoices == 0, (
                f"get_summary_report bypassed currency/is_deleted filters: "
                f"got {report.total_invoices} invoices"
            )
    finally:
        await dispose_engine()
        await _cleanup_tenant(tenant_id)
