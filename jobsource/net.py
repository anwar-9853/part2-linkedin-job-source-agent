"""Shared async HTTP client with sane browser-like defaults and retries."""
from __future__ import annotations

import asyncio
import os
import random
from typing import Optional

import httpx

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
HEADERS = {
    "User-Agent": UA,
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,application/json;q=0.8,*/*;q=0.7",
    "Accept-Language": "en-US,en;q=0.9",
}


def make_client() -> httpx.AsyncClient:
    proxy = os.getenv("HTTP_PROXY_URL") or None  # optional, e.g. a residential proxy for LinkedIn at scale
    return httpx.AsyncClient(
        headers=HEADERS,
        follow_redirects=True,
        timeout=httpx.Timeout(15.0, connect=8.0),
        http2=False,
        proxy=proxy,
        limits=httpx.Limits(max_connections=40, max_keepalive_connections=20),
    )


async def get(
    client: httpx.AsyncClient,
    url: str,
    *,
    retries: int = 2,
    retry_on: tuple[int, ...] = (429, 500, 502, 503, 504, 999),
    timeout: Optional[float] = None,
) -> Optional[httpx.Response]:
    """GET with exponential backoff. Returns None on network failure."""
    for attempt in range(retries + 1):
        try:
            r = await client.get(url, timeout=timeout) if timeout else await client.get(url)
            if r.status_code in retry_on and attempt < retries:
                await asyncio.sleep((2 ** attempt) * 1.5 + random.random())
                continue
            return r
        except (httpx.HTTPError, ValueError):
            if attempt < retries:
                await asyncio.sleep(0.8 * (attempt + 1))
                continue
            return None
    return None
