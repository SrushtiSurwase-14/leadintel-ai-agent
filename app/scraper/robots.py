"""robots.txt policy (RFC 9309 semantics) so we crawl politely."""
from __future__ import annotations

from typing import Optional
from urllib.robotparser import RobotFileParser

import httpx

from app.utils.logger import get_logger

logger = get_logger("robots")
PRODUCT_TOKEN = "LeadIntelAI"


class RobotsPolicy:
    def __init__(self, parser: Optional[RobotFileParser] = None, allow_all: bool = True,
                 crawl_delay: Optional[float] = None, note: str = "") -> None:
        self._parser = parser
        self._allow_all = allow_all
        self.crawl_delay = crawl_delay
        self.note = note

    def can_fetch(self, url: str) -> bool:
        if self._parser is None:
            return self._allow_all
        return self._parser.can_fetch(PRODUCT_TOKEN, url)

    @classmethod
    def allow_everything(cls) -> "RobotsPolicy":
        return cls(None, True, note="robots disabled")

    @classmethod
    async def load(cls, base_url: str, client: httpx.AsyncClient) -> "RobotsPolicy":
        """4xx -> allow all; 5xx -> disallow all; network error -> allow (the real fetch will surface it)."""
        robots_url = base_url.rstrip("/") + "/robots.txt"
        try:
            resp = await client.get(robots_url)
        except httpx.HTTPError as exc:
            logger.info("robots.txt unreachable for %s (%s) - proceeding", base_url, type(exc).__name__)
            return cls(None, True, note="robots.txt unreachable")
        if 400 <= resp.status_code < 500:
            return cls(None, True, note=f"no robots.txt ({resp.status_code})")
        if resp.status_code >= 500:
            logger.warning("robots.txt returned %s for %s - treating as disallow", resp.status_code, base_url)
            return cls(None, False, note=f"robots.txt {resp.status_code}: treated as disallow")
        parser = RobotFileParser()
        parser.parse(resp.text.splitlines())
        delay = parser.crawl_delay(PRODUCT_TOKEN)
        return cls(parser, True, crawl_delay=float(delay) if delay else None, note="robots.txt loaded")
