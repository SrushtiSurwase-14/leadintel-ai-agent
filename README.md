# 🧠 LeadIntel AI – Autonomous Lead Enrichment Agent

> Give it company domains. It browses their public sites, distills the content, asks an LLM for **strictly validated structured intelligence**, then **verifies every claim against the crawled pages** before writing a single line of JSON.

![Python](https://img.shields.io/badge/python-3.11%2B-blue)
![Playwright](https://img.shields.io/badge/browser-Playwright%20Chromium-2EAD33)
![LLM](https://img.shields.io/badge/LLM-OpenAI--compatible-black)
![Validation](https://img.shields.io/badge/validation-Pydantic-e92063)
![Tests](https://img.shields.io/badge/tests-85%20offline-brightgreen)
![Fabricated%20contacts](https://img.shields.io/badge/fabricated%20contact%20data-0-success)

Built for the **SoftwareBrio AI Engineer Intern** take-home.

---

## 🎯 Problem Statement

Sales teams need, for every target account: a **company overview**, an **Ideal Customer Profile**, **contact points** and **decision-makers**. Doing this by hand is slow, and the common "scrape + LLM" shortcut has two serious flaws:

| Naive pipeline problem | Consequence |
|---|---|
| Sends raw HTML to the LLM | Huge token cost, noisy signal, rate-limit failures |
| Trusts whatever the LLM returns | Hallucinated emails, invented people, fake LinkedIn URLs |

In sales, a fabricated email is worse than a missing one. LeadIntel AI is built around that asymmetry: **it prefers honest gaps over confident fiction.**

---

## 💡 Core Philosophy

| Principle | How it shows up |
|---|---|
| **Evidence over fluency** | Every email, LinkedIn URL and leader name is checked against crawled text before it is kept. |
| **Honest uncertainty** | `found` / `not_found` / `unavailable`: "we looked and nothing is there" is not "we could not look". |
| **Graceful degradation** | LLM down? Browser down? Site blocked? The domain still gets the best result that is actually observable. |
| **Isolation** | Each domain runs in its own context. One failure never spreads. |
| **Respect the web** | robots.txt honoured, CAPTCHAs never bypassed, requests rate-limited. |

---

## ✨ Features

| Area | What it does |
|---|---|
| **Crawling** | Discovers `/about /team /leadership /contact /pricing /careers…` **from real links** (scored), sitemap fallback, probes only if navigation is thin. Best-first, bounded by `MAX_PAGES_PER_DOMAIN`, dedupes URLs, stays on the target domain. |
| **Browser** | Playwright Chromium, isolated context per domain, lazy-load scrolling, images/fonts blocked, automatic **httpx fallback**. |
| **Politeness** | Honors `robots.txt` (RFC 9309, incl. Crawl-delay). Detects CAPTCHAs and bot walls, logs, stops, and moves on. **Never bypasses them.** |
| **Cleaning** | HTML → compact Markdown, noise removed, lines deduped within **and across** pages, strict character budgets. Emails and LinkedIn links are harvested from the full DOM first (footers hold them). |
| **LLM** | Groq (default), OpenAI, Ollama or any OpenAI-compatible endpoint. JSON mode, Pydantic validation, **self-repair retries**, auto-shrinks context on token-limit errors, backoff on 429/5xx. |
| **Grounding** | Emails, LinkedIn URLs and leader names must appear in the crawled pages. Invented items are dropped and reported in `warnings`. |
| **Confidence** | 50% model self-assessment + 50% evidence completeness, capped when only one page was retrieved. |
| **Recovery** | If the LLM fails, the domain still returns a `partial` result built only from directly observable data. |
| **Cost** | Tokens from the provider's `usage` block only (`null` if unavailable), estimated cost and duration per domain. |
| **Bonus** | Tavily search for leaders and LinkedIn, concurrency, CSV export, FastAPI endpoint. |

---

## 🏗 Architecture


```mermaid
flowchart TB
    IN["Input: domains<br/>CLI / file / API"] --> PIPE["EnrichmentPipeline<br/>semaphore + per-domain isolation"]

    subgraph SCRAPE["Scraping Layer"]
        direction TB
        CR["crawler.py"] --> BR["browser.py<br/>Playwright or httpx"]
        CR --> RB["robots.py"]
        CR --> UD["url_discovery.py"]
        BR --> PA["parser.py<br/>HTML to Markdown"]
        PA --> CX["context.py<br/>token-budgeted context"]
    end

    subgraph INTEL["Intelligence Layer"]
        direction TB
        EX["llm_extractor.py"] --> LC["llm_client.py"]
        EX --> SC["schemas.py (Pydantic)"]
        EX --> GR["grounding.py<br/>verify + score"]
        SE["search.py (optional)"] -.-> GR
    end

    PIPE --> SCRAPE --> INTEL --> OUT["export.py"]
    OUT --> J["output.json"]
    OUT --> C["cost_report.json"]
    OUT --> CSV["CSV (optional)"]
```

---

## 🔄 Workflow

```mermaid
flowchart TD
    A["Check robots.txt"] --> B["Fetch homepage"]
    B --> C{"Bot wall?"}
    C -- "yes" --> X["Flag blocked, move on"]
    C -- "no" --> D["Harvest emails + LinkedIn from full DOM"]
    D --> E["Score links, crawl best-first"]
    E --> F["Clean to Markdown, dedupe"]
    F --> G["LLM extraction (JSON mode)"]
    G --> H{"Schema valid?"}
    H -- "no" --> G
    H -- "yes" --> I["Grounding: drop unverified claims"]
    I --> J["Blend confidence, export"]
    X --> J
```

| Status | Meaning |
|---|---|
| `success` | Clean run |
| `partial` | Usable but degraded (for example LLM fallback) |
| `failed` | Nothing retrieved |

---

## 🛡 Anti-Hallucination: The Grounding Layer

After the LLM answers, **nothing is trusted until it is verified.**

```mermaid
flowchart LR
    D["LLM draft"] --> E1{"Email in crawled pages?"}
    D --> L1{"LinkedIn URL on the site?"}
    D --> P1{"Leader name in page text?"}
    E1 -- "no" --> X["Drop + warning"]
    L1 -- "no" --> X
    P1 -- "no" --> X
    E1 -- "yes" --> K["Keep + attach source_url"]
    L1 -- "yes" --> K
    P1 -- "yes" --> K
```

`data_availability` then reports the truth: `found` (verified), `not_found` (we looked, nothing there) or `unavailable` (we could not look).

---

## 📂 Folder Structure

```
leadintel-ai-agent/
├── app/
│   ├── main.py  config.py  api.py
│   ├── scraper/       browser crawler parser url_discovery robots context
│   ├── intelligence/  llm_client llm_extractor grounding schemas prompts search
│   ├── pipeline/      enrichment export
│   └── utils/         logger token_tracker helpers
├── tests/             85 offline tests (no network, no paid API)
├── output/            output.json, cost_report.json
├── .env.example  requirements.txt  run.py  pytest.ini
```

---

## ⚙️ Setup

Requires **Python 3.11+**.

```powershell
git clone <your-repo-url> leadintel-ai-agent
cd leadintel-ai-agent
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python -m playwright install chromium
Copy-Item .env.example .env      # then paste your GROQ_API_KEY
```

macOS/Linux: `python3 -m venv .venv && source .venv/bin/activate`, same pip/playwright commands, `cp .env.example .env`.

**API key:** create one at <https://console.groq.com> and set `GROQ_API_KEY=...` in `.env` (never commit it). Default model is `llama-3.3-70b-versatile`; set `LLM_MODEL` if it is retired. Other providers: `LLM_PROVIDER=openai` + `OPENAI_API_KEY`, `ollama` (local), or any endpoint via `LLM_BASE_URL`.

---

## ▶️ Run

```powershell
python run.py                                   # the 3 assignment domains
python run.py stripe.com linear.app --csv       # custom domains + CSV
python run.py --input-file domains.txt --max-pages 8 --concurrency 2
python run.py --no-browser                      # plain HTTP only
python -m uvicorn app.api:app --reload          # API: POST /enrich {"domains": [...]}
```

Outputs: `output/output.json`, `output/cost_report.json`, `logs/app.log`.

---

## 📦 Output (illustrative values, not a real run)

```json
{
  "company_name": "Acme",
  "domain": "acme.com",
  "company_overview": "Acme is a developer platform for shipping widgets.",
  "industry": "Developer tools",
  "ideal_customer_profile": "Engineering teams that ship widgets.",
  "contact_information": {
    "emails": ["hello@acme.com"],
    "contact_pages": ["https://acme.com/contact"]
  },
  "leadership": [{
    "name": "Jane Doe", "role": "CEO",
    "linkedin_url": "https://linkedin.com/in/jane-doe-42",
    "linkedin_source": "website",
    "source_url": "https://acme.com/team"
  }],
  "confidence_score": 0.82,
  "data_availability": { "leadership": "found", "emails": "found", "linkedin_profiles": "found" },
  "scraping_status": "success",
  "warnings": [],
  "usage": { "model": "llama-3.3-70b-versatile", "input_tokens": 4900, "output_tokens": 220, "estimated_cost_usd": 0.0031 }
}
```

---

## 🧯 Error Handling

| Situation | Behaviour |
|---|---|
| 403 / CAPTCHA / Cloudflare wall | Flagged `blocked`, **not bypassed**, other sites continue |
| 429 / 5xx / timeout | Exponential backoff, honours `Retry-After`, bounded by `MAX_RETRIES` |
| DNS / TLS error | Not retried; tries `www.` / `http://` variants |
| Browser cannot launch | httpx fallback + warning |
| LLM invalid JSON / schema failure | Error fed back to the model, retried |
| LLM 413 / token limit | Context halved (up to 2×), retried |
| LLM auth / quota / 5xx | `partial` result with deterministic data + explicit `errors` |
| Unexpected exception | Caught per domain; other domains unaffected |

---

## 💰 Token and Cost Tracking

Per domain: input / output / total tokens (**provider `usage` block only**), model, estimated USD and duration. Unknown price or missing usage gives `null`, never a made-up number. Override prices with `PRICE_INPUT_PER_M` / `PRICE_OUTPUT_PER_M`.

Token savings come from HTML → Markdown conversion, noise removal, cross-page dedupe, link-scored page selection and hard budgets.

---

## 🧪 Tests

```powershell
python -m pytest -q
```

85 offline tests with all HTTP and LLM calls mocked. They cover extraction, URL discovery, robots, retries and bot walls, schema validation, JSON repair, hallucination dropping, cost tracking, failure isolation, exports and the API.

---

## 🔒 Ethics and Compliance

✅ Honors `robots.txt` · ✅ public information only · ✅ every leader carries a `source_url`
❌ No CAPTCHA solving · ❌ no login-gated content · ❌ no proxies or evasion

---

## ⚠️ Limitations

- Fully bot-blocked or robots-disallowed sites yield `failed` / `partial` by design.
- Leadership is only as good as what the site publishes (use the Tavily bonus for gaps).
- Free-tier LLM rate limits can slow runs.
- The pricing table is an estimate.

---

## 🗺 Roadmap

- [x] Crawl, clean, extract, ground, export
- [x] Self-repair, recovery mode, cost report
- [ ] Persistent cache + resume
- [ ] Labelled evaluation set for grounding precision and recall
- [ ] LangGraph / Browser-Use agent loop for dynamic sites
- [ ] Async batch queue + dashboard

---

## 👤 Author

**[Srushti Surwase]** · [GitHub](https://github.com/SrushtiSurwase-14) · [LinkedIn](https://www.linkedin.com/in/srushti-surwase/)
