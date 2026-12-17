"""Command line interface."""
from __future__ import annotations

import argparse
import asyncio
import dataclasses
import sys
from pathlib import Path
from typing import Optional

from app.config import PROVIDER_DEFAULTS, Settings, load_settings
from app.pipeline.enrichment import EnrichmentPipeline, RunReport
from app.pipeline.export import write_cost_report, write_csv, write_json
from app.utils.logger import setup_logging

DEFAULT_DOMAINS = ["postman.com", "supabase.com", "vapi.ai"]


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="leadintel", description="LeadIntel AI - autonomous lead enrichment agent")
    p.add_argument("domains", nargs="*", help="company domains (default: postman.com supabase.com vapi.ai)")
    p.add_argument("--input-file", type=Path, help="text file with one domain per line")
    p.add_argument("--output", type=Path, help="output JSON path (default: output/output.json)")
    p.add_argument("--csv", action="store_true", help="also write a CSV next to the JSON")
    p.add_argument("--max-pages", type=int, help="max pages crawled per domain")
    p.add_argument("--concurrency", type=int, help="domains processed in parallel")
    p.add_argument("--provider", choices=sorted(PROVIDER_DEFAULTS), help="override LLM_PROVIDER")
    p.add_argument("--model", help="override LLM_MODEL")
    p.add_argument("--no-browser", action="store_true", help="plain HTTP only (no JavaScript rendering)")
    p.add_argument("--no-robots", action="store_true", help="do not consult robots.txt (not recommended)")
    p.add_argument("--log-level", default="INFO", choices=["DEBUG", "INFO", "WARNING", "ERROR"])
    return p


def _collect_domains(args: argparse.Namespace) -> list[str]:
    domains: list[str] = list(args.domains)
    if args.input_file:
        domains += [ln.strip() for ln in args.input_file.read_text(encoding="utf-8").splitlines()
                    if ln.strip() and not ln.strip().startswith("#")]
    return domains or list(DEFAULT_DOMAINS)


def _apply_overrides(settings: Settings, args: argparse.Namespace) -> Settings:
    changes: dict = {}
    if args.provider:
        import os
        d = PROVIDER_DEFAULTS[args.provider]
        key = os.getenv(d["key_env"], "").strip() if d["key_env"] else ""
        changes.update(llm_provider=args.provider, llm_base_url=d["base_url"],
                       llm_model=d["model"], llm_api_key=key or None)
    if args.model:
        changes["llm_model"] = args.model
    if args.max_pages:
        changes["max_pages_per_domain"] = max(1, args.max_pages)
    if args.concurrency:
        changes["concurrency"] = max(1, args.concurrency)
    if args.no_browser:
        changes["use_browser"] = False
    if args.no_robots:
        changes["respect_robots"] = False
    return dataclasses.replace(settings, **changes) if changes else settings


def print_summary(report: RunReport) -> None:
    print("\n" + "=" * 78)
    print(f"{'DOMAIN':<20}{'STATUS':<10}{'MODE':<24}{'CONF':<6}{'TOKENS':<9}{'COST(USD)':<10}")
    print("-" * 78)
    for r in report.results:
        tokens = r.usage.total_tokens if r.usage.total_tokens is not None else "n/a"
        cost = f"{r.usage.estimated_cost_usd:.5f}" if r.usage.estimated_cost_usd is not None else "n/a"
        print(f"{r.domain:<20}{r.scraping_status:<10}{r.extraction_mode:<24}{r.confidence_score:<6.2f}{str(tokens):<9}{cost:<10}")
        for err in r.errors[:3]:
            print(f"    ! {err[:140]}")
    s = report.usage_summary
    print("-" * 78)
    print(f"Total tokens: {s['total_tokens'] if s['total_tokens'] is not None else 'n/a'} | "
          f"Est. cost: {('$%.5f' % s['estimated_cost_usd']) if s['estimated_cost_usd'] is not None else 'n/a'} | "
          f"Model: {s['model']} | Elapsed: {report.duration_seconds}s")
    print("=" * 78)


async def _run(args: argparse.Namespace) -> int:
    settings = _apply_overrides(load_settings(), args)
    logger = setup_logging(settings.log_dir, args.log_level)
    logger.info("LeadIntel AI starting (provider=%s, model=%s)", settings.llm_provider, settings.llm_model)
    if not settings.llm_configured:
        logger.warning("No API key for provider '%s' - LLM extraction is DISABLED; results will use the "
                       "limited deterministic fallback. Set the key in .env for full output.", settings.llm_provider)

    domains = _collect_domains(args)
    pipeline = EnrichmentPipeline(settings)
    try:
        report = await pipeline.run(domains)
    finally:
        await pipeline.llm.close()

    out_path: Optional[Path] = args.output or (settings.output_dir / "output.json")
    write_json(report, out_path)
    write_cost_report(report, out_path.with_name("cost_report.json"))
    if args.csv:
        write_csv(report, out_path.with_suffix(".csv"))
    logger.info("Output written to %s", out_path)
    print_summary(report)
    print(f"Results: {out_path}")
    return 0 if any(r.scraping_status != "failed" for r in report.results) else 2


def main(argv: Optional[list[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return asyncio.run(_run(args))
    except KeyboardInterrupt:
        print("\nInterrupted.", file=sys.stderr)
        return 130
