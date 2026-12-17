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

## 📑 Table of Contents
1. [Problem Statement](#1-problem-statement)
2. [Objectives](#2-objectives)
3. [Core Philosophy](#3-core-philosophy)
4. [Features](#4-features)
5. [System Architecture](#5-system-architecture)
6. [End-to-End Workflow](#6-end-to-end-workflow)
7. [Deep Dive: Each Subsystem](#7-deep-dive-each-subsystem)
8. [Folder Structure](#8-folder-structure)
9. [Setup](#9-setup)
10. [Configuration](#10-configuration)
11. [Running the Agent](#11-running-the-agent)
12. [Output Schema](#12-output-schema)
13. [Error Handling and Resilience](#13-error-handling-and-resilience)
14. [Token and Cost Tracking](#14-token-and-cost-tracking)
15. [Testing Strategy](#15-testing-strategy)
16. [Design Decisions and Trade-offs](#16-design-decisions-and-trade-offs)
17. [Ethics, Compliance and Trust Model](#17-ethics-compliance-and-trust-model)
18. [Performance and Scalability](#18-performance-and-scalability)
19. [Troubleshooting](#19-troubleshooting)
20. [Limitations](#20-limitations)
21. [Roadmap](#21-roadmap)

---

## 1. Problem Statement

Sales teams need, for every target account:

- a **company overview** and industry,
- an **Ideal Customer Profile (ICP)**,
- **contact points** (emails, contact pages),
- **decision-makers** (name, role, LinkedIn).

Doing this by hand is slow. The common automated alternative, "scrape + LLM", has two serious flaws:

| Naive pipeline problem | Consequence |
|---|---|
| Sends raw HTML to the LLM | Huge token cost, noisy signal, rate-limit failures |
| Trusts whatever the LLM returns | Hallucinated emails, invented people, fake LinkedIn URLs |

In sales, a fabricated email or person is worse than a missing one. LeadIntel AI is designed around that asymmetry: **it prefers honest gaps over confident fiction.**

---

## 2. Objectives

1. Crawl JavaScript-heavy sites reliably and politely.
2. Send the LLM only compact, deduplicated text (token-optimised).
3. Return schema-validated output with **zero fabricated contact data**.
4. Never crash: one bad site must not affect the others.
5. Report tokens and cost per domain.

---

## 3. Core Philosophy

Five principles drive every design decision in this project:

| # | Principle | How it shows up in the code |
|---|---|---|
| 1 | **Evidence over fluency** | Every email, LinkedIn URL and leader name is checked against crawled text before it is kept. |
| 2 | **Honest uncertainty** | `data_availability` separates `found` / `not_found` / `unavailable`. "We looked and nothing is there" is different from "we could not look". |
| 3 | **Graceful degradation** | LLM down? Browser down? Site blocked? The domain still gets the best result that is actually observable. |
| 4 | **Isolation** | Every domain runs in its own context under a semaphore. One failure never spreads. |
| 5 | **Respect the web** | robots.txt is honoured, CAPTCHAs are not bypassed, requests are rate-limited. |

---

## 4. Features

| Area | What it does |
|---|---|
| **Crawling** | Starts at the homepage and discovers `/about /team /leadership /contact /pricing /careers…` **from real links** (scored). Falls back to the sitemap, and probes guessed URLs only if navigation is thin. Best-first order, bounded by `MAX_PAGES_PER_DOMAIN`. Follows hub pages one level deeper. Dedupes URLs (www / http / trailing slash / tracking params). Stays on the target domain (plus subdomains). |
| **Browser** | Playwright Chromium with one shared browser and an isolated context per domain. Lazy-load scrolling, images and fonts blocked for speed, automatic **httpx fallback** if the browser cannot start. |
| **Politeness** | Honors `robots.txt` (RFC 9309 semantics, including Crawl-delay), per-site delay, bounded retries. **Does not bypass CAPTCHAs or bot walls**: it detects them, logs, stops hitting that site and moves on. |
| **Cleaning** | BeautifulSoup removes script/style/svg/nav/footer/cookie banners/ads and emits compact Markdown. Lines are deduped within **and across** pages, with per-page and total character budgets. Emails and LinkedIn links are harvested from the *full* DOM first, because footers hold them. |
| **LLM** | Any OpenAI-compatible provider (Groq default, OpenAI, Ollama). JSON mode, Pydantic validation, **self-repair retries** (the validation error is fed back to the model), auto-shrinks context on 413 or token-limit errors, backoff on 429/5xx. |
| **Grounding** | Emails must exist in crawled pages. LinkedIn URLs must literally appear on the site. Leaders' names must appear in page text. Invented items are dropped and reported in `warnings`. The source URL is recorded per leader. |
| **Confidence** | 50% model self-assessment + 50% evidence-based completeness, capped when only one page was retrieved. |
| **Honest gaps** | `data_availability` distinguishes `found`, `not_found` (looked, nothing there) and `unavailable` (could not look). |
| **Recovery** | If the LLM is down or returns invalid output, the domain still gets a `partial` result with directly observable data (meta description, emails, contact pages). It never guesses. |
| **Cost** | Tokens come from the provider's `usage` block only (`null` if unavailable). Estimated cost and duration per domain, plus a run summary. |
| **Bonus** | Tavily search for leaders and LinkedIn (`TAVILY_API_KEY`), concurrency, CSV export, FastAPI endpoint. |

---

## 5. System Architecture

### 5.1 High-Level View

```mermaid
flowchart TB
    IN["Input: domains<br/>CLI / file / API"] --> PIPE["EnrichmentPipeline<br/>semaphore + per-domain isolation"]

    subgraph SCRAPE["Scraping Layer"]
        direction TB
        CR["crawler.py<br/>best-first crawl"]
        BR["browser.py<br/>Playwright or httpx"]
        RB["robots.py"]
        UD["url_discovery.py<br/>link scoring, sitemap, probes"]
        PA["parser.py<br/>HTML to Markdown + emails + LinkedIn"]
        CX["context.py<br/>token-budgeted context"]
        CR --> BR
        CR --> RB
        CR --> UD
        BR --> PA
        PA --> CX
    end

    subgraph INTEL["Intelligence Layer"]
        direction TB
        EX["llm_extractor.py"]
        LC["llm_client.py<br/>OpenAI-compatible"]
        SC["schemas.py<br/>Pydantic"]
        PR["prompts.py"]
        GR["grounding.py<br/>verify + categorise + score"]
        SE["search.py<br/>optional Tavily"]
        EX --> LC
        EX --> SC
        EX --> PR
        EX --> GR
        SE -.-> GR
    end

    PIPE --> SCRAPE
    SCRAPE --> INTEL
    INTEL --> OUT["export.py"]
    OUT --> J["output/output.json"]
    OUT --> C["output/cost_report.json"]
    OUT --> CSV["CSV (optional)"]
```

### 5.2 Layer Responsibilities

| Layer | Question it answers | Key guarantee |
|---|---|---|
| **Pipeline** | "How do we run many domains safely?" | A failure in one domain never affects another. |
| **Scraping** | "What does this company publicly say about itself?" | Polite, bounded, non-bypassing, JS-capable. |
| **Context builder** | "What is the smallest text the LLM needs?" | Deduped, budgeted, with grounding candidates preserved. |
| **LLM extraction** | "What structured facts are in that text?" | Output always conforms to the Pydantic schema or is repaired or rejected. |
| **Grounding** | "Is each claim actually on the site?" | No unverifiable contact data survives. |
| **Export** | "How do we hand this to sales?" | JSON, cost report and optional CSV, with an honest status per domain. |

### 5.3 Component Interaction (Sequence)

```mermaid
sequenceDiagram
    autonumber
    participant U as User / CLI / API
    participant P as EnrichmentPipeline
    participant C as Crawler
    participant B as Browser (Playwright / httpx)
    participant X as Context Builder
    participant L as LLM Extractor
    participant G as Grounding
    participant E as Exporter

    U->>P: domains[]
    loop for each domain (bounded by semaphore)
        P->>C: crawl(domain)
        C->>B: fetch(homepage)
        B-->>C: html + status
        C->>C: score links, queue best-first
        C->>B: fetch(about / team / contact ...)
        B-->>C: pages
        C-->>P: pages + harvested emails + LinkedIn
        P->>X: build context (budgeted, deduped)
        X-->>P: context + grounding candidates
        P->>L: extract(context)
        L->>L: validate against schema (repair on failure)
        L-->>P: structured draft
        P->>G: verify draft against crawled evidence
        G-->>P: grounded result + warnings + confidence
    end
    P->>E: all results
    E-->>U: output.json, cost_report.json, csv
```

---

## 6. End-to-End Workflow

### 6.1 Per-Domain Pipeline

```mermaid
flowchart TD
    A["Normalise domain"] --> B{"robots.txt allows?"}
    B -- "no" --> Z1["Status: failed or partial<br/>reason recorded"]
    B -- "yes" --> C["Fetch homepage"]
    C --> D{"Bot wall detected?"}
    D -- "yes" --> Z2["Flag blocked, stop crawling this site"]
    D -- "no" --> E["Harvest emails + LinkedIn from full DOM"]
    E --> F["Discover links and score them"]
    F --> G{"Navigation thin?"}
    G -- "yes" --> H["Sitemap fallback, then probes"]
    G -- "no" --> I["Best-first crawl up to MAX_PAGES_PER_DOMAIN"]
    H --> I
    I --> J["Clean to Markdown<br/>dedupe across pages"]
    J --> K["Build token-budgeted context"]
    K --> L["LLM extraction<br/>JSON mode"]
    L --> M{"Schema valid?"}
    M -- "no" --> N["Feed error back, retry up to MAX_RETRIES"]
    N --> L
    M -- "yes" --> O["Grounding verification"]
    O --> P["Drop unverifiable items, record warnings"]
    P --> Q["Blend confidence score"]
    Q --> R["Write result + usage"]
    Z2 --> R
    Z1 --> R
```

### 6.2 Step-by-Step

1. **Normalise:** clean the domain input (scheme, `www`, trailing slashes).
2. **Permission check:** load and evaluate `robots.txt` (including Crawl-delay).
3. **Homepage fetch:** via Playwright (or httpx fallback), with lazy-load scrolling.
4. **Evidence harvesting:** extract emails and LinkedIn URLs from the **full DOM** before any cleaning, because footers and headers carry them.
5. **Link discovery:** score internal links by how likely they are to be `/about`, `/team`, `/contact` and so on.
6. **Bounded best-first crawl:** highest-scoring pages first, hub pages followed one level deeper.
7. **Cleaning:** strip noise, convert to compact Markdown, dedupe lines.
8. **Context building:** apply per-page and total character budgets, keep grounding candidates.
9. **LLM extraction:** JSON mode, validated by Pydantic, self-repair on failure.
10. **Grounding:** verify every contact and person claim against crawled evidence.
11. **Scoring:** blend model and evidence confidence.
12. **Export:** JSON, cost report, optional CSV.

### 6.3 Result Status State Machine

```mermaid
stateDiagram-v2
    [*] --> Crawling
    Crawling --> Failed: nothing retrieved
    Crawling --> Extracting: pages retrieved
    Extracting --> Success: LLM valid and grounded
    Extracting --> Partial: LLM down or invalid after retries
    Extracting --> Partial: browser fallback or degraded run
    Success --> [*]
    Partial --> [*]
    Failed --> [*]
```

| Status | Meaning |
|---|---|
| `success` | Clean run. |
| `partial` | Usable but degraded (for example LLM fallback with deterministic data only). |
| `failed` | Nothing was retrieved. |

---

## 7. Deep Dive: Each Subsystem

### 7.1 Crawler and URL Discovery

The crawler does **not** guess blindly. The order of preference is:

1. **Real links** found on the homepage, scored by keyword relevance (`about`, `team`, `leadership`, `contact`, `pricing`, `careers`, …).
2. **Sitemap** fallback if navigation is thin.
3. **Probing** guessed paths only as a last resort. A 404 on a guessed probe is silent.

URL deduplication collapses `www` vs non-`www`, `http` vs `https`, trailing slashes, and tracking parameters, so the same page is never fetched twice.

### 7.2 Browser Layer

```mermaid
flowchart LR
    A["Fetch request"] --> B{"Playwright available?"}
    B -- "yes" --> C["Isolated context per domain<br/>block images and fonts<br/>scroll for lazy-load"]
    B -- "no" --> D["httpx fallback<br/>warning added to every result"]
    C --> E["HTML + status"]
    D --> E
    E --> F{"Bot wall?"}
    F -- "yes" --> G["Flag blocked, do not bypass"]
    F -- "no" --> H["Return page"]
```

One shared browser, one isolated context per domain: cookies and state never leak between targets, while startup cost is paid once.

### 7.3 Parser and Cleaner

- Removes `script`, `style`, `svg`, `nav`, `footer`, cookie banners and ads.
- Emits **compact Markdown** (headings, lists, links) instead of raw HTML.
- Dedupes lines **within and across pages**, so repeated navigation and boilerplate cost zero extra tokens.
- Enforces **per-page and total character budgets**.
- Emails and LinkedIn URLs are extracted **before** cleaning, from the whole DOM.

### 7.4 Context Builder

Builds the final LLM input under a strict token budget and keeps a set of **grounding candidates** (every email, LinkedIn URL and visible name seen) that the verifier uses later.

### 7.5 LLM Client and Extractor

```mermaid
flowchart TD
    A["Build prompt + context"] --> B["Call LLM in JSON mode"]
    B --> C{"HTTP result"}
    C -- "413 / token limit" --> D["Halve context, up to 2x, retry"]
    C -- "429 / 5xx" --> E["Exponential backoff, honour Retry-After"]
    C -- "401 / 403 / quota / missing key" --> F["Give up: partial result with deterministic data"]
    C -- "200" --> G{"Valid JSON and schema?"}
    G -- "no" --> H["Append validation error to prompt, retry"]
    G -- "yes" --> I["Pass to grounding"]
    D --> B
    E --> B
    H --> B
```

Supported providers (any OpenAI-compatible endpoint):

| Provider | Setting |
|---|---|
| Groq (default) | `LLM_PROVIDER=groq` + `GROQ_API_KEY` |
| OpenAI | `LLM_PROVIDER=openai` + `OPENAI_API_KEY` |
| Ollama (local, no key) | `LLM_PROVIDER=ollama` |
| Custom | `LLM_BASE_URL=<endpoint>` |

### 7.6 Grounding: The Anti-Hallucination Layer

This is the heart of the project. After the LLM answers, **nothing is trusted until it is verified**.

```mermaid
flowchart LR
    D["LLM draft"] --> E1{"Email exists in crawled pages?"}
    D --> L1{"LinkedIn URL literally on the site?"}
    D --> P1{"Leader name appears in page text?"}
    E1 -- "no" --> X["Drop + warning"]
    L1 -- "no" --> X
    P1 -- "no" --> X
    E1 -- "yes" --> K["Keep"]
    L1 -- "yes" --> K
    P1 -- "yes" --> K
    K --> CAT["Categorise emails:<br/>generic / sales / support"]
    CAT --> SRC["Attach source_url per leader"]
    SRC --> SCORE["Compute confidence"]
```

| Claim type | Verification rule |
|---|---|
| Email | Must appear in crawled pages |
| LinkedIn URL | Must literally appear on the site (or come from the optional Tavily search, labelled `linkedin_source`) |
| Leader name | Must appear in page text |
| Leader role / source | `source_url` recorded for traceability |

Invented items are removed and listed in `warnings`, so a human can see exactly what was rejected.

### 7.7 Confidence Scoring

```
confidence = 0.5 × model_self_assessment + 0.5 × evidence_completeness
```

- **Model self-assessment:** the LLM's own reported certainty.
- **Evidence completeness:** how much of the expected schema is backed by verified evidence.
- **Cap:** if only one page was retrieved, the score is capped, because thin evidence cannot justify high confidence.
- The explanation string shows the exact blend (for example `50% model (0.90) + 50% evidence (0.74)`).

### 7.8 Honest Gaps: `data_availability`

| Value | Meaning |
|---|---|
| `found` | Data exists and was verified. |
| `not_found` | We looked, and the site does not publish it. |
| `unavailable` | We could not look (blocked, crashed, LLM failed). |

This prevents the most common data-quality lie: treating "I could not check" as "it does not exist".

### 7.9 Recovery Mode

If the LLM is unreachable or keeps returning invalid output, the pipeline does **not** fail the domain. It returns a `partial` result built from deterministic facts only: meta description, harvested emails, discovered contact pages. Nothing is inferred.

### 7.10 Optional Search Bonus

With `TAVILY_API_KEY` set, `search.py` looks up leaders and LinkedIn profiles that the website itself does not publish. These findings are labelled by source so a user can tell website-verified data from search-derived data.

---

## 8. Folder Structure

```
leadintel-ai-agent/
├── app/
│   ├── main.py            # CLI orchestration
│   ├── config.py          # Settings loaded from environment
│   ├── api.py             # FastAPI: POST /enrich
│   ├── scraper/
│   │   ├── browser.py         # Playwright / httpx, retries, bot-wall detection
│   │   ├── crawler.py         # Best-first bounded crawl
│   │   ├── parser.py          # HTML to Markdown, emails, LinkedIn
│   │   ├── url_discovery.py   # Link scoring, sitemap, probes
│   │   ├── robots.py          # RFC 9309 robots.txt handling
│   │   └── context.py         # Token-budgeted LLM context
│   ├── intelligence/
│   │   ├── llm_client.py      # OpenAI-compatible client
│   │   ├── llm_extractor.py   # Extraction + self-repair loop
│   │   ├── grounding.py       # Verification, categorisation, scoring
│   │   ├── schemas.py         # Pydantic models
│   │   ├── prompts.py         # Prompt templates
│   │   └── search.py          # Optional Tavily search
│   ├── pipeline/
│   │   ├── enrichment.py      # Per-domain orchestration + concurrency
│   │   └── export.py          # JSON / cost report / CSV
│   └── utils/
│       ├── logger.py
│       ├── token_tracker.py
│       └── helpers.py
├── tests/                 # 85 offline tests: no network, no paid API
├── output/                # output.json (generated), cost_report.json
├── logs/app.log
├── .env.example
├── requirements.txt
├── run.py
└── pytest.ini
```

---

## 9. Setup

Requires **Python 3.11+** (developed and tested on 3.12).

### Windows (PowerShell)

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

### macOS / Linux

```bash
python3 -m venv .venv && source .venv/bin/activate
python -m pip install --upgrade pip
pip install -r requirements.txt
python -m playwright install chromium
cp .env.example .env
```

### Getting an API Key

1. Create a free account at <https://console.groq.com> → **API Keys** → *Create API Key*.
2. Put it in `.env` as `GROQ_API_KEY=...`. Never commit `.env` (it is git-ignored).
3. `LLM_MODEL` defaults to `llama-3.3-70b-versatile`. If Groq retires it, check the Groq models page and set another.
4. Other providers: `LLM_PROVIDER=openai` + `OPENAI_API_KEY`, or `ollama` (local, no key). Any OpenAI-compatible endpoint works via `LLM_BASE_URL`.

---

## 10. Configuration

Settings are read from `.env`. See `.env.example` for the complete list. The key ones:

| Variable | Purpose |
|---|---|
| `LLM_PROVIDER` | `groq` (default), `openai` or `ollama` |
| `LLM_MODEL` | Model name (default `llama-3.3-70b-versatile`) |
| `LLM_BASE_URL` | Any OpenAI-compatible endpoint |
| `GROQ_API_KEY` / `OPENAI_API_KEY` | Provider credentials |
| `MAX_PAGES_PER_DOMAIN` | Upper bound on pages crawled per site |
| `MAX_RETRIES` | Bound for network and LLM retries |
| `TAVILY_API_KEY` | Enables the leader / LinkedIn search bonus |
| `PRICE_INPUT_PER_M` / `PRICE_OUTPUT_PER_M` | Override the price table used for cost estimates |

---

## 11. Running the Agent

```powershell
python run.py                                   # the 3 assignment domains
python run.py stripe.com linear.app --csv       # custom domains + CSV
python run.py --input-file domains.txt --max-pages 8 --concurrency 2
python run.py --no-browser                      # plain HTTP only
python -m uvicorn app.api:app --reload          # optional API: POST /enrich {"domains": [...]}
```

**Outputs**

| File | Content |
|---|---|
| `output/output.json` | Run summary + one result per domain |
| `output/cost_report.json` | Tokens, cost and duration per domain |
| `logs/app.log` | Detailed log |
| Terminal | Live progress and a summary table |

**API example**

```bash
curl -X POST http://127.0.0.1:8000/enrich \
  -H "Content-Type: application/json" \
  -d '{"domains": ["stripe.com", "linear.app"]}'
```

---

## 12. Output Schema

Illustrative values only, **not a real run**.

```json
{
  "run": {
    "domains_total": 1, "succeeded": 1, "partial": 0, "failed": 0,
    "usage_summary": { "total_tokens": 5120 }
  },
  "results": [{
    "company_name": "Acme",
    "domain": "acme.com",
    "company_overview": "Acme is a developer platform for shipping widgets. It serves engineering teams.",
    "industry": "Developer tools",
    "products_and_services": ["Widget platform"],
    "target_audience": ["Developers building widgets"],
    "ideal_customer_profile": "Engineering teams that ship widgets.",
    "contact_information": {
      "emails": ["hello@acme.com"],
      "generic_emails": ["hello@acme.com"],
      "sales_emails": [],
      "support_emails": [],
      "contact_pages": ["https://acme.com/contact"]
    },
    "leadership": [{
      "name": "Jane Doe", "role": "CEO",
      "linkedin_url": "https://linkedin.com/in/jane-doe-42",
      "linkedin_source": "website",
      "source_url": "https://acme.com/team"
    }],
    "confidence_score": 0.82,
    "confidence_explanation": "… [Blended score: 50% model (0.90) + 50% evidence (0.74) …]",
    "data_availability": { "leadership": "found", "emails": "found", "linkedin_profiles": "found" },
    "sources": ["https://acme.com/", "https://acme.com/team"],
    "scraping_status": "success",
    "extraction_mode": "llm",
    "errors": [],
    "warnings": [],
    "usage": {
      "model": "llama-3.3-70b-versatile",
      "input_tokens": 4900, "output_tokens": 220, "estimated_cost_usd": 0.0031
    }
  }]
}
```

---

## 13. Error Handling and Resilience

```mermaid
flowchart TD
    E["Something goes wrong"] --> T{"What kind?"}
    T -- "Bot wall / 403 / CAPTCHA" --> A["Flag blocked, do NOT bypass,<br/>stop this site, continue others"]
    T -- "429 / 5xx / timeout / reset" --> B["Exponential backoff<br/>honour Retry-After, bounded by MAX_RETRIES"]
    T -- "DNS / TLS" --> C["Classify, no retry,<br/>try www. and http:// variants"]
    T -- "Browser cannot launch" --> D["httpx fallback + warning"]
    T -- "LLM bad output" --> F["Feed error back, retry"]
    T -- "LLM 413" --> G["Halve context, retry"]
    T -- "LLM auth / quota / 5xx" --> H["Partial result, deterministic data"]
    T -- "Unexpected exception" --> I["Caught per domain, status failed,<br/>other domains unaffected"]
```

| Situation | Behaviour |
|---|---|
| 404 on a linked page | Warning, continue. 404 on a *guessed* probe: silent. |
| 403 / CAPTCHA / Cloudflare wall | Detected, flagged `blocked`, **not bypassed**, crawl of that site stops, others continue. |
| 429 / 5xx / timeout / connection reset | Exponential backoff (honours `Retry-After`), `MAX_RETRIES` bound. |
| DNS / TLS error | Classified, not retried, tries `www.` / `http://` homepage variants. |
| Browser cannot launch | Fallback to HTTP fetcher, warning in every result. |
| Non-HTML (PDF…) | Skipped. |
| LLM: invalid JSON / schema failure | Error fed back to the model, up to `MAX_RETRIES`. |
| LLM: 413 / too many tokens | Context halved (up to 2×), retried. |
| LLM: 401/403 / missing key / quota / 5xx | Domain returned as `partial` with deterministic data + explicit `errors`. |
| Any unexpected exception | Caught per domain; the domain gets a `failed` result; others unaffected. |

---

## 14. Token and Cost Tracking

Per domain the agent reports input, output and total tokens (**from the provider's `usage` block only**), model, estimated USD and duration, plus a pre-flight *estimated* context size (clearly labelled as an estimate).

- Unknown model price or missing usage ⇒ `null`, **never a made-up number**.
- Prices in `app/utils/token_tracker.py` are approximate list prices. Override with `PRICE_INPUT_PER_M` and `PRICE_OUTPUT_PER_M`.

### Where the Token Savings Come From

| Technique | Effect |
|---|---|
| HTML → compact Markdown | Removes tags and attributes |
| Noise removal (nav, footer, banners, ads, scripts) | Removes repeated, low-value text |
| Cross-page line dedupe | Boilerplate is paid for once |
| Link-scored page selection | Only high-value pages are crawled |
| Per-page and total budgets | Hard upper bound on prompt size |
| Auto-shrink on 413 | Recovers without failing the domain |

---

## 15. Testing Strategy

```powershell
python -m pytest -q
```

**85 offline tests.** All HTTP and LLM calls are mocked (httpx `MockTransport`, fake fetcher), so tests need **no network and no paid API**.

| Area | Covered |
|---|---|
| Extraction | HTML extraction, noise removal, email / LinkedIn extraction |
| Crawling | URL discovery and dedupe, robots.txt |
| Resilience | Retries, 429, timeouts, DNS errors, bot-wall detection |
| LLM | Schema validation, invalid-JSON repair, hallucination dropping |
| Accounting | Token and cost tracking |
| Isolation | Per-domain failure isolation, LLM-failure recovery |
| Outputs | Exports, search bonus, API |

---

## 16. Design Decisions and Trade-offs

| Decision | Why | Trade-off |
|---|---|---|
| Verify after the LLM instead of trusting it | LLMs hallucinate contact data, and wrong contacts are costly in sales | Some true-but-unverifiable items are dropped |
| Link-scored discovery instead of fixed URL guessing | Real navigation is more accurate and generates fewer 404s | Needs a decent homepage |
| Harvest emails from the full DOM before cleaning | Footers contain the best contact data but are stripped for the LLM | Slightly more parsing work |
| Provider-reported tokens only | Honest accounting | Cost can be `null` when a provider omits usage |
| Do not bypass bot walls | Legal, ethical and reputational safety | Some sites yield `partial` or `failed` |
| Three-state availability | Avoids false negatives | Slightly richer schema |
| Self-repair loop | Fixes most schema errors without a human | Extra tokens on bad responses |
| httpx fallback | Runs even where Chromium cannot | No JS rendering in fallback mode |

---

## 17. Ethics, Compliance and Trust Model

- ✅ Honors `robots.txt`, including Crawl-delay.
- ✅ Identifies and rate-limits itself per site.
- ✅ Collects **public** information only.
- ❌ No CAPTCHA solving.
- ❌ No login-gated content.
- ❌ No residential proxies or evasion techniques.
- 🔐 Secrets live only in `.env` (git-ignored).
- 🧾 Every leader carries a `source_url` for auditability.
- ⚠️ Every dropped hallucination is recorded in `warnings`, never silently hidden.

Collected personal data (names, work emails) may be subject to privacy regulation in your jurisdiction (GDPR, CCPA and similar). Review your use case before running at scale.

---

## 18. Performance and Scalability

| Dimension | Current approach |
|---|---|
| Concurrency | Semaphore-bounded parallel domains (`--concurrency`) |
| Browser cost | One shared browser, one context per domain |
| Speed | Images and fonts blocked, bounded pages per domain |
| LLM rate limits | Backoff, context shrinking |
| Memory | Isolated contexts closed per domain |

**Scaling path:** persistent cache and resume, async batch queue, per-site network-idle heuristics, worker pool behind the FastAPI endpoint, dashboard.

---

## 19. Troubleshooting

| Symptom | Likely cause | Fix |
|---|---|---|
| `Executable doesn't exist` (Playwright) | Chromium not installed | `python -m playwright install chromium` |
| Warning: "falling back to HTTP" | Browser could not launch | Reinstall Chromium, or use `--no-browser` deliberately |
| Result is `partial` with `errors` about auth | Missing or invalid API key | Check `.env`, confirm the key and provider |
| Model not found / decommissioned | Model retired by provider | Set a current `LLM_MODEL` |
| Frequent 429 or slow runs | Free-tier TPM limits | Lower `--concurrency`, reduce `--max-pages` |
| Domain is `failed` / `blocked` | Bot wall or robots.txt disallow | Expected behaviour; the agent will not bypass |
| PowerShell cannot activate venv | Execution policy | `Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass` |
| Empty leadership | Site publishes no team page | Enable `TAVILY_API_KEY` for the search bonus |
| `cost` is `null` | Provider omitted usage or model price unknown | Set `PRICE_INPUT_PER_M` / `PRICE_OUTPUT_PER_M` |

---

## 20. Limitations

- Sites that fully block automation (or disallow crawling in robots.txt) yield `failed` / `partial` by design.
- Leadership is only as good as what the site publishes. Many companies have no public team page (use the Tavily bonus).
- Free-tier LLM rate limits (TPM) can slow runs; the client backs off and shrinks context.
- No login-gated content, no CAPTCHA solving, no residential proxies (intentionally).
- The pricing table is an estimate.

---

## 21. Roadmap

```mermaid
timeline
    title LeadIntel AI Evolution
    Now : Grounded extraction
        : Cost tracking
        : Offline test suite
    Next : Persistent cache and resume
         : Per-site network-idle heuristics
         : Labelled evaluation set
    Later : LangGraph / Browser-Use agent loop
          : Async batch queue
          : Dashboard and monitoring
```

- [x] Crawl, clean, extract, ground, export
- [x] Self-repair, recovery mode, cost report
- [ ] Persistent cache + resume
- [ ] Labelled ground-truth evaluation set (precision / recall of grounding)
- [ ] Agentic navigation loop (LangGraph / Browser-Use) for highly dynamic sites
- [ ] Async batch queue + dashboard
- [ ] CRM export connectors

---

## 📄 License

Add your license here (for example MIT).

## 👤 Author

**[Your Name]** · [GitHub](https://github.com/your-username) · [LinkedIn](https://linkedin.com/in/your-username)
