"""Onliner Catalog (catalog.onliner.by) adapter — JSON API + HTML fallback.

IMPORTANT (pre-production checklist):
* ``product_json_template`` / ``search_json_template`` are CONFIG. Before
  enabling, confirm the current public catalog endpoints and response field
  names against a live response — the parser below accepts several common
  shapes (``price`` / ``prices.primary`` / ``price.amount`` ...) and the
  field mapping lives in ``parse_product_json`` only.
* If the JSON API is unavailable, the adapter falls back to HTML parsing
  (JSON-LD -> selectors) via ``HtmlStoreAdapter``.
"""

from __future__ import annotations

from typing import Any

from price_alert_bot.adapters.base import AdapterConfig, ProductData
from price_alert_bot.adapters.html_adapter import HtmlStoreAdapter
from price_alert_bot.adapters.parsers import clean_money


class OnlinerAdapter(HtmlStoreAdapter):
    slug = "onliner"
    config = AdapterConfig(
        slug="onliner",
        name="Onliner Каталог",
        domains=("catalog.onliner.by", "onliner.by"),
        base_url="https://catalog.onliner.by",
        strategy="api",
        # TODO(store): confirm live endpoints/fields before enabling.
        product_json_template="https://catalog.api.onliner.by/products/{external_id}",
        search_json_template="https://catalog.api.onliner.by/search/products?query={query}",
        price_selectors=(
            "[data-price]",
            "[class*='product-card__price']",
            "[class*='price'] .amount",
            ".product-price",
        ),
        old_price_selectors=("[class*='old-price']", "s.price"),
        title_selectors=("h1", "[class*='product-title']"),
        image_selectors=("img[data-src]", ".product-gallery img"),
        buy_button_selectors=("[class*='buy-button']", "a[class*='Buy']"),
    )

    # --- JSON parsing (tolerant to documented shape variants) -------
    @staticmethod
    def _price_from_payload(payload: dict[str, Any]) -> float | None:
        for key in ("price", "current_price", "currentPrice"):
            money = clean_money(payload.get(key))
            if money is not None:
                return money
        prices = payload.get("prices")
        if isinstance(prices, dict):
            for key in ("primary", "price", "amount"):
                money = clean_money(prices.get(key))
                if money is not None:
                    return money
            # {"primary": {"amount": "123.45", "currency": "BYN"}}
            primary = prices.get("primary")
            if isinstance(primary, dict):
                money = clean_money(primary.get("amount") or primary.get("value"))
                if money is not None:
                    return money
        price = payload.get("price")
        if isinstance(price, dict):
            return clean_money(price.get("amount") or price.get("value"))
        return None

    def parse_product_json(self, payload: Any, url: str) -> ProductData:
        if not isinstance(payload, dict):
            raise ValueError("onliner payload is not an object")
        # Some endpoints wrap the product: {"product": {...}}
        data = payload.get("product") if isinstance(payload.get("product"), dict) else payload
        brand = data.get("brand")
        brand_name = (
            brand.get("name") if isinstance(brand, dict) else (brand if isinstance(brand, str) else None)
        )
        images = data.get("images") or data.get("image")
        image_url = None
        if isinstance(images, list) and images:
            first = images[0]
            image_url = first.get("href") or first.get("url") if isinstance(first, dict) else str(first)
        elif isinstance(images, str):
            image_url = images
        status = str(data.get("status") or data.get("availability") or "").lower()
        in_stock = data.get("in_stock", data.get("inStock"))
        if in_stock is None:
            in_stock = "out" not in status and "missing" not in status
        category = data.get("category")
        category_name = (
            category.get("name")
            if isinstance(category, dict)
            else (category if isinstance(category, str) else None)
        )
        return self.make_product(
            external_id=data.get("id") or data.get("external_id") or self.extract_external_id(url),
            url=data.get("url") or data.get("html_url") or url,
            title=data.get("name") or data.get("title") or data.get("full_name"),
            price=self._price_from_payload(data),
            old_store_price=clean_money(data.get("old_price") or data.get("oldPrice")),
            brand=brand_name,
            category_name=category_name,
            image_url=image_url,
            in_stock=bool(in_stock),
            raw={"source": "json_api"},
        )

    def parse_catalog_json(self, payload: Any, *, limit: int = 50) -> list[ProductData]:
        items: Any = payload
        if isinstance(payload, dict):
            items = payload.get("products") or payload.get("items") or payload.get("results") or []
        results: list[ProductData] = []
        if isinstance(items, list):
            for item in items[:limit]:
                if not isinstance(item, dict):
                    continue
                url = item.get("url") or item.get("html_url") or ""
                if not url:
                    continue
                try:
                    results.append(self.parse_product_json(item, str(url)))
                except Exception:
                    continue
        return results

    # --- fetching ----------------------------------------------------
    async def fetch_product_by_url(self, url: str) -> ProductData:
        canonical = self.normalize_url(url)
        template = self.config.product_json_template
        if template:
            try:
                http = await self._require_http()
                external_id = self.extract_external_id(canonical)
                if external_id.isdigit():
                    payload = await http.get_json(template.format(external_id=external_id))
                    return self.parse_product_json(payload, canonical)
            except Exception:
                pass  # fall back to HTML below
        html = await (await self._require_http()).get_text(canonical)
        return self.parse_product_html(html, canonical)

    async def fetch_catalog_batch(self, url_or_query: str, *, limit: int = 50) -> list[ProductData]:
        template = self.config.search_json_template
        if template and not self.can_handle_url(url_or_query):
            http = await self._require_http()
            payload = await http.get_json(template.format(query=url_or_query))
            return self.parse_catalog_json(payload, limit=limit)
        return await super().fetch_catalog_batch(url_or_query, limit=limit)
