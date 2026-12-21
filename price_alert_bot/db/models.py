"""Normalized SQLAlchemy 2.0 models (PostgreSQL in prod, SQLite-friendly types).

Design notes
------------
* One ``products`` row per real-world item. 500 users watching the same URL
  share ONE row and therefore ONE upstream fetch per scan cycle — the worker
  fetches once and then matches the snapshot against every subscription.
* ``price_history`` is de-duplicated by the pricing service (at most one
  snapshot per calendar day unless the price actually changed), so the
  median is not skewed by intra-day re-checks.
* JSON list columns use JSONB on PostgreSQL and plain JSON elsewhere.
"""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from price_alert_bot.db.base import Base

JSONType = JSON().with_variant(JSONB, "postgresql")


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    telegram_id: Mapped[int] = mapped_column(Integer, unique=True, index=True, nullable=False)
    username: Mapped[str | None] = mapped_column(String(64), nullable=True)
    tier: Mapped[str] = mapped_column(String(16), nullable=False, default="free")  # free|premium|pro
    subscription_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    referred_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    settings_json: Mapped[dict] = mapped_column(JSONType, nullable=False, default=dict)
    referral_bonus_days_used: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)

    price_alerts: Mapped[list["PriceAlert"]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )
    filter_subscriptions: Mapped[list["FilterSubscription"]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )
    payments: Mapped[list["Payment"]] = relationship(back_populates="user")


class Store(Base):
    __tablename__ = "stores"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    slug: Mapped[str] = mapped_column(String(32), unique=True, index=True, nullable=False)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    base_url: Mapped[str] = mapped_column(String(255), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    rate_limit_rpm: Mapped[int] = mapped_column(Integer, nullable=False, default=30)
    check_interval_minutes: Mapped[int] = mapped_column(Integer, nullable=False, default=360)
    # strategy: api | feed | json_endpoint | html  (documentation / ops aid)
    strategy: Mapped[str] = mapped_column(String(32), nullable=False, default="html")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)

    products: Mapped[list["Product"]] = relationship(back_populates="store")


class Category(Base):
    __tablename__ = "categories"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    slug: Mapped[str] = mapped_column(String(128), unique=True, index=True, nullable=False)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    parent_id: Mapped[int | None] = mapped_column(ForeignKey("categories.id"), nullable=True)

    products: Mapped[list["Product"]] = relationship(back_populates="category")


class Product(Base):
    __tablename__ = "products"
    __table_args__ = (
        Index("ix_products_store_external", "store_id", "external_id", unique=True),
        Index("ix_products_current_price", "current_price"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    store_id: Mapped[int] = mapped_column(ForeignKey("stores.id"), index=True, nullable=False)
    external_id: Mapped[str] = mapped_column(String(128), nullable=False)
    url: Mapped[str] = mapped_column(Text, nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    brand: Mapped[str | None] = mapped_column(String(255), nullable=True)
    category_id: Mapped[int | None] = mapped_column(ForeignKey("categories.id"), nullable=True)
    image_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    current_price: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True)
    old_store_price: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True)
    median_price_30d: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True)
    min_price_90d: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True)
    max_price_90d: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True)
    in_stock: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    last_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)

    store: Mapped[Store] = relationship(back_populates="products")
    category: Mapped[Category | None] = relationship(back_populates="products")
    price_history: Mapped[list["PriceHistory"]] = relationship(
        back_populates="product", cascade="all, delete-orphan"
    )


class PriceHistory(Base):
    __tablename__ = "price_history"
    __table_args__ = (Index("ix_price_history_product_recorded", "product_id", "recorded_at"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    product_id: Mapped[int] = mapped_column(
        ForeignKey("products.id", ondelete="CASCADE"), index=True, nullable=False
    )
    price: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    in_stock: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)

    product: Mapped[Product] = relationship(back_populates="price_history")


class PriceAlert(Base):
    """Watchlist entry: one user watches one concrete product by URL."""

    __tablename__ = "price_alerts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False
    )
    product_id: Mapped[int] = mapped_column(
        ForeignKey("products.id", ondelete="CASCADE"), index=True, nullable=False
    )
    target_price: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True)
    target_discount_pct: Mapped[Decimal | None] = mapped_column(Numeric(6, 2), nullable=True)
    notify_on_stock: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    # None in target_discount_pct + notify_on_stock=False means "any drop".
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    last_notified_price: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True)
    last_notified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)

    user: Mapped[User] = relationship(back_populates="price_alerts")
    product: Mapped[Product] = relationship()


class FilterSubscription(Base):
    """Smart category/keyword monitoring rule created by a user."""

    __tablename__ = "filter_subscriptions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False
    )
    name: Mapped[str] = mapped_column(String(128), nullable=False, default="Подписка")
    store_ids: Mapped[list] = mapped_column(JSONType, nullable=False, default=list)  # [] = all
    category_ids: Mapped[list] = mapped_column(JSONType, nullable=False, default=list)
    keywords_include: Mapped[list] = mapped_column(JSONType, nullable=False, default=list)
    keywords_exclude: Mapped[list] = mapped_column(JSONType, nullable=False, default=list)
    min_price: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True)
    max_price: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True)
    min_discount_pct: Mapped[Decimal | None] = mapped_column(Numeric(6, 2), nullable=True)
    min_saving_byn: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True)
    only_in_stock: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    only_historical_min: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    anomalies_only: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    last_notified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)

    user: Mapped[User] = relationship(back_populates="filter_subscriptions")


class DetectedDiscount(Base):
    __tablename__ = "detected_discounts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    product_id: Mapped[int] = mapped_column(
        ForeignKey("products.id", ondelete="CASCADE"), index=True, nullable=False
    )
    current_price: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    regular_price: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    discount_pct: Mapped[Decimal] = mapped_column(Numeric(6, 2), nullable=False)
    saving_byn: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    is_anomaly: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    is_historical_min: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    detected_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)
    posted_to_channel_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    product: Mapped[Product] = relationship()


class NotificationQueue(Base):
    """Delayed / de-duplicated user notifications.

    Exactly one of ``discount_id`` / ``alert_id`` is normally set; both are
    nullable so a row can represent either source. ``scheduled_at`` carries
    the per-tier delay (Free +60m, Premium +5m, PRO now).
    """

    __tablename__ = "notification_queue"
    __table_args__ = (Index("ix_notification_queue_status_scheduled", "status", "scheduled_at"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False
    )
    discount_id: Mapped[int | None] = mapped_column(
        ForeignKey("detected_discounts.id", ondelete="CASCADE"), nullable=True
    )
    alert_id: Mapped[int | None] = mapped_column(
        ForeignKey("price_alerts.id", ondelete="CASCADE"), nullable=True
    )
    scheduled_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="pending", index=True
    )  # pending|sent|skipped|cancelled
    payload_json: Mapped[dict] = mapped_column(JSONType, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)


class Payment(Base):
    __tablename__ = "payments"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False
    )
    provider: Mapped[str] = mapped_column(String(32), nullable=False)  # telegram_stars|manual|webhook
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False, default=Decimal("0"))
    currency: Mapped[str] = mapped_column(String(8), nullable=False, default="BYN")
    tier: Mapped[str] = mapped_column(String(16), nullable=False)  # premium|pro
    period_days: Mapped[int] = mapped_column(Integer, nullable=False, default=30)
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="pending", index=True
    )  # pending|paid|failed|refunded
    external_id: Mapped[str | None] = mapped_column(String(255), nullable=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)

    user: Mapped[User] = relationship(back_populates="payments")
