# LeadIntel AI – Autonomous Lead Enrichment Agent

Give it company domains; it browses their public sites with a headless browser, cleans the content,
asks an LLM for **strictly validated structured intelligence**, then **verifies every claim against the
crawled pages** before writing JSON. Built for the SoftwareBrio AI Engineer Intern take-home.

## 1. Problem statement
Sales teams need a company overview, ICP, contact points and decision-makers for each target account.
Doing this by hand is slow; naive "scrape + LLM" pipelines are expensive (raw HTML tokens) and unreliable
(hallucinated emails, people and LinkedIn URLs).

## 2. Objectives
1. Crawl JavaScript-heavy sites reliably and politely.
2. Send the LLM only compact, deduplicated text (token-optimised).
3. Return schema-validated output, with **zero fabricated contact data**.
4. Never crash: one bad site must not affect the others.
5. Report tokens and cost per domain.

## 3. Features
| Area | What it does |
|---|---|
| Crawling | Homepage → discovers `/about /team /leadership /contact /pricing /careers…` **from real links** (scored), sitemap fallback, probes only if navigation is thin; best-first, bounded by `MAX_PAGES_PER_DOMAIN`; follows hub pages one level deeper; dedupes URLs (www/http/trailing-slash/tracking params); stays on target domain (+subdomains). |
| Browser | Playwright Chromium, one shared browser + isolated context per domain, lazy-load scrolling, images/fonts blocked for speed, automatic **httpx fallback** if the browser cannot start. |
| Politeness | Honors `robots.txt` (RFC 9309 semantics, incl. Crawl-delay), per-site delay, bounded retries. **Does not bypass CAPTCHAs / bot walls** – it detects them, logs, stops hitting that site and moves on. |
| Cleaning | BeautifulSoup: removes script/style/svg/nav/footer/cookie banners/ads, emits compact Markdown, dedupes lines within **and across** pages, per-page + total char budgets. Emails / LinkedIn are harvested from the *full* DOM first (footers hold them). |
| LLM | Any OpenAI-compatible provider (Groq default, OpenAI, Ollama). JSON mode, Pydantic validation, **self-repair retries** (the validation error is fed back), auto-shrinks context on 413 / token-limit errors, backoff on 429/5xx. |
| Grounding | Emails must exist in crawled pages; LinkedIn URLs must literally appear on the site; leaders' names must appear in page text; invented items are dropped and reported in `warnings`. Source URL recorded per leader. |
| Confidence | 50 % model self-assessment + 50 % evidence-based completeness; capped when only one page was retrieved. |
| Honest gaps | `data_availability` distinguishes `found` / `not_found` (looked, nothing there) / `unavailable` (could not look). |
| Recovery | If the LLM is down/invalid, the domain still gets a `partial` result with directly observable data (meta description, emails, contact pages) – never guesses. |
| Cost | Tokens from the provider's `usage` block only (`null` if unavailable), estimated cost, duration per domain + run summary. |
| Bonus | Tavily search for leaders & LinkedIn (`TAVILY_API_KEY`), concurrency, CSV export, FastAPI endpoint. |

## 4. Architecture
```
domains ─► EnrichmentPipeline (semaphore, per-domain isolation)
              │
              ├─ scraper/crawler.py ──► browser.py (Playwright | httpx, retries/backoff, bot-wall detect)
              │        ├─ robots.py        ├─ url_discovery.py (link scoring, sitemap, probes)
              │        └─ parser.py (HTML → Markdown + emails + LinkedIn)
              ├─ scraper/context.py   (token-budgeted LLM context + grounding candidates)
              ├─ intelligence/llm_extractor.py ─► llm_client.py (OpenAI-compatible)
              │        └─ schemas.py (Pydantic) · prompts.py
              ├─ intelligence/grounding.py (verify, categorise, score)   [+ search.py optional]
              └─ pipeline/export.py ─► output/output.json, cost_report.json, (csv)
```

## 5. Folder structure
```
leadintel-ai-agent/
├── app/
│   ├── main.py  config.py  api.py
│   ├── scraper/       browser.py crawler.py parser.py url_discovery.py robots.py context.py
│   ├── intelligence/  llm_client.py llm_extractor.py grounding.py schemas.py prompts.py search.py
│   ├── pipeline/      enrichment.py export.py
│   └── utils/         logger.py token_tracker.py helpers.py
├── tests/             (85 offline tests – no network, no paid API)
├── output/            output.json (generated), cost_report.json
├── logs/app.log
├── .env.example  requirements.txt  run.py  pytest.ini
```

## 6. Setup (Windows PowerShell)
Requires Python 3.11+ (developed/tested on 3.12).
```powershell
git clone <your-repo-url> leadintel-ai-agent
cd leadintel-ai-agent

py -3.11 -m venv .venv            # or: python -m venv .venv
.\.venv\Scripts\Activate.ps1      # if blocked: Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass

python -m pip install --upgrade pip
pip install -r requirements.txt
python -m playwright install chromium

Copy-Item .env.example .env
notepad .env                      # paste your GROQ_API_KEY
```
macOS/Linux: `python3 -m venv .venv && source .venv/bin/activate`, same pip/playwright commands, `cp .env.example .env`.

### Getting an API key
1. Create a free account at <https://console.groq.com> → **API Keys** → *Create API Key*.
2. Put it in `.env` as `GROQ_API_KEY=...`. Never commit `.env` (it is git-ignored).
3. `LLM_MODEL` defaults to `llama-3.3-70b-versatile`; check the Groq models page if it is retired and set another.
4. Other providers: `LLM_PROVIDER=openai` + `OPENAI_API_KEY`, or `ollama` (local, no key). Any OpenAI-compatible
   endpoint works via `LLM_BASE_URL`.

## 7. Run
```powershell
python run.py                                   # the 3 assignment domains
python run.py stripe.com linear.app --csv       # custom domains + CSV
python run.py --input-file domains.txt --max-pages 8 --concurrency 2
python run.py --no-browser                      # plain HTTP only
python -m uvicorn app.api:app --reload          # optional API: POST /enrich {"domains": [...]}
```
Outputs: `output/output.json`, `output/cost_report.json`, `logs/app.log`; terminal shows live progress + a summary table.

## 8. Tests
```powershell
python -m pytest -q
```
All HTTP and LLM calls are mocked (httpx `MockTransport`, fake fetcher). Covered: HTML extraction, noise removal,
email/LinkedIn extraction, URL discovery & dedupe, robots, retries/429/timeouts/DNS/bot-wall, schema validation,
invalid-JSON repair, hallucination dropping, token/cost tracking, per-domain failure isolation, LLM-failure
recovery, exports, search bonus, API.

## 9. Output (schema example – illustrative values, NOT a real run)
```json
{
  "run": { "domains_total": 1, "succeeded": 1, "partial": 0, "failed": 0, "usage_summary": { "total_tokens": 5120 } },
  "results": [{
    "company_name": "Acme", "domain": "acme.com",
    "company_overview": "Acme is a developer platform for shipping widgets. It serves engineering teams.",
    "industry": "Developer tools",
    "products_and_services": ["Widget platform"],
    "target_audience": ["Developers building widgets"],
    "ideal_customer_profile": "Engineering teams that ship widgets.",
    "contact_information": { "emails": ["hello@acme.com"], "generic_emails": ["hello@acme.com"],
                             "sales_emails": [], "support_emails": [], "contact_pages": ["https://acme.com/contact"] },
    "leadership": [{ "name": "Jane Doe", "role": "CEO", "linkedin_url": "https://linkedin.com/in/jane-doe-42",
                     "linkedin_source": "website", "source_url": "https://acme.com/team" }],
    "confidence_score": 0.82, "confidence_explanation": "… [Blended score: 50% model (0.90) + 50% evidence (0.74) …]",
    "data_availability": { "leadership": "found", "emails": "found", "linkedin_profiles": "found" },
    "sources": ["https://acme.com/", "https://acme.com/team"],
    "scraping_status": "success", "extraction_mode": "llm", "errors": [], "warnings": [],
    "usage": { "model": "llama-3.3-70b-versatile", "input_tokens": 4900, "output_tokens": 220, "estimated_cost_usd": 0.0031 }
  }]
}
```
`scraping_status`: `success` (clean run) · `partial` (usable but degraded, e.g. LLM fallback) · `failed` (nothing retrieved).

## 10. Error handling
| Situation | Behaviour |
|---|---|
| 404 on a linked page | warning, continue. 404 on a *guessed* probe: silent. |
| 403 / CAPTCHA / Cloudflare wall | detected, flagged `blocked`, **not bypassed**, crawl of that site stops, others continue |
| 429 / 5xx / timeout / connection reset | exponential backoff (honours `Retry-After`), `MAX_RETRIES` bound |
| DNS / TLS error | classified, not retried, tries `www.` / `http://` homepage variants |
| Browser cannot launch | fallback to HTTP fetcher, warning in every result |
| Non-HTML (PDF…) | skipped |
| LLM: invalid JSON / schema failure | error fed back to the model, up to `MAX_RETRIES` |
| LLM: 413 / too many tokens | context halved (up to 2×), retried |
| LLM: 401/403 / missing key / quota / 5xx | domain returned as `partial` with deterministic data + explicit `errors` |
| Any unexpected exception | caught per domain; the domain gets a `failed` result; others unaffected |

## 11. Token & cost tracking
Per domain: input/output/total tokens (**from the provider's usage block only**), model, estimated USD, duration, plus a
pre-flight *estimated* context size (labelled estimate). Unknown model price or missing usage ⇒ `null`, never a made-up number.
Prices in `app/utils/token_tracker.py` are approximate list prices – override with `PRICE_INPUT_PER_M` / `PRICE_OUTPUT_PER_M`.

## 12. Limitations
* Sites that fully block automation (or disallow crawling in robots.txt) yield `failed`/`partial` by design.
* Leadership is only as good as what the site publishes; many companies have no public team page (use the Tavily bonus).
* Free-tier LLM rate limits (TPM) can slow runs; the client backs off and shrinks context.
* No login-gated content, no CAPTCHA solving, no residential proxies (intentionally).
* Pricing table is an estimate.

## 13. Future improvements
Persistent cache + resume, LangGraph/Browser-Use agent loop for dynamic navigation, Playwright network-idle heuristics per
site, evaluation set with labelled ground truth, async batch queue + dashboard.
