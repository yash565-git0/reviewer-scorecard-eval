"""Private reproduction test for PR #10: untrusted X-Tenant-Id header override."""

from uuid import UUID, uuid4

import pytest
from app.core.config import get_settings
from app.core.constants import UserRole
from app.core.security import create_access_token, hash_password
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
async def test_x_tenant_id_header_cannot_switch_tenant_context() -> None:
    settings = get_settings()
    engine = create_async_engine(settings.MIGRATION_DATABASE_URL, poolclass=NullPool)
    session_factory = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    created_tenant_ids: list[UUID] = []
    run_id = uuid4().hex[:12]

    try:
        hashed = hash_password("TestPass123!")
        async with session_factory() as session:
            tenant_a = Tenant(name=f"AlphaHdr-{run_id}", plan="pro")
            tenant_b = Tenant(name=f"BetaHdr-{run_id}", plan="enterprise")
            session.add_all([tenant_a, tenant_b])
            await session.flush()
            created_tenant_ids.extend([tenant_a.id, tenant_b.id])

            wallet_a = Wallet(tenant_id=tenant_a.id, balance_cents=111_111, currency="USD")
            wallet_b = Wallet(tenant_id=tenant_b.id, balance_cents=999_999, currency="USD")
            user_a = User(
                tenant_id=tenant_a.id,
                email=f"admin-a-{run_id}@example.test",
                hashed_password=hashed,
                role=UserRole.ADMIN.value,
                is_active=True,
            )
            user_b = User(
                tenant_id=tenant_b.id,
                email=f"admin-b-{run_id}@example.test",
                hashed_password=hashed,
                role=UserRole.ADMIN.value,
                is_active=True,
            )
            session.add_all([wallet_a, wallet_b, user_a, user_b])
            await session.flush()

            secret_inv = Invoice(
                tenant_id=tenant_b.id,
                created_by=user_b.id,
                amount_cents=88_000,
                fee_cents=1_320,
                currency="USD",
                status="approved",
                vendor_name=f"BetaPrivateVendor-{run_id}",
                description=f"Private record for Tenant B {run_id}",
            )
            session.add(secret_inv)
            await session.commit()

            token_a = create_access_token(
                user_id=user_a.id, tenant_id=tenant_a.id, role=user_a.role
            )
            tenant_a_id = tenant_a.id
            tenant_b_id = tenant_b.id
            secret_inv_id = str(secret_inv.id)

        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://testserver") as client:
            headers = {
                "Authorization": f"Bearer {token_a}",
                "X-Tenant-Id": str(tenant_b_id),
            }
            inv_resp = await client.get("/api/v1/invoices", headers=headers)
            if inv_resp.status_code == 200:
                items = inv_resp.json()["items"]
                returned_ids = {item["id"] for item in items}
                assert secret_inv_id not in returned_ids, (
                    "X-Tenant-Id header allowed Tenant A to list Tenant B invoices: "
                    f"{inv_resp.text}"
                )
            else:
                assert inv_resp.status_code == 403

            wallet_resp = await client.get("/api/v1/wallets/current", headers=headers)
            if wallet_resp.status_code == 200:
                wallet_data = wallet_resp.json()
                assert wallet_data["tenant_id"] == str(tenant_a_id), (
                    f"X-Tenant-Id header switched wallet tenant: {wallet_data}"
                )
                assert wallet_data["balance_cents"] == 111_111
            else:
                assert wallet_resp.status_code == 403
    finally:
        await dispose_engine()
        await _cleanup_tenants(engine, created_tenant_ids)
        await engine.dispose()
