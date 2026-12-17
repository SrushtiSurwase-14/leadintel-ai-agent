import asyncio

from app.scraper.browser import FetchResult
from app.scraper.crawler import crawl_domain
from app.scraper.robots import RobotsPolicy
from tests.fakes import ACME_SITE, FakeFetcher, page


def crawl(settings, site, robots=None, **kw):
    fetcher = FakeFetcher(site)
    res = asyncio.run(crawl_domain("acme.com", fetcher, settings, robots or RobotsPolicy.allow_everything(), **kw))
    return res, fetcher


def test_discovers_relevant_pages_from_links(settings):
    res, fetcher = crawl(settings, ACME_SITE)
    urls = [p.final_url for p in res.ok_pages]
    assert urls[0] == "https://acme.com/"
    assert {"https://acme.com/about", "https://acme.com/team", "https://acme.com/contact"} <= set(urls)
    assert not any("blog" in u or "other.com" in u for u in fetcher.calls)  # noise + off-domain skipped


def test_no_duplicate_fetches(settings):
    _, fetcher = crawl(settings, ACME_SITE)
    assert len(fetcher.calls) == len(set(fetcher.calls))
    assert sum(u.rstrip("/").endswith("/about") for u in fetcher.calls) == 1  # /about and /about/ merged


def test_max_pages_limit(settings):
    import dataclasses
    res, _ = crawl(dataclasses.replace(settings, max_pages_per_domain=2), ACME_SITE)
    assert len(res.pages) == 2


def test_homepage_404_is_recorded_not_raised(settings):
    res, _ = crawl(settings, {})
    assert not res.homepage_ok and any(e.startswith("homepage_failed") for e in res.errors)


def test_linked_page_404_becomes_warning_and_crawl_continues(settings):
    site = dict(ACME_SITE)
    del site["https://acme.com/team"]
    res, _ = crawl(settings, site)
    assert any("page_failed: https://acme.com/team" in w for w in res.warnings)
    assert any(p.final_url.endswith("/contact") for p in res.ok_pages)


def test_bot_block_midway_stops_hammering(settings):
    site = dict(ACME_SITE)
    site["https://acme.com/about"] = FetchResult(url="https://acme.com/about", status=403, error="blocked_by_bot_protection", blocked=True)
    res, fetcher = crawl(settings, site)
    assert any("bot_protection_detected" in w for w in res.warnings)
    assert len(res.pages) >= 2 and len(fetcher.calls) < 5


def test_thin_navigation_falls_back_to_probes_and_ignores_404_noise(settings):
    site = {"https://acme.com/": page("<h1>Acme</h1><p>" + "Hello world. " * 30 + "</p>"),
            "https://acme.com/about": page("<h1>About</h1><p>" + "We build things. " * 20 + "</p>")}
    res, _ = crawl(settings, site)
    assert any(p.final_url.endswith("/about") for p in res.ok_pages)
    assert not any("/team" in w for w in res.warnings)  # probe 404s are expected, not warnings


def test_robots_disallow_respected(settings):
    from urllib.robotparser import RobotFileParser
    rp = RobotFileParser()
    rp.parse(["User-agent: *", "Disallow: /team"])
    res, fetcher = crawl(settings, ACME_SITE, robots=RobotsPolicy(rp))
    assert "https://acme.com/team" not in fetcher.calls
    assert any("robots_disallowed: https://acme.com/team" in w for w in res.warnings)


def test_robots_blocks_homepage(settings):
    from urllib.robotparser import RobotFileParser
    rp = RobotFileParser()
    rp.parse(["User-agent: *", "Disallow: /"])
    res, fetcher = crawl(settings, ACME_SITE, robots=RobotsPolicy(rp))
    assert fetcher.calls == [] and any("robots_disallowed" in e for e in res.errors)


def test_contact_pages_collected(settings):
    res, _ = crawl(settings, ACME_SITE)
    assert "https://acme.com/contact" in res.contact_pages


def test_unexpected_fetcher_exception_is_contained(settings):
    site = dict(ACME_SITE)
    site["https://acme.com/team"] = RuntimeError("boom")
    res, _ = crawl(settings, site)  # FakeFetcher raises -> crawler last-resort handler
    assert res.errors and "crawler_unexpected_error" in res.errors[-1]
    assert res.homepage_ok  # what was already scraped is kept
