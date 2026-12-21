"""Inline keyboards for all bot screens."""

from __future__ import annotations

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from aiogram.utils.keyboard import InlineKeyboardBuilder

from price_alert_bot.bot.callbacks import (
    HistoryCallback,
    MenuCallback,
    SettingsCallback,
    SubCallback,
    TierCallback,
    WatchCallback,
)


def main_menu_kb() -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    b.button(text="➕ Добавить товар по ссылке", callback_data=MenuCallback(action="watch_add"))
    b.button(text="📋 Мои товары", callback_data=MenuCallback(action="watch_list"))
    b.button(text="🎯 Подписки по фильтрам", callback_data=MenuCallback(action="subs_list"))
    b.button(text="💳 Тарифы", callback_data=MenuCallback(action="tariffs"))
    b.button(text="👥 Пригласить друзей", callback_data=MenuCallback(action="referral"))
    b.button(text="⚙️ Настройки", callback_data=MenuCallback(action="settings"))
    b.adjust(1)
    return b.as_markup()


def back_to_menu_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text="⬅️ В меню", callback_data=MenuCallback(action="home"))]]
    )


def target_choice_kb(product_id: int) -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    b.button(
        text="Любое снижение", callback_data=WatchCallback(action="target", product_id=product_id, arg="any")
    )
    b.button(text="−5%", callback_data=WatchCallback(action="target", product_id=product_id, arg="pct5"))
    b.button(text="−10%", callback_data=WatchCallback(action="target", product_id=product_id, arg="pct10"))
    b.button(text="−20%", callback_data=WatchCallback(action="target", product_id=product_id, arg="pct20"))
    b.button(text="−30%", callback_data=WatchCallback(action="target", product_id=product_id, arg="pct30"))
    b.button(
        text="Появление в наличии",
        callback_data=WatchCallback(action="target", product_id=product_id, arg="stock"),
    )
    b.button(
        text="Своя цена, BYN",
        callback_data=WatchCallback(action="target", product_id=product_id, arg="custom"),
    )
    b.button(text="⬅️ В меню", callback_data=MenuCallback(action="home"))
    b.adjust(2, 2, 2, 1, 1)
    return b.as_markup()


def watchlist_item_kb(product_id: int, *, is_active: bool) -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    b.button(
        text="📈 История цены", callback_data=HistoryCallback(action="range", product_id=product_id, days=30)
    )
    b.button(
        text="⏸ Выключить" if is_active else "▶️ Включить",
        callback_data=WatchCallback(action="toggle", product_id=product_id),
    )
    b.button(text="🗑 Удалить", callback_data=WatchCallback(action="delete", product_id=product_id))
    b.adjust(1)
    return b.as_markup()


def history_range_kb(product_id: int) -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    for days in (7, 30, 90):
        b.button(
            text=f"{days} дн.",
            callback_data=HistoryCallback(action="range", product_id=product_id, days=days),
        )
    b.button(text="⬅️ В меню", callback_data=MenuCallback(action="home"))
    b.adjust(3, 1)
    return b.as_markup()


def stores_multiselect_kb(stores: list[tuple[int, str]], selected: set[int]) -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    for store_id, name in stores:
        mark = "✅" if store_id in selected else "▫️"
        b.button(text=f"{mark} {name}", callback_data=SubCallback(action="toggle_store", arg=str(store_id)))
    b.button(text="Далее ➡️", callback_data=SubCallback(action="discount", arg="next"))
    b.button(text="⬅️ Отмена", callback_data=SubCallback(action="back"))
    b.adjust(2)
    return b.as_markup()


def skip_text_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="Пропустить ➡️", callback_data=SubCallback(action="discount", arg="skip")
                )
            ]
        ]
    )


def discount_choice_kb() -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    for label, code in (
        ("Любая реальная", "0"),
        ("от 5%", "5"),
        ("от 10%", "10"),
        ("от 15%", "15"),
        ("от 20%", "20"),
        ("от 30%", "30"),
    ):
        b.button(text=label, callback_data=SubCallback(action="discount", arg=code))
    b.adjust(3)
    return b.as_markup()


def saving_choice_kb(tier_has_access: bool) -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    if tier_has_access:
        for label, code in (
            ("Без минимума", "0"),
            ("от 20 BYN", "20"),
            ("от 50 BYN", "50"),
            ("от 100 BYN", "100"),
        ):
            b.button(text=label, callback_data=SubCallback(action="discount", arg=f"saving:{code}"))
        b.adjust(2)
    else:
        b.button(
            text="Пропустить (экономия — в Premium/PRO)",
            callback_data=SubCallback(action="discount", arg="saving:0"),
        )
    return b.as_markup()


def flags_kb(flags: dict) -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()

    def mark(key: str) -> str:
        return "✅" if flags.get(key) else "▫️"

    b.button(
        text=f"{mark('only_in_stock')} Только в наличии",
        callback_data=SubCallback(action="toggle_flag", arg="only_in_stock"),
    )
    b.button(
        text=f"{mark('only_historical_min')} Только исторический минимум",
        callback_data=SubCallback(action="toggle_flag", arg="only_historical_min"),
    )
    b.button(
        text=f"{mark('anomalies_only')} Только аномалии 🚨 (Premium+)",
        callback_data=SubCallback(action="toggle_flag", arg="anomalies_only"),
    )
    b.button(text="💾 Сохранить подписку", callback_data=SubCallback(action="discount", arg="save"))
    b.adjust(1)
    return b.as_markup()


def subscription_item_kb(sub_id: int, *, is_active: bool) -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    b.button(
        text="⏸ Выключить" if is_active else "▶️ Включить",
        callback_data=SubCallback(action="activate", sub_id=sub_id),
    )
    b.button(text="🗑 Удалить", callback_data=SubCallback(action="delete", sub_id=sub_id))
    b.adjust(2)
    return b.as_markup()


def tariffs_kb() -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    b.button(
        text="⭐ Premium — купить (Stars)", callback_data=TierCallback(action="buy", tier="premium", days=30)
    )
    b.button(text="⭐ PRO — купить (Stars)", callback_data=TierCallback(action="buy", tier="pro", days=30))
    b.button(text="⬅️ В меню", callback_data=MenuCallback(action="home"))
    b.adjust(1)
    return b.as_markup()


def settings_kb(*, muted: bool) -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    b.button(
        text="🔕 Уведомления выключены" if muted else "🔔 Уведомления включены",
        callback_data=SettingsCallback(action="toggle_mute"),
    )
    b.button(text="⬅️ В меню", callback_data=MenuCallback(action="home"))
    b.adjust(1)
    return b.as_markup()


def buy_store_link_kb(url: str, product_id: int | None = None) -> InlineKeyboardMarkup:
    rows = [[InlineKeyboardButton(text="🛒 Открыть в магазине", url=url)]]
    if product_id:
        rows.append(
            [
                InlineKeyboardButton(
                    text="📈 История цены",
                    callback_data=HistoryCallback(action="range", product_id=product_id, days=30),
                )
            ]
        )
    return InlineKeyboardMarkup(inline_keyboard=rows)
