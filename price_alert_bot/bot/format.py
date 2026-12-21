"""User-facing text formatting (HTML parse mode). Pure functions."""

from __future__ import annotations

import html


def esc(text: object) -> str:
    return html.escape(str(text or ""), quote=False)


def fmt_byn(value: float | None) -> str:
    if value is None:
        return "—"
    # 1 234,56 BYN (ru-RU grouping)
    formatted = f"{value:,.2f}"
    formatted = formatted.replace(",", " ").replace(".", ",")
    return f"{formatted} BYN"


def fmt_pct(value: float | None) -> str:
    return "—" if value is None else f"{value:.1f}%"


def discount_badges(*, is_anomaly: bool = False, is_historical_min: bool = False) -> str:
    badges = []
    if is_anomaly:
        badges.append("🚨 <b>ВОЗМОЖНАЯ ЦЕНОВАЯ АНОМАЛИЯ</b> (ошибка цены / короткая акция)")
    if is_historical_min:
        badges.append("🏆 <b>Исторический минимум</b>")
    return "\n".join(badges)


def format_discount_notification(
    *,
    title: str,
    url: str,
    current_price: float,
    discount_pct: float,
    saving_byn: float,
    is_anomaly: bool = False,
    is_historical_min: bool = False,
    reason: str = "",
) -> str:
    lines = [
        "🔔 <b>Реальная скидка найдена</b>",
        "",
        f"<b>{esc(title)}</b>",
        f"💰 Сейчас: <b>{fmt_byn(current_price)}</b>",
        f"📉 Скидка к обычной цене: <b>{fmt_pct(discount_pct)}</b> (экономия {fmt_byn(saving_byn)})",
    ]
    badges = discount_badges(is_anomaly=is_anomaly, is_historical_min=is_historical_min)
    if badges:
        lines += ["", badges]
    if reason == "back_in_stock":
        lines += ["", "✅ Товар снова в наличии"]
    lines += ["", f'<a href="{esc(url)}">Открыть товар</a>']
    lines.append("<i>Скидка считается от медианы цен за 30 дней, а не от зачёркнутой цены магазина.</i>")
    return "\n".join(lines)


def format_channel_post(
    *,
    title: str,
    current_price: float,
    discount_pct: float,
    saving_byn: float,
    is_anomaly: bool = False,
    is_historical_min: bool = False,
) -> str:
    lines = [
        "🛒 <b>Реальная скидка в магазине РБ</b>",
        "",
        f"<b>{esc(title)}</b>",
        f"💰 {fmt_byn(current_price)} · −{fmt_pct(discount_pct)} к обычной цене",
        f"Экономия: {fmt_byn(saving_byn)}",
    ]
    badges = discount_badges(is_anomaly=is_anomaly, is_historical_min=is_historical_min)
    if badges:
        lines += ["", badges]
    lines.append("<i>Цена сверена с историей за 30 дней. Акции быстро заканчиваются.</i>")
    return "\n".join(lines)


def format_product_preview(
    *,
    title: str,
    store_name: str,
    url: str,
    current_price: float,
    median_price: float | None,
    discount_pct: float | None,
    in_stock: bool,
) -> str:
    lines = [
        f"<b>{esc(title)}</b>",
        f"🏪 {esc(store_name)}",
        f"💰 Сейчас: <b>{fmt_byn(current_price)}</b>",
    ]
    if median_price:
        lines.append(f"📊 Обычная цена (медиана 30 дн.): {fmt_byn(median_price)}")
    if discount_pct:
        lines.append(f"📉 Реальная скидка сейчас: {fmt_pct(discount_pct)}")
    lines.append("✅ В наличии" if in_stock else "❌ Нет в наличии")
    lines.append("")
    lines.append("Какую цену отслеживаем?")
    return "\n".join(lines)
