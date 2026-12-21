"""External-discount forwarding hook.

Detected discounts can be POSTed to an external service (used-marketplace
comparator etc.) as signed JSON. Disabled when no URL is configured — the
hook is a no-op then, never a crash in the scan pipeline.
"""

from __future__ import annotations

import hashlib
import hmac
import json
from dataclasses import dataclass

import httpx
import structlog

log = structlog.get_logger(__name__)


@dataclass(frozen=True)
class ExternalDiscountEvent:
    product_id: int
    title: str
    url: str
    store_slug: str
    current_price: float
    regular_price: float
    discount_pct: float
    saving_byn: float
    is_anomaly: bool
    is_historical_min: bool

    def to_payload(self) -> dict:
        return {
            "event": "discount_detected",
            "product_id": self.product_id,
            "title": self.title,
            "url": self.url,
            "store_slug": self.store_slug,
            "currency": "BYN",
            "current_price": self.current_price,
            "regular_price": self.regular_price,
            "discount_pct": self.discount_pct,
            "saving_byn": self.saving_byn,
            "is_anomaly": self.is_anomaly,
            "is_historical_min": self.is_historical_min,
        }


class ExternalDiscountForwarder:
    def __init__(
        self, *, url: str = "", secret: str = "", transport: httpx.AsyncBaseTransport | None = None
    ) -> None:
        self._url = url
        self._secret = secret
        self._transport = transport

    @property
    def enabled(self) -> bool:
        return bool(self._url)

    def sign(self, payload: dict) -> str:
        body = json.dumps(payload, sort_keys=True).encode()
        return hmac.new(self._secret.encode(), body, hashlib.sha256).hexdigest()

    async def forward(self, event: ExternalDiscountEvent) -> bool:
        if not self.enabled:
            return False
        payload = event.to_payload()
        try:
            async with httpx.AsyncClient(timeout=10, transport=self._transport) as client:
                resp = await client.post(
                    self._url,
                    json=payload,
                    headers={"X-Signature": self.sign(payload), "Content-Type": "application/json"},
                )
                resp.raise_for_status()
            log.info("external_discount_forwarded", product_id=event.product_id)
            return True
        except Exception as exc:  # forwarding must never break scanning
            log.warning("external_discount_forward_failed", error=str(exc))
            return False
