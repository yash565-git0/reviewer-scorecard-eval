"""Concurrency test for invoice payouts preventing duplicate debits and ledger entries."""

from __future__ import annotations

import asyncio
from uuid import uuid4

from app.core.config import get_settings
from app.core.constants import InvoiceStatus, LedgerEntryType, UserRole
from app.core.security import create_access_token, hash_password
from app.db.models import Invoice, LedgerEntry, Tenant, User, Wallet
from app.db.session import dispose_engine, get_engine
from app.main import app
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine


async def _reset_and_seed(
    admin_factory: async_sessionmaker[AsyncSession],
    *,
    initial_balance_cents: int,
    amount_cents: int,
    fee_cents: int,
) -> tuple[dict[str, str], object, object, object]:
    suffix = uuid4().hex[:8]
    async with admin_factory() as session:
        tenant = Tenant(name=f"Payout Corp {suffix}", plan="pro")
        session.add(tenant)
        await session.flush()

        wallet = Wallet(
            tenant_id=tenant.id,
            balance_cents=initial_balance_cents,
            currency="USD",
        )
        session.add(wallet)

        user = User(
            tenant_id=tenant.id,
            email=f"admin-{suffix}@payout.example",
            hashed_password=hash_password("Password123!"),
            role=UserRole.ADMIN.value,
            is_active=True,
        )
        session.add(user)
        await session.flush()

        invoice = Invoice(
            tenant_id=tenant.id,
            created_by=user.id,
            amount_cents=amount_cents,
            fee_cents=fee_cents,
            currency="USD",
            status=InvoiceStatus.APPROVED.value,
            vendor_name="Acme Vendor",
            description="Approved payout invoice",
        )
        session.add(invoice)
        await session.flush()

        token = create_access_token(user_id=user.id, tenant_id=tenant.id, role=user.role)
        await session.commit()
        return {"Authorization": f"Bearer {token}"}, tenant.id, wallet.id, invoice.id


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


async def _run_concurrent_payouts() -> None:
    settings = get_settings()
    admin_engine = create_async_engine(settings.MIGRATION_DATABASE_URL)
    admin_factory = async_sessionmaker(
        bind=admin_engine, class_=AsyncSession, expire_on_commit=False
    )

    initial_balance_cents = 500_000
    amount_cents = 10_000
    fee_cents = 150
    tenant_id = None
    concurrency = 8

    try:
        await dispose_engine()
        headers, tenant_id, wallet_id, invoice_id = await _reset_and_seed(
            admin_factory,
            initial_balance_cents=initial_balance_cents,
            amount_cents=amount_cents,
            fee_cents=fee_cents,
        )
        await _warm_pool(concurrency)

        async def _send_pay() -> tuple[int, str]:
            transport = ASGITransport(app=app, raise_app_exceptions=False)
            async with AsyncClient(transport=transport, base_url="http://testserver") as client:
                resp = await client.post(
                    f"/api/v1/invoices/{invoice_id}/pay",
                    headers=headers,
                )
                return resp.status_code, resp.text

        results = await asyncio.gather(*(_send_pay() for _ in range(concurrency)))
        statuses = [status for status, _ in results]
        success_count = statuses.count(200)
        conflict_count = statuses.count(409)

        async with admin_factory() as session:
            wallet_balance = int(
                (
                    await session.execute(
                        select(Wallet.balance_cents).where(Wallet.id == wallet_id)
                    )
                ).scalar_one()
            )
            payout_count = int(
                (
                    await session.execute(
                        select(func.count())
                        .select_from(LedgerEntry)
                        .where(
                            LedgerEntry.tenant_id == tenant_id,
                            LedgerEntry.invoice_id == invoice_id,
                            LedgerEntry.entry_type == LedgerEntryType.INVOICE_PAYOUT.value,
                        )
                    )
                ).scalar_one()
            )
            fee_count = int(
                (
                    await session.execute(
                        select(func.count())
                        .select_from(LedgerEntry)
                        .where(
                            LedgerEntry.tenant_id == tenant_id,
                            LedgerEntry.invoice_id == invoice_id,
                            LedgerEntry.entry_type == LedgerEntryType.FEE.value,
                        )
                    )
                ).scalar_one()
            )
            ledger_sum = int(
                (
                    await session.execute(
                        select(func.coalesce(func.sum(LedgerEntry.delta_cents), 0)).where(
                            LedgerEntry.tenant_id == tenant_id,
                            LedgerEntry.wallet_id == wallet_id,
                        )
                    )
                ).scalar_one()
            )

        expected_balance = initial_balance_cents - (amount_cents + fee_cents)
        assert success_count == 1, (
            f"Expected exactly 1 payout request to succeed, got {success_count} "
            f"(statuses={statuses}, payout_entries={payout_count}, wallet_balance={wallet_balance})"
        )
        assert conflict_count == concurrency - 1, (
            f"Expected {concurrency - 1} HTTP 409 responses, got statuses={statuses}"
        )
        assert payout_count == 1, (
            f"Expected exactly 1 invoice_payout ledger entry, found {payout_count}"
        )
        assert fee_count == 1, f"Expected exactly 1 fee ledger entry, found {fee_count}"
        assert wallet_balance == expected_balance, (
            f"Expected wallet balance {expected_balance}, got {wallet_balance}"
        )
        assert wallet_balance == initial_balance_cents + ledger_sum, (
            f"Wallet balance {wallet_balance} drifted from ledger sum "
            f"{initial_balance_cents + ledger_sum}"
        )
    finally:
        await dispose_engine()
        if tenant_id is not None:
            await _cleanup_tenant(admin_factory, tenant_id)
        await admin_engine.dispose()


def test_concurrent_pay_invoice_executes_once() -> None:
    """Concurrent payout calls for the same approved invoice must debit the wallet once."""
    asyncio.run(_run_concurrent_payouts())
