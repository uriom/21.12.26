"""DB integration (SQLite): ingestion dedup, median stats, matching delays.

These exercise the exact services workers use, minus Postgres/Redis.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest
import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from price_alert_bot.adapters.base import ProductData
from price_alert_bot.config import Settings
from price_alert_bot.db.base import Base
from price_alert_bot.db.models import (
    FilterSubscription,
    NotificationQueue,
    PriceAlert,
    PriceHistory,
    Store,
    User,
)
from price_alert_bot.services.matching_service import match_product
from price_alert_bot.services.pricing import get_or_create_product, ingest_product_data

NOW = datetime(2026, 12, 21, 12, 0, tzinfo=timezone.utc)


@pytest_asyncio.fixture
async def session():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    async with factory() as s:
        yield s
    await engine.dispose()


@pytest_asyncio.fixture
async def store(session):
    st = Store(slug="dns", name="DNS", base_url="https://www.dns-shop.by", is_active=True)
    session.add(st)
    await session.commit()
    return st


def make_data(price: float, *, in_stock: bool = True) -> ProductData:
    return ProductData(
        external_id="1111111",
        url="https://www.dns-shop.by/product/x/1111111",
        title="Смартфон Тестовый",
        price=Decimal(str(price)),
        old_store_price=Decimal("9999"),  # fake struck price — must be ignored
        brand="TestBrand",
        in_stock=in_stock,
    )


async def _ingest_history(session, store, settings, prices: list[float]):
    product = await get_or_create_product(session, store_id=store.id, data=make_data(prices[0]))
    result = None
    for i, price in enumerate(prices):
        day = NOW - timedelta(days=len(prices) - 1 - i)
        result = await ingest_product_data(session, product, make_data(price), settings, now=day)
    await session.commit()
    return product, result


async def test_ingest_builds_history_and_detects_real_discount(session, store):
    settings = Settings()
    product, _ = await _ingest_history(session, store, settings, [1000.0] * 14)

    # Price drops to 750 (and the store screams "9999 -> 750, -92%!")
    dropped = await ingest_product_data(session, product, make_data(750.0), settings, now=NOW)
    await session.commit()
    assert dropped.discount.is_real_discount is True
    assert dropped.discount.discount_pct == pytest.approx(25.0)  # vs median 1000, not vs 9999
    assert dropped.discount.is_anomaly is False
    assert dropped.detected is not None
    assert float(product.median_price_30d) == pytest.approx(1000.0)

    rows = (await session.scalars(select(PriceHistory).where(PriceHistory.product_id == product.id))).all()
    # 14 daily snapshots + today's drop = 15
    assert len(rows) == 15


async def test_history_dedup_same_day_same_price(session, store):
    settings = Settings()
    product = await get_or_create_product(session, store_id=store.id, data=make_data(1000.0))
    for _ in range(5):
        await ingest_product_data(session, product, make_data(1000.0), settings, now=NOW)
    await session.commit()
    rows = (await session.scalars(select(PriceHistory))).all()
    assert len(rows) == 1
    # Same day but changed price -> new snapshot
    await ingest_product_data(session, product, make_data(900.0), settings, now=NOW)
    await session.commit()
    rows = (await session.scalars(select(PriceHistory))).all()
    assert len(rows) == 2


async def test_anomaly_detection(session, store):
    settings = Settings()
    product, _ = await _ingest_history(session, store, settings, [1000.0] * 14)
    dropped = await ingest_product_data(session, product, make_data(500.0), settings, now=NOW)
    assert dropped.discount.is_anomaly is True
    assert dropped.detected is not None and dropped.detected.is_anomaly is True


async def _mk_user(session, telegram_id: int, tier: str, *, expires_days: int = 30) -> User:
    user = User(
        telegram_id=telegram_id,
        tier=tier,
        subscription_expires_at=NOW + timedelta(days=expires_days),
        settings_json={},
    )
    session.add(user)
    await session.flush()
    return user


async def test_watchlist_matching_and_tier_delays(session, store):
    settings = Settings()
    product, _ = await _ingest_history(session, store, settings, [1000.0] * 14)
    free = await _mk_user(session, 1001, "free")
    premium = await _mk_user(session, 1002, "premium")
    pro = await _mk_user(session, 1003, "pro")
    for u in (free, premium, pro):
        session.add(
            PriceAlert(user_id=u.id, product_id=product.id, target_discount_pct=Decimal("20"), is_active=True)
        )
    await session.commit()

    dropped = await ingest_product_data(session, product, make_data(750.0), settings, now=NOW)
    queued = await match_product(
        session,
        product,
        dropped.discount,
        dropped.detected,
        settings,
        previous_price=1000.0,
        previous_in_stock=True,
        now=NOW,
    )
    await session.commit()
    assert queued == 3

    rows = (await session.scalars(select(NotificationQueue))).all()
    by_user = {r.user_id: r for r in rows}

    def naive(dt):
        return dt.replace(tzinfo=None) if dt.tzinfo else dt

    assert naive(by_user[free.id].scheduled_at) == naive(NOW + timedelta(minutes=60))
    assert naive(by_user[premium.id].scheduled_at) == naive(NOW + timedelta(minutes=5))
    assert naive(by_user[pro.id].scheduled_at) == naive(NOW)


async def test_no_repeat_notification_within_cooldown(session, store):
    settings = Settings()
    product, _ = await _ingest_history(session, store, settings, [1000.0] * 14)
    user = await _mk_user(session, 2001, "pro")
    session.add(
        PriceAlert(user_id=user.id, product_id=product.id, target_price=Decimal("800"), is_active=True)
    )
    await session.commit()

    dropped = await ingest_product_data(session, product, make_data(750.0), settings, now=NOW)
    first = await match_product(
        session,
        product,
        dropped.discount,
        dropped.detected,
        settings,
        previous_price=1000.0,
        previous_in_stock=True,
        now=NOW,
    )
    await session.commit()
    assert first == 1

    # One hour later, still 750: anti-spam must suppress the duplicate.
    later = NOW + timedelta(hours=1)
    again = await ingest_product_data(session, product, make_data(750.0), settings, now=later)
    second = await match_product(
        session,
        product,
        again.discount,
        again.detected,
        settings,
        previous_price=750.0,
        previous_in_stock=True,
        now=later,
    )
    await session.commit()
    assert second == 0


async def test_filter_subscription_matching_requires_real_discount(session, store):
    settings = Settings()
    product, _ = await _ingest_history(session, store, settings, [1000.0] * 14)
    user = await _mk_user(session, 3001, "premium")
    session.add(
        FilterSubscription(
            user_id=user.id,
            name="Смартфоны",
            store_ids=[],
            category_ids=[],
            keywords_include=["смартфон"],
            keywords_exclude=[],
            min_discount_pct=Decimal("10"),
            only_in_stock=True,
            is_active=True,
        )
    )
    await session.commit()

    dropped = await ingest_product_data(session, product, make_data(750.0), settings, now=NOW)
    queued = await match_product(
        session,
        product,
        dropped.discount,
        dropped.detected,
        settings,
        previous_price=1000.0,
        previous_in_stock=True,
        now=NOW,
    )
    await session.commit()
    assert queued == 1

    # A fake "discount" without history never even creates DetectedDiscount,
    # so filter matching cannot fire.
    data2 = ProductData(
        external_id="2222222",
        url="https://www.dns-shop.by/product/y/2222222",
        title="Смартфон Без Истории",
        price=Decimal("100"),
        old_store_price=Decimal("9000"),
    )
    product2 = await get_or_create_product(session, store_id=store.id, data=data2)
    res2 = await ingest_product_data(session, product2, data2, settings, now=NOW)
    assert res2.detected is None and res2.discount.is_real_discount is False
