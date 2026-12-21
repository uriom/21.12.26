"""Shared handler helpers: user provisioning + tier display."""

from __future__ import annotations

from aiogram.types import User as TelegramUser
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from price_alert_bot.db.models import User
from price_alert_bot.domain.tiers import Tier, effective_tier


async def ensure_user(
    session: AsyncSession,
    telegram_user: TelegramUser,
    *,
    referral_telegram_id: int | None = None,
) -> tuple[User, bool]:
    """Get or create the DB user. Returns (user, created).

    Referral bonus is granted by the /start handler (it needs settings +
    commit control); here we only link ``referred_by``.
    """
    user = await session.scalar(select(User).where(User.telegram_id == telegram_user.id))
    if user is not None:
        if telegram_user.username and user.username != telegram_user.username:
            user.username = telegram_user.username
        return user, False
    user = User(
        telegram_id=telegram_user.id,
        username=telegram_user.username,
        tier=Tier.FREE.value,
        settings_json={},
    )
    session.add(user)
    await session.flush()
    if referral_telegram_id and referral_telegram_id != telegram_user.id:
        referrer = await session.scalar(select(User).where(User.telegram_id == referral_telegram_id))
        if referrer is not None:
            user.referred_by = referrer.id
            await session.flush()
    return user, True


def user_tier(user: User) -> Tier:
    return effective_tier(user.tier, user.subscription_expires_at)
