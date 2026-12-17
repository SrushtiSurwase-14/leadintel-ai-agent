import asyncio

from app.config import load_settings
from app.utils.helpers import categorize_email, linkedin_slug_matches_name, normalize_linkedin
from app.utils.token_tracker import TokenTracker


def test_tracker_aggregates_and_marks_unknown_model_cost_unavailable():
    t = TokenTracker("some-unknown-model")
    t.add_llm_call("a.com", {"prompt_tokens": 100, "completion_tokens": 50})
    rec = t.record_for("a.com")
    assert rec.total_tokens == 150 and rec.estimated_cost_usd is None
    assert t.summary()["estimated_cost_usd"] is None


def test_tracker_price_override_and_sums():
    t = TokenTracker("anything", price_override=(1.0, 2.0))
    t.add_llm_call("a.com", {"prompt_tokens": 1_000_000, "completion_tokens": 500_000})
    t.add_llm_call("b.com", {"prompt_tokens": 1_000_000, "completion_tokens": 0})
    s = t.summary()
    assert s["total_tokens"] == 2_500_000 and s["estimated_cost_usd"] == 3.0 and s["llm_calls"] == 2


def test_tracker_partial_usage_flagged():
    t = TokenTracker("llama-3.3-70b-versatile")
    t.add_llm_call("a.com", {"prompt_tokens": 10, "completion_tokens": 5})
    t.add_llm_call("a.com", None)
    assert not t.record_for("a.com").usage_available


def test_email_categories():
    assert categorize_email("sales@x.com") == "sales"
    assert categorize_email("support@x.com") == "support"
    assert categorize_email("hello@x.com") == "generic"
    assert categorize_email("jane.doe@x.com") == "other"


def test_linkedin_helpers():
    assert linkedin_slug_matches_name("https://linkedin.com/in/jane-doe-123", "Jane Doe")
    assert not linkedin_slug_matches_name("https://linkedin.com/in/jdoe", "Jane Doe")
    assert normalize_linkedin("https://in.linkedin.com/in/Jane-Doe/?x=1") == "https://linkedin.com/in/jane-doe"


def test_config_placeholders_and_defaults(monkeypatch, tmp_path):
    for k in ("GROQ_API_KEY", "LLM_MODEL", "LLM_PROVIDER", "MAX_RETRIES"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("GROQ_API_KEY", "your_api_key_here")
    monkeypatch.setenv("LLM_MODEL", "your_supported_groq_model")
    monkeypatch.setenv("MAX_RETRIES", "banana")
    s = load_settings(tmp_path / "none.env")
    assert s.llm_api_key is None and not s.llm_configured       # placeholder is not a key
    assert s.llm_model == "llama-3.3-70b-versatile" and s.max_retries == 3


def test_api_endpoints(monkeypatch, tmp_path):
    from fastapi.testclient import TestClient
    import app.api as api
    from app.pipeline.enrichment import RunReport
    from app.intelligence.schemas import CompanyIntelligence

    class FakePipeline:
        def __init__(self, settings):
            class L:
                async def close(self): pass
            self.llm = L()
        async def run(self, domains):
            return RunReport([CompanyIntelligence(domain=d) for d in domains], {"model": "m"}, "t0", "t1", 0.1)
    monkeypatch.setattr(api, "EnrichmentPipeline", FakePipeline)
    c = TestClient(api.app)
    assert c.get("/health").json()["status"] == "ok"
    body = c.post("/enrich", json={"domains": ["a.com", "b.com"]}).json()
    assert [r["domain"] for r in body["results"]] == ["a.com", "b.com"]
    assert c.post("/enrich", json={"domains": []}).status_code == 422
