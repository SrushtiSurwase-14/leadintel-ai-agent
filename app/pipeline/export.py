"""Write results to JSON (required), CSV (bonus) and a cost report."""
from __future__ import annotations

import csv
import json
import os
from pathlib import Path

from app.pipeline.enrichment import RunReport


def _atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def build_payload(report: RunReport) -> dict:
    statuses = [r.scraping_status for r in report.results]
    return {
        "run": {
            "started_at": report.started_at,
            "finished_at": report.finished_at,
            "duration_seconds": report.duration_seconds,
            "domains_total": len(report.results),
            "succeeded": statuses.count("success"),
            "partial": statuses.count("partial"),
            "failed": statuses.count("failed"),
            "settings": report.settings_snapshot,
            "usage_summary": report.usage_summary,
        },
        "results": [r.model_dump(mode="json") for r in report.results],
    }


def write_json(report: RunReport, path: Path) -> dict:
    payload = build_payload(report)
    _atomic_write(path, json.dumps(payload, indent=2, ensure_ascii=False))
    json.loads(path.read_text(encoding="utf-8"))  # verify what we wrote is valid JSON
    return payload


def write_csv(report: RunReport, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    cols = ["domain", "status", "company_name", "company_overview", "industry", "target_audience",
            "emails", "contact_pages", "leadership", "confidence_score", "total_tokens",
            "estimated_cost_usd", "errors"]
    with path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=cols)
        w.writeheader()
        for r in report.results:
            w.writerow({
                "domain": r.domain, "status": r.scraping_status, "company_name": r.company_name or "",
                "company_overview": r.company_overview or "", "industry": r.industry or "",
                "target_audience": "; ".join(r.target_audience),
                "emails": "; ".join(r.contact_information.emails),
                "contact_pages": "; ".join(r.contact_information.contact_pages),
                "leadership": " | ".join(
                    f"{l.name} ({l.role or 'role n/a'})" + (f" <{l.linkedin_url}>" if l.linkedin_url else "")
                    for l in r.leadership),
                "confidence_score": r.confidence_score,
                "total_tokens": r.usage.total_tokens if r.usage.total_tokens is not None else "unavailable",
                "estimated_cost_usd": r.usage.estimated_cost_usd if r.usage.estimated_cost_usd is not None else "unavailable",
                "errors": "; ".join(r.errors),
            })


def write_cost_report(report: RunReport, path: Path) -> None:
    rows = [{"domain": r.domain, **r.usage.model_dump()} for r in report.results]
    _atomic_write(path, json.dumps({"summary": report.usage_summary, "per_domain": rows}, indent=2))
