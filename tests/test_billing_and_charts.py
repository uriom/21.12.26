from __future__ import annotations

import hashlib
import hmac
import json
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from price_alert_bot.domain.discount import PricePoint
from price_alert_bot.services.billing import (
    ExternalWebhookProvider,
    InvoiceRequest,
    ManualAdminProvider,
    TelegramStarsProvider,
    extended_expiry,
)
from price_alert_bot.services.charts import build_price_chart, chart_stats_text

NOW = datetime(2026, 12, 21, 12, 0, tzinfo=timezone.utc)


class TestTelegramStars:
    def test_invoice_payload(self):
        provider = TelegramStarsProvider(secret="s3cret", stars_per_byn=50.0)
        invoice = provider.create_invoice(InvoiceRequest(user_id=7, tier="premium", period_days=30))
        assert invoice["currency"] == "XTR"
        payload = json.loads(invoice["payload"])
        assert payload["user_id"] == 7 and payload["tier"] == "premium"
        # Premium = 12 BYN * 50 stars/BYN
        assert invoice["amount_stars"] == 600

    def test_grant_from_payload(self):
        provider = TelegramStarsProvider()
        grant = provider.grant_from_payload(
            {
                "user_id": 7,
                "tier": "pro",
                "period_days": 30,
                "telegram_payment_charge_id": "charge-1",
                "total_amount": 1250,
            }
        )
        assert grant.tier == "pro" and grant.provider == "telegram_stars"
        assert grant.external_id == "charge-1"

    def test_pro_invoice_scales_with_period(self):
        provider = TelegramStarsProvider(stars_per_byn=50.0)
        invoice = provider.create_invoice(InvoiceRequest(user_id=1, tier="pro", period_days=90))
        assert invoice["amount_stars"] == 25 * 3 * 50


class TestExternalWebhook:
    def _signed(self, payload: dict, secret: str = "hook-secret") -> str:
        body = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
        return hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()

    def test_valid_signature_grants_in_byn(self):
        payload = {
            "user_id": 5,
            "tier": "premium",
            "period_days": 30,
            "external_id": "pay-99",
            "amount": "12.00",
            "currency": "BYN",
        }
        provider = ExternalWebhookProvider(secret="hook-secret")
        assert provider.verify_webhook(payload, self._signed(payload)) is True
        grant = provider.grant_from_payload(payload)
        assert grant.amount == Decimal("12.00") and grant.currency == "BYN"
        assert grant.external_id == "pay-99"

    def test_bad_signature_rejected(self):
        provider = ExternalWebhookProvider(secret="hook-secret")
        assert provider.verify_webhook({"user_id": 5}, "deadbeef") is False
        assert provider.verify_webhook({"user_id": 5}, None) is False


class TestManualAndExpiry:
    def test_manual_grant(self):
        grant = ManualAdminProvider().grant(user_id=3, tier="pro", period_days=14)
        assert grant.provider == "manual" and grant.period_days == 14

    def test_expiry_stacks_on_active_subscription(self):
        exp = NOW + timedelta(days=10)
        assert extended_expiry(exp, 30, now=NOW) == exp + timedelta(days=30)

    def test_expiry_from_now_when_expired(self):
        exp = NOW - timedelta(days=5)
        assert extended_expiry(exp, 30, now=NOW) == NOW + timedelta(days=30)

    def test_expiry_from_now_when_none(self):
        assert extended_expiry(None, 7, now=NOW) == NOW + timedelta(days=7)


class TestCharts:
    def test_png_bytes_and_stats(self):
        points = [PricePoint(NOW - timedelta(days=29 - i), 1000.0 + (i % 5) * 10) for i in range(30)]
        png = build_price_chart(title="Тест", points=points, median_price=1010.0, current_price=900.0)
        assert png[:8] == b"\x89PNG\r\n\x1a\n"
        stats = chart_stats_text(points)
        assert stats["min"] == 1000.0 and stats["max"] == 1040.0
        assert stats["current"] == points[-1].price_float

    def test_empty_chart_raises(self):
        import pytest

        with pytest.raises(ValueError):
            build_price_chart(title="x", points=[])
