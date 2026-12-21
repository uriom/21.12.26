"""Standalone scheduler: periodically enqueues due jobs onto ARQ/Redis.

Kept separate from the worker so scan/notification cadence can be tuned
without restarting workers and so cron logic never runs twice.
"""

from __future__ import annotations

import asyncio

import structlog
from arq import create_pool
from arq.connections import RedisSettings

from price_alert_bot.config import get_settings

log = structlog.get_logger(__name__)

TICK_SECONDS = 60
SCAN_EVERY_TICKS = 5  # every 5 min enqueue a due-scan (products filter themselves by interval)
NOTIFY_EVERY_TICKS = 1  # every minute flush due notifications
CHANNEL_EVERY_TICKS = 5


async def run_scheduler() -> None:  # pragma: no cover - process entrypoint
    settings = get_settings()
    pool = await create_pool(RedisSettings.from_dsn(settings.redis_url))
    tick = 0
    log.info("scheduler_started", redis=settings.redis_url)
    try:
        while True:
            tick += 1
            try:
                if tick % NOTIFY_EVERY_TICKS == 0:
                    await pool.enqueue_job("send_due_notifications")
                if tick % SCAN_EVERY_TICKS == 0:
                    await pool.enqueue_job("scan_due_products")
                if tick % CHANNEL_EVERY_TICKS == 0:
                    await pool.enqueue_job("post_due_channel_discounts")
            except Exception as exc:  # noqa: BLE001 - scheduler must survive Redis blips
                log.warning("scheduler_enqueue_failed", error=str(exc))
            await asyncio.sleep(TICK_SECONDS)
    finally:
        await pool.close()


def main() -> None:  # pragma: no cover
    asyncio.run(run_scheduler())


if __name__ == "__main__":
    main()
