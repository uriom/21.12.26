"""Central configuration (pydantic-settings, .env).

Every tunable business threshold lives here so store/adapters code never
hard-codes magic numbers.  Prices are always BYN (`currency='BYN'`).
"""

from __future__ import annotations

from functools import lru_cache

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # Telegram
    bot_token: str = ""
    bot_username: str = "price_alert_by_bot"
    telegram_channel_id: str = ""
    telegram_channel_link: str = ""
    admin_telegram_ids: list[int] = Field(default_factory=list)

    # Payments / webhooks
    payment_webhook_secret: str = ""
    external_discount_webhook_secret: str = ""
    external_discount_webhook_url: str = ""

    # Infra
    database_url: str = "postgresql+asyncpg://pricebot:pricebot@localhost:5432/pricebot"
    database_url_sync: str = "postgresql+psycopg2://pricebot:pricebot@localhost:5432/pricebot"
    redis_url: str = "redis://localhost:6379/0"
    log_level: str = "INFO"

    # Discount / anomaly engine
    anomaly_discount_pct: float = 40.0
    real_discount_min_pct: float = 5.0
    median_window_days: int = 30
    min_history_days: int = 7
    history_stats_days: int = 90

    # Notification delays (minutes) per tier
    delay_free_minutes: int = 60
    delay_premium_minutes: int = 5
    delay_pro_minutes: int = 0
    channel_post_delay_minutes: int = 45
    notification_cooldown_hours: int = 36
    notification_min_redrop_pct: float = 4.0

    # Scraping hygiene
    http_proxy: str = ""
    http_user_agent: str = (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/126.0 Safari/537.36"
    )
    default_rate_limit_rpm: int = 30
    product_check_interval_minutes: int = 360

    # Referrals
    referral_bonus_days: int = 7
    referral_bonus_limit: int = 10

    # SQLAdmin (/admin) basic auth — set a strong password in production
    admin_username: str = "admin"
    admin_password: str = ""

    # --- validators -------------------------------------------------
    @field_validator("admin_telegram_ids", mode="before")
    @classmethod
    def _parse_admin_ids(cls, v: object) -> object:
        if isinstance(v, str):
            return [int(x) for x in v.split(",") if x.strip().lstrip("-").isdigit()]
        return v

    @property
    def is_admin(self, telegram_id: int) -> bool:
        return telegram_id in self.admin_telegram_ids

    def delay_for_tier(self, tier: str) -> int:
        """Artificial notification delay in minutes for a tier name."""
        return {
            "free": self.delay_free_minutes,
            "premium": self.delay_premium_minutes,
            "pro": self.delay_pro_minutes,
        }.get(str(tier).lower(), self.delay_free_minutes)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
