"""Per-domain token / cost accounting.

Token counts come ONLY from the provider's `usage` block. If a provider does not
return it, values stay `None` and `usage_available` is False - nothing is invented.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Optional

# USD per 1M tokens (input, output). APPROXIMATE list prices - verify against your
# provider's pricing page, or override with PRICE_INPUT_PER_M / PRICE_OUTPUT_PER_M.
PRICING_PER_MILLION: dict[str, tuple[float, float]] = {
    "llama-3.3-70b-versatile": (0.59, 0.79),
    "llama-3.1-8b-instant": (0.05, 0.08),
    "openai/gpt-oss-20b": (0.10, 0.50),
    "openai/gpt-oss-120b": (0.15, 0.75),
    "gpt-4o-mini": (0.15, 0.60),
    "gpt-4o": (2.50, 10.00),
}


@dataclass
class UsageRecord:
    domain: str
    model: str
    calls: int = 0
    input_tokens: Optional[int] = None
    output_tokens: Optional[int] = None
    total_tokens: Optional[int] = None
    estimated_cost_usd: Optional[float] = None
    duration_seconds: Optional[float] = None
    usage_available: bool = False
    estimated_context_tokens: Optional[int] = None  # pre-flight estimate, clearly labelled

    def to_dict(self) -> dict:
        return asdict(self)


class TokenTracker:
    def __init__(
        self,
        model: str,
        provider: str = "groq",
        price_override: tuple[Optional[float], Optional[float]] = (None, None),
    ) -> None:
        self.model = model
        self.provider = provider
        self._override = price_override
        self._records: dict[str, UsageRecord] = {}
        self._missing_usage: dict[str, bool] = {}

    # -- pricing ---------------------------------------------------------
    def _price(self) -> Optional[tuple[float, float]]:
        if self._override[0] is not None and self._override[1] is not None:
            return (self._override[0], self._override[1])
        if self.provider == "ollama":
            return (0.0, 0.0)  # local inference
        return PRICING_PER_MILLION.get(self.model)

    def _cost(self, inp: Optional[int], out: Optional[int]) -> Optional[float]:
        price = self._price()
        if price is None or inp is None or out is None:
            return None
        return round(inp / 1e6 * price[0] + out / 1e6 * price[1], 6)

    # -- recording -------------------------------------------------------
    def record_for(self, domain: str) -> UsageRecord:
        return self._records.setdefault(domain, UsageRecord(domain=domain, model=self.model))

    def add_llm_call(self, domain: str, usage: Optional[dict]) -> None:
        rec = self.record_for(domain)
        rec.calls += 1
        if not usage or usage.get("prompt_tokens") is None or usage.get("completion_tokens") is None:
            self._missing_usage[domain] = True
        else:
            rec.input_tokens = (rec.input_tokens or 0) + int(usage["prompt_tokens"])
            rec.output_tokens = (rec.output_tokens or 0) + int(usage["completion_tokens"])
            rec.total_tokens = (rec.input_tokens or 0) + (rec.output_tokens or 0)
        rec.usage_available = rec.input_tokens is not None and not self._missing_usage.get(domain, False)
        rec.estimated_cost_usd = self._cost(rec.input_tokens, rec.output_tokens)

    def set_context_estimate(self, domain: str, tokens: int) -> None:
        self.record_for(domain).estimated_context_tokens = tokens

    def set_duration(self, domain: str, seconds: float) -> None:
        self.record_for(domain).duration_seconds = round(seconds, 2)

    # -- reporting -------------------------------------------------------
    def records(self) -> list[UsageRecord]:
        return list(self._records.values())

    def summary(self) -> dict:
        recs = self.records()
        reported = [r for r in recs if r.input_tokens is not None]
        costs = [r.estimated_cost_usd for r in recs if r.estimated_cost_usd is not None]
        return {
            "model": self.model,
            "provider": self.provider,
            "domains": len(recs),
            "llm_calls": sum(r.calls for r in recs),
            "input_tokens": sum(r.input_tokens or 0 for r in reported) if reported else None,
            "output_tokens": sum(r.output_tokens or 0 for r in reported) if reported else None,
            "total_tokens": sum(r.total_tokens or 0 for r in reported) if reported else None,
            "estimated_cost_usd": round(sum(costs), 6) if costs else None,
            "usage_available_for_all": bool(recs) and all(r.usage_available for r in recs if r.calls),
            "note": "Cost is an estimate from list prices; None means unavailable (no usage data or unknown model price).",
        }
