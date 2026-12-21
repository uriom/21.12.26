from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from price_alert_bot.domain.discount import (
    AlertTarget,
    PricePoint,
    calculate_discount,
    evaluate_price_alert,
    should_notify,
)

NOW = datetime(2026, 12, 21, 12, 0, tzinfo=timezone.utc)


def daily_points(prices: list[float], *, end_offset_days: int = 1, in_stock: bool = True) -> list[PricePoint]:
    """Points on consecutive days ending `end_offset_days` before NOW."""
    start = NOW - timedelta(days=end_offset_days + len(prices) - 1)
    return [PricePoint(start + timedelta(days=i), p, in_stock) for i, p in enumerate(prices)]


class TestCalculateDiscount:
    def test_real_discount_vs_median(self):
        # 30 daily points around 1000 BYN, current price 800 -> -20% vs median
        prices = [1000.0] * 14 + [1020.0] * 7 + [980.0] * 9
        result = calculate_discount(daily_points(prices), 800.0, now=NOW)
        assert result.median_price == pytest.approx(1000.0)
        assert result.discount_pct == pytest.approx(20.0)
        assert result.saving_byn == pytest.approx(200.0)
        assert result.is_real_discount is True
        assert result.is_historical_min is True
        assert result.is_anomaly is False

    def test_insufficient_history_is_not_real_even_with_big_drop(self):
        result = calculate_discount(daily_points([1000.0] * 3), 500.0, now=NOW)
        assert result.discount_pct == pytest.approx(50.0)  # computable...
        assert result.is_real_discount is False  # ...but <7 days of history
        assert result.is_anomaly is False
        assert result.is_historical_min is False

    def test_anomaly_at_40_pct(self):
        result = calculate_discount(daily_points([1000.0] * 20), 550.0, now=NOW)
        assert result.discount_pct == pytest.approx(45.0)
        assert result.is_anomaly is True
        assert result.is_real_discount is True

    def test_no_discount_when_price_at_median(self):
        result = calculate_discount(daily_points([1000.0] * 20), 1000.0, now=NOW)
        assert result.discount_pct == 0.0
        assert result.is_real_discount is False

    def test_price_increase_gives_zero_discount(self):
        result = calculate_discount(daily_points([1000.0] * 20), 1200.0, now=NOW)
        assert result.discount_pct == 0.0
        assert result.saving_byn == 0.0

    def test_out_of_stock_current_price_not_real(self):
        result = calculate_discount(daily_points([1000.0] * 20), 700.0, now=NOW, in_stock=False)
        assert result.is_real_discount is False
        assert result.is_anomaly is False

    def test_out_of_stock_history_points_excluded(self):
        points = daily_points([1000.0] * 10) + daily_points([100.0] * 10, end_offset_days=11, in_stock=False)
        result = calculate_discount(points, 900.0, now=NOW)
        # If the 100-BYN out-of-stock points leaked in, median would collapse.
        assert result.median_price == pytest.approx(1000.0)

    def test_intra_day_duplicates_collapsed(self):
        points = daily_points([1000.0] * 10)
        # many same-day points at a fake low price must not skew the median
        spam = [PricePoint(NOW - timedelta(days=2, hours=h), 10.0) for h in range(5)]
        result = calculate_discount([*points, *spam], 1000.0, now=NOW)
        assert result.median_price == pytest.approx(1000.0)

    def test_empty_history(self):
        result = calculate_discount([], 999.0, now=NOW)
        assert result.regular_price is None
        assert result.is_real_discount is False
        assert result.history_days == 0

    def test_old_history_outside_30d_window_ignored(self):
        old = daily_points([500.0] * 10, end_offset_days=60)
        result = calculate_discount(old, 450.0, now=NOW)
        assert result.history_days == 0
        assert result.regular_price is None


class TestShouldNotify:
    def test_first_notification_always_allowed(self):
        assert should_notify(last_notified_price=None, last_notified_at=None, new_price=900.0, now=NOW)

    def test_repeat_same_price_within_cooldown_blocked(self):
        assert not should_notify(
            last_notified_price=900.0,
            last_notified_at=NOW - timedelta(hours=5),
            new_price=900.0,
            now=NOW,
        )

    def test_further_drop_beyond_threshold_allowed(self):
        # 900 -> 850 is -5.6% >= 4% redrop threshold
        assert should_notify(
            last_notified_price=900.0,
            last_notified_at=NOW - timedelta(hours=5),
            new_price=850.0,
            now=NOW,
        )

    def test_small_drop_within_cooldown_blocked(self):
        assert not should_notify(
            last_notified_price=900.0,
            last_notified_at=NOW - timedelta(hours=5),
            new_price=890.0,
            now=NOW,
        )

    def test_after_cooldown_allowed(self):
        assert should_notify(
            last_notified_price=900.0,
            last_notified_at=NOW - timedelta(hours=48),
            new_price=900.0,
            now=NOW,
            cooldown_hours=36,
        )


class TestEvaluatePriceAlert:
    def test_target_price(self):
        ok, reason = evaluate_price_alert(
            AlertTarget(target_price=800.0),
            current_price=799.0,
            discount_pct=None,
            in_stock=True,
            was_in_stock=True,
        )
        assert ok and reason == "target_price"

    def test_target_price_not_reached(self):
        ok, _ = evaluate_price_alert(
            AlertTarget(target_price=800.0),
            current_price=801.0,
            discount_pct=50.0,
            in_stock=True,
            was_in_stock=True,
        )
        assert not ok

    def test_target_discount(self):
        ok, reason = evaluate_price_alert(
            AlertTarget(target_discount_pct=20.0),
            current_price=750.0,
            discount_pct=25.0,
            in_stock=True,
            was_in_stock=True,
        )
        assert ok and reason == "target_discount"

    def test_back_in_stock_transition(self):
        ok, reason = evaluate_price_alert(
            AlertTarget(notify_on_stock=True),
            current_price=1000.0,
            discount_pct=0.0,
            in_stock=True,
            was_in_stock=False,
        )
        assert ok and reason == "back_in_stock"

    def test_back_in_stock_not_on_continuous_stock(self):
        ok, _ = evaluate_price_alert(
            AlertTarget(notify_on_stock=True),
            current_price=1000.0,
            discount_pct=0.0,
            in_stock=True,
            was_in_stock=True,
        )
        assert not ok

    def test_any_drop(self):
        ok, _ = evaluate_price_alert(
            AlertTarget(),
            current_price=950.0,
            discount_pct=5.0,
            in_stock=True,
            was_in_stock=True,
        )
        assert ok

    def test_out_of_stock_never_triggers_price_modes(self):
        ok, _ = evaluate_price_alert(
            AlertTarget(target_price=800.0),
            current_price=700.0,
            discount_pct=30.0,
            in_stock=False,
            was_in_stock=True,
        )
        assert not ok
