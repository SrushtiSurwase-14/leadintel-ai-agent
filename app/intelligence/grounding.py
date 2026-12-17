"""Anti-hallucination layer: every LLM claim that CAN be verified, IS verified.

* emails      -> must exist in the crawled pages (deterministic candidate set)
* LinkedIn    -> must be a URL literally present in the crawled pages
* leaders     -> name must appear in the text of a crawled page
* confidence  -> blended with a completeness score computed from the evidence
"""
from __future__ import annotations

import re
from typing import Optional

from app.intelligence.schemas import ContactInformation, Leader, LLMExtraction
from app.scraper.context import ContextBundle
from app.utils.helpers import categorize_email, linkedin_slug_matches_name, normalize_linkedin

MAX_EMAILS = 15
MAX_LEADERS = 25


def _squash(text: str) -> str:
    return re.sub(r"\s+", " ", text.lower())


def ground_emails(selected: list[str], bundle: ContextBundle, warnings: list[str]) -> ContactInformation:
    candidates = set(bundle.email_sources)
    kept = [e.lower().strip() for e in selected if e.lower().strip() in candidates]
    dropped = [e for e in selected if e.lower().strip() not in candidates]
    if dropped:
        warnings.append(f"dropped_ungrounded_emails: {dropped}")
    if not kept:  # model selected nothing valid: fall back to the verified candidates
        kept = list(bundle.email_sources)
    kept = list(dict.fromkeys(kept))[:MAX_EMAILS]
    return build_contact_info(kept, bundle.contact_pages)


def build_contact_info(emails: list[str], contact_pages: list[str]) -> ContactInformation:
    info = ContactInformation(emails=emails, contact_pages=contact_pages)
    for e in emails:
        cat = categorize_email(e)
        if cat == "sales":
            info.sales_emails.append(e)
        elif cat == "support":
            info.support_emails.append(e)
        elif cat == "generic":
            info.generic_emails.append(e)
        else:
            info.other_emails.append(e)
    return info


def ground_leaders(extraction: LLMExtraction, bundle: ContextBundle, warnings: list[str]) -> list[Leader]:
    leaders: list[Leader] = []
    seen_names: set[str] = set()
    squashed_pages = {url: _squash(text) for url, text in bundle.page_texts.items()}
    used_linkedin: set[str] = set()

    for draft in extraction.leadership:
        key = _squash(draft.name)
        if key in seen_names:
            continue
        source = _find_source(key, draft.source_url, squashed_pages)
        if source is None:
            warnings.append(f"dropped_ungrounded_leader: {draft.name}")
            continue
        seen_names.add(key)

        li_url: Optional[str] = None
        li_src: Optional[str] = None
        if draft.linkedin_url:
            canon = normalize_linkedin(draft.linkedin_url)
            if canon in bundle.linkedin_sources:
                li_url, li_src = bundle.linkedin_display[canon], "website"
            else:
                warnings.append(f"dropped_ungrounded_linkedin: {draft.linkedin_url}")
        if li_url is None:  # deterministic rescue: unique slug match on a URL found on the site
            matches = [c for c in bundle.linkedin_sources
                       if linkedin_slug_matches_name(c, draft.name) and c not in used_linkedin]
            if len(matches) == 1:
                li_url, li_src = bundle.linkedin_display[matches[0]], "website"
        if li_url:
            used_linkedin.add(normalize_linkedin(li_url))
        leaders.append(Leader(name=draft.name, role=draft.role, linkedin_url=li_url,
                              linkedin_source=li_src, source_url=source))
        if len(leaders) >= MAX_LEADERS:
            break
    return leaders


def _find_source(name_key: str, claimed: Optional[str], squashed_pages: dict[str, str]) -> Optional[str]:
    """Return the page URL where the person's name really appears (claimed page preferred)."""
    if claimed:
        for url, text in squashed_pages.items():
            if url.rstrip("/") == claimed.rstrip("/") and name_key in text:
                return url
    for url, text in squashed_pages.items():
        if name_key in text:
            return url
    return None


def data_availability(result_like: dict, pages_ok: list[str], failed_pages: int) -> dict[str, str]:
    """found | not_found (looked, nothing there) | unavailable (could not look)."""
    def looked_at(*keys: str) -> bool:
        return any(any(k in u.lower() for k in keys) for u in pages_ok)

    def status(found: bool, *page_keys: str) -> str:
        if found:
            return "found"
        if not pages_ok:
            return "unavailable"
        if page_keys and not looked_at(*page_keys):
            return "unavailable"  # the relevant page was never retrieved
        return "not_found"

    return {
        "company_overview": status(bool(result_like.get("company_overview"))),
        "target_audience": status(bool(result_like.get("target_audience") or result_like.get("ideal_customer_profile"))),
        "emails": status(bool(result_like.get("emails")), "contact", "about", "company", "support"),
        "leadership": status(bool(result_like.get("leadership")), "team", "leadership", "about", "company", "people"),
        "linkedin_profiles": status(bool(result_like.get("linkedin")), "team", "leadership", "about", "company", "people"),
    }


def completeness_score(result_like: dict, pages_ok: int) -> float:
    """Evidence-based 0-1 completeness (independent of what the LLM claims)."""
    s = 0.0
    s += 0.20 if result_like.get("company_overview") else 0.0
    s += 0.05 if result_like.get("industry") else 0.0
    s += 0.10 if result_like.get("products_and_services") else 0.0
    s += 0.15 if (result_like.get("target_audience") or result_like.get("ideal_customer_profile")) else 0.0
    s += 0.15 if (result_like.get("emails") or result_like.get("contact_pages")) else 0.0
    s += 0.15 if result_like.get("leadership") else 0.0
    s += 0.05 if result_like.get("linkedin") else 0.0
    s += 0.15 * min(pages_ok, 5) / 5
    return round(min(s, 1.0), 2)


def blend_confidence(llm_score: float, completeness: float, pages_ok: int, llm_reason: str) -> tuple[float, str]:
    score = round(0.5 * llm_score + 0.5 * completeness, 2)
    if pages_ok <= 1:
        score = min(score, 0.5)  # a single page can never support high confidence
    explanation = (
        f"{llm_reason.strip()} " if llm_reason.strip() else ""
    ) + (f"[Blended score: 50% model self-assessment ({llm_score:.2f}) + 50% evidence completeness "
         f"({completeness:.2f}) computed from {pages_ok} successfully scraped page(s).]")
    return score, explanation
