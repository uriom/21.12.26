"""HTML-strategy adapter base: JSON-LD -> embedded JSON -> CSS selectors.

Concrete adapters supply only ``AdapterConfig`` (selectors, domains) and
override parsing hooks when the store's markup differs.
"""

from __future__ import annotations

from typing import Any

from bs4 import BeautifulSoup

from price_alert_bot.adapters.base import BaseStoreAdapter, ProductData
from price_alert_bot.adapters.parsers import (
    clean_money,
    deep_find_price_dict,
    embedded_json_blobs,
    find_selector_attr,
    find_selector_money,
    find_selector_text,
    parse_json_ld_catalog,
    parse_json_ld_product,
)


class HtmlStoreAdapter(BaseStoreAdapter):
    strategy = "html"

    # --- parsing hooks ---------------------------------------------
    def parse_product_html(self, html: str, url: str) -> ProductData:
        node = parse_json_ld_product(html)
        if node is not None:
            try:
                return self._product_from_json_ld(node, url)
            except Exception:
                pass  # fall through to selectors
        for blob in embedded_json_blobs(html):
            found = deep_find_price_dict(blob)
            if found is not None:
                try:
                    return self._product_from_dict(found, url)
                except Exception:
                    continue
        return self._product_from_selectors(html, url)

    def _product_from_json_ld(self, node: dict[str, Any], url: str) -> ProductData:
        offers = node.get("offers") or {}
        if isinstance(offers, list):
            offers = offers[0] if offers else {}
        availability = str(offers.get("availability", "")) if isinstance(offers, dict) else ""
        brand = node.get("brand")
        if isinstance(brand, dict):
            brand = brand.get("name")
        image = node.get("image")
        if isinstance(image, list):
            image = image[0] if image else None
        return self.make_product(
            external_id=node.get("sku") or node.get("mpn") or self.extract_external_id(url),
            url=url,
            title=node.get("name"),
            price=clean_money(offers.get("price") if isinstance(offers, dict) else None),
            brand=brand,
            category_name=node.get("category"),
            image_url=image if isinstance(image, str) else None,
            in_stock="InStock" in availability if availability else True,
            raw={"source": "json_ld"},
        )

    def _product_from_dict(self, data: dict[str, Any], url: str) -> ProductData:
        price = (
            clean_money(data.get("price"))
            or clean_money(data.get("currentPrice"))
            or clean_money(data.get("current_price"))
        )
        return self.make_product(
            external_id=(data.get("id") or data.get("sku") or self.extract_external_id(url)),
            url=url,
            title=data.get("name") or data.get("title"),
            price=price,
            old_store_price=clean_money(data.get("oldPrice") or data.get("old_price")),
            brand=(data.get("brand") if isinstance(data.get("brand"), str) else None),
            image_url=data.get("image") or data.get("imageUrl"),
            raw={"source": "embedded_json"},
        )

    def _product_from_selectors(self, html: str, url: str) -> ProductData:
        soup = BeautifulSoup(html, "html.parser")
        cfg = self.config
        title = find_selector_text(soup, cfg.title_selectors)
        if not title and soup.title is not None:
            title = soup.title.get_text(strip=True)
        in_stock = self._detect_stock(soup)
        return self.make_product(
            external_id=self.extract_external_id(url),
            url=url,
            title=title,
            price=find_selector_money(soup, cfg.price_selectors),
            old_store_price=find_selector_money(soup, cfg.old_price_selectors),
            image_url=find_selector_attr(soup, cfg.image_selectors, "src")
            or find_selector_attr(soup, cfg.image_selectors, "data-src"),
            in_stock=in_stock,
            raw={"source": "selectors"},
        )

    def _detect_stock(self, soup: BeautifulSoup) -> bool:
        cfg = self.config
        if cfg.buy_button_selectors and soup.select_one(", ".join(cfg.buy_button_selectors)):
            return True
        if cfg.stock_selectors and soup.select_one(", ".join(cfg.stock_selectors)):
            return True
        text = soup.get_text(" ", strip=True).lower()
        return not any(p.lower() in text for p in cfg.out_of_stock_phrases)

    def parse_catalog_html(self, html: str, *, limit: int = 50) -> list[ProductData]:
        """Catalog listing: JSON-LD ItemList first, then selector cards."""
        items: list[ProductData] = []
        seen: set[str] = set()
        for entry in parse_json_ld_catalog(html):
            url = entry.get("url")
            if not url or entry.get("price") is None:
                continue
            url = self.normalize_url(str(url))
            if url in seen:
                continue
            seen.add(url)
            try:
                items.append(
                    self.make_product(
                        external_id=self.extract_external_id(url),
                        url=url,
                        title=entry["name"],
                        price=entry["price"],
                        raw={"source": "json_ld_catalog"},
                    )
                )
            except Exception:
                continue
            if len(items) >= limit:
                return items
        if items:
            return items
        # Selector fallback: product-card links with a price nearby.
        soup = BeautifulSoup(html, "html.parser")
        cfg = self.config
        for card in soup.select(", ".join(cfg.price_selectors) or "a[href]"):
            link = card if card.name == "a" else card.find_parent("a")
            if link is None or not link.get("href"):
                continue
            url = self.normalize_url(link["href"])
            if url in seen or not self.can_handle_url(url):
                continue
            price = clean_money(card.get_text(" ", strip=True))
            title = link.get("title") or link.get_text(" ", strip=True)
            if price is None or not title:
                continue
            seen.add(url)
            try:
                items.append(
                    self.make_product(
                        external_id=self.extract_external_id(url),
                        url=url,
                        title=title,
                        price=price,
                        raw={"source": "selectors_catalog"},
                    )
                )
            except Exception:
                continue
            if len(items) >= limit:
                break
        return items

    # --- fetching ----------------------------------------------------
    async def fetch_product_by_url(self, url: str) -> ProductData:
        http = await self._require_http()
        canonical = self.normalize_url(url)
        html = await http.get_text(canonical)
        return self.parse_product_html(html, canonical)

    async def fetch_catalog_batch(self, url_or_query: str, *, limit: int = 50) -> list[ProductData]:
        if not self.can_handle_url(url_or_query):
            raise ValueError(f"{self.slug}: catalog URL outside store domains: {url_or_query}")
        http = await self._require_http()
        html = await http.get_text(self.normalize_url(url_or_query))
        return self.parse_catalog_html(html, limit=limit)
