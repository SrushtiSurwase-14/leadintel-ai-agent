"""Pydantic models: what the LLM must return, and the final per-company record."""
from __future__ import annotations

from typing import Any, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator

_NULLISH = {"", "null", "none", "n/a", "na", "unknown", "not found", "not available", "-"}


def _blank_to_none(v: Any) -> Any:
    if isinstance(v, str) and v.strip().lower() in _NULLISH:
        return None
    return v.strip() if isinstance(v, str) else v


def _to_str_list(v: Any) -> Any:
    """LLMs sometimes return a bare string / null where a list is expected."""
    if v is None:
        return []
    if isinstance(v, str):
        return [] if v.strip().lower() in _NULLISH else [v.strip()]
    if isinstance(v, (list, tuple)):
        return [str(x).strip() for x in v if x is not None and str(x).strip().lower() not in _NULLISH]
    return v


# ---------------------------------------------------------------------------
# LLM-facing schema (validated on every response)
# ---------------------------------------------------------------------------
class LeaderDraft(BaseModel):
    model_config = ConfigDict(extra="ignore")

    name: str = Field(min_length=2)
    role: Optional[str] = None
    linkedin_url: Optional[str] = None
    source_url: Optional[str] = None

    _clean = field_validator("role", "linkedin_url", "source_url", mode="before")(_blank_to_none)

    @field_validator("name", mode="before")
    @classmethod
    def _strip_name(cls, v: Any) -> Any:
        return v.strip() if isinstance(v, str) else v


class LLMExtraction(BaseModel):
    model_config = ConfigDict(extra="ignore")

    company_name: Optional[str] = None
    company_overview: Optional[str] = None
    industry: Optional[str] = None
    products_and_services: list[str] = Field(default_factory=list)
    target_audience: list[str] = Field(default_factory=list)
    customer_segments: list[str] = Field(default_factory=list)
    intended_users: list[str] = Field(default_factory=list)
    problems_solved: list[str] = Field(default_factory=list)
    ideal_customer_profile: Optional[str] = None
    emails: list[str] = Field(default_factory=list)
    leadership: list[LeaderDraft] = Field(default_factory=list)
    confidence_score: float = Field(ge=0.0, le=1.0)
    confidence_explanation: str = ""

    _clean = field_validator("company_name", "company_overview", "industry",
                             "ideal_customer_profile", mode="before")(_blank_to_none)
    _lists = field_validator("products_and_services", "target_audience", "customer_segments",
                             "intended_users", "problems_solved", "emails", mode="before")(_to_str_list)

    @field_validator("leadership", mode="before")
    @classmethod
    def _drop_unusable_people(cls, v: Any) -> Any:
        if v is None:
            return []
        if not isinstance(v, list):
            return v  # let validation fail -> triggers a repair retry
        return [x for x in v if isinstance(x, dict) and str(x.get("name") or "").strip()]

    @field_validator("confidence_score", mode="before")
    @classmethod
    def _normalise_score(cls, v: Any) -> Any:
        try:
            x = float(str(v).strip().rstrip("%"))
        except (TypeError, ValueError):
            return v
        return x / 100.0 if 1.0 < x <= 100.0 else x  # model answered "85" or "85%"


# ---------------------------------------------------------------------------
# Final output schema
# ---------------------------------------------------------------------------
class Leader(BaseModel):
    name: str
    role: Optional[str] = None
    linkedin_url: Optional[str] = None
    linkedin_source: Optional[Literal["website", "search"]] = None
    source_url: Optional[str] = None


class ContactInformation(BaseModel):
    emails: list[str] = Field(default_factory=list)
    generic_emails: list[str] = Field(default_factory=list)
    sales_emails: list[str] = Field(default_factory=list)
    support_emails: list[str] = Field(default_factory=list)
    other_emails: list[str] = Field(default_factory=list)
    contact_pages: list[str] = Field(default_factory=list)


class PageLog(BaseModel):
    url: str
    final_url: Optional[str] = None
    status_code: Optional[int] = None
    ok: bool
    error: Optional[str] = None
    title: Optional[str] = None
    text_chars: int = 0


class UsageInfo(BaseModel):
    model: Optional[str] = None
    calls: int = 0
    input_tokens: Optional[int] = None
    output_tokens: Optional[int] = None
    total_tokens: Optional[int] = None
    estimated_cost_usd: Optional[float] = None
    usage_available: bool = False
    estimated_context_tokens: Optional[int] = None
    duration_seconds: Optional[float] = None


class CompanyIntelligence(BaseModel):
    company_name: Optional[str] = None
    domain: str
    company_overview: Optional[str] = None
    industry: Optional[str] = None
    products_and_services: list[str] = Field(default_factory=list)
    target_audience: list[str] = Field(default_factory=list)
    customer_segments: list[str] = Field(default_factory=list)
    intended_users: list[str] = Field(default_factory=list)
    problems_solved: list[str] = Field(default_factory=list)
    ideal_customer_profile: Optional[str] = None
    contact_information: ContactInformation = Field(default_factory=ContactInformation)
    leadership: list[Leader] = Field(default_factory=list)
    company_linkedin_url: Optional[str] = None
    confidence_score: float = Field(default=0.0, ge=0.0, le=1.0)
    confidence_explanation: str = ""
    data_availability: dict[str, str] = Field(default_factory=dict)  # found | not_found | unavailable
    sources: list[str] = Field(default_factory=list)
    scraping_status: Literal["success", "partial", "failed"] = "failed"
    extraction_mode: Literal["llm", "deterministic_fallback", "none"] = "none"
    errors: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    crawl_log: list[PageLog] = Field(default_factory=list)
    usage: UsageInfo = Field(default_factory=UsageInfo)
    processed_at: Optional[str] = None
