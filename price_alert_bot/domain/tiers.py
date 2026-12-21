"""Freemium tiers: the single source of truth for limits.

Bot handlers, workers and the API all ask this module — never hard-code
limits in handlers.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from enum import StrEnum


class Tier(StrEnum):
    FREE = "free"
    PREMIUM = "premium"
    PRO = "pro"


@dataclass(frozen=True)
class TierLimits:
    tier: Tier
    max_watchlist_items: int
    max_filter_subscriptions: int
    history_days: int  # chart / stats window exposed to the user
    notification_delay_minutes: int
    anomalies_access: bool
    min_saving_filter: bool  # "минимальная экономия, BYN" filter availability
    instant_notifications: bool
    price_byn_30d: int  # display price for a 30-day plan, BYN (Stars converted by bot)

    @property
    def unlimited_history(self) -> bool:
        return self.history_days >= 3650


TIERS: dict[str, TierLimits] = {
    Tier.FREE.value: TierLimits(
        tier=Tier.FREE,
        max_watchlist_items=3,
        max_filter_subscriptions=1,
        history_days=7,
        notification_delay_minutes=60,
        anomalies_access=False,
        min_saving_filter=False,
        instant_notifications=False,
        price_byn_30d=0,
    ),
    Tier.PREMIUM.value: TierLimits(
        tier=Tier.PREMIUM,
        max_watchlist_items=50,
        max_filter_subscriptions=15,
        history_days=90,
        notification_delay_minutes=5,
        anomalies_access=True,
        min_saving_filter=True,
        instant_notifications=False,
        price_byn_30d=12,
    ),
    Tier.PRO.value: TierLimits(
        tier=Tier.PRO,
        max_watchlist_items=300,
        max_filter_subscriptions=100,
        history_days=3650,  # effective "вся история"
        notification_delay_minutes=0,
        anomalies_access=True,
        min_saving_filter=True,
        instant_notifications=True,
        price_byn_30d=25,
    ),
}


def tier_limits(tier: str | Tier | None) -> TierLimits:
    key = str(tier.value if isinstance(tier, Tier) else (tier or Tier.FREE.value)).lower()
    return TIERS.get(key, TIERS[Tier.FREE.value])


def effective_tier(
    stored_tier: str | Tier | None,
    subscription_expires_at: datetime | None,
    now: datetime | None = None,
) -> Tier:
    """Downgrade to FREE when the paid period has expired."""
    tier = (
        Tier(str(stored_tier).lower()) if str(stored_tier).lower() in Tier.__members__.values() else Tier.FREE
    )
    # StrEnum membership check above is value-based; fall back safely:
    try:
        tier = Tier(
            str(stored_tier.value if isinstance(stored_tier, Tier) else stored_tier or "free").lower()
        )
    except ValueError:
        tier = Tier.FREE
    if tier is Tier.FREE:
        return Tier.FREE
    if subscription_expires_at is None:
        return tier  # manual/admin-granted without expiry
    now = now or datetime.now(timezone.utc)
    exp = subscription_expires_at
    if exp.tzinfo is None:
        exp = exp.replace(tzinfo=timezone.utc)
    return tier if exp > now else Tier.FREE
