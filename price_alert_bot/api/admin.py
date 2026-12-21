"""SQLAdmin views (sync engine — SQLAdmin requirement).

The sync engine uses DATABASE_URL_SYNC (psycopg2). Admin auth is HTTP Basic
against ADMIN_USERNAME/ADMIN_PASSWORD (empty password = local dev only,
a warning is logged — always set it in production).
"""

from __future__ import annotations

import structlog
from sqlalchemy import create_engine
from sqladmin import Admin, ModelView
from sqladmin.authentication import AuthenticationBackend
from starlette.requests import Request
from starlette.responses import RedirectResponse

from price_alert_bot.config import Settings
from price_alert_bot.db.models import (
    Category,
    DetectedDiscount,
    FilterSubscription,
    Payment,
    PriceAlert,
    Product,
    Store,
    User,
)

log = structlog.get_logger(__name__)


class AdminAuth(AuthenticationBackend):
    def __init__(self, settings: Settings) -> None:
        super().__init__(secret_key=settings.payment_webhook_secret or "dev-secret-change-me")
        self._username = settings.admin_username
        self._password = settings.admin_password
        if not self._password:
            log.warning("sqladmin_no_password_open_dev_only")

    async def login(self, request: Request) -> bool:
        form = await request.form()
        ok = form.get("username") == self._username and (
            not self._password or form.get("password") == self._password
        )
        if ok:
            request.session.update({"token": "admin"})
        return ok

    async def logout(self, request: Request) -> bool:
        request.session.clear()
        return True

    async def authenticate(self, request: Request) -> bool:
        if not self._password:
            return True  # dev convenience; set ADMIN_PASSWORD in prod
        token = request.session.get("token")
        if not token:
            return RedirectResponse(request.url_for("admin:login"), status_code=302)  # type: ignore[return-value]
        return True


class UserAdmin(ModelView, model=User):
    column_list = [
        User.id,
        User.telegram_id,
        User.username,
        User.tier,
        User.subscription_expires_at,
        User.created_at,
    ]
    column_searchable_list = [User.telegram_id, User.username]
    column_sortable_list = [User.id, User.created_at, User.tier]
    form_columns = [
        User.telegram_id,
        User.username,
        User.tier,
        User.subscription_expires_at,
        User.referred_by,
        User.settings_json,
    ]


class StoreAdmin(ModelView, model=Store):
    column_list = [
        Store.slug,
        Store.name,
        Store.base_url,
        Store.is_active,
        Store.strategy,
        Store.rate_limit_rpm,
        Store.check_interval_minutes,
    ]


class CategoryAdmin(ModelView, model=Category):
    column_list = [Category.slug, Category.name, Category.parent_id]


class ProductAdmin(ModelView, model=Product):
    column_list = [
        Product.id,
        Product.title,
        Product.store_id,
        Product.current_price,
        Product.median_price_30d,
        Product.in_stock,
        Product.last_checked_at,
    ]
    column_searchable_list = [Product.title, Product.external_id, Product.url]


class PriceAlertAdmin(ModelView, model=PriceAlert):
    column_list = [
        PriceAlert.id,
        PriceAlert.user_id,
        PriceAlert.product_id,
        PriceAlert.target_price,
        PriceAlert.target_discount_pct,
        PriceAlert.notify_on_stock,
        PriceAlert.is_active,
    ]


class FilterSubscriptionAdmin(ModelView, model=FilterSubscription):
    column_list = [
        FilterSubscription.id,
        FilterSubscription.user_id,
        FilterSubscription.name,
        FilterSubscription.min_discount_pct,
        FilterSubscription.only_in_stock,
        FilterSubscription.anomalies_only,
        FilterSubscription.is_active,
    ]


class DetectedDiscountAdmin(ModelView, model=DetectedDiscount):
    column_list = [
        DetectedDiscount.id,
        DetectedDiscount.product_id,
        DetectedDiscount.current_price,
        DetectedDiscount.regular_price,
        DetectedDiscount.discount_pct,
        DetectedDiscount.is_anomaly,
        DetectedDiscount.is_historical_min,
        DetectedDiscount.detected_at,
        DetectedDiscount.posted_to_channel_at,
    ]
    column_sortable_list = [DetectedDiscount.detected_at, DetectedDiscount.discount_pct]


class PaymentAdmin(ModelView, model=Payment):
    column_list = [
        Payment.id,
        Payment.user_id,
        Payment.provider,
        Payment.amount,
        Payment.currency,
        Payment.tier,
        Payment.period_days,
        Payment.status,
        Payment.external_id,
        Payment.created_at,
    ]


def register_admin(app, settings: Settings) -> None:
    engine = create_engine(settings.database_url_sync, pool_pre_ping=True)
    admin = Admin(app, engine, title="Price Alert BY Admin", authentication_backend=AdminAuth(settings))
    for view in (
        UserAdmin,
        StoreAdmin,
        CategoryAdmin,
        ProductAdmin,
        PriceAlertAdmin,
        FilterSubscriptionAdmin,
        DetectedDiscountAdmin,
        PaymentAdmin,
    ):
        admin.add_view(view)
