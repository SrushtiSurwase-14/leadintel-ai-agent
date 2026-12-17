"""Find the *relevant* internal pages from links actually present on the site."""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Iterable
from urllib.parse import urlparse

from app.utils.helpers import (
    has_skipped_extension, is_http_url, is_same_site, normalize_url, url_key,
)

# keyword -> weight. Higher = more valuable for lead intelligence.
KEYWORD_WEIGHTS: dict[str, int] = {
    "team": 10, "leadership": 10, "executives": 9, "founders": 9, "management": 8,
    "people": 7, "about": 9, "about-us": 9, "company": 9, "who-we-are": 9, "our-story": 8,
    "story": 6, "contact": 8, "contact-us": 8, "get-in-touch": 8, "sales": 7, "contact-sales": 8,
    "pricing": 6, "plans": 5, "support": 5, "customers": 4, "enterprise": 4, "careers": 3,
    "jobs": 3, "press": 3, "product": 3, "products": 3, "solutions": 3,
}
NEGATIVE_SEGMENTS = {
    "blog", "docs", "documentation", "changelog", "login", "log-in", "signin", "sign-in",
    "signup", "sign-up", "register", "privacy", "terms", "legal", "cookies", "cookie-policy",
    "security-policy", "tag", "tags", "category", "author", "wp-content", "wp-json", "cdn-cgi",
    "api", "download", "downloads", "status", "events", "webinars", "podcast", "newsletter",
    "search", "cart", "checkout", "account", "dashboard", "api-reference", "reference", "guides",
    "tutorials", "learn", "forum", "community", "marketplace", "templates", "integrations",
}
_LOCALE_RE = re.compile(r"^[a-z]{2}(-[a-z]{2})?$")
COMMON_PROBES = ["/about", "/about-us", "/company", "/team", "/leadership", "/contact", "/pricing"]
CONTACT_PATTERN = re.compile(r"(contact|get-in-touch|sales|support|help)", re.I)


@dataclass(frozen=True)
class Candidate:
    url: str
    score: int
    reason: str = "discovered"


def _segments(path: str) -> list[str]:
    segs = [s for s in path.lower().split("/") if s]
    if segs and _LOCALE_RE.match(segs[0]):
        if segs[0] != "en" and not segs[0].startswith("en-"):
            return ["__other_locale__"]
        segs = segs[1:]
    return segs


def score_link(url: str, anchor_text: str = "") -> int:
    """Relevance score for a URL (0 = ignore)."""
    p = urlparse(url)
    segs = _segments(p.path)
    if not segs or "__other_locale__" in segs:
        return 0
    if any(s in NEGATIVE_SEGMENTS for s in segs):
        return 0
    best = 0
    for seg in segs:
        weight = KEYWORD_WEIGHTS.get(seg, 0)
        if not weight:
            weight = max((KEYWORD_WEIGHTS.get(tok, 0) - 2 for tok in re.split(r"[-_]", seg)), default=0)
        best = max(best, weight)
    anchor = anchor_text.lower().strip()
    if anchor:
        anchor_best = max((w for k, w in KEYWORD_WEIGHTS.items() if re.search(rf"\b{re.escape(k.replace('-', ' '))}\b", anchor)), default=0)
        best = max(best, anchor_best - 1)
    if best == 0:
        return 0
    return max(0, best - (len(segs) - 1))  # deeper pages are less likely to be the hub page


def rank_links(
    links: Iterable[tuple[str, str]],
    bases: Iterable[str],
    seen: set[str],
    min_score: int = 3,
) -> list[Candidate]:
    """Filter to same-site, unseen, relevant links; best first; one candidate per URL."""
    bases = list(bases)
    best: dict[str, Candidate] = {}
    for url, text in links:
        if not is_http_url(url) or has_skipped_extension(url) or not is_same_site(url, bases):
            continue
        key = url_key(url)
        if key in seen:
            continue
        score = score_link(url, text)
        if score < min_score:
            continue
        current = best.get(key)
        if current is None or score > current.score:
            best[key] = Candidate(url=normalize_url(url), score=score)
    return sorted(best.values(), key=lambda c: (-c.score, len(c.url)))


def parse_sitemap(xml_text: str, limit: int = 500) -> list[str]:
    """Extract <loc> URLs from a sitemap (sitemap indexes are returned as-is)."""
    return re.findall(r"<loc>\s*([^<\s]+)\s*</loc>", xml_text or "", flags=re.I)[:limit]


def probe_candidates(base_url: str) -> list[Candidate]:
    root = base_url.rstrip("/")
    return [Candidate(url=root + path, score=2, reason="probe") for path in COMMON_PROBES]


def contact_pages_from(urls: Iterable[str]) -> list[str]:
    """URLs that look like contact / sales / support hubs (deduped, order kept)."""
    out: dict[str, str] = {}
    for u in urls:
        segs = _segments(urlparse(u).path)
        if segs and "__other_locale__" not in segs and any(CONTACT_PATTERN.search(s) for s in segs) \
                and not any(s in NEGATIVE_SEGMENTS for s in segs) and len(segs) <= 2:
            out.setdefault(url_key(u), normalize_url(u))
    return list(out.values())
