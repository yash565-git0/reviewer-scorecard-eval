"""Private regression test for PR #24: half-up rounding in calculate_fee_cents."""

from app.services.fee_service import calculate_fee_cents


def test_calculate_fee_cents_uses_half_up_rounding() -> None:
    # 100 * 250 / 10,000 = 2.5 -> must round half-up to 3 cents.
    assert calculate_fee_cents(100, 250) == 3
    # 1,000 * 15 / 10,000 = 1.5 -> must round half-up to 2 cents.
    assert calculate_fee_cents(1_000, 15) == 2
    # Exact integer result remains unchanged.
    assert calculate_fee_cents(10_000, 150) == 150
