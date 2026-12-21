"""21vek.by adapter — HTML strategy.

IMPORTANT: verify selectors against a live product page before enabling.
Product URLs look like https://21vek.by/products/<slug>-<id>.html — the
default external-id extractor uses the trailing numeric id.
"""

from price_alert_bot.adapters.base import AdapterConfig
from price_alert_bot.adapters.html_adapter import HtmlStoreAdapter


class Vek21Adapter(HtmlStoreAdapter):
    slug = "21vek"
    config = AdapterConfig(
        slug="21vek",
        name="21vek.by",
        domains=("21vek.by",),
        base_url="https://21vek.by",
        strategy="html",
        # TODO(store): verify against live markup.
        price_selectors=(
            "[data-price]",
            ".product-buy__price",
            "[class*='ProductCardPrice']",
            "[class*='price-current']",
            ".price",
        ),
        old_price_selectors=(
            "[class*='price-old']",
            "s.price",
            ".old-price",
            "[class*='ProductCardOldPrice']",
        ),
        title_selectors=("h1", "[class*='ProductName']", "[data-role='product-name']"),
        image_selectors=("img[data-src]", ".product__image img"),
        buy_button_selectors=("[data-role='add-to-cart']", "button[class*='BuyButton']"),
    )
