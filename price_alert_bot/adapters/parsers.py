"""Shared, store-agnostic parsing helpers.

Strategy order used by HTML adapters (most reliable first):
1. JSON-LD ``Product`` microdata (schema.org) — survives CSS redesigns.
2. Embedded JSON (``__NEXT_DATA__`` / ``window.__data`` style blobs).
3. Configured CSS selectors (``AdapterConfig``) — the part that must be
   re-checked when a store redesigns its pages; keep it in config only.

All money parsing normalizes BYN formats: ``1 234,56 руб.``, ``1234.56``,
non-breaking spaces, ``≈`` prefixes, etc.
"""

from __future__ import annotations

import json
import re
from typing import Any, Iterable

from bs4 import BeautifulSoup

_MONEY_RE = re.compile(r"\d{1,3}(?:[\s\xa0]\d{3})+(?:[.,]\d+)?|\d+(?:[.,]\d+)?")


def clean_money(value: Any) -> float | None:
    """Parse a BYN price from float/int/str/soup-text into a float."""
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value) if float(value) > 0 else None
    text = str(value).replace("\xa0", " ").replace(" ", " ")
    m = _MONEY_RE.search(text)
    if not m:
        return None
    raw = m.group(0).replace(" ", "").replace("\xa0", "")
    if "," in raw and "." in raw:  # 1.234,56  ->  1234.56
        raw = raw.replace(".", "").replace(",", ".")
    elif "," in raw:
        raw = raw.replace(",", ".")
    try:
        result = float(raw)
    except ValueError:
        return None
    return result if result > 0 else None


def _iter_ld_nodes(data: Any) -> Iterable[dict]:
    if isinstance(data, dict):
        yield data
        for key in ("@graph", "itemListElement", "item", "mainEntity"):
            sub = data.get(key)
            if isinstance(sub, (dict, list)):
                yield from _iter_ld_nodes(sub)
    elif isinstance(data, list):
        for item in data:
            yield from _iter_ld_nodes(item)


def parse_json_ld_product(html: str) -> dict[str, Any] | None:
    """Return the raw schema.org Product node from JSON-LD blocks, if any."""
    soup = BeautifulSoup(html, "html.parser")
    for script in soup.find_all("script", attrs={"type": "application/ld+json"}):
        try:
            data = json.loads(script.string or "")
        except (json.JSONDecodeError, TypeError):
            continue
        for node in _iter_ld_nodes(data):
            types = node.get("@type")
            if types == "Product" or (isinstance(types, list) and "Product" in types):
                return node
    return None


def parse_json_ld_catalog(html: str) -> list[dict[str, Any]]:
    """ItemList entries (name/url/price) for catalog-listing pages."""
    soup = BeautifulSoup(html, "html.parser")
    results: list[dict[str, Any]] = []
    for script in soup.find_all("script", attrs={"type": "application/ld+json"}):
        try:
            data = json.loads(script.string or "")
        except (json.JSONDecodeError, TypeError):
            continue
        for node in _iter_ld_nodes(data):
            offers = node.get("offers") or {}
            price = clean_money(offers.get("price") if isinstance(offers, dict) else None)
            name = node.get("name")
            url = node.get("url")
            if name and (price is not None or url):
                results.append({"name": name, "url": url, "price": price, "node": node})
    return results


def find_selector_text(soup: BeautifulSoup, selectors: Iterable[str]) -> str | None:
    for sel in selectors:
        el = soup.select_one(sel)
        if el is not None:
            text = el.get_text(" ", strip=True)
            if text:
                return text
    return None


def find_selector_attr(soup: BeautifulSoup, selectors: Iterable[str], attr: str) -> str | None:
    for sel in selectors:
        el = soup.select_one(sel)
        if el is not None:
            val = el.get(attr)
            if val:
                return str(val)
    return None


def find_selector_money(soup: BeautifulSoup, selectors: Iterable[str]) -> float | None:
    for sel in selectors:
        el = soup.select_one(sel)
        if el is None:
            continue
        # data-price style attributes are the most stable signal on BY stores.
        for attr in ("data-price", "data-current-price", "content", "value"):
            val = el.get(attr)
            money = clean_money(val) if val else None
            if money is not None:
                return money
        money = clean_money(el.get_text(" ", strip=True))
        if money is not None:
            return money
    return None


def embedded_json_blobs(html: str) -> list[Any]:
    """Parse common embedded-JSON script blobs (__NEXT_DATA__, ld+json excluded)."""
    soup = BeautifulSoup(html, "html.parser")
    blobs: list[Any] = []
    for script in soup.find_all("script"):
        sid = script.get("id") or ""
        if sid == "__NEXT_DATA__":
            try:
                blobs.append(json.loads(script.string or ""))
            except (json.JSONDecodeError, TypeError):
                pass
    return blobs


def deep_find_price_dict(data: Any, depth: int = 0) -> dict | None:
    """Best-effort search for a dict that looks like a product (name + price)."""
    if depth > 8:
        return None
    if isinstance(data, dict):
        keys = {str(k).lower() for k in data}
        if ({"name", "title"} & keys) and ({"price", "currentprice", "current_price", "cost"} & keys):
            return data
        for value in data.values():
            found = deep_find_price_dict(value, depth + 1)
            if found is not None:
                return found
    elif isinstance(data, list):
        for item in data:
            found = deep_find_price_dict(item, depth + 1)
            if found is not None:
                return found
    return None
