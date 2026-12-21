"""5element.by adapter — HTML strategy.

IMPORTANT: verify selectors against a live product page before enabling.
"""

from price_alert_bot.adapters.base import AdapterConfig
from price_alert_bot.adapters.html_adapter import HtmlStoreAdapter


class Element5Adapter(HtmlStoreAdapter):
    slug = "5element"
    config = AdapterConfig(
        slug="5element",
        name="5element.by",
        domains=("5element.by",),
        base_url="https://5element.by",
        strategy="html",
        # TODO(store): verify against live markup.
        price_selectors=(
            "[data-price]",
            ".product-price__current",
            "[class*='price-current']",
            ".current-price",
            ".price",
        ),
        old_price_selectors=(
            ".product-price__old",
            "[class*='price-old']",
            "s.price",
            ".old-price",
        ),
        title_selectors=("h1", ".product-name", "[data-role='product-name']"),
        image_selectors=("img[data-src]", ".product-gallery img"),
        buy_button_selectors=("[data-role='add-to-cart']", ".buy-btn", "button[class*='Buy']"),
    )
