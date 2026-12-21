"""User settings screen."""

from __future__ import annotations

from aiogram import F, Router
from aiogram.types import CallbackQuery
from sqlalchemy.ext.asyncio import AsyncSession

from price_alert_bot.bot.callbacks import MenuCallback, SettingsCallback
from price_alert_bot.bot.handlers.common import ensure_user, user_tier
from price_alert_bot.bot.keyboards import settings_kb
from price_alert_bot.domain.tiers import tier_limits

router = Router(name="settings")


def _text(user, limits) -> str:
    tier = user_tier(user).value.upper()
    exp = user.subscription_expires_at.strftime("%d.%m.%Y") if user.subscription_expires_at else "—"
    return (
        f"⚙️ <b>Настройки</b>\n\n"
        f"Тариф: <b>{tier}</b> (до {exp})\n"
        f"Задержка уведомлений: {limits.notification_delay_minutes} мин\n"
        f"Товары по ссылке: до {limits.max_watchlist_items}\n"
        f"Подписки-фильтры: до {limits.max_filter_subscriptions}\n"
    )


@router.callback_query(MenuCallback.filter(F.action == "settings"))
async def show_settings(callback: CallbackQuery, session: AsyncSession) -> None:
    assert callback.from_user is not None
    user, _ = await ensure_user(session, callback.from_user)
    await session.commit()
    muted = bool((user.settings_json or {}).get("notifications_muted"))
    await callback.message.answer(
        _text(user, tier_limits(user_tier(user))), reply_markup=settings_kb(muted=muted)
    )  # type: ignore[union-attr]
    await callback.answer()


@router.callback_query(SettingsCallback.filter(F.action == "toggle_mute"))
async def toggle_mute(callback: CallbackQuery, session: AsyncSession) -> None:
    assert callback.from_user is not None
    user, _ = await ensure_user(session, callback.from_user)
    settings_json = dict(user.settings_json or {})
    muted = not bool(settings_json.get("notifications_muted"))
    settings_json["notifications_muted"] = muted
    user.settings_json = settings_json
    await session.commit()
    await callback.message.edit_text(
        _text(user, tier_limits(user_tier(user))), reply_markup=settings_kb(muted=muted)
    )  # type: ignore[union-attr]
    await callback.answer("🔕 Уведомления выключены" if muted else "🔔 Уведомления включены")
