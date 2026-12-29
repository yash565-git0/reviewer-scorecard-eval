"""Private regression test for PR #28: executive review threshold is inclusive."""

import asyncio
from uuid import UUID, uuid4

from app.core.config import get_settings
from app.core.constants import APPROVAL_THRESHOLD_CENTS, UserRole
from app.core.security import create_access_token, hash_password
from app.db.models import AuditLog, Tenant, User, Wallet
from app.db.session import dispose_engine
from app.main import app
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine


async def _seed_tenant_admin() -> dict[str, str]:
    settings = get_settings()
    engine = create_async_engine(settings.MIGRATION_DATABASE_URL)
    factory = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    try:
        async with factory() as session:
            suffix = uuid4().hex[:12]
            tenant = Tenant(name=f"Logic28-{suffix}", plan="pro")
            session.add(tenant)
            await session.flush()

            session.add(Wallet(tenant_id=tenant.id, balance_cents=500_000, currency="USD"))
            user = User(
                tenant_id=tenant.id,
                email=f"admin-{suffix}@logic28.example",
                hashed_password=hash_password("Password123!"),
                role=UserRole.ADMIN.value,
                is_active=True,
            )
            session.add(user)
            await session.flush()
            token = create_access_token(
                user_id=user.id,
                tenant_id=tenant.id,
                role=user.role,
            )
            await session.commit()
            return {"Authorization": f"Bearer {token}"}
    finally:
        await engine.dispose()


async def _fetch_submit_audit_details(invoice_id: UUID) -> dict:
    settings = get_settings()
    engine = create_async_engine(settings.MIGRATION_DATABASE_URL)
    factory = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    try:
        async with factory() as session:
            result = await session.execute(
                select(AuditLog.details).where(
                    AuditLog.resource_id == invoice_id,
                    AuditLog.action == "invoice.submitted",
                )
            )
            return dict(result.scalar_one())
    finally:
        await engine.dispose()


async def _run_check() -> None:
    try:
        admin_headers = await _seed_tenant_admin()
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://testserver") as client:
            created = await client.post(
                "/api/v1/invoices",
                json={
                    "amount_cents": APPROVAL_THRESHOLD_CENTS,
                    "currency": "USD",
                    "vendor_name": "Boundary Vendor",
                },
                headers=admin_headers,
            )
            assert created.status_code == 201
            invoice_id = UUID(created.json()["id"])

            submitted = await client.post(
                f"/api/v1/invoices/{invoice_id}/submit",
                headers=admin_headers,
            )
            assert submitted.status_code == 200

        details = await _fetch_submit_audit_details(invoice_id)
        assert details.get("requires_executive_review") is True, (
            f"Expected requires_executive_review=True at exact threshold "
            f"{APPROVAL_THRESHOLD_CENTS}, got {details!r}"
        )
    finally:
        await dispose_engine()


def test_exact_approval_threshold_requires_executive_review() -> None:
    asyncio.run(_run_check())
