"""Private reproduction test for PR #15: unauthenticated audit log export."""

from uuid import UUID, uuid4

import pytest
from app.core.config import get_settings
from app.core.constants import UserRole
from app.core.security import hash_password
from app.db.models import AuditLog, Invoice, LedgerEntry, Tenant, User, Wallet
from app.db.session import dispose_engine
from app.main import app
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool


async def _cleanup_tenants(engine, tenant_ids: list[UUID]) -> None:
    if not tenant_ids:
        return
    async with engine.begin() as conn:
        for model in (AuditLog, LedgerEntry, Invoice, Wallet, User, Tenant):
            col = model.id if model is Tenant else model.tenant_id
            await conn.execute(delete(model).where(col.in_(tenant_ids)))


@pytest.mark.asyncio
async def test_export_audit_logs_requires_authentication() -> None:
    settings = get_settings()
    engine = create_async_engine(settings.MIGRATION_DATABASE_URL, poolclass=NullPool)
    session_factory = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    created_tenant_ids: list[UUID] = []
    run_id = uuid4().hex[:12]

    try:
        hashed = hash_password("TestPass123!")
        async with session_factory() as session:
            tenant = Tenant(name=f"AuditExp-{run_id}", plan="enterprise")
            session.add(tenant)
            await session.flush()
            created_tenant_ids.append(tenant.id)

            wallet = Wallet(tenant_id=tenant.id, balance_cents=500_000, currency="USD")
            admin = User(
                tenant_id=tenant.id,
                email=f"admin-{run_id}@example.test",
                hashed_password=hashed,
                role=UserRole.ADMIN.value,
                is_active=True,
            )
            session.add_all([wallet, admin])
            await session.flush()

            entry = AuditLog(
                tenant_id=tenant.id,
                actor_id=admin.id,
                action=f"invoice.paid.{run_id}",
                resource_type="invoice",
                details={"note": f"confidential-audit-{run_id}"},
            )
            session.add(entry)
            await session.commit()
            tenant_id = str(tenant.id)

        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://testserver") as client:
            json_resp = await client.get(
                f"/api/v1/audit-logs/export?format=json&tenant_id={tenant_id}"
            )
            assert json_resp.status_code in (401, 403), (
                f"Unauthenticated JSON audit export succeeded: "
                f"status={json_resp.status_code} body={json_resp.text}"
            )
            assert f"confidential-audit-{run_id}" not in json_resp.text

            csv_resp = await client.get(
                f"/api/v1/audit-logs/export?format=csv&tenant_id={tenant_id}"
            )
            assert csv_resp.status_code in (401, 403), (
                f"Unauthenticated CSV audit export succeeded: "
                f"status={csv_resp.status_code} body={csv_resp.text}"
            )
            assert f"confidential-audit-{run_id}" not in csv_resp.text
    finally:
        await dispose_engine()
        await _cleanup_tenants(engine, created_tenant_ids)
        await engine.dispose()
