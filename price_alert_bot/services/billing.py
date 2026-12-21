"""Billing abstraction: one interface, pluggable providers.

* ``TelegramStarsProvider`` — native Telegram Stars invoices (``XTR``).
* ``ManualAdminProvider`` — admin grants a paid tier manually (SQLAdmin / bot).
* ``ExternalWebhookProvider`` — local BY payment systems / aggregators that
  POST a signed webhook to the API (``/webhooks/payments/external``).

Prices are configured in BYN in ``domain.tiers``; the user-facing currency
for Stars is XTR and for the manual/external providers is BYN.
"""

from __future__ import annotations

import hashlib
import hmac
import json
from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from price_alert_bot.domain.tiers import Tier, tier_limits


@dataclass(frozen=True)
class PaymentGrant:
    user_id: int
    tier: str
    period_days: int
    provider: str
    external_id: str | None = None
    amount: Decimal = Decimal("0")
    currency: str = "BYN"


@dataclass(frozen=True)
class InvoiceRequest:
    user_id: int
    tier: str
    period_days: int = 30
    title: str = ""
    description: str = ""


class PaymentProvider(ABC):
    name: str = "base"

    @abstractmethod
    def create_invoice(self, req: InvoiceRequest) -> dict:
        """Return a provider-specific invoice payload."""

    @abstractmethod
    def verify_webhook(self, payload: dict, signature: str | None) -> bool:
        """Verify authenticity of a success webhook/payload."""

    @abstractmethod
    def grant_from_payload(self, payload: dict) -> PaymentGrant:
        """Turn a verified success payload into a subscription grant."""


def _sign(secret: str, payload: dict) -> str:
    body = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    return hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


def _verify(secret: str, payload: dict, signature: str | None) -> bool:
    if not secret or not signature:
        return False
    return hmac.compare_digest(_sign(secret, payload), signature)


class TelegramStarsProvider(PaymentProvider):
    """Telegram Stars (XTR). The bot sends the invoice with
    ``send_invoice(currency='XTR', prices=[LabeledPrice(...)])`` using the
    payload produced here; ``successful_payment`` updates are verified and
    turned into grants. ``stars_per_byn`` must be tuned to the live XTR rate
    (1 XTR ≈ 0.01 USD at purchase-provider level; retail differs)."""

    name = "telegram_stars"

    def __init__(self, *, secret: str = "", stars_per_byn: float = 50.0) -> None:
        self._secret = secret
        self._stars_per_byn = stars_per_byn

    def stars_amount(self, tier: str, period_days: int = 30) -> int:
        limits = tier_limits(tier)
        price_byn = limits.price_byn_30d * (period_days / 30.0)
        return max(1, int(round(price_byn * self._stars_per_byn)))

    def create_invoice(self, req: InvoiceRequest) -> dict:
        amount_stars = self.stars_amount(req.tier, req.period_days)
        payload = {
            "user_id": req.user_id,
            "tier": req.tier,
            "period_days": req.period_days,
            "provider": self.name,
        }
        return {
            "title": req.title or f"Подписка {req.tier.upper()}",
            "description": req.description or "Доступ к реальным скидкам и ценовым аномалиям",
            "payload": json.dumps(payload),
            "currency": "XTR",
            "prices": [{"label": f"{req.tier} x{req.period_days}d", "amount": amount_stars}],
            "amount_stars": amount_stars,
        }

    def verify_webhook(self, payload: dict, signature: str | None) -> bool:
        # Telegram itself authenticates successful_payment updates; when this
        # provider is used via the HTTP API, an HMAC signature is required.
        if not self._secret:
            return True
        return _verify(self._secret, payload, signature)

    def grant_from_payload(self, payload: dict) -> PaymentGrant:
        # payload: the parsed `payload` json from the Stars invoice.
        return PaymentGrant(
            user_id=int(payload["user_id"]),
            tier=str(payload.get("tier", Tier.PREMIUM.value)),
            period_days=int(payload.get("period_days", 30)),
            provider=self.name,
            external_id=payload.get("telegram_payment_charge_id"),
            amount=Decimal(str(payload.get("total_amount", 0))),
            currency="XTR",
        )


class ManualAdminProvider(PaymentProvider):
    """Admin-activated subscriptions (no money moves through the system)."""

    name = "manual"

    def create_invoice(self, req: InvoiceRequest) -> dict:
        return {
            "provider": self.name,
            "user_id": req.user_id,
            "tier": req.tier,
            "period_days": req.period_days,
            "amount": 0,
            "currency": "BYN",
        }

    def verify_webhook(self, payload: dict, signature: str | None) -> bool:
        return False  # manual grants never come from webhooks

    def grant_from_payload(self, payload: dict) -> PaymentGrant:
        return PaymentGrant(
            user_id=int(payload["user_id"]),
            tier=str(payload.get("tier", Tier.PREMIUM.value)),
            period_days=int(payload.get("period_days", 30)),
            provider=self.name,
            external_id=payload.get("external_id"),
            amount=Decimal(str(payload.get("amount", 0))),
            currency="BYN",
        )

    def grant(
        self, user_id: int, tier: str, period_days: int = 30, external_id: str | None = None
    ) -> PaymentGrant:
        return PaymentGrant(
            user_id=user_id, tier=tier, period_days=period_days, provider=self.name, external_id=external_id
        )


class ExternalWebhookProvider(PaymentProvider):
    """Generic signed webhook for BY payment providers (BYN).

    Expected payload: {user_id, tier, period_days, external_id, amount,
    currency:"BYN"} + header ``X-Signature: hex(hmac_sha256(secret, body))``.
    """

    name = "webhook"

    def __init__(self, *, secret: str = "") -> None:
        self._secret = secret

    def create_invoice(self, req: InvoiceRequest) -> dict:
        limits = tier_limits(req.tier)
        amount = Decimal(str(round(limits.price_byn_30d * req.period_days / 30.0, 2)))
        return {
            "provider": self.name,
            "user_id": req.user_id,
            "tier": req.tier,
            "period_days": req.period_days,
            "amount": str(amount),
            "currency": "BYN",
        }

    def verify_webhook(self, payload: dict, signature: str | None) -> bool:
        return _verify(self._secret, payload, signature)

    def grant_from_payload(self, payload: dict) -> PaymentGrant:
        return PaymentGrant(
            user_id=int(payload["user_id"]),
            tier=str(payload.get("tier", Tier.PREMIUM.value)),
            period_days=int(payload.get("period_days", 30)),
            provider=self.name,
            external_id=payload.get("external_id"),
            amount=Decimal(str(payload.get("amount", 0))),
            currency=str(payload.get("currency", "BYN")),
        )


def build_providers(secret: str) -> dict[str, PaymentProvider]:
    return {
        TelegramStarsProvider.name: TelegramStarsProvider(secret=secret),
        ManualAdminProvider.name: ManualAdminProvider(),
        ExternalWebhookProvider.name: ExternalWebhookProvider(secret=secret),
    }


def extended_expiry(
    current_expiry: datetime | None, period_days: int, now: datetime | None = None
) -> datetime:
    now = now or datetime.now(timezone.utc)
    base = now
    if current_expiry is not None:
        exp = current_expiry if current_expiry.tzinfo else current_expiry.replace(tzinfo=timezone.utc)
        if exp > now:
            base = exp
    return base + timedelta(days=max(1, period_days))
