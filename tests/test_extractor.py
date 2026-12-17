import asyncio
import copy

import httpx
import pytest

from app.intelligence.llm_client import (
    LLMAuthError, LLMQuotaError, LLMRequestTooLarge, LLMUnavailable, OpenAICompatClient,
)
from app.intelligence.llm_extractor import ExtractionFailed, LLMExtractor
from app.intelligence import grounding
from app.scraper.crawler import crawl_domain
from app.scraper.robots import RobotsPolicy
from app.utils.token_tracker import TokenTracker
from tests.fakes import ACME_SITE, FakeFetcher, GOOD_LLM_JSON, llm_envelope, scripted_llm_transport


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch):
    async def fake_sleep(_):
        return None
    monkeypatch.setattr(asyncio, "sleep", fake_sleep)


@pytest.fixture
def crawled(settings):
    return asyncio.run(crawl_domain("acme.com", FakeFetcher(ACME_SITE), settings, RobotsPolicy.allow_everything()))


def build(settings, responses):
    transport, state = scripted_llm_transport(responses)
    client = OpenAICompatClient(settings, httpx.AsyncClient(transport=transport))
    tracker = TokenTracker(settings.llm_model, "groq")
    return LLMExtractor(client, settings, tracker), tracker, state


def extract(settings, crawled, responses):
    ex, tracker, state = build(settings, responses)
    out = asyncio.run(ex.extract("acme.com", crawled.pages, crawled.contact_pages))
    return out, tracker, state


def test_happy_path_and_token_tracking(settings, crawled):
    out, tracker, state = extract(settings, crawled, [llm_envelope(GOOD_LLM_JSON)])
    assert out.extraction.company_name == "Acme" and out.attempts == 1
    rec = tracker.record_for("acme.com")
    assert (rec.input_tokens, rec.output_tokens, rec.total_tokens) == (1000, 200, 1200)
    assert rec.usage_available and rec.estimated_cost_usd == pytest.approx(0.00059 + 0.000158, rel=1e-3)
    assert state["payloads"][0]["response_format"] == {"type": "json_object"}
    assert "<html" not in state["payloads"][0]["messages"][1]["content"].lower()  # no raw HTML sent


def test_missing_usage_is_reported_unavailable_not_invented(settings, crawled):
    _, tracker, _ = extract(settings, crawled, [llm_envelope(GOOD_LLM_JSON, usage=False)])
    rec = tracker.record_for("acme.com")
    assert rec.input_tokens is None and rec.estimated_cost_usd is None and not rec.usage_available
    assert tracker.summary()["total_tokens"] is None


def test_invalid_json_triggers_repair_then_succeeds(settings, crawled):
    out, tracker, state = extract(settings, crawled, [llm_envelope("sorry, here you go: not json"), llm_envelope(GOOD_LLM_JSON)])
    assert out.attempts == 2 and tracker.record_for("acme.com").calls == 2
    assert "could not be accepted" in state["payloads"][1]["messages"][-1]["content"]  # repair prompt sent


def test_schema_violation_triggers_repair(settings, crawled):
    bad = dict(GOOD_LLM_JSON, confidence_score="very high")
    out, _, _ = extract(settings, crawled, [llm_envelope(bad), llm_envelope(GOOD_LLM_JSON)])
    assert out.attempts == 2


def test_gives_up_after_retry_budget(settings, crawled):
    with pytest.raises(ExtractionFailed):
        extract(settings, crawled, [llm_envelope("nope")])


def test_rate_limit_retried_then_succeeds(settings, crawled):
    out, _, state = extract(settings, crawled, [429, llm_envelope(GOOD_LLM_JSON)])
    assert out.attempts == 1 and state["calls"] == 2


def test_persistent_429_raises_quota_error(settings, crawled):
    with pytest.raises(LLMQuotaError):
        extract(settings, crawled, [429])


def test_auth_error_not_retried(settings, crawled):
    ex, _, st = build(settings, [401])
    with pytest.raises(LLMAuthError):
        asyncio.run(ex.extract("acme.com", crawled.pages, crawled.contact_pages))
    assert st["calls"] == 1


def test_5xx_and_network_errors(settings, crawled):
    with pytest.raises(LLMUnavailable):
        extract(settings, crawled, [500])
    with pytest.raises(LLMUnavailable):
        extract(settings, crawled, [httpx.ConnectError("down")])


def test_request_too_large_shrinks_context_and_retries(settings, crawled):
    out, _, state = extract(settings, crawled, [413, llm_envelope(GOOD_LLM_JSON)])
    first, second = (len(p["messages"][1]["content"]) for p in state["payloads"])
    assert second <= first and any("context_reduced" in n for n in out.notes)


def test_json_mode_rejection_falls_back(settings, crawled):
    transport, state = scripted_llm_transport([llm_envelope(GOOD_LLM_JSON)])
    calls = {"n": 0}
    inner = transport.handler
    def handler(request):
        import json
        body = json.loads(request.content)
        calls["n"] += 1
        if "response_format" in body:
            return httpx.Response(400, json={"error": {"message": "response_format is not supported"}})
        return inner(request)
    client = OpenAICompatClient(settings, httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    ex = LLMExtractor(client, settings, TokenTracker(settings.llm_model))
    out = asyncio.run(ex.extract("acme.com", crawled.pages, crawled.contact_pages))
    assert out.extraction.company_name == "Acme"


def test_missing_key_raises_auth_error_without_http(settings):
    import dataclasses
    s = dataclasses.replace(settings, llm_api_key=None)
    transport, state = scripted_llm_transport([llm_envelope(GOOD_LLM_JSON)])
    client = OpenAICompatClient(s, httpx.AsyncClient(transport=transport))
    with pytest.raises(LLMAuthError):
        asyncio.run(client.complete([{"role": "user", "content": "x"}]))
    assert state["calls"] == 0


# ---- grounding: hallucinated data must never reach the output ------------
def ground(settings, crawled, payload):
    out, _, _ = extract(settings, crawled, [llm_envelope(payload)])
    warnings: list[str] = []
    contact = grounding.ground_emails(out.extraction.emails, out.bundle, warnings)
    leaders = grounding.ground_leaders(out.extraction, out.bundle, warnings)
    return contact, leaders, warnings


def test_grounding_keeps_valid_data(settings, crawled):
    contact, leaders, warnings = ground(settings, crawled, GOOD_LLM_JSON)
    assert contact.emails == ["hello@acme.com", "sales@acme.com", "support@acme.com"]
    assert contact.sales_emails == ["sales@acme.com"] and contact.support_emails == ["support@acme.com"]
    assert [l.name for l in leaders] == ["Jane Doe", "John Smith"]
    assert leaders[0].linkedin_url == "https://linkedin.com/in/jane-doe-42" and leaders[0].linkedin_source == "website"
    assert leaders[0].source_url == "https://acme.com/team" and warnings == []


def test_grounding_drops_hallucinations(settings, crawled):
    bad = copy.deepcopy(GOOD_LLM_JSON)
    bad["emails"] = ["ceo@acme.com", "hello@acme.com"]                      # first one invented
    bad["leadership"] += [{"name": "Elon Fakeman", "role": "CFO", "linkedin_url": "https://linkedin.com/in/elon-fakeman"}]
    bad["leadership"][1]["linkedin_url"] = "https://linkedin.com/in/john-smith-guess"  # guessed URL
    contact, leaders, warnings = ground(settings, crawled, bad)
    assert contact.emails == ["hello@acme.com"]
    assert [l.name for l in leaders] == ["Jane Doe", "John Smith"]            # invented CFO removed
    assert leaders[1].linkedin_url is None                                   # guessed LinkedIn removed
    joined = " ".join(warnings)
    assert "ceo@acme.com" in joined and "Elon Fakeman" in joined and "john-smith-guess" in joined


def test_grounding_falls_back_to_verified_emails_when_model_selects_none(settings, crawled):
    bad = dict(GOOD_LLM_JSON, emails=["made@up.com"])
    contact, _, _ = ground(settings, crawled, bad)
    assert set(contact.emails) == {"hello@acme.com", "sales@acme.com", "support@acme.com"}


def test_slug_match_rescues_linkedin_when_model_omits_it(settings, crawled):
    payload = copy.deepcopy(GOOD_LLM_JSON)
    payload["leadership"][0]["linkedin_url"] = None
    _, leaders, _ = ground(settings, crawled, payload)
    assert leaders[0].linkedin_url == "https://linkedin.com/in/jane-doe-42"


def test_confidence_is_blended_with_evidence():
    score, text = grounding.blend_confidence(0.95, 0.40, pages_ok=3, llm_reason="Looks good.")
    assert score == 0.68 and "Blended" in text and "Looks good." in text
    assert grounding.blend_confidence(1.0, 1.0, pages_ok=1, llm_reason="")[0] == 0.5  # one page => capped


def test_availability_distinguishes_not_found_from_unavailable():
    like = {"company_overview": "x", "emails": [], "leadership": []}
    only_home = grounding.data_availability(like, ["https://a.com/"], 0)
    assert only_home["leadership"] == "unavailable"       # team/about page never retrieved
    with_team = grounding.data_availability(like, ["https://a.com/", "https://a.com/team"], 0)
    assert with_team["leadership"] == "not_found"          # looked, nothing there
    assert grounding.data_availability({}, [], 3)["company_overview"] == "unavailable"
