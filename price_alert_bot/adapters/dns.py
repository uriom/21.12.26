"""DNS (dns-shop.by) adapter — HTML strategy.

IMPORTANT (pre-production checklist):
* Selectors below are the integration point. Before enabling in prod,
  open a live product page and verify `price_selectors` etc.; JSON-LD is
  tried first and usually makes the adapter survive redesigns.
* Respect rate limits (store row ``rate_limit_rpm``) and the site's ToS /
  robots for public pages. No login/CAPTCHA bypass is implemented.
"""

from price_alert_bot.adapters.base import AdapterConfig
from price_alert_bot.adapters.html_adapter import HtmlStoreAdapter


class DnsAdapter(HtmlStoreAdapter):
    slug = "dns"
    config = AdapterConfig(
        slug="dns",
        name="DNS",
        domains=("dns-shop.by",),
        base_url="https://www.dns-shop.by",
        strategy="html",
        # TODO(store): verify against live markup.
        price_selectors=(
            "[data-role='product-price']",
            ".product-buy__price",
            "[class*='price-current']",
            "[data-price]",
        ),
        old_price_selectors=(
            ".product-buy__old-price",
            "[class*='price-old']",
            "s.price",
            ".old-price",
        ),
        title_selectors=("h1", "[data-role='product-name']", ".product-card-top__name"),
        image_selectors=(".product-images__img img", "img[data-src]"),
        buy_button_selectors=(".product-buy__btn", "[data-role='add-to-cart']"),
    )
