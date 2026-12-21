"""Watchlist: add product by URL (FSM), list, toggle, delete,-set target."""

from __future__ import annotations

from decimal import Decimal, InvalidOperation

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from price_alert_bot.adapters.base import StoreDisabledError
from price_alert_bot.adapters.registry import AdapterRegistry
from price_alert_bot.bot.callbacks import MenuCallback, WatchCallback
from price_alert_bot.bot.format import esc, fmt_byn, format_product_preview
from price_alert_bot.bot.handlers.common import ensure_user, user_tier
from price_alert_bot.bot.keyboards import (
    back_to_menu_kb,
    main_menu_kb,
    target_choice_kb,
    watchlist_item_kb,
)
from price_alert_bot.bot.states import AddProduct
from price_alert_bot.config import Settings
from price_alert_bot.db.models import PriceAlert, Product, Store
from price_alert_bot.domain.tiers import tier_limits
from price_alert_bot.services.pricing import get_or_create_product, ingest_product_data

router = Router(name="watchlist")

SUPPORTED_HINT = (
    "Поддерживаются: dns-shop.by, 21vek.by, 5element.by, catalog.onliner.by. "
    "Wildberries и Ozon не поддерживаются."
)


def _target_from_code(code: str) -> dict:
    if code == "any":
        return {"target_price": None, "target_discount_pct": None, "notify_on_stock": False}
    if code == "stock":
        return {"target_price": None, "target_discount_pct": None, "notify_on_stock": True}
    if code.startswith("pct"):
        return {
            "target_price": None,
            "target_discount_pct": Decimal(code[3:]),
            "notify_on_stock": False,
        }
    raise ValueError(code)


@router.callback_query(MenuCallback.filter(F.action == "watch_add"))
async def watch_add_start(callback: CallbackQuery, state: FSMContext, session: AsyncSession) -> None:
    assert callback.from_user is not None
    user, _ = await ensure_user(session, callback.from_user)
    await session.commit()
    await state.set_state(AddProduct.waiting_url)
    await callback.message.answer(  # type: ignore[union-attr]
        "🔗 Пришлите ссылку на товар из поддерживаемого магазина.\n" + SUPPORTED_HINT,
        reply_markup=back_to_menu_kb(),
    )
    await callback.answer()


@router.message(AddProduct.waiting_url, F.text)
async def watch_add_url(
    message: Message,
    session: AsyncSession,
    settings: Settings,
    adapter_registry: AdapterRegistry,
    state: FSMContext,
) -> None:
    assert message.from_user is not None and message.text
    url = message.text.strip()
    adapter = adapter_registry.resolve(url)
    if adapter is None:
        await message.answer("❌ Магазин по этой ссылке не поддерживается.\n" + SUPPORTED_HINT)
        return
    if not adapter.is_enabled:
        await message.answer(f"⏳ Магазин «{esc(adapter.config.name)}» скоро появится. Следите за новостями!")
        return
    user, _ = await ensure_user(session, message.from_user)

    # Tier limit check (only when it would be a NEW watchlist entry)
    try:
        data = await adapter.fetch_product_by_url(url)
    except StoreDisabledError:
        await message.answer("⏳ Этот магазин скоро появится.")
        return
    except Exception as exc:  # noqa: BLE001 - user-facing error text
        await message.answer(f"❌ Не удалось получить товар: {esc(exc)}")
        return

    store = await session.scalar(select(Store).where(Store.slug == adapter.slug))
    if store is None:
        await message.answer("❌ Магазин ещё не настроен в системе.")
        return
    product = await get_or_create_product(session, store_id=store.id, data=data)
    result = await ingest_product_data(session, product, data, settings)
    await session.commit()

    existing = await session.scalar(
        select(PriceAlert).where(PriceAlert.user_id == user.id, PriceAlert.product_id == product.id)
    )
    if existing is None:
        limits = tier_limits(user_tier(user))
        active_count = await session.scalar(
            select(func.count())
            .select_from(PriceAlert)
            .where(PriceAlert.user_id == user.id, PriceAlert.is_active.is_(True))
        )
        if (active_count or 0) >= limits.max_watchlist_items:
            await message.answer(
                f"🚫 Лимит тарифа достигнут: {limits.max_watchlist_items} товар(ов). "
                "Удалите товар или обновите тариф в разделе «Тарифы».",
                reply_markup=main_menu_kb(),
            )
            return

    await state.set_state(AddProduct.choosing_target)
    await state.update_data(product_id=product.id)
    await message.answer(
        format_product_preview(
            title=product.title,
            store_name=store.name,
            url=product.url,
            current_price=float(data.price),
            median_price=result.discount.median_price,
            discount_pct=result.discount.discount_pct if result.discount.is_real_discount else None,
            in_stock=data.in_stock,
        ),
        reply_markup=target_choice_kb(product.id),
    )


@router.callback_query(WatchCallback.filter(F.action == "target"))
async def watch_choose_target(
    callback: CallbackQuery,
    callback_data: WatchCallback,
    session: AsyncSession,
    state: FSMContext,
) -> None:
    assert callback.from_user is not None
    if callback_data.arg == "custom":
        await state.set_state(AddProduct.waiting_custom_price)
        await state.update_data(product_id=callback_data.product_id)
        await callback.message.answer("💸 Укажите целевую цену в BYN (например, 899.99):")
        await callback.answer()
        return
    user, _ = await ensure_user(session, callback.from_user)
    await _save_alert(session, user.id, callback_data.product_id, _target_from_code(callback_data.arg))
    await session.commit()
    await state.clear()
    await callback.message.answer(
        "✅ Отслеживание включено! Уведомим, когда цена достигнет цели.", reply_markup=main_menu_kb()
    )
    await callback.answer()


@router.message(AddProduct.waiting_custom_price, F.text)
async def watch_custom_price(message: Message, session: AsyncSession, state: FSMContext) -> None:
    assert message.from_user is not None and message.text
    raw = message.text.replace(",", ".").replace(" ", "").replace("BYN", "").replace("руб.", "").strip()
    try:
        price = Decimal(raw)
        if price <= 0:
            raise InvalidOperation
    except (InvalidOperation, ValueError):
        await message.answer("❌ Нужна положительная цена, например 899.99")
        return
    data = await state.get_data()
    product_id = data.get("product_id")
    if not product_id:
        await state.clear()
        await message.answer("Сессия устарела, начните с «Добавить товар».", reply_markup=main_menu_kb())
        return
    user, _ = await ensure_user(session, message.from_user)
    await _save_alert(
        session,
        user.id,
        int(product_id),
        {"target_price": price, "target_discount_pct": None, "notify_on_stock": False},
    )
    await session.commit()
    await state.clear()
    await message.answer(f"✅ Уведомим при цене ≤ {fmt_byn(float(price))}.", reply_markup=main_menu_kb())


async def _save_alert(session: AsyncSession, user_id: int, product_id: int, target: dict) -> PriceAlert:
    alert = await session.scalar(
        select(PriceAlert).where(PriceAlert.user_id == user_id, PriceAlert.product_id == product_id)
    )
    if alert is None:
        alert = PriceAlert(user_id=user_id, product_id=product_id, **target)
        session.add(alert)
    else:
        for key, value in target.items():
            setattr(alert, key, value)
        alert.is_active = True
    await session.flush()
    return alert


@router.callback_query(MenuCallback.filter(F.action == "watch_list"))
async def watch_list(callback: CallbackQuery, session: AsyncSession) -> None:
    assert callback.from_user is not None
    user, _ = await ensure_user(session, callback.from_user)
    await session.commit()
    alerts = (
        await session.scalars(
            select(PriceAlert)
            .where(PriceAlert.user_id == user.id)
            .options(selectinload(PriceAlert.product))
            .order_by(PriceAlert.created_at.desc())
        )
    ).all()
    if not alerts:
        await callback.message.answer(
            "📋 Список пуст. Добавьте товар по ссылке ➕", reply_markup=main_menu_kb()
        )
        await callback.answer()
        return
    await callback.message.answer(f"📋 Ваши товары: {len(alerts)}")
    for alert in alerts:
        p: Product = alert.product
        target_bits = []
        if alert.target_price is not None:
            target_bits.append(f"цена ≤ {fmt_byn(float(alert.target_price))}")
        if alert.target_discount_pct is not None:
            target_bits.append(f"скидка ≥ {alert.target_discount_pct}%")
        if alert.notify_on_stock:
            target_bits.append("появление в наличии")
        if not target_bits:
            target_bits.append("любое снижение")
        text = (
            f"<b>{esc(p.title)}</b>\n"
            f"💰 {fmt_byn(float(p.current_price)) if p.current_price else '—'}"
            f"{' · нет в наличии' if not p.in_stock else ''}\n"
            f"🎯 {' · '.join(target_bits)}\n"
            f'<a href="{esc(p.url)}">Товар</a>'
        )
        await callback.message.answer(text, reply_markup=watchlist_item_kb(p.id, is_active=alert.is_active))
    await callback.answer()


@router.callback_query(WatchCallback.filter(F.action.in_({"toggle", "delete"})))
async def watch_toggle_delete(
    callback: CallbackQuery, callback_data: WatchCallback, session: AsyncSession
) -> None:
    assert callback.from_user is not None
    user, _ = await ensure_user(session, callback.from_user)
    alert = await session.scalar(
        select(PriceAlert).where(
            PriceAlert.user_id == user.id, PriceAlert.product_id == callback_data.product_id
        )
    )
    if alert is None:
        await callback.answer("Товар уже удалён", show_alert=True)
        return
    if callback_data.action == "delete":
        await session.delete(alert)
        await session.commit()
        await callback.answer("🗑 Удалено")
        await callback.message.answer("Товар удалён из отслеживания.", reply_markup=main_menu_kb())
    else:
        alert.is_active = not alert.is_active
        await session.commit()
        await callback.answer("▶️ Включено" if alert.is_active else "⏸ Выключено")
