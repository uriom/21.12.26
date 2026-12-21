from __future__ import annotations

import json

import pytest

from price_alert_bot.adapters.base import ProductData, StoreDisabledError
from price_alert_bot.adapters.dns import DnsAdapter
from price_alert_bot.adapters.element5 import Element5Adapter
from price_alert_bot.adapters.parsers import clean_money
from price_alert_bot.adapters.registry import build_default_registry
from price_alert_bot.adapters.vek21 import Vek21Adapter
from price_alert_bot.adapters.onliner import OnlinerAdapter


class FakeHttp:
    """Duck-typed stand-in for RateLimitedHttpClient (adapters only call get_text/get_json)."""

    def __init__(self, text: str = "", json_data=None):
        self._text = text
        self._json = json_data
        self.requests: list[str] = []

    async def get_text(self, url: str) -> str:
        self.requests.append(url)
        return self._text

    async def get_json(self, url: str):
        self.requests.append(url)
        return self._json


class TestCleanMoney:
    def test_byn_formats(self):
        assert clean_money("1 099,00 руб.") == 1099.00
        assert clean_money("1\xa0099,00 BYN") == 1099.00
        assert clean_money("1099") == 1099.0
        assert clean_money(42.5) == 42.5
        assert clean_money("нет цены") is None
        assert clean_money(None) is None
        assert clean_money(0) is None


class TestRegistry:
    def test_resolves_enabled_stores(self):
        reg = build_default_registry()
        assert reg.resolve("https://www.dns-shop.by/product/notebook/1234567/").slug == "dns"
        assert reg.resolve("https://21vek.by/products/noutbuk-lenovo-999888.html").slug == "21vek"
        assert reg.resolve("https://5element.by/product/tv-lg-555").slug == "5element"
        assert reg.resolve("https://catalog.onliner.by/mobile/samsung123").slug == "onliner"

    def test_disabled_stores_resolve_but_are_disabled(self):
        reg = build_default_registry()
        for slug, url in [
            ("sila", "https://sila.by/p/1"),
            ("amd", "https://amd.by/x"),
            ("oz", "https://oz.by/p/123"),
            ("oma", "https://oma.by/p/9"),
        ]:
            adapter = reg.resolve(url)
            assert adapter is not None and adapter.slug == slug
            assert adapter.is_enabled is False

    def test_wildberries_and_ozon_never_resolve(self):
        reg = build_default_registry()
        assert reg.resolve("https://www.wildberries.by/catalog/123.htm") is None
        assert reg.resolve("https://www.ozon.by/product/123") is None

    def test_enabled_slugs_exact(self):
        reg = build_default_registry()
        assert {a.slug for a in reg.enabled()} == {"dns", "21vek", "5element", "onliner"}


class TestNormalizeAndIds:
    def test_strips_tracking_params_and_fragment(self):
        a = DnsAdapter(FakeHttp())  # type: ignore[arg-type]
        out = a.normalize_url("https://www.DNS-SHOP.by/product/abc-1234567/?utm_source=x&fbclid=zzz#reviews")
        assert out == "https://www.dns-shop.by/product/abc-1234567"

    def test_extract_external_id(self):
        a = DnsAdapter(FakeHttp())  # type: ignore[arg-type]
        assert a.extract_external_id("https://www.dns-shop.by/product/noutbuk/1234567/") == "1234567"
        v = Vek21Adapter(FakeHttp())  # type: ignore[arg-type]
        assert v.extract_external_id("https://21vek.by/products/noutbuk-lenovo-999888.html") == "999888"

    def test_can_handle_url(self):
        assert DnsAdapter(FakeHttp()).can_handle_url("https://dns-shop.by/x")  # type: ignore[arg-type]
        assert not DnsAdapter(FakeHttp()).can_handle_url("https://example.by/x")  # type: ignore[arg-type]


class TestParsing:
    def test_dns_json_ld(self, fixture_text):
        adapter = DnsAdapter(FakeHttp())  # type: ignore[arg-type]
        p = adapter.parse_product_html(
            fixture_text("dns_product.html"), "https://www.dns-shop.by/product/x/1234567/"
        )
        assert isinstance(p, ProductData)
        assert p.external_id == "1234567"
        assert p.price == pytest.approx(1099.00)
        assert "Samsung" in p.title and p.brand == "Samsung"
        assert p.in_stock is True
        assert p.currency == "BYN"

    def test_21vek_selectors(self, fixture_text):
        adapter = Vek21Adapter(FakeHttp())  # type: ignore[arg-type]
        p = adapter.parse_product_html(
            fixture_text("21vek_product.html"), "https://21vek.by/products/noutbuk-174950.html"
        )
        assert p.price == pytest.approx(1749.50)
        assert p.old_store_price == pytest.approx(2099.00)
        assert "Lenovo" in p.title
        assert p.in_stock is True

    def test_5element_selectors(self, fixture_text):
        adapter = Element5Adapter(FakeHttp())  # type: ignore[arg-type]
        p = adapter.parse_product_html(
            fixture_text("5element_product.html"), "https://5element.by/product/tv-555"
        )
        assert p.price == pytest.approx(1499.00)
        assert p.old_store_price == pytest.approx(1799.00)

    def test_onliner_json_api_shape(self, fixture_text):
        adapter = OnlinerAdapter(FakeHttp())  # type: ignore[arg-type]
        payload = json.loads(fixture_text("onliner_product.json"))
        p = adapter.parse_product_json(payload, "https://catalog.onliner.by/mobile/x")
        assert p.external_id == "987654"
        assert p.price == pytest.approx(2799.00)
        assert p.old_store_price == pytest.approx(3199.00)
        assert p.brand == "Apple"
        assert p.in_stock is True

    def test_onliner_flat_price_shape(self):
        adapter = OnlinerAdapter(FakeHttp())  # type: ignore[arg-type]
        p = adapter.parse_product_json(
            {"id": 42, "name": "Товар", "price": "100.5", "url": "https://catalog.onliner.by/p/42"},
            "https://catalog.onliner.by/p/42",
        )
        assert p.price == pytest.approx(100.50)

    def test_onliner_catalog_json(self, fixture_text):
        adapter = OnlinerAdapter(FakeHttp())  # type: ignore[arg-type]
        payload = {"products": [json.loads(fixture_text("onliner_product.json"))]}
        items = adapter.parse_catalog_json(payload)
        assert len(items) == 1 and items[0].price == pytest.approx(2799.00)


class TestFetchWithFakeHttp:
    async def test_dns_fetch_by_url(self, fixture_text):
        http = FakeHttp(text=fixture_text("dns_product.html"))
        adapter = DnsAdapter(http)  # type: ignore[arg-type]
        p = await adapter.fetch_product_by_url("https://www.dns-shop.by/product/x/1234567/?utm_medium=cpc")
        assert p.price == pytest.approx(1099.00)
        assert http.requests == ["https://www.dns-shop.by/product/x/1234567"]

    async def test_onliner_fetch_uses_json_endpoint(self, fixture_text):
        http = FakeHttp(json_data=json.loads(fixture_text("onliner_product.json")))
        adapter = OnlinerAdapter(http)  # type: ignore[arg-type]
        p = await adapter.fetch_product_by_url("https://catalog.onliner.by/mobile/products/987654")
        assert p.external_id == "987654"
        assert "catalog.api.onliner.by" in http.requests[0]

    async def test_disabled_adapter_raises(self):
        reg = build_default_registry()
        sila = reg.get_by_slug("sila")
        assert sila is not None
        with pytest.raises(StoreDisabledError):
            await sila.fetch_product_by_url("https://sila.by/product/1")

    async def test_dns_catalog_batch_from_json_ld(self):
        html = """
        <html><head><script type="application/ld+json">
        {"@type":"ItemList","itemListElement":[
          {"@type":"Product","name":"Товар A","url":"https://www.dns-shop.by/product/a/1111111",
           "offers":{"price":"500","priceCurrency":"BYN"}},
          {"@type":"Product","name":"Товар B","url":"https://www.dns-shop.by/product/b/2222222",
           "offers":{"price":"700","priceCurrency":"BYN"}}
        ]}
        </script></head><body></body></html>
        """
        http = FakeHttp(text=html)
        adapter = DnsAdapter(http)  # type: ignore[arg-type]
        batch = await adapter.fetch_catalog_batch("https://www.dns-shop.by/catalog/elektronika/")
        assert [p.external_id for p in batch] == ["1111111", "2222222"]
        assert batch[0].price == pytest.approx(500)
