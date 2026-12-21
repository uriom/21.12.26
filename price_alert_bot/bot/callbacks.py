"""CallbackData factories (typed, no raw string parsing in handlers)."""

from __future__ import annotations

from aiogram.filters.callback_data import CallbackData


class MenuCallback(CallbackData, prefix="m"):
    action: str  # home|watch_add|watch_list|subs_list|tariffs|settings|referral|help
    arg: str = ""


class WatchCallback(CallbackData, prefix="w"):
    action: str  # target|delete|toggle|history
    product_id: int = 0
    arg: str = ""  # target code: any|pct5|pct10|pct20|pct30|stock|custom


class SubCallback(CallbackData, prefix="s"):
    action: str  # toggle_store|toggle_flag|discount|back|delete|activate|create
    arg: str = ""
    sub_id: int = 0


class TierCallback(CallbackData, prefix="t"):
    action: str  # buy
    tier: str = "premium"
    days: int = 30


class HistoryCallback(CallbackData, prefix="h"):
    action: str  # range
    product_id: int = 0
    days: int = 30


class SettingsCallback(CallbackData, prefix="set"):
    action: str  # toggle_mute
    arg: str = ""
