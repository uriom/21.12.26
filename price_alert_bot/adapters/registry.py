"""AdapterRegistry: stores are plugins, resolved by URL host or slug.

Wildberries / Ozon are deliberately absent — never register them here.
"""

from __future__ import annotations

from urllib.parse import urlsplit

from price_alert_bot.adapters.base import BaseStoreAdapter
from price_alert_bot.adapters.dns import DnsAdapter
from price_alert_bot.adapters.element5 import Element5Adapter
from price_alert_bot.adapters.http_client import RateLimitedHttpClient
from price_alert_bot.adapters.onliner import OnlinerAdapter
from price_alert_bot.adapters.stubs import STUB_STORES, DisabledStoreAdapter
from price_alert_bot.adapters.vek21 import Vek21Adapter

ACTIVE_ADAPTER_CLASSES: tuple[type[BaseStoreAdapter], ...] = (
    DnsAdapter,
    Vek21Adapter,
    Element5Adapter,
    OnlinerAdapter,
)

DISABLED_STORE_SLUGS: tuple[str, ...] = tuple(s.slug for s in STUB_STORES)


class AdapterRegistry:
    def __init__(self, adapters: list[BaseStoreAdapter]) -> None:
        self._adapters = adapters
        self._by_slug = {a.slug: a for a in adapters}

    def all(self) -> list[BaseStoreAdapter]:
        return list(self._adapters)

    def enabled(self) -> list[BaseStoreAdapter]:
        return [a for a in self._adapters if a.is_enabled]

    def get_by_slug(self, slug: str) -> BaseStoreAdapter | None:
        return self._by_slug.get(slug.lower())

    @staticmethod
    def _host_matches(domains: tuple[str, ...], url: str) -> bool:
        host = (urlsplit(url).hostname or "").lower()
        return any(host == d or host.endswith("." + d) for d in domains)

    def resolve(self, url: str) -> BaseStoreAdapter | None:
        """Best adapter for a URL (enabled adapters first)."""
        for adapter in self.enabled():
            if adapter.can_handle_url(url):
                return adapter
        # Disabled stubs still resolve so callers can say "store soon" instead
        # of "store not supported".
        for adapter in self._adapters:
            if self._host_matches(adapter.config.domains, url):
                return adapter
        return None


def build_default_registry(http_client: RateLimitedHttpClient | None = None) -> AdapterRegistry:
    adapters: list[BaseStoreAdapter] = []
    for cls in ACTIVE_ADAPTER_CLASSES:
        adapters.append(cls(http_client))  # type: ignore[arg-type]
    for stub in STUB_STORES:
        adapters.append(DisabledStoreAdapter(stub))
    return AdapterRegistry(adapters)
