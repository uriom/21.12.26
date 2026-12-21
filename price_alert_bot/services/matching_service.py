"""DB matching: one fetched product snapshot -> many users' queue rows.

The product is fetched ONCE by the worker; this service then fans the
result out to:
* watchlist price alerts (``price_alerts``), and
* filter subscriptions (``filter_subscriptions``),
creating ``notification_queue`` rows with per-tier delay
(Free +60m / Premium +5m / PRO now) and anti-spam de-duplication.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from price_alert_bot.config import Settings
from price_alert_bot.db.models import (
    DetectedDiscount,
    FilterSubscription,
    NotificationQueue,
    PriceAlert,
    Product,
    User,
)
from price_alert_bot.domain.discount import AlertTarget, DiscountResult, evaluate_price_alert, should_notify
from price_alert_bot.domain.tiers import effective_tier, tier_limits
from price_alert_bot.services.matching import FilterRule, ProductSnapshot, matches_filter


def scheduled_at_for(user: User, settings: Settings, now: datetime) -> datetime:
    tier = effective_tier(user.tier, user.subscription_expires_at, now)
    delay = tier_limits(tier).notification_delay_minutes
    # Settings override tier table so ops can tune delays via .env.
    delay = settings.delay_for_tier(str(tier.value))
    return now + timedelta(minutes=delay)


def snapshot_from_product(product: Product, discount: DiscountResult) -> ProductSnapshot:
    category_name = product.category.name if product.category is not None else None
    return ProductSnapshot(
        product_id=product.id,
        store_id=product.store_id,
        store_slug=product.store.slug if product.store is not None else "",
        title=product.title,
        brand=product.brand,
        category_id=product.category_id,
        category_name=category_name,
        current_price=float(product.current_price) if product.current_price is not None else None,
        in_stock=product.in_stock,
        discount_pct=discount.discount_pct,
        saving_byn=discount.saving_byn,
        is_real_discount=discount.is_real_discount,
        is_historical_min=discount.is_historical_min,
        is_anomaly=discount.is_anomaly,
    )


def rule_from_subscription(sub: FilterSubscription) -> FilterRule:
    return FilterRule(
        store_ids=tuple(int(x) for x in (sub.store_ids or [])),
        category_ids=tuple(int(x) for x in (sub.category_ids or [])),
        keywords_include=tuple(sub.keywords_include or []),
        keywords_exclude=tuple(sub.keywords_exclude or []),
        min_price=float(sub.min_price) if sub.min_price is not None else None,
        max_price=float(sub.max_price) if sub.max_price is not None else None,
        min_discount_pct=float(sub.min_discount_pct) if sub.min_discount_pct is not None else None,
        min_saving_byn=float(sub.min_saving_byn) if sub.min_saving_byn is not None else None,
        only_in_stock=sub.only_in_stock,
        only_historical_min=sub.only_historical_min,
        anomalies_only=sub.anomalies_only,
    )


async def _recent_pending_exists(
    session: AsyncSession, user_id: int, product_id: int, now: datetime, cooldown_hours: int
) -> bool:
    since = now - timedelta(hours=cooldown_hours)
    rows = (
        await session.scalars(
            select(NotificationQueue)
            .where(
                NotificationQueue.user_id == user_id,
                NotificationQueue.status.in_(["pending", "sent"]),
                NotificationQueue.scheduled_at >= since,
            )
            .order_by(NotificationQueue.scheduled_at.desc())
        )
    ).all()
    for row in rows:
        if (row.payload_json or {}).get("product_id") == product_id:
            return True
    return False


async def match_product(
    session: AsyncSession,
    product: Product,
    discount: DiscountResult,
    detected: DetectedDiscount | None,
    settings: Settings,
    *,
    previous_price: float | None,
    previous_in_stock: bool | None,
    now: datetime | None = None,
) -> int:
    """Create queue rows for all interested users. Returns rows created."""
    now = now or datetime.now(timezone.utc)
    snapshot = snapshot_from_product(product, discount)
    created = 0

    # --- 1) Watchlist alerts ----------------------------------------
    alerts = (
        await session.scalars(
            select(PriceAlert)
            .where(PriceAlert.product_id == product.id, PriceAlert.is_active.is_(True))
            .options(selectinload(PriceAlert.user))
        )
    ).all()
    for alert in alerts:
        user = alert.user
        if user is None or (user.settings_json or {}).get("notifications_muted"):
            continue
        triggered, reason = evaluate_price_alert(
            AlertTarget(
                target_price=float(alert.target_price) if alert.target_price is not None else None,
                target_discount_pct=float(alert.target_discount_pct)
                if alert.target_discount_pct is not None
                else None,
                notify_on_stock=alert.notify_on_stock,
            ),
            current_price=snapshot.current_price,
            discount_pct=discount.discount_pct
            if discount.is_real_discount or discount.history_days >= settings.min_history_days
            else None,
            in_stock=product.in_stock,
            was_in_stock=previous_in_stock,
        )
        # "Any drop" mode: price fell vs previous snapshot and no explicit target.
        if (
            not triggered
            and alert.target_price is None
            and alert.target_discount_pct is None
            and not alert.notify_on_stock
            and snapshot.current_price is not None
            and previous_price is not None
            and snapshot.current_price < previous_price
        ):
            triggered, reason = True, "any_drop"
        if not triggered:
            continue
        if not should_notify(
            last_notified_price=float(alert.last_notified_price)
            if alert.last_notified_price is not None
            else None,
            last_notified_at=alert.last_notified_at,
            new_price=snapshot.current_price or 0,
            now=now,
            cooldown_hours=settings.notification_cooldown_hours,
            min_redrop_pct=settings.notification_min_redrop_pct,
        ):
            continue
        if await _recent_pending_exists(
            session, user.id, product.id, now, settings.notification_cooldown_hours
        ):
            continue
        session.add(
            NotificationQueue(
                user_id=user.id,
                discount_id=detected.id if detected else None,
                alert_id=alert.id,
                scheduled_at=scheduled_at_for(user, settings, now),
                status="pending",
                payload_json={
                    "product_id": product.id,
                    "price": snapshot.current_price,
                    "reason": reason,
                    "discount_pct": discount.discount_pct,
                    "saving_byn": discount.saving_byn,
                },
            )
        )
        created += 1

    # --- 2) Filter subscriptions (only on real discounts) ------------
    if detected is not None:
        subs = (
            await session.scalars(
                select(FilterSubscription)
                .where(FilterSubscription.is_active.is_(True))
                .options(selectinload(FilterSubscription.user))
            )
        ).all()
        for sub in subs:
            user = sub.user
            if user is None or (user.settings_json or {}).get("notifications_muted"):
                continue
            tier = effective_tier(user.tier, user.subscription_expires_at, now)
            limits = tier_limits(tier)
            rule = rule_from_subscription(sub)
            if rule.anomalies_only and not limits.anomalies_access:
                continue  # tier gate: anomalies are a paid feature
            if rule.min_saving_byn is not None and not limits.min_saving_filter:
                # Free users: ignore the saving filter rather than leak it.
                rule = FilterRule(**{**rule.__dict__, "min_saving_byn": None})
            if not matches_filter(snapshot, rule):
                continue
            if sub.last_notified_at is not None and now - _aware(sub.last_notified_at) < timedelta(
                hours=settings.notification_cooldown_hours
            ):
                # Per-subscription cooldown is coarse; per-product pending
                # check below still applies. Keep processing other users.
                pass
            if await _recent_pending_exists(
                session, user.id, product.id, now, settings.notification_cooldown_hours
            ):
                continue
            session.add(
                NotificationQueue(
                    user_id=user.id,
                    discount_id=detected.id,
                    alert_id=None,
                    scheduled_at=scheduled_at_for(user, settings, now),
                    status="pending",
                    payload_json={
                        "product_id": product.id,
                        "price": snapshot.current_price,
                        "reason": "filter_match",
                        "subscription_id": sub.id,
                        "discount_pct": discount.discount_pct,
                        "saving_byn": discount.saving_byn,
                        "is_anomaly": discount.is_anomaly,
                        "is_historical_min": discount.is_historical_min,
                    },
                )
            )
            created += 1

    await session.flush()
    return created


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)
