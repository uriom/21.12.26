from aiogram import Router

from price_alert_bot.bot.handlers import admin, history, settings, start, subscriptions, tariffs, watchlist


def build_router() -> Router:
    router = Router(name="price_alert_bot")
    router.include_router(start.router)
    router.include_router(watchlist.router)
    router.include_router(subscriptions.router)
    router.include_router(history.router)
    router.include_router(tariffs.router)
    router.include_router(settings.router)
    router.include_router(admin.router)
    return router
