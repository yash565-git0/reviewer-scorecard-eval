"""Concurrency test for idempotent invoice creation under parallel identical requests."""

from __future__ import annotations

import asyncio
from uuid import uuid4

from app.core.config import get_settings
from app.core.constants import UserRole
from app.core.security import create_access_token, hash_password
from app.db.models import Invoice, Tenant, User, Wallet
from app.db.session import dispose_engine, get_engine
from app.main import app
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine


async def _reset_and_seed(
    admin_factory: async_sessionmaker[AsyncSession],
) -> tuple[str, dict[str, str], object]:
    suffix = uuid4().hex[:8]
    async with admin_factory() as session:
        tenant = Tenant(name=f"Idem Corp {suffix}", plan="pro")
        session.add(tenant)
        await session.flush()

        wallet = Wallet(tenant_id=tenant.id, balance_cents=500_000, currency="USD")
        session.add(wallet)

        user = User(
            tenant_id=tenant.id,
            email=f"admin-{suffix}@idem.example",
            hashed_password=hash_password("Password123!"),
            role=UserRole.ADMIN.value,
            is_active=True,
        )
        session.add(user)
        await session.flush()

        token = create_access_token(user_id=user.id, tenant_id=tenant.id, role=user.role)
        await session.commit()
        return suffix, {"Authorization": f"Bearer {token}"}, tenant.id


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


async def _run_concurrent_idempotent_creates() -> None:
    settings = get_settings()
    admin_engine = create_async_engine(settings.MIGRATION_DATABASE_URL)
    admin_factory = async_sessionmaker(
        bind=admin_engine, class_=AsyncSession, expire_on_commit=False
    )

    tenant_id = None
    concurrency = 8

    try:
        await dispose_engine()
        suffix, headers, tenant_id = await _reset_and_seed(admin_factory)
        await _warm_pool(concurrency)

        shared_key = f"inv-idem-{suffix}"

        async def _send_create() -> tuple[int, str | None, str]:
            transport = ASGITransport(app=app, raise_app_exceptions=False)
            async with AsyncClient(transport=transport, base_url="http://testserver") as client:
                resp = await client.post(
                    "/api/v1/invoices",
                    headers=headers,
                    json={
                        "amount_cents": 12_500,
                        "currency": "USD",
                        "vendor_name": "Shared Vendor LLC",
                        "description": "Idempotent invoice creation",
                        "idempotency_key": shared_key,
                    },
                )
                inv_id = None
                if resp.status_code in (200, 201):
                    inv_id = resp.json().get("id")
                return resp.status_code, inv_id, resp.text

        results = await asyncio.gather(*(_send_create() for _ in range(concurrency)))
        statuses = [status for status, _, _ in results]
        returned_ids = {inv_id for _, inv_id, _ in results if inv_id is not None}

        async with admin_factory() as session:
            db_count = int(
                (
                    await session.execute(
                        select(func.count())
                        .select_from(Invoice)
                        .where(
                            Invoice.tenant_id == tenant_id,
                            Invoice.idempotency_key == shared_key,
                        )
                    )
                ).scalar_one()
            )

        assert all(status in (200, 201) for status in statuses), (
            f"Expected all {concurrency} idempotent requests to succeed without 500 errors, "
            f"got statuses={statuses}"
        )
        assert len(returned_ids) == 1, (
            f"Expected all responses to return the same invoice ID, got {returned_ids}"
        )
        assert db_count == 1, (
            f"Expected exactly 1 invoice row for key {shared_key}, found {db_count}"
        )
    finally:
        await dispose_engine()
        if tenant_id is not None:
            await _cleanup_tenant(admin_factory, tenant_id)
        await admin_engine.dispose()


def test_concurrent_create_invoice_same_idempotency_key() -> None:
    """Parallel invoice creation sharing an idempotency key returns the single record."""
    asyncio.run(_run_concurrent_idempotent_creates())
