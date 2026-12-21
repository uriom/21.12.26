"""Price-history PNG charts (headless matplotlib Agg -> BytesIO).

The bot sends the PNG bytes directly with ``BufferedInputFile``; nothing
touches disk, so the chart service is safe under multiple workers.
"""

from __future__ import annotations

import io
import statistics
from collections.abc import Sequence
from datetime import datetime

import matplotlib

matplotlib.use("Agg")  # headless; must run before pyplot import
import matplotlib.pyplot as plt  # noqa: E402
import matplotlib.dates as mdates  # noqa: E402

from price_alert_bot.domain.discount import PricePoint  # noqa: E402


def chart_stats_text(points: Sequence[PricePoint]) -> dict[str, float | None]:
    prices = [p.price_float for p in points if p.price_float > 0]
    if not prices:
        return {"min": None, "median": None, "max": None, "current": None}
    return {
        "min": min(prices),
        "median": float(statistics.median(prices)),
        "max": max(prices),
        "current": prices[-1],
    }


def build_price_chart(
    *,
    title: str,
    points: Sequence[PricePoint],
    median_price: float | None = None,
    current_price: float | None = None,
) -> bytes:
    """Render a PNG price chart. ``points`` should be daily-deduplicated."""
    valid = [p for p in points if p.price_float > 0]
    if not valid:
        raise ValueError("no valid price points for chart")

    stats = chart_stats_text(valid)
    med = median_price if median_price is not None else stats["median"]
    cur = current_price if current_price is not None else stats["current"]

    fig, ax = plt.subplots(figsize=(10, 4.5), dpi=150)
    xs: list[datetime] = [p.recorded_at for p in valid]
    ys: list[float] = [p.price_float for p in valid]
    ax.plot(xs, ys, marker="o", markersize=3, linewidth=1.8, label="Цена, BYN")
    ax.fill_between(xs, ys, alpha=0.12)

    if med is not None:
        ax.axhline(med, linestyle="--", linewidth=1.2, color="tab:orange", label=f"Медиана: {med:,.2f} BYN")
    if cur is not None:
        ax.scatter([xs[-1]], [cur], s=70, zorder=5, color="tab:red", label=f"Сейчас: {cur:,.2f} BYN")

    ax.set_title(title[:110], fontsize=11, loc="left")
    ax.set_ylabel("BYN")
    ax.yaxis.set_major_formatter(lambda v, _: f"{v:,.0f}")
    ax.xaxis.set_major_formatter(mdates.DateFormatter("%d.%m"))
    ax.xaxis.set_major_locator(mdates.AutoDateLocator(minticks=3, maxticks=8))
    fig.autofmt_xdate(rotation=30)
    ax.grid(True, alpha=0.3)
    ax.legend(loc="best", fontsize=8)

    stats_line = (
        f"Мин: {stats['min']:,.2f}  ·  Медиана: {(med or 0):,.2f}  ·  "
        f"Макс: {stats['max']:,.2f}  ·  Сейчас: {(cur or 0):,.2f} BYN"
    )
    fig.text(0.01, 0.01, stats_line, fontsize=9)
    fig.tight_layout(rect=(0, 0.06, 1, 1))

    buf = io.BytesIO()
    fig.savefig(buf, format="png", bbox_inches="tight")
    plt.close(fig)
    buf.seek(0)
    return buf.getvalue()
