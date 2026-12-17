"""Prompt templates. Strictness here is what keeps the LLM from hallucinating leads."""
from __future__ import annotations

SYSTEM_PROMPT = """You are a meticulous B2B research analyst. You convert scraped website text into \
structured company intelligence for a sales team.

ABSOLUTE RULES (violations make the data useless):
1. Use ONLY the supplied page text. Never use prior knowledge about the company.
2. Never invent or guess company facts, people, titles, emails or LinkedIn URLs.
3. "emails": only addresses listed under CANDIDATE_EMAILS. Prefer business/role mailboxes \
(contact@, sales@, support@, hello@, press@...). If none qualify, return [].
4. "linkedin_url": only URLs listed under CANDIDATE_LINKEDIN_PROFILES AND clearly adjacent to \
that person in the text (the text contains markers like "(LinkedIn: <url>)" right after a person). Otherwise null.
5. "leadership": only people whose name AND role appear in the text (founders, C-level, VPs, \
board/leadership). Do not include customers, testimonial authors or blog authors. \
"source_url" must be one of PAGE_URLS where you saw them.
6. If information is missing, use null (for strings) or [] (for lists). Do not write "N/A" or "unknown".
7. "company_overview" must be EXACTLY two sentences: what the company does and for whom.
8. "target_audience": who the product is built for (e.g. "Developers building backend applications").
9. "confidence_score" is a number from 0.0 to 1.0 reflecting evidence quality: pages available, \
completeness of the requested fields, and how directly the text states each fact. Be conservative: \
no leadership and no contacts found => at most 0.6.
10. Respond with ONE JSON object only. No markdown fences, no commentary."""

USER_TEMPLATE = """Extract company intelligence from the website content below.

Return JSON with EXACTLY these keys:
{{
  "company_name": string|null,
  "company_overview": string|null,            // exactly 2 sentences
  "industry": string|null,
  "products_and_services": [string],
  "target_audience": [string],                // e.g. "Developers building backend applications"
  "customer_segments": [string],              // e.g. "Startups", "Enterprises"
  "intended_users": [string],                 // job roles that use the product
  "problems_solved": [string],
  "ideal_customer_profile": string|null,      // 1-2 sentences
  "emails": [string],                         // subset of CANDIDATE_EMAILS
  "leadership": [{{"name": string, "role": string|null, "linkedin_url": string|null, "source_url": string|null}}],
  "confidence_score": number,                 // 0.0 - 1.0
  "confidence_explanation": string            // 1-3 sentences citing evidence and gaps
}}

=== WEBSITE CONTENT (cleaned) ===
{context}
=== END ==="""

REPAIR_TEMPLATE = """Your previous reply could not be accepted:
{problem}

Reply again with ONE valid JSON object that follows the schema exactly (same keys, correct types, \
confidence_score between 0.0 and 1.0). No markdown, no commentary."""

SEARCH_LEADERS_SYSTEM = """You extract company leadership from web-search snippets. Use ONLY the \
snippets. Return JSON: {"leadership": [{"name": string, "role": string, "source_url": string}]}. \
Include only founders / C-level / VP-level people explicitly tied to the target company in a snippet. \
If none, return {"leadership": []}. Never guess. JSON only."""
