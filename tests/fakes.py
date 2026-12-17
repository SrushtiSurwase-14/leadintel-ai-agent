"""Shared offline test doubles: a fake website fetcher and a scripted LLM transport."""
from __future__ import annotations

import json

import httpx

from app.scraper.browser import FetchResult


def page(body: str, title: str = "T", desc: str = "") -> str:
    return (f"<html><head><title>{title}</title><meta name='description' content='{desc}'></head>"
            f"<body><main>{body}</main></body></html>")


class FakeFetcher:
    """Serves a dict {url: html | FetchResult | Exception}. Unknown URLs -> 404."""

    def __init__(self, site: dict):
        self.site, self.calls = site, []

    async def fetch(self, url: str) -> FetchResult:
        self.calls.append(url)
        item = self.site.get(url)
        if isinstance(item, Exception):
            raise item
        if isinstance(item, FetchResult):
            return item
        if item is None:
            return FetchResult(url=url, final_url=url, status=404, error="http_404")
        return FetchResult(url=url, final_url=url, status=200, html=item)

    async def close(self):
        pass


ACME_HOME = page(
    "<h1>Acme builds widgets</h1><p>Acme is a developer platform for shipping widgets quickly and safely every day.</p>"
    "<a href='/about'>About</a><a href='/team'>Team</a><a href='/contact'>Contact</a><a href='/blog/post'>Blog</a>"
    "<a href='https://other.com/about'>Partner</a><a href='/about/'>About again</a>",
    title="Acme | Widgets", desc="Acme makes widgets for developers.")
ACME_TEAM = page(
    "<h2>Leadership</h2><div class='card'><h3>Jane Doe</h3><p>CEO and Co-founder</p>"
    "<a href='https://linkedin.com/in/jane-doe-42'>in</a></div>"
    "<div class='card'><h3>John Smith</h3><p>CTO</p></div>", title="Team")
ACME_CONTACT = page("<h1>Contact us</h1><p>Email <a href='mailto:hello@acme.com'>hello@acme.com</a> or "
                    "sales@acme.com. Support: support@acme.com</p>", title="Contact")
ACME_ABOUT = page("<h1>About Acme</h1><p>We started in 2020 to make widgets painless for engineering teams.</p>", title="About")

ACME_SITE = {
    "https://acme.com/": ACME_HOME, "https://acme.com/about": ACME_ABOUT,
    "https://acme.com/team": ACME_TEAM, "https://acme.com/contact": ACME_CONTACT,
}

GOOD_LLM_JSON = {
    "company_name": "Acme",
    "company_overview": "Acme is a developer platform for shipping widgets. It serves engineering teams.",
    "industry": "Developer tools",
    "products_and_services": ["Widget platform"],
    "target_audience": ["Developers building widgets"],
    "customer_segments": ["Startups"], "intended_users": ["Engineers"], "problems_solved": ["Slow widget delivery"],
    "ideal_customer_profile": "Engineering teams that ship widgets.",
    "emails": ["hello@acme.com", "sales@acme.com", "support@acme.com"],
    "leadership": [
        {"name": "Jane Doe", "role": "CEO and Co-founder", "linkedin_url": "https://linkedin.com/in/jane-doe-42",
         "source_url": "https://acme.com/team"},
        {"name": "John Smith", "role": "CTO", "linkedin_url": None, "source_url": "https://acme.com/team"},
    ],
    "confidence_score": 0.9, "confidence_explanation": "Team and contact pages were available.",
}


def llm_envelope(content, usage=True) -> dict:
    body = {"model": "llama-3.3-70b-versatile",
            "choices": [{"message": {"role": "assistant", "content": content if isinstance(content, str) else json.dumps(content)}}]}
    if usage:
        body["usage"] = {"prompt_tokens": 1000, "completion_tokens": 200, "total_tokens": 1200}
    return body


def scripted_llm_transport(responses: list):
    """Each call pops the next item: dict -> 200 JSON; int -> that HTTP status; Exception -> raised."""
    state = {"calls": 0, "payloads": []}

    def handler(request: httpx.Request) -> httpx.Response:
        state["payloads"].append(json.loads(request.content))
        item = responses[min(state["calls"], len(responses) - 1)]
        state["calls"] += 1
        if isinstance(item, Exception):
            raise item
        if isinstance(item, int):
            return httpx.Response(item, json={"error": {"message": f"status {item}"}})
        return httpx.Response(200, json=item)

    return httpx.MockTransport(handler), state
