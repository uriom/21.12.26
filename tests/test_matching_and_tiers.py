from __future__ import annotations

from datetime import datetime, timedelta, timezone

from price_alert_bot.domain.tiers import Tier, effective_tier, tier_limits
from price_alert_bot.services.matching import FilterRule, ProductSnapshot, matches_filter

NOW = datetime(2026, 12, 21, 12, 0, tzinfo=timezone.utc)


def snap(**kw) -> ProductSnapshot:
    base = dict(
        product_id=1,
        store_id=1,
        store_slug="dns",
        title="Смартфон Samsung Galaxy A55",
        brand="Samsung",
        category_id=10,
        category_name="Смартфоны",
        current_price=800.0,
        in_stock=True,
        discount_pct=20.0,
        saving_byn=200.0,
        is_real_discount=True,
        is_historical_min=False,
        is_anomaly=False,
    )
    base.update(kw)
    return ProductSnapshot(**base)


class TestMatchesFilter:
    def test_empty_rule_matches_real_discount_product(self):
        assert matches_filter(snap(), FilterRule())

    def test_store_filter(self):
        assert matches_filter(snap(store_id=2), FilterRule(store_ids=(2,)))
        assert not matches_filter(snap(store_id=2), FilterRule(store_ids=(1,)))

    def test_category_filter(self):
        assert not matches_filter(snap(category_id=99), FilterRule(category_ids=(10,)))

    def test_keywords_include_any(self):
        assert matches_filter(snap(), FilterRule(keywords_include=("iphone", "samsung")))
        assert not matches_filter(snap(), FilterRule(keywords_include=("iphone",)))

    def test_keywords_exclude(self):
        assert not matches_filter(snap(), FilterRule(keywords_exclude=("galaxy",)))
        assert matches_filter(snap(), FilterRule(keywords_exclude=("iphone",)))

    def test_keywords_case_insensitive_and_brand(self):
        assert matches_filter(snap(), FilterRule(keywords_include=("SAMSUNG",)))

    def test_price_range(self):
        assert matches_filter(snap(current_price=800.0), FilterRule(min_price=500, max_price=1000))
        assert not matches_filter(snap(current_price=800.0), FilterRule(max_price=799))
        assert not matches_filter(snap(current_price=800.0), FilterRule(min_price=801))

    def test_min_discount_requires_real_discount(self):
        rule = FilterRule(min_discount_pct=15.0)
        assert matches_filter(snap(discount_pct=20.0, is_real_discount=True), rule)
        # Big % but NOT real (insufficient history / fake store discount) -> no match
        assert not matches_filter(snap(discount_pct=20.0, is_real_discount=False), rule)
        assert not matches_filter(snap(discount_pct=10.0, is_real_discount=True), rule)

    def test_min_saving_requires_real_discount(self):
        rule = FilterRule(min_saving_byn=150.0)
        assert matches_filter(snap(saving_byn=200.0, is_real_discount=True), rule)
        assert not matches_filter(snap(saving_byn=200.0, is_real_discount=False), rule)
        assert not matches_filter(snap(saving_byn=100.0, is_real_discount=True), rule)

    def test_only_in_stock(self):
        assert not matches_filter(snap(in_stock=False), FilterRule(only_in_stock=True))
        assert matches_filter(snap(in_stock=False, current_price=800.0), FilterRule(only_in_stock=False))

    def test_only_historical_min(self):
        assert matches_filter(snap(is_historical_min=True), FilterRule(only_historical_min=True))
        assert not matches_filter(snap(is_historical_min=False), FilterRule(only_historical_min=True))

    def test_anomalies_only(self):
        assert matches_filter(snap(is_anomaly=True), FilterRule(anomalies_only=True))
        assert not matches_filter(snap(is_anomaly=False), FilterRule(anomalies_only=True))


class TestTiers:
    def test_spec_limits(self):
        free, premium, pro = tier_limits("free"), tier_limits("premium"), tier_limits("pro")
        assert (free.max_watchlist_items, free.max_filter_subscriptions, free.history_days) == (3, 1, 7)
        assert free.notification_delay_minutes == 60 and not free.anomalies_access
        assert (premium.max_watchlist_items, premium.max_filter_subscriptions, premium.history_days) == (
            50,
            15,
            90,
        )
        assert premium.notification_delay_minutes == 5 and premium.anomalies_access
        assert (pro.max_watchlist_items, pro.max_filter_subscriptions) == (300, 100)
        assert pro.unlimited_history and pro.notification_delay_minutes == 0

    def test_expired_paid_downgrades_to_free(self):
        past = NOW - timedelta(days=1)
        assert effective_tier("premium", past, now=NOW) is Tier.FREE

    def test_active_paid_keeps_tier(self):
        assert effective_tier("pro", NOW + timedelta(days=3), now=NOW) is Tier.PRO

    def test_no_expiry_manual_grant_keeps_tier(self):
        assert effective_tier("premium", None, now=NOW) is Tier.PREMIUM

    def test_unknown_tier_is_free(self):
        assert tier_limits("gold") is tier_limits("free")
        assert effective_tier("nonsense", None, now=NOW) is Tier.FREE
