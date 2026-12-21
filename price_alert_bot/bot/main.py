"""Bot entrypoint: wiring (dispatcher, middlewares, adapters, polling)."""

from __future__ import annotations

import asyncio
import logging

import structlog
from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import BotCommand

from price_alert_bot.adapters.http_client import RateLimitedHttpClient
from price_alert_bot.adapters.registry import build_default_registry
from price_alert_bot.bot.handlers import build_router
from price_alert_bot.bot.middlewares import DbSessionMiddleware, ThrottlingMiddleware
from price_alert_bot.config import get_settings

log = structlog.get_logger(__name__)


def configure_logging(level: str) -> None:
    logging.basicConfig(level=getattr(logging, level.upper(), logging.INFO))
    structlog.configure(
        processors=[
            structlog.processors.add_log_level,
            structlog.processors.TimeStamper(fmt="iso"),
            structlog.processors.JSONRenderer(),
        ],
        wrapper_class=structlog.make_filtering_bound_logger(getattr(logging, level.upper(), logging.INFO)),
        cache_logger_on_first_use=True,
    )


async def _build_storage(settings) -> object:
    """Redis FSM storage in prod; MemoryStorage fallback for local dev."""
    try:
        from aiogram.fsm.storage.redis import RedisStorage
        from redis.asyncio import Redis

        redis = Redis.from_url(settings.redis_url)
        await redis.ping()
        log.info("fsm_storage_redis")
        return RedisStorage(redis=redis)
    except Exception as exc:  # noqa: BLE001
        log.warning("fsm_storage_memory_fallback", error=str(exc))
        return MemoryStorage()


async def main_async() -> None:
    settings = get_settings()
    configure_logging(settings.log_level)
    if not settings.bot_token:
        raise RuntimeError("BOT_TOKEN is not configured (see .env.example)")
    http = RateLimitedHttpClient(
        user_agent=settings.http_user_agent,
        proxy=settings.http_proxy,
        default_rpm=settings.default_rate_limit_rpm,
    )
    registry = build_default_registry(http)

    bot = Bot(token=settings.bot_token, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    storage = await _build_storage(settings)
    dp = Dispatcher(storage=storage)  # type: ignore[arg-type]
    dp.workflow_data["settings"] = settings
    dp.workflow_data["adapter_registry"] = registry

    dp.update.outer_middleware(DbSessionMiddleware())
    dp.update.outer_middleware(ThrottlingMiddleware(min_interval=0.8))
    dp.include_router(build_router())

    await bot.set_my_commands(
        [
            BotCommand(command="start", description="Меню"),
            BotCommand(command="help", description="Помощь"),
            BotCommand(command="mytariff", description="Мой тариф"),
        ]
    )
    log.info("bot_starting", username=settings.bot_username, stores=[a.slug for a in registry.enabled()])
    try:
        await bot.delete_webhook(drop_pending_updates=True)
        await dp.start_polling(bot)
    finally:
        await http.aclose()
        await bot.session.close()
        # Release FSM storage connection if Redis-backed
        try:
            await dp.storage.close()  # type: ignore[attr-defined]
        except Exception:
            pass


def main() -> None:
    asyncio.run(main_async())


if __name__ == "__main__":
    main()
