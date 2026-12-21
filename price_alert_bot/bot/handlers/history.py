"""Price history: PNG chart + stats, tier-gated window."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone

from aiogram import F, Router
from aiogram.types import BufferedInputFile, CallbackQuery
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from price_alert_bot.bot.callbacks import HistoryCallback
from price_alert_bot.bot.format import esc, fmt_byn
from price_alert_bot.bot.handlers.common import ensure_user, user_tier
from price_alert_bot.bot.keyboards import history_range_kb
from price_alert_bot.config import Settings
from price_alert_bot.db.models import PriceHistory, PriceAlert, Product
from price_alert_bot.domain.discount import PricePoint, daily_history, history_stats
from price_alert_bot.domain.tiers import tier_limits
from price_alert_bot.services.charts import build_price_chart

router = Router(name="history")


@router.callback_query(HistoryCallback.filter(F.action == "range"))
async def show_history(
    callback: CallbackQuery,
    callback_data: HistoryCallback,
    session: AsyncSession,
    settings: Settings,
) -> None:
    assert callback.from_user is not None
    user, _ = await ensure_user(session, callback.from_user)
    await session.commit()
    # History is available for products the user watches.
    owned = await session.scalar(
        select(PriceAlert).where(
            PriceAlert.user_id == user.id, PriceAlert.product_id == callback_data.product_id
        )
    )
    product = await session.get(Product, callback_data.product_id)
    if product is None or owned is None:
        await callback.answer(
            "Товар не найден в вашем списке. Сначала добавьте его по ссылке.", show_alert=True
        )
        return

    limits = tier_limits(user_tier(user))
    requested = callback_data.days
    effective_days = min(requested, limits.history_days)
    clamped = effective_days < requested

    rows = (
        await session.scalars(
            select(PriceHistory)
            .where(PriceHistory.product_id == product.id)
            .order_by(PriceHistory.recorded_at.asc())
        )
    ).all()
    points = daily_history([PricePoint(r.recorded_at, float(r.price), r.in_stock) for r in rows])
    now = datetime.now(timezone.utc)
    window_points = [p for p in points if p.recorded_at >= now - timedelta(days=effective_days)]
    if not window_points:
        await callback.answer(
            "История пока пуста — загляните завтра, мы собираем её ежедневно.", show_alert=True
        )
        return

    min_p, median_p, max_p = history_stats(window_points, effective_days, now=now)
    current = float(product.current_price) if product.current_price else window_points[-1].price_float

    chart_bytes = await asyncio.to_thread(
        build_price_chart,
        title=product.title,
        points=window_points,
        median_price=median_p,
        current_price=current,
    )
    caption = (
        f"<b>{esc(product.title)}</b>\n"
        f"📊 За {effective_days} дн.: мин {fmt_byn(min_p)} · медиана {fmt_byn(median_p)} · "
        f"макс {fmt_byn(max_p)}\n"
        f"💰 Сейчас: <b>{fmt_byn(current)}</b>"
    )
    if clamped:
        caption += (
            f"\n<i>Показано {effective_days} дн. — лимит тарифа "
            f"{user_tier(user).value}. PRO: вся история.</i>"
        )
    try:
        await callback.message.answer_photo(  # type: ignore[union-attr]
            BufferedInputFile(chart_bytes, filename=f"price_{product.id}.png"),
            caption=caption,
            reply_markup=history_range_kb(product.id),
        )
    except Exception:
        # Callback message may be a photo already; fall back to a fresh message via chat id
        await callback.message.answer("Не удалось открыть график здесь, отправляю новым сообщением.")  # type: ignore[union-attr]
        await callback.message.answer_photo(
            BufferedInputFile(chart_bytes, filename=f"price_{product.id}.png"), caption=caption
        )  # type: ignore[union-attr]
    await callback.answer()
