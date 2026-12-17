import asyncio

import httpx
import pytest

from app.scraper.browser import HttpxFetcher, looks_like_bot_wall


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch):
    async def fake_sleep(_):
        return None
    monkeypatch.setattr(asyncio, "sleep", fake_sleep)


def make(settings, handler):
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler), follow_redirects=True)
    return HttpxFetcher(settings, client)


def run(coro):
    return asyncio.run(coro)


def test_success(settings):
    f = make(settings, lambda r: httpx.Response(200, html="<html><body>ok</body></html>"))
    res = run(f.fetch("https://a.com/"))
    assert res.ok and res.status == 200


def test_404_not_retried(settings):
    calls = []
    def h(r):
        calls.append(1)
        return httpx.Response(404, html="nope")
    res = run(make(settings, h).fetch("https://a.com/x"))
    assert not res.ok and res.error == "http_404" and len(calls) == 1


def test_429_retried_then_reported(settings):
    calls = []
    def h(r):
        calls.append(1)
        return httpx.Response(429, html="slow down", headers={"retry-after": "1"})
    res = run(make(settings, h).fetch("https://a.com/"))
    assert res.blocked and len(calls) == settings.max_retries


def test_503_then_success(settings):
    seq = iter([503, 200])
    def h(r):
        code = next(seq)
        return httpx.Response(code, html="<html><body>fine</body></html>")
    assert run(make(settings, h).fetch("https://a.com/")).ok


def test_timeout_retried_and_never_raises(settings):
    calls = []
    def h(r):
        calls.append(1)
        raise httpx.ReadTimeout("slow", request=r)
    res = run(make(settings, h).fetch("https://a.com/"))
    assert res.error == "timeout" and len(calls) == settings.max_retries


def test_dns_error_classified_and_not_retried(settings):
    calls = []
    def h(r):
        calls.append(1)
        raise httpx.ConnectError("[Errno -2] Name or service not known", request=r)
    res = run(make(settings, h).fetch("https://nope.invalid/"))
    assert res.error == "dns_error" and len(calls) == 1


def test_cloudflare_challenge_flagged_not_bypassed(settings):
    html = "<html><head><title>Just a moment...</title></head><body>cf-chl</body></html>"
    res = run(make(settings, lambda r: httpx.Response(403, html=html)).fetch("https://a.com/"))
    assert res.blocked and res.error == "blocked_by_bot_protection" and not res.ok


def test_non_html_rejected(settings):
    res = run(make(settings, lambda r: httpx.Response(200, content=b"%PDF", headers={"content-type": "application/pdf"})).fetch("https://a.com/x"))
    assert res.error == "non_html_content"


def test_bot_wall_detection_does_not_flag_normal_captcha_forms():
    assert not looks_like_bot_wall(200, "<html><title>Contact</title><div class='g-recaptcha-response'></div></html>")
    assert looks_like_bot_wall(200, "<html><title>Attention Required! | Cloudflare</title></html>")
