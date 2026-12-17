"""OPTIONAL bonus: Tavily web search to find leaders and their LinkedIn profiles.

Enabled only when TAVILY_API_KEY is set. Everything returned is grounded:
names must appear in a search snippet, LinkedIn URLs must come from search results
and their slug must match the person's name.
"""
from __future__ import annotations

import json
import re
from typing import Optional

import httpx

from app.config import Settings
from app.intelligence.llm_client import LLMError, OpenAICompatClient
from app.intelligence.llm_extractor import parse_json_object
from app.intelligence.prompts import SEARCH_LEADERS_SYSTEM
from app.intelligence.schemas import Leader
from app.utils.helpers import linkedin_slug_matches_name
from app.utils.logger import get_logger
from app.utils.token_tracker import TokenTracker

logger = get_logger("search")
_LINKEDIN_IN = re.compile(r"linkedin\.com/in/", re.I)


class TavilySearch:
    URL = "https://api.tavily.com/search"

    def __init__(self, api_key: str, http: Optional[httpx.AsyncClient] = None, timeout: int = 20) -> None:
        self._key = api_key
        self._http = http or httpx.AsyncClient(timeout=timeout)

    async def search(self, query: str, max_results: int = 6) -> list[dict]:
        """Return [{'url','title','content'}...]; [] on ANY failure (bonus must never break the run)."""
        try:
            resp = await self._http.post(
                self.URL, headers={"Authorization": f"Bearer {self._key}"},
                json={"query": query, "max_results": max_results, "search_depth": "basic"},
            )
            if resp.status_code != 200:
                logger.warning("Tavily HTTP %s for query %r", resp.status_code, query)
                return []
            return list(resp.json().get("results", []))
        except (httpx.HTTPError, ValueError) as exc:
            logger.warning("Tavily search failed: %s", type(exc).__name__)
            return []

    async def close(self) -> None:
        await self._http.aclose()


async def discover_leaders(search: TavilySearch, llm: OpenAICompatClient, tracker: TokenTracker,
                           domain: str, company_name: Optional[str]) -> tuple[list[Leader], list[str]]:
    """Used when the website itself revealed no leadership."""
    warnings: list[str] = []
    name = company_name or domain
    results = await search.search(f"{name} ({domain}) founders CEO leadership team")
    if not results:
        return [], ["search_returned_no_results"]
    snippets = "\n\n".join(f"URL: {r.get('url')}\nTITLE: {r.get('title')}\nSNIPPET: {(r.get('content') or '')[:600]}"
                           for r in results[:6])
    try:
        resp = await llm.complete([
            {"role": "system", "content": SEARCH_LEADERS_SYSTEM},
            {"role": "user", "content": f"Target company: {name} ({domain})\n\n{snippets}"},
        ], max_tokens=700)
        tracker.add_llm_call(domain, resp.usage)
        data = parse_json_object(resp.text)
    except (LLMError, ValueError) as exc:
        return [], [f"search_leader_extraction_failed: {type(exc).__name__}"]

    haystack = snippets.lower()
    urls = {r.get("url", "") for r in results}
    leaders: list[Leader] = []
    for item in (data.get("leadership") or [])[:8]:
        if not isinstance(item, dict) or not str(item.get("name", "")).strip():
            continue
        person = str(item["name"]).strip()
        if person.lower() not in haystack:
            warnings.append(f"dropped_ungrounded_search_leader: {person}")
            continue
        src = item.get("source_url") if item.get("source_url") in urls else None
        leaders.append(Leader(name=person, role=(item.get("role") or None), source_url=src))
    return leaders, warnings


async def find_linkedin(search: TavilySearch, person: str, company: str) -> Optional[str]:
    """Look up ONE person's LinkedIn profile. Accept only /in/ URLs whose slug matches the name."""
    results = await search.search(f'"{person}" {company} LinkedIn', max_results=5)
    for r in results:
        url = r.get("url", "")
        if _LINKEDIN_IN.search(url) and linkedin_slug_matches_name(url, person):
            return url.split("?")[0].rstrip("/")
    return None
