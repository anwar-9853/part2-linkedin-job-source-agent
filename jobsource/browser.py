"""Headless Chromium renderer (Playwright).

Many careers pages are JavaScript apps whose job list (or ATS iframe) only
appears after rendering. We render the page, record *every network request*
(ATS boards are usually fetched from their API) and every frame URL.
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import Optional

from .net import UA


@dataclass
class Rendered:
    url: str
    final_url: str
    html: str = ""
    requests: list[str] = field(default_factory=list)
    frames: list[str] = field(default_factory=list)
    links: list[tuple[str, str]] = field(default_factory=list)  # (href, text)
    error: Optional[str] = None


class Browser:
    def __init__(self, max_pages: int = 3):
        self._pw = None
        self._browser = None
        self._lock = asyncio.Lock()
        self._sem = asyncio.Semaphore(max_pages)

    async def _ensure(self):
        async with self._lock:
            if self._browser is None:
                from playwright.async_api import async_playwright
                self._pw = await async_playwright().start()
                self._browser = await self._pw.chromium.launch(
                    headless=True, args=["--no-sandbox", "--disable-dev-shm-usage"]
                )

    async def close(self):
        if self._browser:
            await self._browser.close()
        if self._pw:
            await self._pw.stop()
        self._browser = self._pw = None

    async def render(self, url: str, timeout_ms: int = 15000) -> Rendered:
        await self._ensure()
        out = Rendered(url=url, final_url=url)
        async with self._sem:
            ctx = await self._browser.new_context(user_agent=UA, viewport={"width": 1366, "height": 900},
                                                  locale="en-US")
            page = await ctx.new_page()
            page.on("request", lambda req: out.requests.append(req.url))

            # Images/fonts/media are irrelevant for link discovery: skip them for speed.
            async def _route(route):
                if route.request.resource_type in ("image", "media", "font"):
                    await route.abort()
                else:
                    await route.continue_()
            await page.route("**/*", _route)
            try:
                await page.goto(url, wait_until="domcontentloaded", timeout=timeout_ms)
                try:
                    await page.wait_for_load_state("networkidle", timeout=5000)
                except Exception:
                    pass
                # Lazy-loaded job widgets often appear on scroll.
                for _ in range(3):
                    await page.mouse.wheel(0, 2500)
                    await page.wait_for_timeout(500)
                out.final_url = page.url
                out.html = await page.content()
                out.frames = [f.url for f in page.frames if f.url and f.url != "about:blank"]
                out.links = await page.eval_on_selector_all(
                    "a[href]",
                    "els => els.map(e => [e.href, (e.innerText || e.getAttribute('aria-label') || '').trim().slice(0,120)])",
                )
            except Exception as e:  # timeouts, navigation errors, crashes
                out.error = f"{type(e).__name__}: {str(e)[:160]}"
            finally:
                await ctx.close()
        return out
