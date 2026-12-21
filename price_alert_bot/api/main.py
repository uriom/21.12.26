"""FastAPI application factory: admin panel + webhooks.

Run: uvicorn price_alert_bot.api.main:app --host 0.0.0.0 --port 8000
"""

from __future__ import annotations

import hashlib
import hmac
import json
from decimal import Decimal

import structlog
from fastapi import Depends, FastAPI, Header, HTTPException, Request
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from price_alert_bot.config import get_settings
from price_alert_bot.db.models import DetectedDiscount, Payment, Product, User
from price_alert_bot.db.session import async_session_factory
from price_alert_bot.services.billing import (
    ExternalWebhookProvider,
    TelegramStarsProvider,
    extended_expiry,
)

log = structlog.get_logger(__name__)


async def get_db() -> AsyncSession:
    async with async_session_factory() as session:
        yield session


def _valid_signature(secret: str, payload: dict, signature: str | None) -> bool:
    if not secret:
        return False
    body = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    expected = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return bool(signature) and hmac.compare_digest(expected, signature)


async def _apply_grant(session: AsyncSession, grant, *, amount: Decimal, currency: str) -> dict:
    user = await session.get(User, grant.user_id)
    if user is None:
        raise HTTPException(status_code=404, detail="user not found")
    if grant.external_id:
        existing = await session.scalar(select(Payment).where(Payment.external_id == grant.external_id))
        if existing is not None:
            return {"status": "already_processed", "payment_id": existing.id}
    user.tier = grant.tier
    user.subscription_expires_at = extended_expiry(user.subscription_expires_at, grant.period_days)
    payment = Payment(
        user_id=user.id,
        provider=grant.provider,
        amount=amount,
        currency=currency,
        tier=grant.tier,
        period_days=grant.period_days,
        status="paid",
        external_id=grant.external_id,
    )
    session.add(payment)
    await session.commit()
    return {
        "status": "activated",
        "payment_id": payment.id,
        "tier": grant.tier,
        "expires_at": user.subscription_expires_at.isoformat(),
    }


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(title="Price Alert BY API/Admin", version="1.0.0")

    @app.get("/health")
    async def health(session: AsyncSession = Depends(get_db)) -> dict:
        try:
            await session.scalar(select(func.count()).select_from(User))
            db_ok = True
        except Exception:
            db_ok = False
        return {"status": "ok" if db_ok else "degraded", "db": db_ok}

    @app.get("/api/stats")
    async def stats(session: AsyncSession = Depends(get_db)) -> dict:
        users = await session.scalar(select(func.count()).select_from(User)) or 0
        products = await session.scalar(select(func.count()).select_from(Product)) or 0
        discounts = await session.scalar(select(func.count()).select_from(DetectedDiscount)) or 0
        return {"users": users, "products": products, "detected_discounts": discounts}

    @app.post("/webhooks/payments/external")
    async def payment_webhook(
        request: Request,
        x_signature: str | None = Header(default=None),
        session: AsyncSession = Depends(get_db),
    ) -> dict:
        payload = await request.json()
        provider = ExternalWebhookProvider(secret=settings.payment_webhook_secret)
        if not provider.verify_webhook(payload, x_signature):
            raise HTTPException(status_code=401, detail="invalid signature")
        try:
            grant = provider.grant_from_payload(payload)
        except Exception as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return await _apply_grant(session, grant, amount=grant.amount, currency=grant.currency)

    @app.post("/webhooks/payments/telegram-stars")
    async def stars_webhook(
        request: Request,
        x_signature: str | None = Header(default=None),
        session: AsyncSession = Depends(get_db),
    ) -> dict:
        payload = await request.json()
        provider = TelegramStarsProvider(secret=settings.payment_webhook_secret)
        if settings.payment_webhook_secret and not provider.verify_webhook(payload, x_signature):
            raise HTTPException(status_code=401, detail="invalid signature")
        try:
            grant = provider.grant_from_payload(payload)
        except Exception as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return await _apply_grant(session, grant, amount=grant.amount, currency=grant.currency)

    @app.post("/webhooks/external/discount")
    async def external_discount_webhook(
        request: Request,
        x_signature: str | None = Header(default=None),
        session: AsyncSession = Depends(get_db),
    ) -> dict:
        """Inbound hook: an external parser announces a found discount.

        Signed with EXTERNAL_DISCOUNT_WEBHOOK_SECRET. Creates a
        DetectedDiscount row for an existing product (workers then match it
        like any other detection). Outbound forwarding to external services
        is handled by ``services.external.ExternalDiscountForwarder``.
        """
        payload = await request.json()
        if not _valid_signature(settings.external_discount_webhook_secret, payload, x_signature):
            raise HTTPException(status_code=401, detail="invalid signature")
        product_id = payload.get("product_id")
        product = await session.get(Product, int(product_id)) if product_id else None
        if product is None:
            raise HTTPException(status_code=404, detail="product not found")
        current = Decimal(str(payload.get("current_price", product.current_price or 0)))
        regular = Decimal(str(payload.get("regular_price", product.median_price_30d or current)))
        if regular <= 0 or current <= 0:
            raise HTTPException(status_code=422, detail="invalid prices")
        discount_pct = Decimal(str(round(float((regular - current) / regular * 100), 2)))
        detected = DetectedDiscount(
            product_id=product.id,
            current_price=current,
            regular_price=regular,
            discount_pct=discount_pct,
            saving_byn=regular - current,
            is_anomaly=bool(payload.get("is_anomaly", False)),
            is_historical_min=bool(payload.get("is_historical_min", False)),
        )
        session.add(detected)
        await session.commit()
        log.info("external_discount_received", product_id=product.id, discount_id=detected.id)
        return {"status": "accepted", "discount_id": detected.id}

    # --- SQLAdmin ----------------------------------------------------
    try:
        from price_alert_bot.api.admin import register_admin

        register_admin(app, settings)
    except Exception as exc:  # admin panel must not take the API down
        log.warning("sqladmin_registration_failed", error=str(exc))

    return app


app = create_app()


def run() -> None:  # pragma: no cover
    import uvicorn

    uvicorn.run("price_alert_bot.api.main:app", host="0.0.0.0", port=8000)
