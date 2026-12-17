import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import dataclasses

import pytest

from app.config import load_settings


@pytest.fixture
def settings(tmp_path):
    base = load_settings(env_file=tmp_path / "nonexistent.env")
    return dataclasses.replace(
        base, llm_provider="groq", llm_model="llama-3.3-70b-versatile", llm_api_key="test-key",
        llm_base_url="https://llm.test/v1", max_retries=2, crawl_delay=0.0, concurrency=3,
        respect_robots=False, use_browser=False, max_pages_per_domain=6, tavily_api_key=None,
        request_timeout=5, output_dir=tmp_path / "out", log_dir=tmp_path / "logs",
    )
