"""HTML -> compact Markdown + structured signals (emails, LinkedIn, links).

The LLM never sees raw HTML. Pipeline per page:
  1. Parse DOM once, harvest emails / LinkedIn / links from the FULL DOM
     (footers and headers are where contact data lives).
  2. Strip scripts, styles, SVGs, nav, footer, cookie banners and ads.
  3. Render the remaining text as Markdown, dedupe lines, cap length.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Optional
from urllib.parse import urljoin

from bs4 import BeautifulSoup, Comment, NavigableString, Tag

from app.utils.helpers import is_http_url, normalize_ws, truncate_at_line

try:  # lxml is faster and more forgiving, but html.parser is a safe fallback
    import lxml  # noqa: F401
    _PARSER = "lxml"
except ImportError:  # pragma: no cover
    _PARSER = "html.parser"

HARD_NOISE_TAGS = [
    "script", "style", "svg", "noscript", "iframe", "canvas", "template",
    "select", "option", "input", "button", "video", "audio", "object", "embed",
]
BOILERPLATE_TAGS = ["nav", "footer", "aside"]
PROTECTED_TAGS = {"html", "body", "main", "article"}

_NOISE_ATTR = re.compile(
    r"(^|[\s_-])(cookie|cookies|consent|gdpr|onetrust|advert|advertisement|adsbygoogle|ad-slot|ad-container)($|[\s_-])",
    re.I,
)
_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9\-]+(?:\.[A-Za-z0-9\-]+)*\.[A-Za-z]{2,}")
_OBFUSCATED_AT = re.compile(r"\s*[\[\(\{]\s*at\s*[\]\)\}]\s*", re.I)
_OBFUSCATED_DOT = re.compile(r"\s*[\[\(\{]\s*dot\s*[\]\)\}]\s*", re.I)
_FAKE_TLDS = {"png", "jpg", "jpeg", "gif", "svg", "webp", "css", "js", "ico", "woff", "woff2", "ttf", "mp4"}
_PLACEHOLDER_DOMAINS = {
    "example.com", "domain.com", "email.com", "yourcompany.com", "yourdomain.com",
    "sentry.io", "sentry-next.wixpress.com", "wixpress.com", "test.com", "company.com",
}
_PLACEHOLDER_LOCALS = {"you", "name", "user", "email", "your", "yourname", "username", "john.doe", "first.last"}

_LINKEDIN_PROFILE = re.compile(r"https?://(?:[a-z]{2,3}\.)?linkedin\.com/in/[^\s\"'<>)?#]+", re.I)
_LINKEDIN_COMPANY = re.compile(r"https?://(?:[a-z]{2,3}\.)?linkedin\.com/company/[^\s\"'<>)?#]+", re.I)

_HEADINGS = {"h1": 1, "h2": 2, "h3": 3, "h4": 4, "h5": 5, "h6": 6}
_BLOCKISH = {
    "p", "li", "ul", "ol", "div", "section", "article", "table", "tr", "td", "th",
    "blockquote", "dl", "dt", "dd", "figure", "figcaption", "address", "details",
    "summary", "h1", "h2", "h3", "h4", "h5", "h6",
}
_EMIT_TAGS = set(_HEADINGS) | {
    "p", "li", "td", "th", "blockquote", "figcaption", "dt", "dd", "summary", "address",
    "div", "span", "strong", "b", "em", "small",
}


@dataclass
class ParsedPage:
    url: str
    title: str = ""
    meta_description: str = ""
    site_name: str = ""
    headings: list[str] = field(default_factory=list)
    markdown: str = ""
    emails: list[str] = field(default_factory=list)
    linkedin_profiles: list[str] = field(default_factory=list)
    linkedin_companies: list[str] = field(default_factory=list)
    links: list[tuple[str, str]] = field(default_factory=list)  # (absolute_url, anchor_text)
    raw_chars: int = 0

    @property
    def text_chars(self) -> int:
        return len(self.markdown)


# --------------------------------------------------------------------------
# Public entry point
# --------------------------------------------------------------------------
def parse_html(html: str, url: str, max_chars: int = 6000) -> ParsedPage:
    """Parse one page. Never raises on malformed HTML."""
    page = ParsedPage(url=url, raw_chars=len(html or ""))
    if not html or not html.strip():
        return page
    try:
        soup = BeautifulSoup(html, _PARSER)
    except Exception:  # extremely malformed input
        soup = BeautifulSoup(html, "html.parser")

    page.title = normalize_ws(soup.title.get_text(" ")) if soup.title else ""
    page.meta_description = _meta(soup, ("description", "og:description", "twitter:description"))
    page.site_name = _meta(soup, ("og:site_name", "application-name"))

    # Phase 1: harvest signals from the FULL DOM (before stripping footer/nav).
    page.links = _extract_links(soup, url)
    jsonld = _jsonld_text(soup)
    _drop(soup, HARD_NOISE_TAGS)
    full_text = soup.get_text(" ") + " " + jsonld
    hrefs = [a.get("href", "") for a in soup.find_all("a", href=True)]
    page.emails = extract_emails(full_text, hrefs)
    page.linkedin_profiles, page.linkedin_companies = extract_linkedin(hrefs, jsonld)

    # Phase 2: strip boilerplate, render Markdown.
    markdown = _render_clean(BeautifulSoup(str(soup), _PARSER), strip_boilerplate=True)
    if len(markdown) < 300:  # over-stripped (site puts content in <nav>/<aside>?) -> relax
        relaxed = _render_clean(BeautifulSoup(str(soup), _PARSER), strip_boilerplate=False)
        if len(relaxed) > len(markdown):
            markdown = relaxed
    page.markdown = truncate_at_line(markdown, max_chars)
    page.headings = [ln.lstrip("# ").strip() for ln in page.markdown.splitlines()
                     if ln.startswith(("# ", "## ", "### "))][:30]
    return page


# --------------------------------------------------------------------------
# Signal extraction
# --------------------------------------------------------------------------
def extract_emails(text: str, hrefs: Optional[list[str]] = None) -> list[str]:
    """Return unique, plausible email addresses (order of first appearance)."""
    candidates: list[str] = []
    for href in hrefs or []:
        if href.lower().startswith("mailto:"):
            candidates.append(href[7:].split("?")[0].strip())
    de_obfuscated = _OBFUSCATED_DOT.sub(".", _OBFUSCATED_AT.sub("@", text or ""))
    candidates += _EMAIL_RE.findall(de_obfuscated)
    seen: dict[str, None] = {}
    for raw in candidates:
        for piece in re.split(r"[,;\s]+", raw):  # mailto:a@x.com,b@x.com
            email = piece.strip(" .,;:<>()[]\"'").lower()
            if _is_plausible_email(email):
                seen.setdefault(email, None)
    return list(seen)


def _is_plausible_email(email: str) -> bool:
    if not _EMAIL_RE.fullmatch(email):
        return False
    local, _, domain = email.partition("@")
    tld = domain.rsplit(".", 1)[-1]
    return (
        tld not in _FAKE_TLDS
        and domain not in _PLACEHOLDER_DOMAINS
        and local not in _PLACEHOLDER_LOCALS
        and len(local) <= 64
        and not re.fullmatch(r"[0-9a-f]{16,}", local)  # hashes
        and not re.search(r"@\d+x(\.|$)", email)       # image@2x.png
    )


def extract_linkedin(hrefs: list[str], extra_text: str = "") -> tuple[list[str], list[str]]:
    blob = "\n".join(hrefs) + "\n" + extra_text
    profiles = list(dict.fromkeys(m.rstrip("/") for m in _LINKEDIN_PROFILE.findall(blob)))
    companies = list(dict.fromkeys(m.rstrip("/") for m in _LINKEDIN_COMPANY.findall(blob)))
    return profiles, companies


def _extract_links(soup: BeautifulSoup, base_url: str) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        if not href or href.startswith(("#", "mailto:", "tel:", "javascript:", "data:")):
            continue
        try:
            absolute = urljoin(base_url, href)
        except ValueError:
            continue
        if is_http_url(absolute):
            out.append((absolute, normalize_ws(a.get_text(" "))[:80]))
    return out


def _meta(soup: BeautifulSoup, names: tuple[str, ...]) -> str:
    for name in names:
        tag = soup.find("meta", attrs={"name": name}) or soup.find("meta", attrs={"property": name})
        if tag and tag.get("content"):
            return normalize_ws(tag["content"])
    return ""


def _jsonld_text(soup: BeautifulSoup) -> str:
    """Flatten JSON-LD blocks (often contain Organization email / sameAs LinkedIn)."""
    chunks: list[str] = []
    for tag in soup.find_all("script", attrs={"type": "application/ld+json"}):
        raw = tag.string or tag.get_text() or ""
        try:
            chunks.append(json.dumps(json.loads(raw)))
        except (ValueError, TypeError):
            chunks.append(raw)
    return " ".join(chunks)


# --------------------------------------------------------------------------
# Cleaning + Markdown rendering
# --------------------------------------------------------------------------
def _drop(root: Tag, names: list[str]) -> None:
    for el in root.find_all(names):
        el.decompose()
    for c in root.find_all(string=lambda s: isinstance(s, Comment)):
        c.extract()


def _is_noise_element(el: Tag) -> bool:
    if el.attrs is None or el.name in PROTECTED_TAGS or el.find(["h1"]):
        return False
    attrs = " ".join(
        [" ".join(el.get("class", []) if isinstance(el.get("class"), list) else [str(el.get("class", ""))]),
         str(el.get("id", ""))]
    )
    if not _NOISE_ATTR.search(attrs):
        return False
    return len(el.get_text(" ", strip=True)) < 3000  # banners are short; wrappers are not


def _render_clean(soup: BeautifulSoup, strip_boilerplate: bool) -> str:
    if strip_boilerplate:
        _drop(soup, BOILERPLATE_TAGS)
    for el in list(soup.find_all(True)):
        if el.attrs is not None and _is_noise_element(el):
            el.decompose()
    root = soup.body or soup
    main = root.find("main")
    if main is not None and len(main.get_text(" ", strip=True)) > 300:
        root = main
    return "\n".join(_render_lines(root))


def _has_block_descendant(el: Tag) -> bool:
    return el.find(_BLOCKISH_LIST) is not None


_BLOCKISH_LIST = sorted(_BLOCKISH)


def _direct_text(el: Tag) -> str:
    return normalize_ws(" ".join(
        str(c) for c in el.children
        if isinstance(c, NavigableString) and not isinstance(c, Comment)
    ))


def _render_lines(root: Tag) -> list[str]:
    lines: list[str] = []
    seen: set[str] = set()
    emitted: set[int] = set()
    company_li_added = False

    def add(line: str) -> None:
        key = line.lower()
        if key not in seen:
            seen.add(key)
            lines.append(line)

    for el in root.find_all(True):
        if el.attrs is None:
            continue
        # LinkedIn markers keep names adjacent to their profile URL in document order.
        if el.name == "a" and el.get("href"):
            href = str(el["href"])
            m = _LINKEDIN_PROFILE.search(href)
            if m:
                add(f"(LinkedIn: {m.group(0).rstrip('/')})")
            elif _LINKEDIN_COMPANY.search(href) and not company_li_added:
                add(f"(Company LinkedIn: {_LINKEDIN_COMPANY.search(href).group(0).rstrip('/')})")
                company_li_added = True
            continue
        if el.name not in _EMIT_TAGS:
            continue
        if any(id(p) in emitted for p in el.parents):
            continue
        if _has_block_descendant(el):
            direct = _direct_text(el)  # text sitting beside child blocks
            if len(direct) >= 20:
                add(direct)
            continue
        text = normalize_ws(el.get_text(" "))
        if len(text) < 2:
            continue
        emitted.add(id(el))
        if el.name in _HEADINGS:
            add("#" * _HEADINGS[el.name] + " " + text)
        elif el.name == "li":
            add("- " + text)
        else:
            add(text)
    return lines
