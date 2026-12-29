"""Private regression test for PR #25: exact Decimal half-up FX conversion."""

from app.services.fee_service import convert_currency_cents


def test_convert_currency_cents_uses_decimal_half_up() -> None:
    # 100 * 1.0850 / 1.0000 = 108.5 -> ROUND_HALF_UP yields 109 (float round gives 108).
    assert convert_currency_cents(100, "EUR", "USD") == 109
    assert convert_currency_cents(10_000, "EUR", "USD") == 10_850
    assert convert_currency_cents(250, "USD", "USD") == 250
