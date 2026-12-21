"""Base store adapter contract.

One adapter per store, registered as a plugin in ``AdapterRegistry``.
Adapters own ONLY store-specific knowledge (selectors / endpoints / JSON
field mapping, all in class-level config). Everything else — fetching,
rate limiting, retries, dedup, matching — lives in workers/services, so a
product watched by 500 users is fetched exactly once per scan cycle.
"""

from __future__ import annotations

import re
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from decimal import Decimal
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from price_alert_bot.adapters.http_client import RateLimitedHttpClient

_TRACKING_PARAMS = {
    "utm_source",
    "utm_medium",
    "utm_campaign",
    "utm_term",
    "utm_content",
    "fbclid",
    "gclid",
    "yclid",
    "_openstat",
    "yclid",
    "odv",
}


class AdapterError(RuntimeError):
    """Unrecoverable adapter failure (parse error, missing price, ...)."""


class ProductNotFoundError(AdapterError):
    pass


class StoreDisabledError(AdapterError):
    """Raised by stub adapters for stores not enabled yet."""


@dataclass(frozen=True)
class ProductData:
    """Adapter-neutral snapshot of one product. Prices always BYN."""

    external_id: str
    url: str
    title: str
    price: Decimal
    old_store_price: Decimal | None = None  # store's struck-through price (display only)
    brand: str | None = None
    category_name: str | None = None
    image_url: str | None = None
    in_stock: bool = True
    currency: str = "BYN"
    raw: dict = field(default_factory=dict, repr=False, compare=False)


@dataclass(frozen=True)
class AdapterConfig:
    """All store-specific knobs in one place — update these, not logic."""

    slug: str
    name: str
    domains: tuple[str, ...]
    base_url: str
    strategy: str = "html"  # api | feed | json_endpoint | html
    # HTML selectors (fallback after JSON-LD / embedded JSON). VERIFY against
    # the live site before enabling a store in production.
    price_selectors: tuple[str, ...] = ()
    old_price_selectors: tuple[str, ...] = ()
    title_selectors: tuple[str, ...] = ()
    image_selectors: tuple[str, ...] = ("img[src]",)
    out_of_stock_phrases: tuple[str, ...] = ("нет в наличии", "закончился", "товар отсутствует")
    stock_selectors: tuple[str, ...] = ()  # elements present only when available
    buy_button_selectors: tuple[str, ...] = ()  # "Купить" button(s)
    # JSON endpoint templates for api/json_endpoint strategies, e.g.
    # "https://api.example.by/products/{external_id}".
    product_json_template: str = ""
    search_json_template: str = ""  # must contain "{query}"


def normalize_url(url: str) -> str:
    """Canonical URL: strip tracking params/fragment, unify host & trailing slash."""
    parts = urlsplit(url.strip())
    host = (parts.hostname or "").lower()
    netloc = host if parts.port in (None, 80, 443) else f"{host}:{parts.port}"
    query = [
        (k, v)
        for k, v in parse_qsl(parts.query, keep_blank_values=False)
        if k.lower() not in _TRACKING_PARAMS and not k.lower().startswith("utm_")
    ]
    path = parts.path or "/"
    if len(path) > 1:
        path = path.rstrip("/")
    scheme = parts.scheme.lower() or "https"
    return urlunsplit((scheme, netloc, path, urlencode(query), ""))


_TRAILING_ID_RE = re.compile(r"(\d{4,})$")


class BaseStoreAdapter(ABC):
    slug: str = ""
    config: AdapterConfig  # set by concrete adapters
    is_enabled: bool = True

    def __init__(
        self, http_client: RateLimitedHttpClient | None = None, *, base_url: str | None = None
    ) -> None:
        self.http = http_client
        self._base_url_override = base_url

    # -- identity -----------------------------------------------------
    def can_handle_url(self, url: str) -> bool:
        if not self.is_enabled:
            return False
        host = (urlsplit(url).hostname or "").lower()
        return any(host == d or host.endswith("." + d) for d in self.config.domains)

    def normalize_url(self, url: str) -> str:  # noqa: B902 - API name per spec
        return normalize_url(url)

    def extract_external_id(self, url: str) -> str:
        """Default: trailing numeric id, else last path segment."""
        parts = urlsplit(url)
        segments = [s for s in parts.path.split("/") if s]
        for seg in reversed(segments):
            # strip file extension (e.g. "-999888.html" -> "-999888")
            if "." in seg:
                seg = seg.rsplit(".", 1)[0]
            m = _TRAILING_ID_RE.search(seg)
            if m:
                return m.group(1)
        if segments:
            return segments[-1]
        # ?product_id=123 style URLs
        for k, v in parse_qsl(parts.query):
            if k.lower() in {"product_id", "productid", "id", "pid"} and v:
                return v
        raise AdapterError(f"cannot extract external_id from {url!r}")

    # -- fetching -----------------------------------------------------
    @abstractmethod
    async def fetch_product_by_url(self, url: str) -> ProductData:
        """Fetch one product by its canonical URL."""

    async def fetch_catalog_batch(self, url_or_query: str, *, limit: int = 50) -> list[ProductData]:
        """Fetch a listing (category page / search). Default: unsupported."""
        raise NotImplementedError(f"{self.slug}: catalog batch not configured for this adapter yet")

    # -- helpers ------------------------------------------------------
    async def _require_http(self) -> RateLimitedHttpClient:
        if self.http is None:
            raise AdapterError(f"{self.slug}: no HTTP client configured")
        return self.http

    def make_product(self, **kwargs) -> ProductData:
        """Coerce loose parser values into a validated ProductData."""
        price = kwargs.get("price")
        if price is None or float(price) <= 0:
            raise ProductNotFoundError(f"{self.slug}: no valid price for {kwargs.get('url')}")
        title = str(kwargs.get("title") or "").strip()
        if not title:
            raise AdapterError(f"{self.slug}: empty title for {kwargs.get('url')}")
        return ProductData(
            external_id=str(kwargs["external_id"]),
            url=self.normalize_url(str(kwargs["url"])),
            title=title,
            price=Decimal(str(round(float(price), 2))),
            old_store_price=(
                Decimal(str(round(float(kwargs["old_store_price"]), 2)))
                if kwargs.get("old_store_price")
                else None
            ),
            brand=kwargs.get("brand"),
            category_name=kwargs.get("category_name"),
            image_url=kwargs.get("image_url"),
            in_stock=bool(kwargs.get("in_stock", True)),
            currency=str(kwargs.get("currency") or "BYN").upper(),
            raw=kwargs.get("raw") or {},
        )
