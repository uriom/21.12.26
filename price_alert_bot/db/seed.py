"""Seed `stores` (and a starter category tree) from adapter config.

Idempotent: safe to run on every deploy. Disabled stubs are inserted with
is_active=False so the admin panel lists them as "planned".
"""

from __future__ import annotations

import asyncio

import structlog
from sqlalchemy import select

from price_alert_bot.adapters.registry import build_default_registry
from price_alert_bot.adapters.stubs import STUB_STORES
from price_alert_bot.config import get_settings
from price_alert_bot.db.models import Category, Store
from price_alert_bot.db.session import async_session_factory

log = structlog.get_logger(__name__)

STARTER_CATEGORIES: tuple[tuple[str, str, str | None], ...] = (
    ("smartphones", "Смартфоны", "electronics"),
    ("laptops", "Ноутбуки", "electronics"),
    ("tvs", "Телевизоры", "electronics"),
    ("electronics", "Электроника", None),
    ("appliances", "Бытовая техника", None),
    ("beauty", "Красота и уход", None),
)


async def seed_stores() -> dict:
    settings = get_settings()
    registry = build_default_registry()
    counts = {"stores_inserted": 0, "stores_updated": 0, "categories_inserted": 0}
    async with async_session_factory() as session:
        # Enabled adapters
        for adapter in registry.enabled():
            cfg = adapter.config
            existing = await session.scalar(select(Store).where(Store.slug == cfg.slug))
            if existing is None:
                session.add(
                    Store(
                        slug=cfg.slug,
                        name=cfg.name,
                        base_url=cfg.base_url,
                        is_active=True,
                        rate_limit_rpm=settings.default_rate_limit_rpm,
                        check_interval_minutes=settings.product_check_interval_minutes,
                        strategy=cfg.strategy,
                    )
                )
                counts["stores_inserted"] += 1
            else:
                existing.name = cfg.name
                existing.base_url = cfg.base_url
                existing.strategy = cfg.strategy
                counts["stores_updated"] += 1
        # Disabled stubs
        for stub in STUB_STORES:
            existing = await session.scalar(select(Store).where(Store.slug == stub.slug))
            if existing is None:
                session.add(
                    Store(
                        slug=stub.slug,
                        name=stub.name,
                        base_url=stub.base_url,
                        is_active=False,
                        rate_limit_rpm=settings.default_rate_limit_rpm,
                        check_interval_minutes=settings.product_check_interval_minutes,
                        strategy=stub.planned_strategy,
                    )
                )
                counts["stores_inserted"] += 1
        # Categories (two-pass so parents exist first)
        by_slug: dict[str, Category] = {}
        for slug, name, parent_slug in STARTER_CATEGORIES:
            existing = await session.scalar(select(Category).where(Category.slug == slug))
            if existing is None:
                cat = Category(slug=slug, name=name)
                session.add(cat)
                counts["categories_inserted"] += 1
            else:
                cat = existing
            by_slug[slug] = cat
        await session.flush()
        for slug, _name, parent_slug in STARTER_CATEGORIES:
            if parent_slug and by_slug[slug].parent_id is None:
                by_slug[slug].parent_id = by_slug[parent_slug].id
        await session.commit()
    log.info("seed_done", **counts)
    return counts


def main() -> None:
    print(asyncio.run(seed_stores()))


if __name__ == "__main__":
    main()
