"""OPTIONAL bonus: FastAPI endpoint.   uvicorn app.api:app --reload"""
from __future__ import annotations

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

from app.config import load_settings
from app.pipeline.enrichment import EnrichmentPipeline
from app.pipeline.export import build_payload
from app.utils.logger import setup_logging

app = FastAPI(title="LeadIntel AI", version="1.0")
_settings = load_settings()
setup_logging(_settings.log_dir)


class EnrichRequest(BaseModel):
    domains: list[str] = Field(min_length=1, max_length=10)


@app.get("/health")
async def health() -> dict:
    return {"status": "ok", "llm_configured": _settings.llm_configured, "model": _settings.llm_model}


@app.post("/enrich")
async def enrich(req: EnrichRequest) -> dict:
    pipeline = EnrichmentPipeline(_settings)
    try:
        report = await pipeline.run(req.domains)
    except Exception as exc:  # pragma: no cover
        raise HTTPException(status_code=500, detail=f"{type(exc).__name__}") from exc
    finally:
        await pipeline.llm.close()
    return build_payload(report)
