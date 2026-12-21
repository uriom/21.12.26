"""/start (incl. referral deep-link), /help, main-menu navigation."""

from __future__ import annotations

from aiogram import F, Router
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from sqlalchemy.ext.asyncio import AsyncSession

from price_alert_bot.bot.callbacks import MenuCallback
from price_alert_bot.bot.format import esc
from price_alert_bot.bot.handlers.common import ensure_user, user_tier
from price_alert_bot.bot.keyboards import main_menu_kb, tariffs_kb
from price_alert_bot.config import Settings
from price_alert_bot.db.models import User
from price_alert_bot.domain.tiers import TIERS
from price_alert_bot.services.referrals import grant_referral_bonus, referral_link

router = Router(name="start")


def tariff_text() -> str:
    lines = ["💳 <b>Тарифы (BYN)</b>", ""]
    for tier in ("free", "premium", "pro"):
        limits = TIERS[tier]
        price = "бесплатно" if limits.price_byn_30d == 0 else f"{limits.price_byn_30d} BYN / 30 дн."
        lines += [
            f"<b>{tier.upper()}</b> — {price}",
            f"• товаров по ссылке: до {limits.max_watchlist_items}",
            f"• подписок-фильтров: до {limits.max_filter_subscriptions}",
            f"• история цен: {'вся' if limits.unlimited_history else str(limits.history_days) + ' дн.'}",
            f"• задержка уведомлений: {limits.notification_delay_minutes} мин",
            f"• ценовые аномалии: {'да 🚨' if limits.anomalies_access else 'нет'}",
            "",
        ]
    return "\n".join(lines)


HOME_TEXT = (
    "👋 <b>Price Alert BY</b> — реальные скидки магазинов Беларуси.\n\n"
    "Мы не верим зачёркнутым ценам: обычная цена — это <b>медиана за 30 дней</b> "
    "по нашей истории цен. Уведомляем только о настоящих скидках, "
    "исторических минимумах и ценовых аномалиях.\n\n"
    "➕ Пришлите ссылку на товар — начнём отслеживать.\n"
    "🎯 Или создайте подписку на категорию/ключевые слова."
)


@router.message(CommandStart())
async def cmd_start(message: Message, session: AsyncSession, settings: Settings, state: FSMContext) -> None:
    await state.clear()
    assert message.from_user is not None
    referral_id: int | None = None
    if message.text and len(message.text.split()) > 1:
        raw = message.text.split(maxsplit=1)[1].strip()
        if raw.lstrip("-").isdigit():
            referral_id = int(raw)
    user, created = await ensure_user(session, message.from_user, referral_telegram_id=referral_id)
    if created and referral_id and user.referred_by:
        referrer = await session.get(User, user.referred_by)
        if referrer is not None:
            await grant_referral_bonus(session, referrer, settings)
    await session.commit()
    await message.answer(HOME_TEXT, reply_markup=main_menu_kb())


@router.message(Command("help"))
async def cmd_help(message: Message) -> None:
    await message.answer(
        "Команды:\n"
        "/start — меню\n"
        "/mytariff — текущий тариф\n"
        "Отправьте ссылку на товар из DNS / 21vek / 5element / Onliner — "
        "бот покажет цену и предложит цель снижения.\n\n"
        "Поддерживаемые магазины: dns-shop.by, 21vek.by, 5element.by, "
        "catalog.onliner.by. Скоро: sila.by, amd.by, newton.by, 7745.by, "
        "emall.by, goldapple.by, oz.by, oma.by.",
        reply_markup=main_menu_kb(),
    )


@router.message(Command("mytariff"))
async def cmd_my_tariff(message: Message, session: AsyncSession) -> None:
    assert message.from_user is not None
    user, _ = await ensure_user(session, message.from_user)
    await session.commit()
    tier = user_tier(user)
    exp = user.subscription_expires_at.strftime("%d.%m.%Y") if user.subscription_expires_at else "—"
    await message.answer(f"Ваш тариф: <b>{esc(tier.value.upper())}</b>\nДействует до: {exp}")


@router.callback_query(MenuCallback.filter(F.action == "home"))
async def menu_home(callback: CallbackQuery, state: FSMContext, settings: Settings) -> None:
    await state.clear()
    await callback.message.answer(HOME_TEXT, reply_markup=main_menu_kb())  # type: ignore[union-attr]
    await callback.answer()


@router.callback_query(MenuCallback.filter(F.action == "tariffs"))
async def menu_tariffs(callback: CallbackQuery) -> None:
    await callback.message.answer(tariff_text(), reply_markup=tariffs_kb())  # type: ignore[union-attr]
    await callback.answer()


@router.callback_query(MenuCallback.filter(F.action == "referral"))
async def menu_referral(callback: CallbackQuery, session: AsyncSession, settings: Settings) -> None:
    assert callback.from_user is not None
    user, _ = await ensure_user(session, callback.from_user)
    await session.commit()
    link = referral_link(settings.bot_username, user.telegram_id)
    used = user.referral_bonus_days_used or 0
    await callback.message.answer(  # type: ignore[union-attr]
        f"👥 Приглашайте друзей и получайте <b>+{settings.referral_bonus_days} дн.</b> "
        f"подписки за каждого (до {settings.referral_bonus_limit}).\n\n"
        f"Использовано бонусов: {used}/{settings.referral_bonus_limit}\n"
        f"<code>{esc(link)}</code>"
    )
    await callback.answer()
