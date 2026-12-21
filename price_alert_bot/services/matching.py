"""Pure matching logic: does a product snapshot satisfy a filter rule?

DB objects are converted to these dataclasses by the matching service, so
the rules are unit-testable without a database.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ProductSnapshot:
    product_id: int
    store_id: int
    store_slug: str
    title: str
    brand: str | None = None
    category_id: int | None = None
    category_name: str | None = None
    current_price: float | None = None
    in_stock: bool = True
    discount_pct: float = 0.0
    saving_byn: float = 0.0
    is_real_discount: bool = False
    is_historical_min: bool = False
    is_anomaly: bool = False

    @property
    def search_text(self) -> str:
        return " ".join(p for p in (self.title, self.brand, self.category_name) if p).lower()


@dataclass(frozen=True)
class FilterRule:
    store_ids: tuple[int, ...] = ()  # empty = all stores
    category_ids: tuple[int, ...] = ()
    keywords_include: tuple[str, ...] = ()
    keywords_exclude: tuple[str, ...] = ()
    min_price: float | None = None
    max_price: float | None = None
    min_discount_pct: float | None = None
    min_saving_byn: float | None = None
    only_in_stock: bool = True
    only_historical_min: bool = False
    anomalies_only: bool = False


def _kw_hit(keywords: tuple[str, ...], text: str) -> bool:
    return any(kw.lower() in text for kw in keywords if kw.strip())


def matches_filter(snapshot: ProductSnapshot, rule: FilterRule) -> bool:
    if rule.only_in_stock and not snapshot.in_stock:
        return False
    if snapshot.current_price is None or snapshot.current_price <= 0:
        return False
    if rule.store_ids and snapshot.store_id not in rule.store_ids:
        return False
    if rule.category_ids and snapshot.category_id not in rule.category_ids:
        return False
    text = snapshot.search_text
    # Include: at least one keyword must appear (if any are configured).
    if rule.keywords_include and not _kw_hit(rule.keywords_include, text):
        return False
    # Exclude: any keyword kills the match.
    if rule.keywords_exclude and _kw_hit(rule.keywords_exclude, text):
        return False
    if rule.min_price is not None and snapshot.current_price < rule.min_price:
        return False
    if rule.max_price is not None and snapshot.current_price > rule.max_price:
        return False
    # Discount-based filters require a REAL (median-based) discount:
    # never trust the store's struck-through price here.
    if rule.min_discount_pct is not None:
        if not snapshot.is_real_discount or snapshot.discount_pct < rule.min_discount_pct:
            return False
    if rule.min_saving_byn is not None:
        if not snapshot.is_real_discount or snapshot.saving_byn < rule.min_saving_byn:
            return False
    if rule.only_historical_min and not snapshot.is_historical_min:
        return False
    if rule.anomalies_only and not snapshot.is_anomaly:
        return False
    return True
