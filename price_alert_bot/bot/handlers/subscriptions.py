"""Filter subscriptions: FSM builder + list/toggle/delete."""

from __future__ import annotations

from decimal import Decimal, InvalidOperation

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from price_alert_bot.bot.callbacks import MenuCallback, SubCallback
from price_alert_bot.bot.format import esc, fmt_byn
from price_alert_bot.bot.handlers.common import ensure_user, user_tier
from price_alert_bot.bot.keyboards import (
    back_to_menu_kb,
    discount_choice_kb,
    flags_kb,
    main_menu_kb,
    saving_choice_kb,
    skip_text_kb,
    stores_multiselect_kb,
    subscription_item_kb,
)
from price_alert_bot.bot.states import CreateSubscription
from price_alert_bot.db.models import FilterSubscription, Store
from price_alert_bot.domain.tiers import tier_limits

router = Router(name="subscriptions")


async def _active_stores(session: AsyncSession) -> list[Store]:
    return list(
        (await session.scalars(select(Store).where(Store.is_active.is_(True)).order_by(Store.name))).all()
    )


def _summary(data: dict) -> str:
    stores = data.get("store_ids") or []
    lines = [
        f"🏪 Магазины: {'все активные' if not stores else str(len(stores)) + ' выбр.'}",
        f"🔑 Включая слова: {', '.join(data.get('keywords_include') or []) or '—'}",
        f"🚫 Исключая слова: {', '.join(data.get('keywords_exclude') or []) or '—'}",
    ]
    if data.get("min_price") or data.get("max_price"):
        lines.append(f"💸 Диапазон цен: {fmt_byn(data.get('min_price'))} – {fmt_byn(data.get('max_price'))}")
    if data.get("min_discount_pct"):
        lines.append(f"📉 Мин. реальная скидка: {data['min_discount_pct']}%")
    if data.get("min_saving_byn"):
        lines.append(f"💰 Мин. экономия: {fmt_byn(float(data['min_saving_byn']))}")
    lines.append(f"✅ Только в наличии: {'да' if data.get('only_in_stock', True) else 'нет'}")
    lines.append(f"🏆 Только исторический минимум: {'да' if data.get('only_historical_min') else 'нет'}")
    lines.append(f"🚨 Только аномалии: {'да' if data.get('anomalies_only') else 'нет'}")
    return "\n".join(lines)


@router.callback_query(MenuCallback.filter(F.action == "subs_list"))
async def subs_list(callback: CallbackQuery, session: AsyncSession, state: FSMContext) -> None:
    assert callback.from_user is not None
    user, _ = await ensure_user(session, callback.from_user)
    await session.commit()
    subs = list(
        await session.scalars(
            select(FilterSubscription)
            .where(FilterSubscription.user_id == user.id)
            .order_by(FilterSubscription.created_at.desc())
        )
    )
    limits = tier_limits(user_tier(user))
    if not subs:
        await callback.message.answer(
            "🎯 У вас пока нет подписок-фильтров. Создадим первую?", reply_markup=back_to_menu_kb()
        )
    else:
        for sub in subs:
            text = f"<b>{esc(sub.name)}</b> ({'активна' if sub.is_active else 'выкл.'})\n" + _summary(
                {
                    "store_ids": sub.store_ids,
                    "keywords_include": sub.keywords_include,
                    "keywords_exclude": sub.keywords_exclude,
                    "min_price": float(sub.min_price) if sub.min_price else None,
                    "max_price": float(sub.max_price) if sub.max_price else None,
                    "min_discount_pct": float(sub.min_discount_pct) if sub.min_discount_pct else None,
                    "min_saving_byn": float(sub.min_saving_byn) if sub.min_saving_byn else None,
                    "only_in_stock": sub.only_in_stock,
                    "only_historical_min": sub.only_historical_min,
                    "anomalies_only": sub.anomalies_only,
                }
            )
            await callback.message.answer(
                text, reply_markup=subscription_item_kb(sub.id, is_active=sub.is_active)
            )
    # Offer creation (subject to limit, checked again on save)
    active_count = sum(1 for s in subs if s.is_active)
    if active_count < limits.max_filter_subscriptions:
        from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

        kb = InlineKeyboardMarkup(
            inline_keyboard=[
                [InlineKeyboardButton(text="➕ Создать подписку", callback_data=SubCallback(action="create"))]
            ]
        )
        await callback.message.answer(
            f"Активных подписок: {active_count}/"
            f"{limits.max_filter_subscriptions} (тариф {user_tier(user).value})",
            reply_markup=kb,
        )
    else:
        await callback.message.answer(
            f"🚫 Лимит подписок тарифа ({limits.max_filter_subscriptions}) "
            "исчерпан. Обновите тариф в меню «Тарифы».",
            reply_markup=back_to_menu_kb(),
        )
    await state.clear()
    await callback.answer()


@router.callback_query(SubCallback.filter(F.action == "create"))
async def sub_create_start(callback: CallbackQuery, session: AsyncSession, state: FSMContext) -> None:
    stores = await _active_stores(session)
    await state.set_state(CreateSubscription.choosing_stores)
    await state.update_data(store_ids=[], only_in_stock=True, only_historical_min=False, anomalies_only=False)
    await callback.message.answer(
        "Выберите магазины (можно несколько; пустой выбор = все активные):",
        reply_markup=stores_multiselect_kb([(s.id, s.name) for s in stores], set()),
    )
    await callback.answer()


@router.callback_query(SubCallback.filter(F.action == "toggle_store"))
async def sub_toggle_store(
    callback: CallbackQuery, callback_data: SubCallback, state: FSMContext, session: AsyncSession
) -> None:
    data = await state.get_data()
    selected = set(data.get("store_ids") or [])
    store_id = int(callback_data.arg)
    selected.symmetric_difference_update({store_id})
    await state.update_data(store_ids=sorted(selected))
    stores = await _active_stores(session)
    await callback.message.edit_reply_markup(
        reply_markup=stores_multiselect_kb([(s.id, s.name) for s in stores], selected)
    )
    await callback.answer()


@router.callback_query(SubCallback.filter(F.action == "back"))
async def sub_cancel(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await callback.message.answer("Создание подписки отменено.", reply_markup=main_menu_kb())
    await callback.answer()


@router.callback_query(
    CreateSubscription.choosing_stores, SubCallback.filter((F.action == "discount") & (F.arg == "next"))
)
async def sub_after_stores(callback: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(CreateSubscription.waiting_keywords_include)
    await callback.message.answer(
        "🔑 Ключевые слова (через запятую) — товар должен содержать хотя бы одно. Или пропустите:",
        reply_markup=skip_text_kb(),
    )
    await callback.answer()


@router.message(CreateSubscription.waiting_keywords_include, F.text)
async def sub_keywords_include(message: Message, state: FSMContext) -> None:
    assert message.text
    kws = [k.strip() for k in message.text.split(",") if k.strip()][:10]
    await state.update_data(keywords_include=kws)
    await state.set_state(CreateSubscription.waiting_keywords_exclude)
    await message.answer("🚫 Исключающие слова (через запятую) или пропустите:", reply_markup=skip_text_kb())


@router.message(CreateSubscription.waiting_keywords_exclude, F.text)
async def sub_keywords_exclude(message: Message, state: FSMContext) -> None:
    assert message.text
    kws = [k.strip() for k in message.text.split(",") if k.strip()][:10]
    await state.update_data(keywords_exclude=kws)
    await state.set_state(CreateSubscription.waiting_price_range)
    await message.answer("💸 Диапазон цен в BYN: «100-500» или пропустите:", reply_markup=skip_text_kb())


@router.message(CreateSubscription.waiting_price_range, F.text)
async def sub_price_range(message: Message, state: FSMContext) -> None:
    assert message.text
    parts = message.text.replace(" ", "").split("-")
    try:
        lo = Decimal(parts[0]) if parts and parts[0] else None
        hi = Decimal(parts[1]) if len(parts) > 1 and parts[1] else None
        if (lo is not None and lo <= 0) or (hi is not None and hi <= 0) or (lo and hi and lo > hi):
            raise InvalidOperation
    except (InvalidOperation, ValueError):
        await message.answer("❌ Формат: 100-500")
        return
    await state.update_data(min_price=str(lo) if lo else None, max_price=str(hi) if hi else None)
    await state.set_state(CreateSubscription.choosing_discount)
    await message.answer(
        "📉 Минимальная реальная скидка (от медианы 30 дн.):", reply_markup=discount_choice_kb()
    )


@router.callback_query(SubCallback.filter((F.action == "discount") & (F.arg == "skip")))
async def sub_skip_text_step(callback: CallbackQuery, state: FSMContext) -> None:
    current = await state.get_state()
    if current == CreateSubscription.waiting_keywords_include.state:
        await state.update_data(keywords_include=[])
        await state.set_state(CreateSubscription.waiting_keywords_exclude)
        await callback.message.answer(
            "🚫 Исключающие слова (через запятую) или пропустите:", reply_markup=skip_text_kb()
        )
    elif current == CreateSubscription.waiting_keywords_exclude.state:
        await state.update_data(keywords_exclude=[])
        await state.set_state(CreateSubscription.waiting_price_range)
        await callback.message.answer(
            "💸 Диапазон цен в BYN: «100-500» или пропустите:", reply_markup=skip_text_kb()
        )
    elif current == CreateSubscription.waiting_price_range.state:
        await state.update_data(min_price=None, max_price=None)
        await state.set_state(CreateSubscription.choosing_discount)
        await callback.message.answer(
            "📉 Минимальная реальная скидка (от медианы 30 дн.):", reply_markup=discount_choice_kb()
        )
    await callback.answer()


@router.callback_query(CreateSubscription.choosing_discount, SubCallback.filter(F.action == "discount"))
async def sub_discount_chosen(
    callback: CallbackQuery, callback_data: SubCallback, state: FSMContext, session: AsyncSession
) -> None:
    assert callback.from_user is not None
    pct = Decimal(callback_data.arg) if callback_data.arg.replace(".", "").isdigit() else Decimal("0")
    await state.update_data(min_discount_pct=str(pct) if pct else None)
    await state.set_state(CreateSubscription.choosing_saving)
    user, _ = await ensure_user(session, callback.from_user)
    await session.commit()
    has_access = tier_limits(user_tier(user)).min_saving_filter
    await callback.message.answer(
        "💰 Минимальная экономия в BYN:" if has_access else "💰 Минимальная экономия доступна в Premium/PRO:",
        reply_markup=saving_choice_kb(has_access),
    )
    await callback.answer()


@router.callback_query(
    CreateSubscription.choosing_saving,
    SubCallback.filter((F.action == "discount") & (F.arg.startswith("saving:"))),
)
async def sub_saving_chosen(callback: CallbackQuery, callback_data: SubCallback, state: FSMContext) -> None:
    value = callback_data.arg.split(":", 1)[1]
    await state.update_data(min_saving_byn=value if value != "0" else None)
    await state.set_state(CreateSubscription.choosing_flags)
    data = await state.get_data()
    await callback.message.answer(
        "Настройте флаги и сохраните:\n\n" + _summary(data),
        reply_markup=flags_kb(data),
    )
    await callback.answer()


@router.callback_query(CreateSubscription.choosing_flags, SubCallback.filter(F.action == "toggle_flag"))
async def sub_toggle_flag(callback: CallbackQuery, callback_data: SubCallback, state: FSMContext) -> None:
    data = await state.get_data()
    flags = {
        "only_in_stock": data.get("only_in_stock", True),
        "only_historical_min": data.get("only_historical_min", False),
        "anomalies_only": data.get("anomalies_only", False),
    }
    key = callback_data.arg
    flags[key] = not bool(flags.get(key))
    await state.update_data(**flags)
    merged = {**data, **flags}
    await callback.message.edit_text(
        "Настройте флаги и сохраните:\n\n" + _summary(merged), reply_markup=flags_kb(merged)
    )
    await callback.answer()


@router.callback_query(
    CreateSubscription.choosing_flags, SubCallback.filter((F.action == "discount") & (F.arg == "save"))
)
async def sub_save(callback: CallbackQuery, session: AsyncSession, state: FSMContext) -> None:
    assert callback.from_user is not None
    user, _ = await ensure_user(session, callback.from_user)
    limits = tier_limits(user_tier(user))
    active_count = await session.scalar(
        select(func.count())
        .select_from(FilterSubscription)
        .where(FilterSubscription.user_id == user.id, FilterSubscription.is_active.is_(True))
    )
    if (active_count or 0) >= limits.max_filter_subscriptions:
        await callback.answer(
            f"Лимит тарифа: {limits.max_filter_subscriptions} подписок. Обновите тариф.", show_alert=True
        )
        return
    data = await state.get_data()
    anomalies_only = bool(data.get("anomalies_only"))
    if anomalies_only and not limits.anomalies_access:
        await callback.answer(
            "🚨 Аномалии доступны в Premium/PRO. Сохранено без этого флага.", show_alert=True
        )
        anomalies_only = False
    sub = FilterSubscription(
        user_id=user.id,
        name=f"Подписка {(active_count or 0) + 1}",
        store_ids=data.get("store_ids") or [],
        category_ids=data.get("category_ids") or [],
        keywords_include=data.get("keywords_include") or [],
        keywords_exclude=data.get("keywords_exclude") or [],
        min_price=Decimal(data["min_price"]) if data.get("min_price") else None,
        max_price=Decimal(data["max_price"]) if data.get("max_price") else None,
        min_discount_pct=Decimal(data["min_discount_pct"]) if data.get("min_discount_pct") else None,
        min_saving_byn=Decimal(data["min_saving_byn"])
        if (data.get("min_saving_byn") and limits.min_saving_filter)
        else None,
        only_in_stock=bool(data.get("only_in_stock", True)),
        only_historical_min=bool(data.get("only_historical_min", False)),
        anomalies_only=anomalies_only,
        is_active=True,
    )
    session.add(sub)
    await session.commit()
    await state.clear()
    await callback.message.answer(
        "✅ Подписка сохранена! Будем присылать реальные скидки по фильтру.", reply_markup=main_menu_kb()
    )
    await callback.answer()


@router.callback_query(SubCallback.filter(F.action.in_({"activate", "delete"})))
async def sub_activate_delete(
    callback: CallbackQuery, callback_data: SubCallback, session: AsyncSession
) -> None:
    assert callback.from_user is not None
    user, _ = await ensure_user(session, callback.from_user)
    sub = await session.scalar(
        select(FilterSubscription).where(
            FilterSubscription.id == callback_data.sub_id, FilterSubscription.user_id == user.id
        )
    )
    if sub is None:
        await callback.answer("Подписка не найдена", show_alert=True)
        return
    if callback_data.action == "delete":
        await session.delete(sub)
        await session.commit()
        await callback.answer("🗑 Удалено")
    else:
        sub.is_active = not sub.is_active
        await session.commit()
        await callback.answer("▶️ Включено" if sub.is_active else "⏸ Выключено")
