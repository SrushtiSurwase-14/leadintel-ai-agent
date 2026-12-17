"""Provider-agnostic chat client for any OpenAI-compatible endpoint (Groq, OpenAI, Ollama...)."""
from __future__ import annotations

import asyncio
import random
from dataclasses import dataclass
from typing import Optional

import httpx

from app.config import Settings
from app.utils.logger import get_logger

logger = get_logger("llm")


class LLMError(Exception):
    """Base class for LLM failures."""


class LLMAuthError(LLMError):
    """401/403 - bad or missing API key. Not retryable."""


class LLMQuotaError(LLMError):
    """429 that persisted after retries (rate limit or exhausted quota)."""


class LLMRequestTooLarge(LLMError):
    """413 / context-length errors: caller should send less text."""


class LLMUnavailable(LLMError):
    """5xx / network / timeout after retries."""


@dataclass
class LLMResponse:
    text: str
    usage: Optional[dict]
    model: str


class OpenAICompatClient:
    def __init__(self, settings: Settings, http: Optional[httpx.AsyncClient] = None) -> None:
        self.settings = settings
        self._http = http or httpx.AsyncClient(timeout=max(settings.request_timeout, 60))
        self._json_mode = True  # auto-disabled if the model rejects response_format

    async def close(self) -> None:
        await self._http.aclose()

    def _headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self.settings.llm_api_key:  # never logged
            headers["Authorization"] = f"Bearer {self.settings.llm_api_key}"
        return headers

    async def complete(self, messages: list[dict], max_tokens: int = 1800) -> LLMResponse:
        if self.settings.llm_requires_key and not self.settings.llm_api_key:
            raise LLMAuthError(f"No API key configured for provider '{self.settings.llm_provider}'")
        url = f"{self.settings.llm_base_url}/chat/completions"
        last_error: Optional[Exception] = None

        for attempt in range(1, self.settings.max_retries + 1):
            payload: dict = {
                "model": self.settings.llm_model,
                "messages": messages,
                "temperature": 0,
                "max_tokens": max_tokens,
            }
            if self._json_mode:
                payload["response_format"] = {"type": "json_object"}
            try:
                resp = await self._http.post(url, headers=self._headers(), json=payload)
            except httpx.TimeoutException as exc:
                last_error = LLMUnavailable(f"timeout: {exc}")
            except httpx.HTTPError as exc:
                last_error = LLMUnavailable(f"{type(exc).__name__}: {exc}")
            else:
                status = resp.status_code
                if status == 200:
                    return self._parse(resp)
                body = resp.text[:500]
                if status in (401, 403):
                    raise LLMAuthError(f"HTTP {status}: authentication failed")
                if status == 413 or (status in (400, 429) and _too_large(body)):
                    raise LLMRequestTooLarge(f"HTTP {status}: {body}")
                if status == 400 and self._json_mode and "response_format" in body.lower():
                    logger.info("Model rejected JSON mode; retrying without response_format")
                    self._json_mode = False
                    continue
                if status == 429:
                    last_error = LLMQuotaError(f"HTTP 429: {body}")
                    wait = _retry_after(resp)
                    if wait is not None:
                        await self._sleep(attempt, wait)
                        continue
                elif status >= 500:
                    last_error = LLMUnavailable(f"HTTP {status}: {body}")
                else:
                    raise LLMError(f"HTTP {status}: {body}")
            if attempt < self.settings.max_retries:
                await self._sleep(attempt, None)
        raise last_error or LLMUnavailable("LLM request failed")

    async def _sleep(self, attempt: int, hinted: Optional[float]) -> None:
        delay = min(hinted if hinted is not None else 2 ** attempt + random.random(), 30.0)
        logger.warning("LLM call failed (attempt %d/%d); retrying in %.1fs",
                       attempt, self.settings.max_retries, delay)
        await asyncio.sleep(delay)

    @staticmethod
    def _parse(resp: httpx.Response) -> LLMResponse:
        try:
            data = resp.json()
            text = data["choices"][0]["message"]["content"] or ""
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise LLMUnavailable(f"Malformed LLM response envelope: {exc}") from exc
        usage = data.get("usage")
        if usage is not None:
            usage = {"prompt_tokens": usage.get("prompt_tokens"),
                     "completion_tokens": usage.get("completion_tokens")}
        return LLMResponse(text=text, usage=usage, model=data.get("model", ""))


def _too_large(body: str) -> bool:
    b = body.lower()
    return any(k in b for k in ("request too large", "context_length", "maximum context length",
                                "reduce your message", "too many tokens", "tokens per minute"))


def _retry_after(resp: httpx.Response) -> Optional[float]:
    try:
        return float(resp.headers["retry-after"])
    except (KeyError, ValueError):
        return None
