"""Small pure helpers: URL/domain normalisation, email categorisation, text utils."""
from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Iterable, Optional
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

_TRACKING_PARAM = re.compile(
    r"^(utm_.*|fbclid|gclid|mc_.*|ref|ref_.*|_hsenc|_hsmi|hsctatracking)$", re.I
)
SKIP_EXTENSIONS = (
    ".pdf", ".jpg", ".jpeg", ".png", ".gif", ".svg", ".webp", ".ico", ".zip", ".gz",
    ".mp4", ".mp3", ".mov", ".avi", ".css", ".js", ".json", ".xml", ".woff", ".woff2",
    ".ttf", ".dmg", ".exe", ".pkg", ".doc", ".docx", ".ppt", ".pptx", ".xls", ".xlsx",
)


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def normalize_domain(raw: str) -> Optional[str]:
    """'https://www.Postman.com/path' -> 'postman.com'. Returns None if invalid."""
    raw = (raw or "").strip().lower()
    if not raw:
        return None
    if "://" not in raw:
        raw = "https://" + raw
    try:
        host = urlparse(raw).hostname
    except ValueError:
        return None
    if not host or "." not in host or not re.fullmatch(r"[a-z0-9.-]+", host):
        return None
    if host.startswith(".") or host.endswith(".") or ".." in host:
        return None
    return host[4:] if host.startswith("www.") else host


def normalize_url(url: str) -> str:
    """Canonical form: lowercase host, no fragment, no tracking params, no trailing slash."""
    p = urlparse(url.strip())
    scheme = (p.scheme or "https").lower()
    host = (p.hostname or "").lower()
    if p.port and p.port not in (80, 443):
        host = f"{host}:{p.port}"
    path = re.sub(r"/{2,}", "/", p.path or "/")
    if len(path) > 1:
        path = path.rstrip("/") or "/"
    query = urlencode(
        sorted((k, v) for k, v in parse_qsl(p.query, keep_blank_values=True)
               if not _TRACKING_PARAM.match(k))
    )
    return urlunparse((scheme, host, path, "", query, ""))


def url_key(url: str) -> str:
    """Dedupe key: like normalize_url but ignores www. and http/https differences."""
    p = urlparse(normalize_url(url))
    host = p.netloc[4:] if p.netloc.startswith("www.") else p.netloc
    return urlunparse(("https", host, p.path, "", p.query, ""))


def host_of(url: str) -> str:
    host = (urlparse(url).hostname or "").lower()
    return host[4:] if host.startswith("www.") else host


def is_same_site(url: str, bases: Iterable[str]) -> bool:
    """True if url's host equals a base domain or is a subdomain of it."""
    host = host_of(url)
    return bool(host) and any(host == b or host.endswith("." + b) for b in bases)


def has_skipped_extension(url: str) -> bool:
    return urlparse(url).path.lower().endswith(SKIP_EXTENSIONS)


def is_http_url(url: str) -> bool:
    return urlparse(url).scheme in ("http", "https")


def normalize_ws(text: str) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


def truncate_at_line(text: str, max_chars: int) -> str:
    """Cut text to max_chars on a line boundary where possible."""
    if len(text) <= max_chars:
        return text
    cut = text[:max_chars]
    nl = cut.rfind("\n")
    return cut[:nl] if nl > max_chars * 0.6 else cut


def estimate_tokens(text: str) -> int:
    """Rough estimate (~4 chars/token). Only used for logging, never for billing."""
    return max(1, len(text) // 4)


_EMAIL_CATEGORIES = (
    ("sales", ("sales", "partnership", "partners", "enterprise", "business", "bizdev", "demo")),
    ("support", ("support", "help", "care", "service", "customer", "success", "billing")),
    ("generic", ("contact", "info", "hello", "hi", "team", "office", "mail", "general", "inquiries", "enquiries")),
    ("press", ("press", "media", "pr")),
    ("careers", ("jobs", "careers", "recruiting", "hiring", "talent", "people")),
)


def categorize_email(email: str) -> str:
    """Classify by local part: sales | support | generic | press | careers | other."""
    local = email.split("@", 1)[0].lower()
    tokens = set(re.split(r"[._+\-]", local)) | {local}
    for category, keys in _EMAIL_CATEGORIES:
        if any(k in tokens for k in keys):
            return category
    return "other"


def linkedin_slug_matches_name(linkedin_url: str, name: str) -> bool:
    """True if both first and last name tokens appear in the LinkedIn /in/ slug."""
    m = re.search(r"linkedin\.com/in/([^/?#]+)", linkedin_url.lower())
    parts = re.findall(r"[a-z]+", name.lower())
    if not m or len(parts) < 2:
        return False
    slug_tokens = set(re.findall(r"[a-z]+", m.group(1)))
    return parts[0] in slug_tokens and parts[-1] in slug_tokens


def normalize_linkedin(url: str) -> str:
    """Canonical LinkedIn URL for comparison (lowercase, no query, no trailing slash)."""
    p = urlparse(url.strip())
    host = (p.hostname or "").lower()
    if host.startswith("www."):
        host = host[4:]
    # country sub-domains like in.linkedin.com -> linkedin.com
    if host.endswith(".linkedin.com"):
        host = "linkedin.com"
    return f"https://{host}{p.path.rstrip('/').lower()}"
