"""Autonomous, polite, bounded crawl of one company domain."""
from __future__ import annotations

import asyncio
import heapq
import itertools
from dataclasses import dataclass, field
from typing import Optional

import httpx

from app.config import Settings
from app.scraper.browser import FetchResult, Fetcher
from app.scraper.parser import ParsedPage, parse_html
from app.scraper.robots import RobotsPolicy
from app.scraper.url_discovery import (
    Candidate, contact_pages_from, parse_sitemap, probe_candidates, rank_links,
)
from app.utils.helpers import host_of, is_same_site, normalize_url, url_key
from app.utils.logger import get_logger

logger = get_logger("crawler")


@dataclass
class CrawledPage:
    url: str
    final_url: str
    status: Optional[int]
    parsed: Optional[ParsedPage]
    error: Optional[str] = None
    blocked: bool = False
    is_probe: bool = False

    @property
    def ok(self) -> bool:
        return self.parsed is not None and self.error is None


@dataclass
class CrawlResult:
    domain: str
    pages: list[CrawledPage] = field(default_factory=list)
    contact_pages: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)      # domain-level problems
    warnings: list[str] = field(default_factory=list)    # page-level, non-fatal
    robots_note: str = ""

    @property
    def ok_pages(self) -> list[CrawledPage]:
        return [p for p in self.pages if p.ok]

    @property
    def homepage_ok(self) -> bool:
        return bool(self.pages) and self.pages[0].ok


async def crawl_domain(
    domain: str,
    fetcher: Fetcher,
    settings: Settings,
    robots: Optional[RobotsPolicy] = None,
    http_client: Optional[httpx.AsyncClient] = None,
) -> CrawlResult:
    """Crawl homepage + the most relevant internal pages. Never raises."""
    result = CrawlResult(domain=domain)
    own_client = http_client is None
    client = http_client or httpx.AsyncClient(
        follow_redirects=True, timeout=min(15, settings.request_timeout),
        headers={"User-Agent": settings.user_agent},
    )
    try:
        await _crawl(result, domain, fetcher, settings, robots, client)
    except Exception as exc:  # last-resort isolation; partial results are still returned
        logger.exception("Unexpected crawler failure for %s", domain)
        result.errors.append(f"crawler_unexpected_error: {type(exc).__name__}: {exc}")
    finally:
        if own_client:
            await client.aclose()
    return result


async def _crawl(result: CrawlResult, domain: str, fetcher: Fetcher, settings: Settings,
                 robots: Optional[RobotsPolicy], client: httpx.AsyncClient) -> None:
    if robots is None:
        robots = (await RobotsPolicy.load(f"https://{domain}", client)
                  if settings.respect_robots else RobotsPolicy.allow_everything())
    result.robots_note = robots.note
    delay = max(settings.crawl_delay, min(robots.crawl_delay or 0.0, 10.0))

    bases = {domain}
    seen: set[str] = set()
    order = itertools.count()
    frontier: list[tuple[int, int, Candidate]] = []

    def push(cands: list[Candidate]) -> None:
        for c in cands:
            if url_key(c.url) not in seen:
                heapq.heappush(frontier, (-c.score, next(order), c))

    # ---- 1. Homepage (with host variants as fallback) -------------------
    home: Optional[CrawledPage] = None
    for home_url in (f"https://{domain}/", f"https://www.{domain}/", f"http://{domain}/"):
        if not robots.can_fetch(home_url):
            result.errors.append(f"robots_disallowed: {home_url}")
            logger.warning("[%s] robots.txt disallows the homepage - skipping domain", domain)
            return
        seen.add(url_key(home_url))
        fetched = await fetcher.fetch(home_url)
        home = _to_page(fetched, settings)
        logger.info("[%s] homepage %s -> %s", domain, home_url, home.status or home.error)
        if home.ok or fetched.status is not None:  # got an HTTP answer: other variants won't help
            break
        await asyncio.sleep(0.2)
    assert home is not None
    result.pages.append(home)
    if not home.ok:
        result.errors.append(f"homepage_failed: {home.error or home.status}")
        if home.blocked:
            result.errors.append("blocked_by_bot_protection (not bypassed)")
        return

    # Follow a legitimate redirect (e.g. brand moved) but stay on the redirected site.
    final_host = host_of(home.final_url)
    if final_host and not is_same_site(home.final_url, bases):
        bases.add(final_host)
        result.warnings.append(f"homepage_redirected_to: {final_host}")

    # ---- 2. Discovery ---------------------------------------------------
    assert home.parsed is not None
    all_links = list(home.parsed.links)
    push(rank_links(home.parsed.links, bases, seen))

    if len(frontier) < 4:  # thin navigation (JS menus etc.): consult sitemap, then probe
        sitemap = await _sitemap_links(client, f"https://{domain}", bases)
        push(rank_links([(u, "") for u in sitemap], bases, seen))
    if not frontier:
        push(probe_candidates(f"https://{domain}"))
    logger.info("[%s] %d candidate pages queued: %s", domain, len(frontier),
                [c.url for _, _, c in sorted(frontier)[:6]])

    # ---- 3. Bounded best-first crawl ------------------------------------
    while frontier and len(result.pages) < settings.max_pages_per_domain:
        _, _, cand = heapq.heappop(frontier)
        key = url_key(cand.url)
        if key in seen:
            continue
        seen.add(key)
        if not robots.can_fetch(cand.url):
            result.warnings.append(f"robots_disallowed: {cand.url}")
            continue
        await asyncio.sleep(delay)
        fetched = await fetcher.fetch(cand.url)
        page = _to_page(fetched, settings, is_probe=cand.reason == "probe")
        result.pages.append(page)
        if page.ok:
            logger.info("[%s] scraped %s (%d chars)", domain, page.final_url, page.parsed.text_chars)  # type: ignore[union-attr]
            assert page.parsed is not None
            all_links.extend(page.parsed.links)
            push(rank_links(page.parsed.links, bases, seen))  # follow hub pages one level deeper
        else:
            if not (page.is_probe and page.status == 404):
                result.warnings.append(f"page_failed: {cand.url} ({page.error or page.status})")
            logger.warning("[%s] could not scrape %s (%s)", domain, cand.url, page.error or page.status)
            if page.blocked:
                result.warnings.append("bot_protection_detected: stopping further requests")
                break  # do not keep hammering a site that is blocking us

    result.contact_pages = contact_pages_from(
        [u for u, _ in all_links if is_same_site(u, bases)] + [p.final_url for p in result.ok_pages]
    )


async def _sitemap_links(client: httpx.AsyncClient, base: str, bases: set[str]) -> list[str]:
    try:
        resp = await client.get(base + "/sitemap.xml")
    except httpx.HTTPError:
        return []
    if resp.status_code != 200:
        return []
    urls = parse_sitemap(resp.text)
    if urls and all(u.lower().endswith(".xml") for u in urls[:3]):  # sitemap index: skip (too heavy)
        return []
    return [u for u in urls if is_same_site(u, bases)]


def _to_page(res: FetchResult, settings: Settings, is_probe: bool = False) -> CrawledPage:
    if not res.ok:
        return CrawledPage(url=res.url, final_url=res.final_url or res.url, status=res.status,
                           parsed=None, error=res.error or f"http_{res.status}",
                           blocked=res.blocked, is_probe=is_probe)
    try:
        parsed = parse_html(res.html, res.final_url or res.url, settings.max_chars_per_page)
    except Exception as exc:  # parser must never take the domain down
        return CrawledPage(url=res.url, final_url=res.final_url, status=res.status, parsed=None,
                           error=f"parse_error: {type(exc).__name__}", is_probe=is_probe)
    if not parsed.markdown.strip() and not parsed.meta_description:
        return CrawledPage(url=res.url, final_url=res.final_url, status=res.status, parsed=None,
                           error="empty_content", is_probe=is_probe)
    return CrawledPage(url=res.url, final_url=res.final_url or res.url, status=res.status, parsed=parsed,
                       is_probe=is_probe)
