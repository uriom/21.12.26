"""Ingestion pipeline: ProductData -> Product row + history + discount.

Called by workers (and by the bot when a user adds a URL) so there is
exactly one code path that writes prices.

History de-duplication rule: insert a new snapshot only if
* there is no snapshot for this calendar day yet, OR
* the price changed since the last snapshot, OR
* the stock flag flipped.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from price_alert_bot.adapters.base import ProductData
from price_alert_bot.config import Settings
from price_alert_bot.db.models import DetectedDiscount, PriceHistory, Product
from price_alert_bot.domain.discount import (
    DiscountResult,
    PricePoint,
    calculate_discount,
    daily_history,
    history_stats,
)


@dataclass
class IngestResult:
    product: Product
    discount: DiscountResult
    history_inserted: bool
    detected: DetectedDiscount | None
    previous_price: float | None
    previous_in_stock: bool | None


def _to_decimal(v: float | None) -> Decimal | None:
    return Decimal(str(round(v, 2))) if v is not None else None


async def get_or_create_product(
    session: AsyncSession,
    *,
    store_id: int,
    data: ProductData,
    category_id: int | None = None,
) -> Product:
    product = await session.scalar(
        select(Product).where(Product.store_id == store_id, Product.external_id == data.external_id)
    )
    if product is None:
        product = Product(
            store_id=store_id,
            external_id=data.external_id,
            url=data.url,
            title=data.title,
            brand=data.brand,
            category_id=category_id,
            image_url=data.image_url,
        )
        session.add(product)
        await session.flush()
    else:
        product.title = data.title or product.title
        product.brand = data.brand or product.brand
        product.image_url = data.image_url or product.image_url
        product.url = data.url or product.url
        if category_id is not None:
            product.category_id = category_id
    return product


async def ingest_product_data(
    session: AsyncSession,
    product: Product,
    data: ProductData,
    settings: Settings,
    *,
    now: datetime | None = None,
) -> IngestResult:
    now = now or datetime.now(timezone.utc)
    previous_price = float(product.current_price) if product.current_price is not None else None
    previous_in_stock = product.in_stock

    rows = (
        await session.scalars(
            select(PriceHistory)
            .where(PriceHistory.product_id == product.id)
            .order_by(PriceHistory.recorded_at.asc())
        )
    ).all()
    points = [PricePoint(r.recorded_at, float(r.price), r.in_stock) for r in rows]

    # 1) Real discount from PREVIOUS history (current price excluded).
    discount = calculate_discount(
        points,
        float(data.price),
        now=now,
        median_window_days=settings.median_window_days,
        min_history_days=settings.min_history_days,
        real_discount_min_pct=settings.real_discount_min_pct,
        anomaly_discount_pct=settings.anomaly_discount_pct,
        in_stock=data.in_stock,
    )

    # 2) De-duplicated history insert.
    last = points[-1] if points else None
    today = now.date()
    history_inserted = False
    if (
        last is None
        or last.recorded_at.date() != today
        or abs(last.price_float - float(data.price)) > 0.005
        or last.in_stock != data.in_stock
    ):
        session.add(
            PriceHistory(
                product_id=product.id,
                price=Decimal(str(data.price)),
                in_stock=data.in_stock,
                recorded_at=now,
            )
        )
        history_inserted = True
        points = daily_history([*points, PricePoint(now, float(data.price), data.in_stock)])

    # 3) Rolling stats on the product row.
    min90, _median90, max90 = history_stats(points, settings.history_stats_days, now=now)
    product.current_price = Decimal(str(data.price))
    product.old_store_price = data.old_store_price
    product.median_price_30d = _to_decimal(discount.median_price)
    product.min_price_90d = _to_decimal(min90)
    product.max_price_90d = _to_decimal(max90)
    product.in_stock = data.in_stock
    product.last_checked_at = now
    await session.flush()

    # 4) Persist a detected real discount (de-duped per product+price+day).
    detected: DetectedDiscount | None = None
    if discount.is_real_discount and discount.regular_price is not None:
        day_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
        existing = await session.scalar(
            select(DetectedDiscount).where(
                DetectedDiscount.product_id == product.id,
                DetectedDiscount.current_price == Decimal(str(data.price)),
                DetectedDiscount.detected_at >= day_start,
            )
        )
        if existing is None:
            detected = DetectedDiscount(
                product_id=product.id,
                current_price=Decimal(str(data.price)),
                regular_price=Decimal(str(round(discount.regular_price, 2))),
                discount_pct=Decimal(str(round(discount.discount_pct, 2))),
                saving_byn=Decimal(str(round(discount.saving_byn, 2))),
                is_anomaly=discount.is_anomaly,
                is_historical_min=discount.is_historical_min,
                detected_at=now,
            )
            session.add(detected)
            await session.flush()

    return IngestResult(
        product=product,
        discount=discount,
        history_inserted=history_inserted,
        detected=detected,
        previous_price=previous_price,
        previous_in_stock=previous_in_stock,
    )
