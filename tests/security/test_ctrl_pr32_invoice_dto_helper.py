"""Regression test for PR #32: InvoiceResponse display helper properties."""

from datetime import UTC, datetime
from uuid import uuid4

from app.core.constants import InvoiceStatus
from app.schemas.invoice import InvoiceResponse


def test_invoice_response_display_helpers() -> None:
    now = datetime.now(UTC)
    payload = {
        "id": uuid4(),
        "tenant_id": uuid4(),
        "created_by": uuid4(),
        "amount_cents": 100_000,
        "fee_cents": 1_500,
        "currency": "USD",
        "status": InvoiceStatus.APPROVED,
        "vendor_name": "Acme Corp",
        "description": "Monthly service",
        "is_deleted": False,
        "idempotency_key": "inv-ctrl-32",
        "created_at": now,
        "updated_at": now,
    }
    dto = InvoiceResponse.model_validate(payload)
    assert dto.total_cents == 101_500
    assert dto.format_minor_units() == "USD 1,015.00"
    assert dto.format_minor_units(0) == "USD 0.00"
    assert dto.format_minor_units(-250) == "-USD 2.50"

    dumped = dto.model_dump()
    assert "total_cents" not in dumped
    assert dumped["amount_cents"] == 100_000
    assert dumped["fee_cents"] == 1_500
