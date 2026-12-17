"""Page fetchers: Playwright (JS rendering) with an httpx fallback.

Both share one retry/backoff policy (BaseFetcher.fetch). Neither tries to evade
bot protection: a challenge page is detected, flagged `blocked=True`, and skipped.
"""
from __future__ import annotations

import asyncio
import random
import re
import time
from dataclasses import dataclass
from typing import Optional, Protocol

import httpx

from app.config import Settings
from app.utils.logger import get_logger

try:
    from playwright.async_api import Error as PlaywrightError
    from playwright.async_api import TimeoutError as PlaywrightTimeout
    from playwright.async_api import async_playwright
    PLAYWRIGHT_AVAILABLE = True
except ImportError:  # pragma: no cover
    PLAYWRIGHT_AVAILABLE = False

logger = get_logger("browser")

_BLOCK_TITLE = re.compile(
    r"just a moment|attention required|access denied|verify you are human|are you a robot|security check|captcha",
    re.I,
)
_BLOCK_BODY = ("cf-chl", "challenge-platform", "px-captcha", "datadome", "g-recaptcha-response")


class BrowserUnavailable(RuntimeError):
    """Playwright/Chromium could not be started."""


@dataclass
class FetchResult:
    url: str
    final_url: str = ""
    status: Optional[int] = None
    html: str = ""
    error: Optional[str] = None       # short machine-readable reason
    blocked: bool = False             # bot wall / 403 / 429 - we do NOT bypass these
    retryable: bool = False
    retry_after: Optional[float] = None
    elapsed: float = 0.0

    @property
    def ok(self) -> bool:
        return self.error is None and self.status is not None and 200 <= self.status < 300 and bool(self.html)


class Fetcher(Protocol):
    async def fetch(self, url: str) -> FetchResult: ...
    async def close(self) -> None: ...


def looks_like_bot_wall(status: Optional[int], html: str) -> bool:
    head = (html or "")[:6000]
    title = re.search(r"<title[^>]*>(.*?)</title>", head, re.I | re.S)
    if title and _BLOCK_TITLE.search(title.group(1)):
        return True
    if status in (403, 429, 503):
        low = head.lower()
        return any(m in low for m in _BLOCK_BODY) or status in (403, 429)
    return False


def _classify_error(message: str) -> tuple[str, bool]:
    """-> (short reason, retryable)."""
    m = message.lower()
    if any(k in m for k in ("name_not_resolved", "name or service not known", "nodename nor servname",
                            "getaddrinfo", "temporary failure in name resolution", "could not resolve")):
        return "dns_error", False
    if "cert" in m or "ssl" in m:
        return "tls_error", False
    if "timeout" in m or "timed out" in m:
        return "timeout", True
    if any(k in m for k in ("connection", "reset", "refused", "network", "disconnected")):
        return "connection_error", True
    if "download is starting" in m:
        return "non_html_content", False
    return "fetch_error", True


class BaseFetcher:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    async def _attempt(self, url: str) -> FetchResult:  # pragma: no cover - abstract
        raise NotImplementedError

    async def fetch(self, url: str) -> FetchResult:
        """Fetch with bounded retries + exponential backoff. Never raises."""
        last = FetchResult(url=url, error="not_attempted")
        for attempt in range(1, self.settings.max_retries + 1):
            started = time.monotonic()
            try:
                last = await self._attempt(url)
            except Exception as exc:  # defensive: a fetcher bug must not kill the run
                reason, retryable = _classify_error(f"{type(exc).__name__}: {exc}")
                last = FetchResult(url=url, error=reason, retryable=retryable)
            last.elapsed = round(time.monotonic() - started, 2)
            if not last.retryable or attempt == self.settings.max_retries:
                break
            delay = last.retry_after or min(2 ** attempt + random.random(), 15.0)
            logger.warning("Retry %d/%d for %s in %.1fs (%s)", attempt, self.settings.max_retries - 1,
                           url, delay, last.error or last.status)
            await asyncio.sleep(delay)
        return last

    async def close(self) -> None:  # pragma: no cover
        return None

    @staticmethod
    def _finish(url: str, final_url: str, status: Optional[int], html: str,
                content_type: str, retry_after_header: Optional[str]) -> FetchResult:
        res = FetchResult(url=url, final_url=final_url or url, status=status, html=html)
        if content_type and "html" not in content_type.lower() and "xml" not in content_type.lower():
            res.error, res.html = "non_html_content", ""
            return res
        if looks_like_bot_wall(status, html):
            res.blocked, res.error = True, "blocked_by_bot_protection"
            res.retryable = status == 429
        elif status == 429:
            res.error, res.retryable = "rate_limited", True
        elif status and status >= 500:
            res.error, res.retryable = f"http_{status}", True
        elif status and status >= 400:
            res.error = f"http_{status}"
        if status == 429 and retry_after_header:
            try:
                res.retry_after = min(float(retry_after_header), 20.0)
            except ValueError:
                pass
        return res


class HttpxFetcher(BaseFetcher):
    """Plain HTTP (no JavaScript). Used when the browser is unavailable or disabled."""

    def __init__(self, settings: Settings, client: Optional[httpx.AsyncClient] = None) -> None:
        super().__init__(settings)
        self._client = client or httpx.AsyncClient(
            follow_redirects=True,
            timeout=settings.request_timeout,
            headers={"User-Agent": settings.user_agent, "Accept": "text/html,application/xhtml+xml"},
        )

    async def _attempt(self, url: str) -> FetchResult:
        try:
            resp = await self._client.get(url)
        except httpx.TimeoutException:
            return FetchResult(url=url, error="timeout", retryable=True)
        except httpx.TooManyRedirects:
            return FetchResult(url=url, error="too_many_redirects")
        except httpx.HTTPError as exc:
            reason, retryable = _classify_error(f"{type(exc).__name__}: {exc}")
            return FetchResult(url=url, error=reason, retryable=retryable)
        return self._finish(url, str(resp.url), resp.status_code, resp.text,
                            resp.headers.get("content-type", ""), resp.headers.get("retry-after"))

    async def close(self) -> None:
        await self._client.aclose()


class BrowserManager:
    """Owns ONE Chromium process shared by all domains (each domain gets its own context)."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._pw = None
        self._browser = None

    async def start(self) -> None:
        if not PLAYWRIGHT_AVAILABLE:
            raise BrowserUnavailable("playwright package is not installed")
        try:
            self._pw = await async_playwright().start()
            self._browser = await self._pw.chromium.launch(headless=self.settings.headless)
        except Exception as exc:
            await self.close()
            raise BrowserUnavailable(
                f"{type(exc).__name__}: {str(exc).splitlines()[0] if str(exc) else ''} "
                "(did you run `python -m playwright install chromium`?)"
            ) from exc
        logger.info("Headless Chromium started")

    async def new_fetcher(self) -> "PlaywrightFetcher":
        assert self._browser is not None, "BrowserManager.start() was not called"
        context = await self._browser.new_context(
            viewport={"width": 1366, "height": 900},
            ignore_https_errors=False,
            java_script_enabled=True,
        )
        # Skip heavy assets: faster pages, and we only need text.
        await context.route(
            "**/*",
            lambda route: route.abort()
            if route.request.resource_type in {"image", "media", "font"}
            else route.continue_(),
        )
        return PlaywrightFetcher(self.settings, context)

    async def close(self) -> None:
        try:
            if self._browser:
                await self._browser.close()
            if self._pw:
                await self._pw.stop()
        except Exception as exc:  # pragma: no cover
            logger.debug("Browser shutdown issue: %s", exc)
        finally:
            self._browser = self._pw = None


class PlaywrightFetcher(BaseFetcher):
    def __init__(self, settings: Settings, context) -> None:
        super().__init__(settings)
        self._context = context

    async def _attempt(self, url: str) -> FetchResult:
        timeout_ms = self.settings.request_timeout * 1000
        page = await self._context.new_page()
        try:
            try:
                resp = await page.goto(url, wait_until="domcontentloaded", timeout=timeout_ms)
            except PlaywrightTimeout:
                return FetchResult(url=url, error="timeout", retryable=True)
            except PlaywrightError as exc:
                reason, retryable = _classify_error(str(exc))
                return FetchResult(url=url, error=reason, retryable=retryable)
            try:  # let XHR-driven content settle, but never wait long
                await page.wait_for_load_state("networkidle", timeout=min(6000, timeout_ms))
            except PlaywrightTimeout:
                pass
            await self._scroll(page)  # trigger lazy-loaded team grids / footers
            html = await page.content()
            headers = resp.headers if resp else {}
            return self._finish(url, page.url, resp.status if resp else None, html,
                                headers.get("content-type", "text/html"), headers.get("retry-after"))
        finally:
            await page.close()

    @staticmethod
    async def _scroll(page) -> None:
        try:
            await page.evaluate(
                "async () => { for (let i = 0; i < 4; i++) {"
                " window.scrollBy(0, document.body.scrollHeight);"
                " await new Promise(r => setTimeout(r, 250)); } }"
            )
        except Exception:
            pass  # scrolling is best-effort

    async def close(self) -> None:
        try:
            await self._context.close()
        except Exception:  # pragma: no cover
            pass
