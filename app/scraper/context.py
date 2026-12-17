"""Turn crawled pages into one compact, token-budgeted LLM context + grounding data."""
from __future__ import annotations

from dataclasses import dataclass, field
from urllib.parse import urlparse

from app.scraper.crawler import CrawledPage
from app.utils.helpers import estimate_tokens, normalize_linkedin, truncate_at_line


@dataclass
class ContextBundle:
    text: str
    included_urls: list[str]
    email_sources: dict[str, str]          # email -> first page it appeared on
    linkedin_sources: dict[str, str]       # canonical profile URL -> page
    linkedin_display: dict[str, str]       # canonical -> original form
    company_linkedin: list[str]
    contact_pages: list[str]
    page_texts: dict[str, str]             # url -> lowercase full text (for grounding checks)
    estimated_tokens: int = 0


def _priority(url: str, index: int) -> int:
    if index == 0:
        return 0
    path = urlparse(url).path.lower()
    for rank, keys in enumerate((("team", "leadership", "people", "founder", "executive"),
                                 ("about", "company", "story", "who-we-are"),
                                 ("contact", "sales"), ("pricing", "plans")), start=1):
        if any(k in path for k in keys):
            return rank
    return 9


def build_context(domain: str, pages: list[CrawledPage], contact_pages: list[str],
                  budget_chars: int) -> ContextBundle:
    ok = [(i, p) for i, p in enumerate(pages) if p.ok and p.parsed]
    ok.sort(key=lambda ip: (_priority(ip[1].final_url, ip[0]), ip[0]))

    email_sources: dict[str, str] = {}
    linkedin_sources: dict[str, str] = {}
    linkedin_display: dict[str, str] = {}
    company_li: dict[str, None] = {}
    page_texts: dict[str, str] = {}
    for _, p in ok:
        parsed = p.parsed
        assert parsed is not None
        page_texts[p.final_url] = (parsed.title + "\n" + parsed.meta_description + "\n" + parsed.markdown).lower()
        for e in parsed.emails:
            email_sources.setdefault(e, p.final_url)
        for li in parsed.linkedin_profiles:
            canon = normalize_linkedin(li)
            linkedin_sources.setdefault(canon, p.final_url)
            linkedin_display.setdefault(canon, li)
        for li in parsed.linkedin_companies:
            company_li.setdefault(li, None)

    header = [
        f"TARGET DOMAIN: {domain}",
        "CANDIDATE_EMAILS (the ONLY emails you may return): " + (", ".join(email_sources) or "none found"),
        "CANDIDATE_LINKEDIN_PROFILES (the ONLY LinkedIn URLs you may return): "
        + (", ".join(linkedin_display.values()) or "none found"),
        "PAGE_URLS: " + ", ".join(p.final_url for _, p in ok),
    ]
    header_text = "\n".join(header)

    remaining = max(0, budget_chars - len(header_text))
    seen_lines: set[str] = set()
    blocks: list[str] = []
    for n, (_, p) in enumerate(ok):
        parsed = p.parsed
        assert parsed is not None
        share = max(1200, remaining // max(1, len(ok) - n))
        lines = []
        for ln in parsed.markdown.splitlines():  # cross-page dedupe removes repeated boilerplate
            key = ln.lower()
            if key in seen_lines:
                continue
            seen_lines.add(key)
            lines.append(ln)
        body = truncate_at_line("\n".join(lines), share)
        block = f"\n\n### PAGE: {p.final_url}\nTitle: {parsed.title}\nMeta description: {parsed.meta_description}\n{body}"
        remaining -= len(block)
        blocks.append(block)

    text = header_text + "".join(blocks)
    return ContextBundle(
        text=text, included_urls=[p.final_url for _, p in ok], email_sources=email_sources,
        linkedin_sources=linkedin_sources, linkedin_display=linkedin_display,
        company_linkedin=list(company_li), contact_pages=contact_pages, page_texts=page_texts,
        estimated_tokens=estimate_tokens(text),
    )
