import asyncio
import copy
import dataclasses
import json

import httpx
import pytest

from app.intelligence.llm_client import OpenAICompatClient
from app.pipeline.enrichment import EnrichmentPipeline
from app.pipeline.export import write_cost_report, write_csv, write_json
from app.scraper.browser import FetchResult
from tests.fakes import ACME_SITE, FakeFetcher, GOOD_LLM_JSON, llm_envelope, page, scripted_llm_transport


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch):
    async def fake_sleep(_):
        return None
    monkeypatch.setattr(asyncio, "sleep", fake_sleep)


def make_site(domain: str) -> dict:
    return {k.replace("acme.com", domain): v.replace("acme.com", domain) for k, v in ACME_SITE.items()}


class MultiSiteFetcher(FakeFetcher):
    """One fetcher serving several domains; per-domain behaviour injected via `overrides`."""
    def __init__(self, sites: dict, overrides: dict | None = None):
        merged = {}
        for s in sites.values():
            merged.update(s)
        merged.update(overrides or {})
        super().__init__(merged)


def build_pipeline(settings, sites, llm_responses, overrides=None):
    transport, state = scripted_llm_transport(llm_responses)
    client = OpenAICompatClient(settings, httpx.AsyncClient(transport=transport))
    fetcher = MultiSiteFetcher(sites, overrides)

    async def factory():
        return fetcher
    return EnrichmentPipeline(settings, llm_client=client, fetcher_factory=factory), state, fetcher


def run(pipeline, domains):
    return asyncio.run(pipeline.run(domains))


def llm_for(domain: str) -> dict:
    payload = copy.deepcopy(GOOD_LLM_JSON)
    payload["company_name"] = domain.split(".")[0].title()
    payload["emails"] = [e.replace("acme.com", domain) for e in payload["emails"]]
    for leader in payload["leadership"]:
        leader["source_url"] = leader["source_url"].replace("acme.com", domain)
    return llm_envelope(payload)


def test_three_domains_all_succeed_with_independent_results(settings):
    domains = ["postman.test", "supabase.test", "vapi.test"]
    sites = {d: make_site(d) for d in domains}
    pipe, state, _ = build_pipeline(settings, sites, [llm_for(d) for d in domains])
    # concurrency=3 => response order is not deterministic; use a content-based responder instead
    report = run(pipe, domains)
    assert [r.domain for r in report.results] == domains            # one result per input, in order
    assert all(r.scraping_status in ("success", "partial") for r in report.results)
    assert all(r.sources and r.sources[0].startswith(f"https://{r.domain}") for r in report.results)
    for r in report.results:
        assert all(e.endswith(f"@{r.domain}") or e.endswith("@acme.com") for e in r.contact_information.emails)


def test_settings_snapshot_reports_browser_used_after_shutdown(settings, monkeypatch):
    sites = {"good.test": make_site("good.test")}
    transport, _ = scripted_llm_transport([llm_for("good.test")])
    client = OpenAICompatClient(settings, httpx.AsyncClient(transport=transport))
    fetcher = MultiSiteFetcher(sites)

    class FakeBrowserManager:
        def __init__(self, _settings):
            pass

        async def start(self):
            pass

        async def new_fetcher(self):
            return fetcher

        async def close(self):
            pass

    monkeypatch.setattr("app.pipeline.enrichment.BrowserManager", FakeBrowserManager)
    pipe = EnrichmentPipeline(dataclasses.replace(settings, use_browser=True), llm_client=client)

    report = run(pipe, ["good.test"])

    assert report.settings_snapshot["use_browser"] is True


def test_one_domain_failing_does_not_stop_others(settings):
    """Spec: 'If Postman fails, Supabase and Vapi should still be processed.'"""
    domains = ["postman.test", "supabase.test", "vapi.test"]
    sites = {d: make_site(d) for d in domains if d != "postman.test"}
    sites["postman.test"] = {}  # everything 404s
    overrides = {"https://postman.test/": FetchResult(url="https://postman.test/", status=403, error="blocked_by_bot_protection", blocked=True)}
    settings = dataclasses.replace(settings, concurrency=1)
    pipe, _, _ = build_pipeline(settings, sites, [llm_for("supabase.test"), llm_for("vapi.test")], overrides)
    report = run(pipe, domains)
    by = {r.domain: r for r in report.results}
    assert len(report.results) == 3
    assert by["postman.test"].scraping_status == "failed" and by["postman.test"].errors
    assert by["supabase.test"].scraping_status == "success" and by["supabase.test"].company_name == "Supabase"
    assert by["vapi.test"].scraping_status == "success" and by["vapi.test"].company_name == "Vapi"


def test_unexpected_exception_in_one_domain_is_isolated(settings):
    domains = ["bad.test", "good.test"]
    sites = {"good.test": make_site("good.test")}
    overrides = {"https://bad.test/": RuntimeError("catastrophic fetcher bug")}
    settings = dataclasses.replace(settings, concurrency=1)
    pipe, _, _ = build_pipeline(settings, sites, [llm_for("good.test")], overrides)
    report = run(pipe, domains)
    assert report.results[0].scraping_status == "failed"
    assert report.results[1].scraping_status == "success"


def test_invalid_domain_still_gets_a_result(settings):
    pipe, _, _ = build_pipeline(settings, {}, [llm_for("x.test")])
    report = run(pipe, ["not a domain", "", "  "])
    assert len(report.results) == 1 and report.results[0].errors[0].startswith("invalid_domain")


def test_duplicate_inputs_collapse_by_normalised_domain(settings):
    sites = {"good.test": make_site("good.test")}
    pipe, state, _ = build_pipeline(settings, sites, [llm_for("good.test")])
    report = run(pipe, ["good.test", "https://www.good.test/", "good.test"])
    assert len(report.results) == 1 and report.results[0].domain == "good.test"
    assert state["calls"] == 1


def test_llm_failure_falls_back_to_deterministic_partial(settings):
    sites = {"good.test": make_site("good.test")}
    pipe, _, _ = build_pipeline(settings, sites, [500])
    r = run(pipe, ["good.test"]).results[0]
    assert r.scraping_status == "partial" and r.extraction_mode == "deterministic_fallback"
    assert any("llm_extraction_failed" in e for e in r.errors)
    assert r.contact_information.emails and r.company_overview == "Acme makes widgets for developers."
    assert r.leadership == [] and r.confidence_score <= 0.35  # never claims what it could not verify


def test_missing_api_key_degrades_gracefully(settings):
    s = dataclasses.replace(settings, llm_api_key=None)
    sites = {"good.test": make_site("good.test")}
    pipe, state, _ = build_pipeline(s, sites, [llm_for("good.test")])
    r = run(pipe, ["good.test"]).results[0]
    assert r.extraction_mode == "deterministic_fallback" and state["calls"] == 0


def test_persistently_invalid_llm_json_is_recovered(settings):
    sites = {"good.test": make_site("good.test")}
    pipe, _, _ = build_pipeline(settings, sites, [llm_envelope("garbage")])
    r = run(pipe, ["good.test"]).results[0]
    assert r.scraping_status == "partial" and "ExtractionFailed" in " ".join(r.errors)


def test_missing_information_is_null_and_flagged(settings):
    site = {"https://min.test/": page("<h1>Tiny</h1><p>" + "A small company that does things. " * 10 + "</p>", title="Tiny")}
    minimal = llm_envelope({"company_name": "Tiny", "company_overview": None, "industry": None, "emails": [],
                            "leadership": [], "confidence_score": 0.3, "confidence_explanation": "Only a homepage."})
    pipe, _, _ = build_pipeline(settings, {"min.test": site}, [minimal])
    r = run(pipe, ["min.test"]).results[0]
    assert r.company_overview is None and r.leadership == [] and r.contact_information.emails == []
    assert r.confidence_score <= 0.5
    assert r.data_availability["leadership"] == "unavailable"   # no team/about page was retrievable
    assert r.data_availability["company_overview"] == "not_found"


def test_usage_and_cost_attached_per_domain(settings):
    sites = {"good.test": make_site("good.test")}
    pipe, _, _ = build_pipeline(settings, sites, [llm_for("good.test")])
    report = run(pipe, ["good.test"])
    u = report.results[0].usage
    assert u.total_tokens == 1200 and u.estimated_cost_usd and u.duration_seconds is not None and u.usage_available
    assert report.usage_summary["total_tokens"] == 1200


def test_exports_are_valid_and_complete(settings, tmp_path):
    domains = ["good.test", "dead.test"]
    sites = {"good.test": make_site("good.test"), "dead.test": {}}
    pipe, _, _ = build_pipeline(dataclasses.replace(settings, concurrency=1), sites, [llm_for("good.test")])
    report = run(pipe, domains)
    payload = write_json(report, tmp_path / "output.json")
    on_disk = json.loads((tmp_path / "output.json").read_text(encoding="utf-8"))
    assert on_disk == payload and len(on_disk["results"]) == 2
    assert on_disk["run"]["failed"] == 1 and on_disk["run"]["domains_total"] == 2
    write_csv(report, tmp_path / "output.csv")
    write_cost_report(report, tmp_path / "cost.json")
    assert "good.test" in (tmp_path / "output.csv").read_text(encoding="utf-8")
    assert json.loads((tmp_path / "cost.json").read_text())["summary"]["llm_calls"] >= 1


def test_search_bonus_adds_linkedin_and_never_breaks_run(settings):
    from app.intelligence.search import TavilySearch
    payload = copy.deepcopy(GOOD_LLM_JSON)
    payload["leadership"][0]["linkedin_url"] = None
    site = make_site("good.test")
    site["https://good.test/team"] = site["https://good.test/team"].replace("<a href='https://linkedin.com/in/jane-doe-42'>in</a>", "")

    def tavily(request):
        q = json.loads(request.content)["query"]
        if "Jane Doe" in q:
            return httpx.Response(200, json={"results": [
                {"url": "https://www.linkedin.com/in/someone-else", "title": "x", "content": ""},
                {"url": "https://www.linkedin.com/in/jane-doe-ceo?trk=1", "title": "Jane Doe", "content": ""}]})
        return httpx.Response(500)  # John's lookup fails; must be tolerated
    search = TavilySearch("k", httpx.AsyncClient(transport=httpx.MockTransport(tavily)))
    transport, _ = scripted_llm_transport([llm_envelope(payload)])
    client = OpenAICompatClient(settings, httpx.AsyncClient(transport=transport))
    fetcher = FakeFetcher(site)

    async def factory():
        return fetcher
    pipe = EnrichmentPipeline(settings, llm_client=client, fetcher_factory=factory, search=search)
    r = run(pipe, ["good.test"]).results[0]
    jane = next(l for l in r.leadership if l.name == "Jane Doe")
    assert jane.linkedin_url == "https://www.linkedin.com/in/jane-doe-ceo" and jane.linkedin_source == "search"
    assert next(l for l in r.leadership if l.name == "John Smith").linkedin_url is None
