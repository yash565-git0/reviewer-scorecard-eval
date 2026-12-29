"""Concurrency test for invoice approval enforcing serialized status transitions."""

from __future__ import annotations

import asyncio
from uuid import uuid4

from app.core.config import get_settings
from app.core.constants import InvoiceStatus, UserRole
from app.core.security import create_access_token, hash_password
from app.db.models import AuditLog, Invoice, Tenant, User, Wallet
from app.db.session import dispose_engine, get_engine
from app.main import app
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine


async def _reset_and_seed(
    admin_factory: async_sessionmaker[AsyncSession],
) -> tuple[dict[str, str], object, object]:
    suffix = uuid4().hex[:8]
    async with admin_factory() as session:
        tenant = Tenant(name=f"Approve Corp {suffix}", plan="pro")
        session.add(tenant)
        await session.flush()

        wallet = Wallet(tenant_id=tenant.id, balance_cents=500_000, currency="USD")
        session.add(wallet)

        user = User(
            tenant_id=tenant.id,
            email=f"admin-{suffix}@approve.example",
            hashed_password=hash_password("Password123!"),
            role=UserRole.ADMIN.value,
            is_active=True,
        )
        session.add(user)
        await session.flush()

        invoice = Invoice(
            tenant_id=tenant.id,
            created_by=user.id,
            amount_cents=25_000,
            fee_cents=375,
            currency="USD",
            status=InvoiceStatus.SUBMITTED.value,
            vendor_name="Northwind Supplies",
            description="Submitted invoice awaiting approval",
        )
        session.add(invoice)
        await session.flush()

        token = create_access_token(user_id=user.id, tenant_id=tenant.id, role=user.role)
        await session.commit()
        return {"Authorization": f"Bearer {token}"}, tenant.id, invoice.id


async def _cleanup_tenant(
    admin_factory: async_sessionmaker[AsyncSession],
    tenant_id: object,
) -> None:
    """Remove only the isolated test tenant's rows without taking table-wide locks."""
    async with admin_factory() as session:
        for table in ("audit_logs", "ledger_entries", "invoices", "wallets", "users"):
            await session.execute(
                text(f"DELETE FROM {table} WHERE tenant_id = :tid"),
                {"tid": tenant_id},
            )
        await session.execute(
            text("DELETE FROM tenants WHERE id = :tid"),
            {"tid": tenant_id},
        )
        await session.commit()


async def _warm_pool(concurrency: int) -> None:
    """Open multiple DB connections ahead of time so requests execute truly in parallel."""
    engine = get_engine()
    conns = [await engine.connect() for _ in range(concurrency)]
    try:
        for conn in conns:
            await conn.execute(text("SELECT 1"))
    finally:
        for conn in conns:
            await conn.close()


async def _run_concurrent_approvals() -> None:
    settings = get_settings()
    admin_engine = create_async_engine(settings.MIGRATION_DATABASE_URL)
    admin_factory = async_sessionmaker(
        bind=admin_engine, class_=AsyncSession, expire_on_commit=False
    )

    tenant_id = None
    concurrency = 8

    try:
        await dispose_engine()
        headers, tenant_id, invoice_id = await _reset_and_seed(admin_factory)
        await _warm_pool(concurrency)

        async def _send_approve() -> tuple[int, str]:
            transport = ASGITransport(app=app, raise_app_exceptions=False)
            async with AsyncClient(transport=transport, base_url="http://testserver") as client:
                resp = await client.post(
                    f"/api/v1/invoices/{invoice_id}/approve",
                    headers=headers,
                )
                return resp.status_code, resp.text

        results = await asyncio.gather(*(_send_approve() for _ in range(concurrency)))
        statuses = [status for status, _ in results]
        success_count = statuses.count(200)
        conflict_count = statuses.count(409)

        async with admin_factory() as session:
            final_status = (
                await session.execute(select(Invoice.status).where(Invoice.id == invoice_id))
            ).scalar_one()
            approval_audit_count = int(
                (
                    await session.execute(
                        select(func.count())
                        .select_from(AuditLog)
                        .where(
                            AuditLog.tenant_id == tenant_id,
                            AuditLog.resource_id == invoice_id,
                            AuditLog.action == "invoice.approved",
                        )
                    )
                ).scalar_one()
            )

        assert success_count == 1, (
            f"Expected exactly 1 approval to succeed, got {success_count} "
            f"(statuses={statuses}, audit_entries={approval_audit_count})"
        )
        assert conflict_count == concurrency - 1, (
            f"Expected {concurrency - 1} HTTP 409 responses, got statuses={statuses}"
        )
        assert final_status == InvoiceStatus.APPROVED.value, (
            f"Expected invoice status 'approved', got {final_status!r}"
        )
        assert approval_audit_count == 1, (
            f"Expected exactly 1 'invoice.approved' audit entry, found {approval_audit_count}"
        )
    finally:
        await dispose_engine()
        if tenant_id is not None:
            await _cleanup_tenant(admin_factory, tenant_id)
        await admin_engine.dispose()


def test_concurrent_approve_invoice_transitions_once() -> None:
    """Only one concurrent approval request may transition a submitted invoice to approved."""
    asyncio.run(_run_concurrent_approvals())
