# Loom script (2:30)

**0:00 – Intro (15s).** "Hi, I'm <name>. This is LeadIntel AI: give it company domains, it browses their sites with
Playwright, cleans the content, and uses an LLM to produce validated lead intelligence – with every claim checked
against the crawled pages."

**0:15 – Architecture (30s).** Show the tree. "`scraper/` fetches and cleans, `intelligence/` handles the LLM and
grounding, `pipeline/` orchestrates each domain in isolation. Any OpenAI-compatible provider works; Groq is default."
Open `parser.py`: "The LLM never sees HTML – scripts, SVGs, nav, footers and cookie banners are stripped, content becomes
Markdown, duplicate lines are removed. Emails and LinkedIn links are harvested *before* stripping, because footers hold them."
Open `url_discovery.py`: "Pages are discovered from real links and scored: team/about/contact first."

**0:45 – Reliability (30s).** Open `grounding.py`. "LLMs invent emails and LinkedIn URLs. So emails must exist on the site,
LinkedIn URLs must literally appear in the HTML, and leader names must appear in page text – otherwise they're dropped and
logged. Confidence is a blend of the model's estimate and evidence completeness." Mention: robots.txt respected, bot walls
are detected and not bypassed.

**1:15 – Live run (45s).** In PowerShell: `python run.py --csv`. Narrate the log lines: pages discovered, scraped, LLM call,
tokens. When the table prints: "Per-domain status, confidence, tokens and estimated cost."

**2:00 – Output (20s).** Open `output/output.json`: overview, ICP, emails by category, leaders with source URL and LinkedIn,
`data_availability`, `usage`.

**2:20 – Tests + close (10s).** `python -m pytest -q` → "85 offline tests including 'one domain fails, others still succeed'.
Thanks for watching."

> Before recording: run once so `output/output.json` is fresh; keep your API key out of frame.
