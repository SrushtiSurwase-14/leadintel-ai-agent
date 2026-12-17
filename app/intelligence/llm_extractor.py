"""LLM extraction with strict validation, self-repair retries and size back-off."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Optional

from pydantic import ValidationError

from app.config import Settings
from app.intelligence.llm_client import LLMRequestTooLarge, OpenAICompatClient
from app.intelligence.prompts import REPAIR_TEMPLATE, SYSTEM_PROMPT, USER_TEMPLATE
from app.intelligence.schemas import LLMExtraction
from app.scraper.context import ContextBundle, build_context
from app.scraper.crawler import CrawledPage
from app.utils.logger import get_logger
from app.utils.token_tracker import TokenTracker

logger = get_logger("extractor")


class ExtractionFailed(Exception):
    """The model never produced a schema-valid answer within the retry budget."""


@dataclass
class ExtractionOutcome:
    extraction: LLMExtraction
    bundle: ContextBundle
    attempts: int
    notes: list[str] = field(default_factory=list)


def parse_json_object(text: str) -> dict:
    """Robustly pull one JSON object out of a model reply (handles ``` fences / chatter)."""
    cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", (text or "").strip(), flags=re.I)
    try:
        value = json.loads(cleaned)
    except json.JSONDecodeError:
        start, end = cleaned.find("{"), cleaned.rfind("}")
        if start == -1 or end <= start:
            raise
        value = json.loads(cleaned[start:end + 1])
    if not isinstance(value, dict):
        raise ValueError("top-level JSON value is not an object")
    return value


class LLMExtractor:
    def __init__(self, client: OpenAICompatClient, settings: Settings, tracker: TokenTracker) -> None:
        self.client = client
        self.settings = settings
        self.tracker = tracker

    async def extract(self, domain: str, pages: list[CrawledPage], contact_pages: list[str]) -> ExtractionOutcome:
        budget = self.settings.max_content_chars
        notes: list[str] = []
        shrink_steps = 0
        while True:
            bundle = build_context(domain, pages, contact_pages, budget)
            self.tracker.set_context_estimate(domain, bundle.estimated_tokens)
            logger.info("[%s] LLM context: %d pages, ~%d tokens (estimate)", domain,
                        len(bundle.included_urls), bundle.estimated_tokens)
            try:
                extraction, attempts = await self._extract_validated(domain, bundle)
                return ExtractionOutcome(extraction, bundle, attempts, notes)
            except LLMRequestTooLarge as exc:
                shrink_steps += 1
                if shrink_steps > 2 or budget < 3000:
                    raise
                budget = budget // 2
                notes.append(f"context_reduced_to_{budget}_chars_after_size_error")
                logger.warning("[%s] request too large (%s); retrying with %d chars", domain,
                               str(exc)[:120], budget)

    async def _extract_validated(self, domain: str, bundle: ContextBundle) -> tuple[LLMExtraction, int]:
        messages = [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": USER_TEMPLATE.format(context=bundle.text)},
        ]
        last_problem = "unknown"
        for attempt in range(1, self.settings.max_retries + 1):
            logger.info("[%s] LLM call %d/%d (%s)", domain, attempt, self.settings.max_retries,
                        self.settings.llm_model)
            resp = await self.client.complete(messages)
            self.tracker.add_llm_call(domain, resp.usage)
            if resp.usage:
                logger.info("[%s] tokens in=%s out=%s", domain, resp.usage.get("prompt_tokens"),
                            resp.usage.get("completion_tokens"))
            try:
                return LLMExtraction.model_validate(parse_json_object(resp.text)), attempt
            except (ValueError, ValidationError) as exc:  # JSONDecodeError subclasses ValueError
                last_problem = _summarise_problem(exc)
                logger.warning("[%s] invalid LLM output on attempt %d: %s", domain, attempt, last_problem)
                messages.append({"role": "assistant", "content": resp.text[:4000]})
                messages.append({"role": "user", "content": REPAIR_TEMPLATE.format(problem=last_problem)})
        raise ExtractionFailed(f"No schema-valid response after {self.settings.max_retries} attempts: {last_problem}")


def _summarise_problem(exc: Exception) -> str:
    if isinstance(exc, ValidationError):
        parts = [f"{'.'.join(str(p) for p in e['loc'])}: {e['msg']}" for e in exc.errors()[:6]]
        return "Schema validation errors - " + "; ".join(parts)
    return f"Not valid JSON ({type(exc).__name__}: {str(exc)[:120]})"
