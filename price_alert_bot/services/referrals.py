"""Referral bonuses: +N days of the referrer's current (or Premium) tier
for every invited friend, capped by ``REFERRAL_BONUS_LIMIT``."""

from __future__ import annotations


from sqlalchemy.ext.asyncio import AsyncSession

from price_alert_bot.config import Settings
from price_alert_bot.db.models import User
from price_alert_bot.domain.tiers import Tier, effective_tier
from price_alert_bot.services.billing import extended_expiry


async def grant_referral_bonus(session: AsyncSession, referrer: User, settings: Settings) -> int:
    """Grant one bonus. Returns days granted (0 when the cap is reached)."""
    if (referrer.referral_bonus_days_used or 0) >= settings.referral_bonus_limit:
        return 0
    tier = effective_tier(referrer.tier, referrer.subscription_expires_at)
    if tier is Tier.FREE:
        # Promote free referrers to Premium for the bonus period so the
        # reward is actually usable; they keep it until expiry.
        referrer.tier = Tier.PREMIUM.value
    referrer.subscription_expires_at = extended_expiry(
        referrer.subscription_expires_at, settings.referral_bonus_days
    )
    referrer.referral_bonus_days_used = (referrer.referral_bonus_days_used or 0) + 1
    await session.flush()
    return settings.referral_bonus_days


def referral_link(bot_username: str, telegram_id: int) -> str:
    return f"https://t.me/{bot_username.lstrip('@')}?start={telegram_id}"
