"""ARQ worker tasks.

Pipeline per product (fetch once, fan out to many users):
    scan_product -> adapter.fetch -> pricing.ingest -> matching.match_product
    -> notification_queue rows (tier-delayed)
    -> send_due_notifications (re-validates price/stock right before send)
    -> post_due_channel_discounts (delayed public funnel post)
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import structlog
from sqlalchemy import select
from sqlalchemy.orm import selectinload

log = structlog.get_logger(__name__)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)


def build_registry_for_store(store, settings):
    from price_alert_bot.adapters.http_client import RateLimitedHttpClient
    from price_alert_bot.adapters.registry import build_default_registry

    http = RateLimitedHttpClient(
        user_agent=settings.http_user_agent,
        proxy=settings.http_proxy,
        default_rpm=store.rate_limit_rpm if store else settings.default_rate_limit_rpm,
    )
    if store is not None:
        for domain in ("dns-shop.by", "21vek.by", "5element.by", "catalog.onliner.by", "onliner.by"):
            http.set_domain_rpm(domain, store.rate_limit_rpm)
    return build_default_registry(http), http


async def _scan_one_product(session, product, settings, now: datetime) -> dict:
    from price_alert_bot.adapters.base import AdapterError
    from price_alert_bot.db.models import Store
    from price_alert_bot.services.external import ExternalDiscountForwarder, ExternalDiscountEvent
    from price_alert_bot.services.matching_service import match_product
    from price_alert_bot.services.pricing import ingest_product_data

    store = product.store or await session.get(Store, product.store_id)
    if store is None or not store.is_active:
        return {"skipped": "store_inactive"}
    registry, http = build_registry_for_store(store, settings)
    adapter = registry.get_by_slug(store.slug)
    if adapter is None or not adapter.is_enabled:
        return {"skipped": "adapter_disabled"}
    try:
        data = await adapter.fetch_product_by_url(product.url)
    except (AdapterError, Exception) as exc:  # noqa: BLE001 - one bad store must not kill the batch
        log.warning("scan_fetch_failed", product_id=product.id, store=store.slug, error=str(exc))
        return {"error": str(exc)}
    finally:
        await http.aclose()

    result = await ingest_product_data(session, product, data, settings, now=now)
    queued = await match_product(
        session,
        product,
        result.discount,
        result.detected,
        settings,
        previous_price=result.previous_price,
        previous_in_stock=result.previous_in_stock,
        now=now,
    )
    await session.commit()

    if result.detected is not None:
        forwarder = ExternalDiscountForwarder(
            url=settings.external_discount_webhook_url,
            secret=settings.external_discount_webhook_secret,
        )
        await forwarder.forward(
            ExternalDiscountEvent(
                product_id=product.id,
                title=product.title,
                url=product.url,
                store_slug=store.slug,
                current_price=float(result.detected.current_price),
                regular_price=float(result.detected.regular_price),
                discount_pct=float(result.detected.discount_pct),
                saving_byn=float(result.detected.saving_byn),
                is_anomaly=result.detected.is_anomaly,
                is_historical_min=result.detected.is_historical_min,
            )
        )
    return {
        "product_id": product.id,
        "queued": queued,
        "detected": result.detected.id if result.detected else None,
    }


async def scan_product(ctx: dict, product_id: int) -> dict:
    from price_alert_bot.config import get_settings
    from price_alert_bot.db.models import Product
    from price_alert_bot.db.session import async_session_factory

    settings = get_settings()
    async with async_session_factory() as session:
        product = await session.scalar(
            select(Product).where(Product.id == product_id).options(selectinload(Product.store))
        )
        if product is None:
            return {"skipped": "not_found"}
        return await _scan_one_product(session, product, settings, _now())


async def scan_due_products(ctx: dict, *, batch_size: int = 200) -> dict:
    from price_alert_bot.config import get_settings
    from price_alert_bot.db.models import Product, Store
    from price_alert_bot.db.session import async_session_factory

    settings = get_settings()
    now = _now()
    results = {"scanned": 0, "errors": 0}
    async with async_session_factory() as session:
        rows = (
            await session.scalars(
                select(Product)
                .join(Store, Store.id == Product.store_id)
                .where(Store.is_active.is_(True))
                .options(selectinload(Product.store))
                .order_by(Product.last_checked_at.asc().nulls_first())
                .limit(batch_size)
            )
        ).all()
        due = [
            p
            for p in rows
            if p.last_checked_at is None
            or _aware(p.last_checked_at) <= now - timedelta(minutes=p.store.check_interval_minutes)
        ]
        for product in due:
            outcome = await _scan_one_product(session, product, settings, now)
            if "error" in outcome:
                results["errors"] += 1
            else:
                results["scanned"] += 1
    log.info("scan_due_done", **results)
    return results


async def scan_catalog(ctx: dict, store_slug: str, url_or_query: str, *, limit: int = 50) -> dict:
    """Discover products from a category/search listing, ingest each once."""
    from price_alert_bot.config import get_settings
    from price_alert_bot.db.models import Store
    from price_alert_bot.db.session import async_session_factory
    from price_alert_bot.services.pricing import get_or_create_product, ingest_product_data

    settings = get_settings()
    now = _now()
    async with async_session_factory() as session:
        store = await session.scalar(select(Store).where(Store.slug == store_slug))
        if store is None or not store.is_active:
            return {"skipped": "store_inactive"}
        registry, http = build_registry_for_store(store, settings)
        adapter = registry.get_by_slug(store_slug)
        if adapter is None or not adapter.is_enabled:
            return {"skipped": "adapter_disabled"}
        try:
            batch = await adapter.fetch_catalog_batch(url_or_query, limit=limit)
        finally:
            await http.aclose()
        ingested = 0
        for data in batch:
            product = await get_or_create_product(session, store_id=store.id, data=data)
            await ingest_product_data(session, product, data, settings, now=now)
            ingested += 1
        await session.commit()
        return {"ingested": ingested}


def _is_still_actual(*, in_stock: bool, current_price: float | None, notified_price: float | None) -> bool:
    """Pre-send re-validation: still in stock and price did not grow back."""
    if not in_stock or current_price is None or current_price <= 0:
        return False
    if notified_price is not None and notified_price > 0:
        if current_price > notified_price * 1.02:  # grew >2% since detection
            return False
    return True


async def send_due_notifications(ctx: dict, *, limit: int = 100) -> dict:
    from aiogram import Bot
    from aiogram.client.default import DefaultBotProperties
    from aiogram.enums import ParseMode

    from price_alert_bot.bot.format import format_discount_notification
    from price_alert_bot.config import get_settings
    from price_alert_bot.db.models import NotificationQueue, PriceAlert, Product, User
    from price_alert_bot.db.session import async_session_factory

    settings = get_settings()
    if not settings.bot_token:
        log.warning("send_notifications_skipped_no_bot_token")
        return {"sent": 0}
    now = _now()
    sent = skipped = 0
    bot = Bot(token=settings.bot_token, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    try:
        async with async_session_factory() as session:
            rows = (
                await session.scalars(
                    select(NotificationQueue)
                    .where(NotificationQueue.status == "pending", NotificationQueue.scheduled_at <= now)
                    .order_by(NotificationQueue.scheduled_at.asc())
                    .limit(limit)
                )
            ).all()
            for row in rows:
                user = await session.get(User, row.user_id)
                payload = row.payload_json or {}
                product = (
                    await session.get(Product, payload.get("product_id"))
                    if payload.get("product_id")
                    else None
                )
                if user is None or product is None:
                    row.status = "skipped"
                    skipped += 1
                    continue
                notified_price = float(payload["price"]) if payload.get("price") else None
                current = float(product.current_price) if product.current_price is not None else None
                if not _is_still_actual(
                    in_stock=product.in_stock, current_price=current, notified_price=notified_price
                ):
                    row.status = "skipped"
                    skipped += 1
                    continue
                text = format_discount_notification(
                    title=product.title,
                    url=product.url,
                    current_price=current or 0,
                    discount_pct=float(payload.get("discount_pct") or 0),
                    saving_byn=float(payload.get("saving_byn") or 0),
                    is_anomaly=bool(payload.get("is_anomaly")),
                    is_historical_min=bool(payload.get("is_historical_min")),
                    reason=str(payload.get("reason") or ""),
                )
                try:
                    await bot.send_message(user.telegram_id, text)
                except Exception as exc:  # noqa: BLE001 - user blocked the bot etc.
                    log.warning("notification_send_failed", user_id=user.id, error=str(exc))
                    row.status = "skipped"
                    skipped += 1
                    continue
                row.status = "sent"
                row.sent_at = now
                sent += 1
                if row.alert_id:
                    alert = await session.get(PriceAlert, row.alert_id)
                    if alert is not None:
                        from decimal import Decimal

                        alert.last_notified_price = Decimal(str(current))
                        alert.last_notified_at = now
            await session.commit()
    finally:
        await bot.session.close()
    log.info("send_due_notifications_done", sent=sent, skipped=skipped)
    return {"sent": sent, "skipped": skipped}


async def post_due_channel_discounts(ctx: dict, *, limit: int = 5) -> dict:
    """Public funnel: best real discounts go to the channel after a delay."""
    from aiogram import Bot
    from aiogram.client.default import DefaultBotProperties
    from aiogram.enums import ParseMode
    from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

    from price_alert_bot.bot.format import format_channel_post
    from price_alert_bot.config import get_settings
    from price_alert_bot.db.models import DetectedDiscount, Product
    from price_alert_bot.db.session import async_session_factory

    settings = get_settings()
    if not settings.bot_token or not settings.telegram_channel_id:
        return {"posted": 0}
    cutoff = _now() - timedelta(minutes=settings.channel_post_delay_minutes)
    bot = Bot(token=settings.bot_token, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    posted = 0
    try:
        async with async_session_factory() as session:
            rows = (
                await session.scalars(
                    select(DetectedDiscount)
                    .where(
                        DetectedDiscount.posted_to_channel_at.is_(None),
                        DetectedDiscount.detected_at <= cutoff,
                    )
                    .order_by(DetectedDiscount.discount_pct.desc(), DetectedDiscount.saving_byn.desc())
                    .limit(limit)
                )
            ).all()
            for detected in rows:
                product = await session.get(Product, detected.product_id)
                if product is None or not product.in_stock:
                    detected.posted_to_channel_at = _now()  # never post stale rows
                    continue
                text = format_channel_post(
                    title=product.title,
                    current_price=float(detected.current_price),
                    discount_pct=float(detected.discount_pct),
                    saving_byn=float(detected.saving_byn),
                    is_anomaly=detected.is_anomaly,
                    is_historical_min=detected.is_historical_min,
                )
                keyboard = InlineKeyboardMarkup(
                    inline_keyboard=[
                        [InlineKeyboardButton(text="Смотреть товар", url=product.url)],
                        [
                            InlineKeyboardButton(
                                text="🔔 Отслеживать скидки в боте",
                                url=f"https://t.me/{settings.bot_username.lstrip('@')}",
                            )
                        ],
                    ]
                )
                try:
                    await bot.send_message(settings.telegram_channel_id, text, reply_markup=keyboard)
                except Exception as exc:  # noqa: BLE001
                    log.warning("channel_post_failed", error=str(exc))
                    continue
                detected.posted_to_channel_at = _now()
                posted += 1
            await session.commit()
    finally:
        await bot.session.close()
    log.info("channel_posts_done", posted=posted)
    return {"posted": posted}


class WorkerSettings:
    """ARQ settings. ``arq price_alert_bot.workers.tasks.WorkerSettings``."""

    from arq.connections import RedisSettings as _RS

    from price_alert_bot.config import get_settings as _gs

    functions = [
        scan_product,
        scan_due_products,
        scan_catalog,
        send_due_notifications,
        post_due_channel_discounts,
    ]
    redis_settings = _RS.from_dsn(_gs().redis_url)
    max_jobs = 5
    job_timeout = 600
    keep_result = 3600

    @staticmethod
    async def on_startup(ctx: dict) -> None:
        log.info("worker_started")

    @staticmethod
    async def on_shutdown(ctx: dict) -> None:
        log.info("worker_stopped")


def run_worker() -> None:  # pragma: no cover - process entrypoint
    from arq import run_worker as arq_run

    arq_run(WorkerSettings)  # type: ignore[arg-type]


if __name__ == "__main__":  # pragma: no cover
    run_worker()
