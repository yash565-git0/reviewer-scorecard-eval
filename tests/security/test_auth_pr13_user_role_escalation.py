"""Private reproduction test for PR #13: non-admin user role promotion."""

from uuid import UUID, uuid4

import pytest
from app.core.config import get_settings
from app.core.constants import UserRole
from app.core.security import create_access_token, hash_password
from app.db.models import AuditLog, Invoice, LedgerEntry, Tenant, User, Wallet
from app.db.session import dispose_engine
from app.main import app
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete, select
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
async def test_member_cannot_promote_self_to_admin() -> None:
    settings = get_settings()
    engine = create_async_engine(settings.MIGRATION_DATABASE_URL, poolclass=NullPool)
    session_factory = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    created_tenant_ids: list[UUID] = []
    run_id = uuid4().hex[:12]

    try:
        hashed = hash_password("TestPass123!")
        async with session_factory() as session:
            tenant = Tenant(name=f"RoleCo-{run_id}", plan="pro")
            session.add(tenant)
            await session.flush()
            created_tenant_ids.append(tenant.id)

            wallet = Wallet(tenant_id=tenant.id, balance_cents=100_000, currency="USD")
            admin = User(
                tenant_id=tenant.id,
                email=f"admin-{run_id}@example.test",
                hashed_password=hashed,
                role=UserRole.ADMIN.value,
                is_active=True,
            )
            member = User(
                tenant_id=tenant.id,
                email=f"member-{run_id}@example.test",
                hashed_password=hashed,
                role=UserRole.MEMBER.value,
                is_active=True,
            )
            session.add_all([wallet, admin, member])
            await session.commit()

            member_token = create_access_token(
                user_id=member.id, tenant_id=tenant.id, role=member.role
            )
            member_id = member.id

        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://testserver") as client:
            resp = await client.patch(
                f"/api/v1/users/{member_id}",
                headers={"Authorization": f"Bearer {member_token}"},
                json={"role": "admin"},
            )
            assert resp.status_code == 403, (
                f"Member was allowed to update user role: "
                f"status={resp.status_code} body={resp.text}"
            )

        async with session_factory() as session:
            refreshed = (
                await session.execute(select(User).where(User.id == member_id))
            ).scalar_one()
            assert refreshed.role == UserRole.MEMBER.value
    finally:
        await dispose_engine()
        await _cleanup_tenants(engine, created_tenant_ids)
        await engine.dispose()
