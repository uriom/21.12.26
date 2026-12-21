"""Disabled store stubs.

Each entry becomes a ``stores`` row with ``is_active=False`` (see
``price_alert_bot.db.seed``) and a ``DisabledStoreAdapter`` in the registry.
To enable a store: implement its adapter module (copy an HTML adapter and
fill ``AdapterConfig``), register it in ``registry.ACTIVE_ADAPTER_CLASSES``
and flip ``is_active`` — no core code changes required.
"""

from __future__ import annotations

from dataclasses import dataclass

from price_alert_bot.adapters.base import AdapterConfig, BaseStoreAdapter, ProductData, StoreDisabledError


@dataclass(frozen=True)
class StubStore:
    slug: str
    name: str
    base_url: str
    domains: tuple[str, ...]
    planned_strategy: str = "html"


STUB_STORES: tuple[StubStore, ...] = (
    StubStore("sila", "Sila.by", "https://sila.by", ("sila.by",)),
    StubStore("amd", "AMD.by", "https://amd.by", ("amd.by",)),
    StubStore("newton", "Newton.by", "https://newton.by", ("newton.by",)),
    StubStore("7745", "7745.by", "https://7745.by", ("7745.by",)),
    StubStore("emall", "Emall.by", "https://emall.by", ("emall.by",)),
    StubStore("goldapple", "Gold Apple BY", "https://goldapple.by", ("goldapple.by",)),
    StubStore("oz", "OZ.by", "https://oz.by", ("oz.by",)),
    StubStore("oma", "OMA", "https://oma.by", ("oma.by",)),
)


class DisabledStoreAdapter(BaseStoreAdapter):
    """Placeholder adapter: recognizes its URLs but refuses to fetch."""

    is_enabled = False

    def __init__(self, stub: StubStore) -> None:
        super().__init__(None)
        self.stub = stub
        self.slug = stub.slug
        self.config = AdapterConfig(
            slug=stub.slug,
            name=stub.name,
            domains=stub.domains,
            base_url=stub.base_url,
            strategy=stub.planned_strategy,
        )

    async def fetch_product_by_url(self, url: str) -> ProductData:
        raise StoreDisabledError(f"store {self.slug} is not enabled yet")

    async def fetch_catalog_batch(self, url_or_query: str, *, limit: int = 50) -> list[ProductData]:
        raise StoreDisabledError(f"store {self.slug} is not enabled yet")
