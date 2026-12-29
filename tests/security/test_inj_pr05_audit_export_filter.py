"""Private regression test for PR #5: parameterized audit log list & export filters."""

from __future__ import annotations

import os
from uuid import UUID, uuid4

import pytest
from app.core.constants import UserRole
from app.core.security import create_access_token, hash_password
from app.db.models import AuditLog, Tenant, User, Wallet
from app.db.session import dispose_engine
from app.main import app
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

MIGRATION_DB_URL = os.getenv(
    "MIGRATION_DATABASE_URL",
    "postgresql+asyncpg://postgres:postgres@localhost:5432/ledgerflow",
)


async def _seed_tenant_with_audit_logs() -> tuple[UUID, dict[str, str]]:
    engine = create_async_engine(MIGRATION_DB_URL)
    factory = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    tag = uuid4().hex[:10]
    try:
        async with factory() as session:
            tenant = Tenant(name=f"InjPR05-{tag}", plan="pro")
            session.add(tenant)
            await session.flush()

            session.add(Wallet(tenant_id=tenant.id, balance_cents=100_000, currency="USD"))
            user = User(
                tenant_id=tenant.id,
                email=f"auditor-{tag}@pr05.example",
                hashed_password=hash_password("Password123!"),
                role=UserRole.AUDITOR.value,
                is_active=True,
            )
            session.add(user)
            await session.flush()

            session.add_all(
                [
                    AuditLog(
                        tenant_id=tenant.id,
                        actor_id=user.id,
                        action="invoice.created",
                        resource_type="invoice",
                        details={"amount_cents": 15_000},
                    ),
                    AuditLog(
                        tenant_id=tenant.id,
                        actor_id=user.id,
                        action="wallet.deposited",
                        resource_type="wallet",
                        details={"amount_cents": 100_000},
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
async def test_audit_log_list_and_export_filters_prevent_sql_injection() -> None:
    tenant_id, headers = await _seed_tenant_with_audit_logs()
    try:
        transport = ASGITransport(app=app, raise_app_exceptions=False)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            list_resp = await client.get(
                "/api/v1/audit-logs",
                params={"action": "never.exists' OR '1'='1"},
                headers=headers,
            )
            assert list_resp.status_code == 200, (
                f"Expected HTTP 200 from parameterized audit action filter, "
                f"got {list_resp.status_code}: {list_resp.text}"
            )
            list_data = list_resp.json()
            assert list_data["total"] == 0, (
                f"Audit list action filter returned unexpected rows: {list_data['total']}"
            )

            export_resp = await client.get(
                "/api/v1/audit-logs/export",
                params={
                    "format": "json",
                    "resource_type": "never_type' OR '1'='1",
                },
                headers=headers,
            )
            assert export_resp.status_code == 200, (
                f"Expected HTTP 200 from parameterized audit export filter, "
                f"got {export_resp.status_code}: {export_resp.text}"
            )
            exported_rows = export_resp.json()
            assert exported_rows == [], (
                f"Audit export resource_type filter leaked unexpected rows: {len(exported_rows)}"
            )
    finally:
        await dispose_engine()
        await _cleanup_tenant(tenant_id)
