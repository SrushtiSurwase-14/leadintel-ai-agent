"""Orchestrates crawl -> clean -> LLM -> ground -> score for each domain, in isolation."""
from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field
from typing import Awaitable, Callable, Optional

from app.config import Settings
from app.intelligence import grounding
from app.intelligence.llm_client import LLMError, OpenAICompatClient
from app.intelligence.llm_extractor import ExtractionFailed, LLMExtractor
from app.intelligence.schemas import CompanyIntelligence, Leader, PageLog, UsageInfo
from app.intelligence.search import TavilySearch, discover_leaders, find_linkedin
from app.scraper.browser import BrowserManager, BrowserUnavailable, Fetcher, HttpxFetcher
from app.scraper.context import ContextBundle, build_context
from app.scraper.crawler import CrawlResult, crawl_domain
from app.utils.helpers import normalize_domain, utc_now_iso
from app.utils.logger import get_logger
from app.utils.token_tracker import TokenTracker

logger = get_logger("pipeline")
FetcherFactory = Callable[[], Awaitable[Fetcher]]


@dataclass
class RunReport:
    results: list[CompanyIntelligence]
    usage_summary: dict
    started_at: str
    finished_at: str
    duration_seconds: float
    settings_snapshot: dict = field(default_factory=dict)


class EnrichmentPipeline:
    def __init__(
        self,
        settings: Settings,
        llm_client: Optional[OpenAICompatClient] = None,
        fetcher_factory: Optional[FetcherFactory] = None,
        tracker: Optional[TokenTracker] = None,
        search: Optional[TavilySearch] = None,
    ) -> None:
        self.settings = settings
        self.tracker = tracker or TokenTracker(
            settings.llm_model, settings.llm_provider,
            (settings.price_input_per_m, settings.price_output_per_m),
        )
        self.llm = llm_client or OpenAICompatClient(settings)
        self.extractor = LLMExtractor(self.llm, settings, self.tracker)
        self.search = search or (TavilySearch(settings.tavily_api_key) if settings.tavily_api_key else None)
        self._fetcher_factory = fetcher_factory
        self._browser: Optional[BrowserManager] = None
        self._run_notes: list[str] = []

    # ------------------------------------------------------------------ run
    async def run(self, domains: list[str]) -> RunReport:
        started = time.monotonic()
        started_at = utc_now_iso()
        # Dedupe by normalised domain ("postman.com" == "https://www.postman.com/"); invalid
        # inputs are kept (once) so they still get a result that explains the problem.
        keyed = {(normalize_domain(d) or d.strip()): d.strip() for d in domains if d and d.strip()}
        unique = list(keyed.values())
        logger.info("Starting enrichment for %d domain(s): %s", len(unique), unique)
        await self._start_browser()
        browser_used = self._browser is not None
        sem = asyncio.Semaphore(self.settings.concurrency)

        async def guarded(raw: str) -> CompanyIntelligence:
            async with sem:
                return await self.process_domain(raw)

        try:
            outcomes = await asyncio.gather(*(guarded(d) for d in unique), return_exceptions=True)
        finally:
            await self._shutdown()

        results: list[CompanyIntelligence] = []
        for raw, out in zip(unique, outcomes):  # input order preserved, one result per input
            if isinstance(out, BaseException):  # should be impossible; belt and braces
                logger.error("Unhandled error for %s: %r", raw, out)
                out = CompanyIntelligence(domain=raw, scraping_status="failed",
                                          errors=[f"unhandled_error: {type(out).__name__}: {out}"],
                                          processed_at=utc_now_iso())
            results.append(out)
        duration = round(time.monotonic() - started, 2)
        logger.info("Finished %d domain(s) in %.1fs", len(results), duration)
        return RunReport(
            results=results, usage_summary=self.tracker.summary(), started_at=started_at,
            finished_at=utc_now_iso(), duration_seconds=duration,
            settings_snapshot={
                "llm_provider": self.settings.llm_provider, "llm_model": self.settings.llm_model,
                "max_pages_per_domain": self.settings.max_pages_per_domain,
                "max_content_chars": self.settings.max_content_chars,
                "use_browser": browser_used,
                "respect_robots": self.settings.respect_robots,
                "search_enabled": self.search is not None,
            },
        )

    async def _start_browser(self) -> None:
        self._run_notes = []
        if self._fetcher_factory or not self.settings.use_browser:
            if not self._fetcher_factory:
                self._run_notes.append("browser_disabled: plain HTTP used, JavaScript-rendered content is not captured")
            return
        manager = BrowserManager(self.settings)
        try:
            await manager.start()
            self._browser = manager
        except BrowserUnavailable as exc:
            logger.error("Browser unavailable, falling back to plain HTTP: %s", exc)
            self._run_notes.append(f"browser_unavailable_fallback_to_http: {exc}")

    async def _shutdown(self) -> None:
        if self._browser:
            await self._browser.close()
            self._browser = None

    async def _make_fetcher(self) -> Fetcher:
        if self._fetcher_factory:
            return await self._fetcher_factory()
        if self._browser:
            return await self._browser.new_fetcher()
        return HttpxFetcher(self.settings)

    # -------------------------------------------------------------- per domain
    async def process_domain(self, raw: str) -> CompanyIntelligence:
        """Process one domain. NEVER raises: failures become a result with errors."""
        started = time.monotonic()
        domain = normalize_domain(raw)
        if domain is None:
            logger.error("Invalid domain input: %r", raw)
            return CompanyIntelligence(domain=raw.strip(), scraping_status="failed",
                                       errors=[f"invalid_domain: {raw!r}"], processed_at=utc_now_iso())
        logger.info("[%s] processing started", domain)
        try:
            result = await self._process(domain)
        except Exception as exc:
            logger.exception("[%s] unexpected failure", domain)
            result = CompanyIntelligence(domain=domain, scraping_status="failed",
                                         errors=[f"unexpected_error: {type(exc).__name__}: {exc}"])
        elapsed = time.monotonic() - started
        self.tracker.set_duration(domain, elapsed)
        rec = self.tracker.record_for(domain).to_dict()
        rec.pop("domain", None)
        result.usage = UsageInfo(**rec)
        result.processed_at = utc_now_iso()
        logger.info("[%s] done: status=%s mode=%s confidence=%.2f in %.1fs", domain, result.scraping_status,
                    result.extraction_mode, result.confidence_score, elapsed)
        return result

    async def _process(self, domain: str) -> CompanyIntelligence:
        fetcher = await self._make_fetcher()
        try:
            crawl = await crawl_domain(domain, fetcher, self.settings)
        finally:
            try:
                await fetcher.close()
            except Exception:  # pragma: no cover
                pass

        result = CompanyIntelligence(
            domain=domain,
            sources=[p.final_url for p in crawl.ok_pages],
            errors=list(crawl.errors),
            warnings=list(crawl.warnings) + list(self._run_notes),
            crawl_log=[PageLog(url=p.url, final_url=p.final_url, status_code=p.status, ok=p.ok,
                               error=p.error, title=(p.parsed.title if p.parsed else None),
                               text_chars=(p.parsed.text_chars if p.parsed else 0))
                       for p in crawl.pages],
        )
        if not crawl.ok_pages:
            result.scraping_status = "failed"
            result.confidence_explanation = "No pages could be retrieved, so nothing could be extracted."
            result.data_availability = grounding.data_availability({}, [], len(crawl.pages))
            return result

        # ---- LLM extraction (with deterministic recovery) ------------------
        try:
            if not self.settings.llm_configured:
                raise LLMError("no API key configured")
            outcome = await self.extractor.extract(domain, crawl.pages, crawl.contact_pages)
            await self._assemble_llm(result, outcome.extraction, outcome.bundle, crawl)
            result.warnings += outcome.notes
            if outcome.attempts > 1:
                result.warnings.append(f"llm_output_repaired_after_{outcome.attempts}_attempts")
        except (LLMError, ExtractionFailed) as exc:
            logger.error("[%s] LLM extraction unavailable: %s", domain, exc)
            result.errors.append(f"llm_extraction_failed: {type(exc).__name__}: {str(exc)[:200]}")
            self._assemble_fallback(result, crawl)

        result.scraping_status = "partial" if (result.errors or result.extraction_mode != "llm") else "success"
        return result

    # ---------------------------------------------------------------- assembly
    async def _assemble_llm(self, result: CompanyIntelligence, ex, bundle: ContextBundle,
                            crawl: CrawlResult) -> None:
        warnings: list[str] = []
        contact = grounding.ground_emails(ex.emails, bundle, warnings)
        leaders = grounding.ground_leaders(ex, bundle, warnings)

        if self.search is not None:  # optional bonus; failures only add warnings
            try:
                leaders = await self._enrich_with_search(result.domain, ex.company_name, leaders, warnings)
            except Exception as exc:
                warnings.append(f"search_enrichment_failed: {type(exc).__name__}")

        result.company_name = ex.company_name
        result.company_overview = ex.company_overview
        result.industry = ex.industry
        result.products_and_services = ex.products_and_services
        result.target_audience = ex.target_audience
        result.customer_segments = ex.customer_segments
        result.intended_users = ex.intended_users
        result.problems_solved = ex.problems_solved
        result.ideal_customer_profile = ex.ideal_customer_profile
        result.contact_information = contact
        result.leadership = leaders
        result.company_linkedin_url = bundle.company_linkedin[0] if bundle.company_linkedin else None
        result.extraction_mode = "llm"
        result.warnings += warnings
        self._score(result, ex.confidence_score, ex.confidence_explanation, len(crawl.ok_pages))
        for leader in leaders:  # keep every cited source traceable
            if leader.source_url and leader.source_url not in result.sources:
                result.sources.append(leader.source_url)

    async def _enrich_with_search(self, domain: str, company: Optional[str], leaders: list[Leader],
                                  warnings: list[str]) -> list[Leader]:
        assert self.search is not None
        if not leaders:
            leaders, w = await discover_leaders(self.search, self.llm, self.tracker, domain, company)
            warnings += w
        for leader in leaders[:5]:
            if not leader.linkedin_url:
                url = await find_linkedin(self.search, leader.name, company or domain)
                if url:
                    leader.linkedin_url, leader.linkedin_source = url, "search"
        return leaders

    def _assemble_fallback(self, result: CompanyIntelligence, crawl: CrawlResult) -> None:
        """No LLM: report only what is directly observable (never guessed)."""
        bundle = build_context(result.domain, crawl.pages, crawl.contact_pages, self.settings.max_content_chars)
        home = next(p.parsed for p in crawl.pages if p.ok and p.parsed)
        name = home.site_name or (home.title.split("|")[0].split(" - ")[0].strip() if home.title else None)
        result.company_name = name or None
        result.company_overview = home.meta_description or None
        result.contact_information = grounding.build_contact_info(
            list(bundle.email_sources)[:grounding.MAX_EMAILS], bundle.contact_pages)
        result.company_linkedin_url = bundle.company_linkedin[0] if bundle.company_linkedin else None
        result.extraction_mode = "deterministic_fallback"
        result.warnings.append("fallback_mode: only meta description, emails and contact pages were extracted (no LLM)")
        self._score(result, 0.0, "LLM extraction was unavailable; only directly observable fields were captured.",
                    len(crawl.ok_pages), fallback=True)

    def _score(self, result: CompanyIntelligence, llm_score: float, reason: str, pages_ok: int,
               fallback: bool = False) -> None:
        like = {
            "company_overview": result.company_overview, "industry": result.industry,
            "products_and_services": result.products_and_services, "target_audience": result.target_audience,
            "ideal_customer_profile": result.ideal_customer_profile,
            "emails": result.contact_information.emails, "contact_pages": result.contact_information.contact_pages,
            "leadership": result.leadership, "linkedin": any(l.linkedin_url for l in result.leadership),
        }
        completeness = grounding.completeness_score(like, pages_ok)
        result.data_availability = grounding.data_availability(like, list(result.sources), 0)
        if fallback:
            result.confidence_score = round(min(completeness * 0.6, 0.35), 2)
            result.confidence_explanation = f"{reason} Completeness {completeness:.2f} (scaled down for fallback mode)."
        else:
            result.confidence_score, result.confidence_explanation = grounding.blend_confidence(
                llm_score, completeness, pages_ok, reason)
