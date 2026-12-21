"""Core pricing analytics — pure functions, no DB / network.

Real discount = deviation from the MEDIAN price over the previous
``median_window_days`` (default 30), computed from daily snapshots that
exclude the current price. The store's struck-through price is never
trusted except as display data (``old_store_price``).
"""

from __future__ import annotations

import statistics
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Iterable, Sequence


@dataclass(frozen=True)
class PricePoint:
    recorded_at: datetime
    price: Decimal | float
    in_stock: bool = True

    @property
    def price_float(self) -> float:
        return float(self.price)


@dataclass(frozen=True)
class DiscountResult:
    current_price: float
    regular_price: float | None  # median-30d, None without enough history
    discount_pct: float  # 0.0 when not computable / price rose
    saving_byn: float
    is_real_discount: bool  # >= min_history_days AND discount >= min pct
    is_historical_min: bool
    is_anomaly: bool
    history_days: int  # distinct valid days in the median window
    min_price: float | None
    max_price: float | None
    median_price: float | None


def _as_aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)


def daily_history(points: Iterable[PricePoint]) -> list[PricePoint]:
    """Collapse to at most one point per calendar day (last one wins).

    This is the de-duplication rule that protects the median from intra-day
    re-check bursts. Valid = price > 0 and in stock.
    """
    by_day: dict[object, PricePoint] = {}
    for p in points:
        if p.price_float <= 0 or not p.in_stock:
            continue
        by_day[_as_aware(p.recorded_at).date()] = p
    return [by_day[d] for d in sorted(by_day)]


def median(values: Sequence[float]) -> float | None:
    vals = [v for v in values if v > 0]
    return float(statistics.median(vals)) if vals else None


def history_stats(
    points: Iterable[PricePoint], days: int, now: datetime | None = None
) -> tuple[float | None, float | None, float | None]:
    """(min, median, max) over the last ``days`` days, daily-deduplicated."""
    now = _as_aware(now or datetime.now(timezone.utc))
    since = now - timedelta(days=days)
    daily = [p for p in daily_history(points) if _as_aware(p.recorded_at) >= since]
    prices = [p.price_float for p in daily]
    if not prices:
        return None, None, None
    return min(prices), median(prices), max(prices)


def calculate_discount(
    history: Iterable[PricePoint],
    current_price: Decimal | float,
    *,
    now: datetime | None = None,
    median_window_days: int = 30,
    min_history_days: int = 7,
    real_discount_min_pct: float = 5.0,
    anomaly_discount_pct: float = 40.0,
    in_stock: bool = True,
) -> DiscountResult:
    """Compute the real discount of ``current_price`` vs. historical median.

    ``history`` must contain snapshots taken BEFORE the current check
    (the pricing service computes first, then inserts today's snapshot),
    which is how the current price is excluded from its own median.
    """
    now = _as_aware(now or datetime.now(timezone.utc))
    current = float(current_price)
    daily_all = daily_history(history)

    # 90-day stats (informational; window configurable by caller via history slice)
    stats_points = [p for p in daily_all if _as_aware(p.recorded_at) >= now - timedelta(days=90)]
    min_price = min((p.price_float for p in stats_points), default=None)
    max_price = max((p.price_float for p in stats_points), default=None)

    # Contract: `history` contains snapshots taken BEFORE the current check
    # (pricing service computes first, inserts today's snapshot afterwards),
    # so the current price is excluded from its own median even if a test
    # stamps the newest snapshot with exactly `now`.
    window = [
        p for p in daily_all if now - timedelta(days=median_window_days) <= _as_aware(p.recorded_at) <= now
    ]
    med = median([p.price_float for p in window]) if len(window) >= 1 else None
    history_days = len(window)

    if med is None or med <= 0 or current <= 0:
        return DiscountResult(
            current_price=current,
            regular_price=None,
            discount_pct=0.0,
            saving_byn=0.0,
            is_real_discount=False,
            is_historical_min=False,
            is_anomaly=False,
            history_days=history_days,
            min_price=min_price,
            max_price=max_price,
            median_price=med,
        )

    discount_pct = max(0.0, (med - current) / med * 100.0)
    saving = max(0.0, med - current)
    has_enough_history = history_days >= min_history_days
    all_known_prices = [p.price_float for p in daily_all]
    is_hist_min = current > 0 and (not all_known_prices or current <= min(all_known_prices))
    # A price equal to a previous low is "historical min" only with real history.
    if history_days < min_history_days:
        is_hist_min = False

    is_real = bool(in_stock and has_enough_history and discount_pct >= real_discount_min_pct)
    is_anomaly = bool(in_stock and has_enough_history and discount_pct >= anomaly_discount_pct)

    return DiscountResult(
        current_price=current,
        regular_price=med,
        discount_pct=round(discount_pct, 2),
        saving_byn=round(saving, 2),
        is_real_discount=is_real,
        is_historical_min=is_hist_min and current < med,
        is_anomaly=is_anomaly,
        history_days=history_days,
        min_price=min_price,
        max_price=max_price,
        median_price=med,
    )


def should_notify(
    *,
    last_notified_price: float | None,
    last_notified_at: datetime | None,
    new_price: float,
    now: datetime | None = None,
    cooldown_hours: int = 36,
    min_redrop_pct: float = 4.0,
) -> bool:
    """Anti-spam rule: suppress repeats within the cooldown unless the price
    dropped a further ``min_redrop_pct`` below the last notified price."""
    if last_notified_price is None or last_notified_at is None:
        return True
    now = _as_aware(now or datetime.now(timezone.utc))
    last_at = _as_aware(last_notified_at)
    if now - last_at >= timedelta(hours=cooldown_hours):
        return True
    if last_notified_price <= 0:
        return True
    drop_pct = (float(last_notified_price) - float(new_price)) / float(last_notified_price) * 100.0
    return drop_pct >= min_redrop_pct


@dataclass(frozen=True)
class AlertTarget:
    target_price: float | None = None
    target_discount_pct: float | None = None
    notify_on_stock: bool = False


def evaluate_price_alert(
    target: AlertTarget,
    *,
    current_price: float | None,
    discount_pct: float | None,
    in_stock: bool,
    was_in_stock: bool | None,
) -> tuple[bool, str | None]:
    """Watchlist trigger check. Returns (triggered, reason_key).

    Modes (user picks one in the bot):
    * custom price   -> current_price <= target_price
    * -X % discount  -> discount_pct >= target_discount_pct (real, median based)
    * any drop       -> both targets None -> any price below the
                        last observed price is handled by the caller via
                        ``current_price`` vs previous snapshot; here: any
                        positive real discount counts.
    * back in stock  -> notify_on_stock and transition out->in
    """
    if target.notify_on_stock and in_stock and was_in_stock is False:
        return True, "back_in_stock"
    if not in_stock or current_price is None or current_price <= 0:
        return False, None
    if target.target_price is not None:
        return (current_price <= target.target_price), (
            "target_price" if current_price <= target.target_price else None
        )
    if target.target_discount_pct is not None:
        if discount_pct is not None and discount_pct >= target.target_discount_pct:
            return True, "target_discount"
        return False, None
    if target.notify_on_stock:
        return False, None  # stock-only mode: no price trigger
    # "Любое снижение": caller passes the real discount; any positive real
    # discount (>=1%) triggers, refined by anti-spam cooldown upstream.
    if discount_pct is not None and discount_pct >= 1.0:
        return True, "any_drop"
    return False, None
