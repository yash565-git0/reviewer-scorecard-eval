"""Concurrency test for wallet withdrawals enforcing row-locked balance checks."""

from __future__ import annotations

import asyncio
from uuid import uuid4

from app.core.config import get_settings
from app.core.constants import LedgerEntryType, UserRole
from app.core.security import create_access_token, hash_password
from app.db.models import LedgerEntry, Tenant, User, Wallet
from app.db.session import dispose_engine, get_engine
from app.main import app
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine


async def _reset_and_seed(
    admin_factory: async_sessionmaker[AsyncSession],
    *,
    initial_balance_cents: int,
) -> tuple[str, dict[str, str], object, object]:
    suffix = uuid4().hex[:8]
    async with admin_factory() as session:
        tenant = Tenant(name=f"Withdraw Corp {suffix}", plan="pro")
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
            email=f"admin-{suffix}@withdraw.example",
            hashed_password=hash_password("Password123!"),
            role=UserRole.ADMIN.value,
            is_active=True,
        )
        session.add(user)
        await session.flush()

        token = create_access_token(user_id=user.id, tenant_id=tenant.id, role=user.role)
        await session.commit()
        return suffix, {"Authorization": f"Bearer {token}"}, tenant.id, wallet.id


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


async def _run_concurrent_withdrawals() -> None:
    settings = get_settings()
    admin_engine = create_async_engine(settings.MIGRATION_DATABASE_URL)
    admin_factory = async_sessionmaker(
        bind=admin_engine, class_=AsyncSession, expire_on_commit=False
    )

    initial_balance_cents = 1_000
    withdraw_amount_cents = 800
    tenant_id = None
    concurrency = 8

    try:
        await dispose_engine()
        suffix, headers, tenant_id, wallet_id = await _reset_and_seed(
            admin_factory, initial_balance_cents=initial_balance_cents
        )
        await _warm_pool(concurrency)

        async def _send_withdraw(idx: int) -> tuple[int, str]:
            transport = ASGITransport(app=app, raise_app_exceptions=False)
            async with AsyncClient(transport=transport, base_url="http://testserver") as client:
                resp = await client.post(
                    "/api/v1/wallets/withdraw",
                    headers=headers,
                    json={
                        "amount_cents": withdraw_amount_cents,
                        "currency": "USD",
                        "description": f"Concurrent withdrawal {idx}",
                        "idempotency_key": f"wd-{suffix}-{idx}",
                    },
                )
                return resp.status_code, resp.text

        results = await asyncio.gather(*(_send_withdraw(i) for i in range(concurrency)))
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
            withdrawal_count = int(
                (
                    await session.execute(
                        select(func.count())
                        .select_from(LedgerEntry)
                        .where(
                            LedgerEntry.tenant_id == tenant_id,
                            LedgerEntry.wallet_id == wallet_id,
                            LedgerEntry.entry_type == LedgerEntryType.WITHDRAWAL.value,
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

        assert success_count == 1, (
            f"Expected exactly 1 withdrawal to succeed from balance {initial_balance_cents}, "
            f"got {success_count} (statuses={statuses}, ledger_sum={ledger_sum}, "
            f"wallet_balance={wallet_balance}, withdrawal_entries={withdrawal_count})"
        )
        assert conflict_count == concurrency - 1, (
            f"Expected {concurrency - 1} HTTP 409 responses, got statuses={statuses}"
        )
        assert withdrawal_count == 1, (
            f"Expected 1 withdrawal ledger entry, found {withdrawal_count}"
        )
        assert wallet_balance == initial_balance_cents - withdraw_amount_cents, (
            f"Expected balance {initial_balance_cents - withdraw_amount_cents}, "
            f"got {wallet_balance}"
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


def test_concurrent_withdrawals_prevent_double_spend() -> None:
    """Only one of several concurrent 800-cent withdrawals succeeds on a 1000-cent wallet."""
    asyncio.run(_run_concurrent_withdrawals())
