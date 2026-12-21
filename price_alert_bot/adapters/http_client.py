"""Rate-limited async HTTP client shared by all store adapters.

Rules enforced here (single place, not per-adapter):
* per-domain concurrency + minimum interval derived from ``rate_limit_rpm``;
* exponential backoff with jitter on 429 / 5xx, honoring ``Retry-After``;
* configured User-Agent and optional proxy;
* short timeout so one slow store cannot stall a scan batch.
"""

from __future__ import annotations

import asyncio
import random
import time
from urllib.parse import urlparse

import httpx
import structlog

log = structlog.get_logger(__name__)


class HttpFetchError(RuntimeError):
    pass


class RateLimitedHttpClient:
    def __init__(
        self,
        *,
        user_agent: str,
        proxy: str = "",
        default_rpm: int = 30,
        timeout: float = 20.0,
        max_retries: int = 3,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._user_agent = user_agent
        self._default_rpm = max(1, default_rpm)
        self._timeout = timeout
        self._max_retries = max_retries
        self._transport = transport
        self._locks: dict[str, asyncio.Lock] = {}
        self._next_allowed: dict[str, float] = {}
        self._rpm_by_domain: dict[str, int] = {}
        self._client: httpx.AsyncClient | None = None
        self._proxy = proxy or None

    def set_domain_rpm(self, domain: str, rpm: int) -> None:
        self._rpm_by_domain[domain.lower()] = max(1, rpm)

    async def _get_client(self) -> httpx.AsyncClient:
        if self._client is None or self._client.is_closed:
            self._client = httpx.AsyncClient(
                headers={"User-Agent": self._user_agent, "Accept-Language": "ru-BY,ru;q=0.9"},
                timeout=self._timeout,
                proxy=self._proxy,
                transport=self._transport,
                follow_redirects=True,
            )
        return self._client

    async def aclose(self) -> None:
        if self._client is not None and not self._client.is_closed:
            await self._client.aclose()

    async def _throttle(self, domain: str) -> None:
        lock = self._locks.setdefault(domain, asyncio.Lock())
        rpm = self._rpm_by_domain.get(domain, self._default_rpm)
        interval = 60.0 / rpm
        async with lock:
            now = time.monotonic()
            wait = self._next_allowed.get(domain, 0.0) - now
            if wait > 0:
                await asyncio.sleep(wait)
            self._next_allowed[domain] = time.monotonic() + interval

    async def get(self, url: str) -> httpx.Response:
        domain = (urlparse(url).hostname or "").lower()
        last_exc: Exception | None = None
        for attempt in range(self._max_retries + 1):
            await self._throttle(domain)
            try:
                client = await self._get_client()
                response = await client.get(url)
            except httpx.HTTPError as exc:  # network-level, retryable
                last_exc = exc
                response = None  # type: ignore[assignment]
            if response is not None:
                if response.status_code == 404:
                    raise HttpFetchError(f"404 for {url}")
                if response.status_code == 429 or response.status_code >= 500:
                    if attempt >= self._max_retries:
                        raise HttpFetchError(f"{response.status_code} for {url} after retries")
                    retry_after = response.headers.get("Retry-After", "")
                    delay = (
                        float(retry_after)
                        if retry_after.replace(".", "").isdigit()
                        else min(30.0, 2**attempt)
                    )
                    delay += random.uniform(0, 0.5)
                    log.warning("http_retry", url=url, status=response.status_code, delay=round(delay, 2))
                    await asyncio.sleep(delay)
                    continue
                response.raise_for_status()
                return response
            if attempt >= self._max_retries:
                raise HttpFetchError(f"request failed for {url}: {last_exc}")
            await asyncio.sleep(min(30.0, 2**attempt) + random.uniform(0, 0.5))
        raise HttpFetchError(f"request failed for {url}: {last_exc}")  # pragma: no cover

    async def get_text(self, url: str) -> str:
        return (await self.get(url)).text

    async def get_json(self, url: str) -> object:
        response = await self.get(url)
        return response.json()
