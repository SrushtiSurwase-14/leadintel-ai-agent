"""Central configuration loaded from environment variables (.env supported)."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent.parent

# Every provider speaks the OpenAI-compatible chat-completions protocol, so adding
# another one (Together, Fireworks, vLLM, ...) is a one-line entry here.
PROVIDER_DEFAULTS: dict[str, dict[str, str]] = {
    "groq": {
        "base_url": "https://api.groq.com/openai/v1",
        "key_env": "GROQ_API_KEY",
        "model": "llama-3.3-70b-versatile",
    },
    "openai": {
        "base_url": "https://api.openai.com/v1",
        "key_env": "OPENAI_API_KEY",
        "model": "gpt-4o-mini",
    },
    "ollama": {
        "base_url": "http://localhost:11434/v1",
        "key_env": "",
        "model": "llama3.1",
    },
}

_PLACEHOLDERS = {"", "your_api_key_here", "your_supported_groq_model", "changeme"}


def _get_int(name: str, default: int, minimum: int = 0) -> int:
    try:
        return max(minimum, int(os.getenv(name, default)))
    except (TypeError, ValueError):
        return default


def _get_float(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, default))
    except (TypeError, ValueError):
        return default


def _get_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _optional_float(name: str) -> Optional[float]:
    raw = os.getenv(name)
    if not raw:
        return None
    try:
        return float(raw)
    except ValueError:
        return None


@dataclass(frozen=True)
class Settings:
    llm_provider: str
    llm_model: str
    llm_api_key: Optional[str]
    llm_base_url: str
    request_timeout: int
    max_pages_per_domain: int
    max_retries: int
    crawl_delay: float
    concurrency: int
    respect_robots: bool
    use_browser: bool
    headless: bool
    max_content_chars: int
    max_chars_per_page: int
    tavily_api_key: Optional[str]
    price_input_per_m: Optional[float]
    price_output_per_m: Optional[float]
    user_agent: str
    output_dir: Path
    log_dir: Path

    @property
    def llm_requires_key(self) -> bool:
        return self.llm_provider != "ollama"

    @property
    def llm_configured(self) -> bool:
        return bool(self.llm_api_key) or not self.llm_requires_key


def load_settings(env_file: Optional[Path] = None) -> Settings:
    """Load settings. Real environment variables win over the .env file."""
    load_dotenv(env_file or PROJECT_ROOT / ".env", override=False)

    provider = os.getenv("LLM_PROVIDER", "groq").strip().lower()
    defaults = PROVIDER_DEFAULTS.get(provider, PROVIDER_DEFAULTS["groq"])

    model = os.getenv("LLM_MODEL", "").strip()
    if model in _PLACEHOLDERS:
        model = defaults["model"]

    key_env = defaults["key_env"]
    api_key = os.getenv(key_env, "").strip() if key_env else ""
    if api_key in _PLACEHOLDERS:
        api_key = ""

    base_url = os.getenv("LLM_BASE_URL", "").strip() or defaults["base_url"]
    tavily = os.getenv("TAVILY_API_KEY", "").strip()

    return Settings(
        llm_provider=provider,
        llm_model=model,
        llm_api_key=api_key or None,
        llm_base_url=base_url.rstrip("/"),
        request_timeout=_get_int("REQUEST_TIMEOUT", 30, 5),
        max_pages_per_domain=_get_int("MAX_PAGES_PER_DOMAIN", 10, 1),
        max_retries=_get_int("MAX_RETRIES", 3, 1),
        crawl_delay=_get_float("CRAWL_DELAY", 1.0),
        concurrency=_get_int("CONCURRENCY", 2, 1),
        respect_robots=_get_bool("RESPECT_ROBOTS", True),
        use_browser=_get_bool("USE_BROWSER", True),
        headless=_get_bool("HEADLESS", True),
        max_content_chars=_get_int("MAX_CONTENT_CHARS", 18000, 2000),
        max_chars_per_page=_get_int("MAX_CHARS_PER_PAGE", 6000, 500),
        tavily_api_key=tavily if tavily and tavily not in _PLACEHOLDERS else None,
        price_input_per_m=_optional_float("PRICE_INPUT_PER_M"),
        price_output_per_m=_optional_float("PRICE_OUTPUT_PER_M"),
        user_agent=os.getenv(
            "USER_AGENT", "Mozilla/5.0 (compatible; LeadIntelAI/1.0; research-assignment)"
        ),
        output_dir=Path(os.getenv("OUTPUT_DIR", PROJECT_ROOT / "output")),
        log_dir=Path(os.getenv("LOG_DIR", PROJECT_ROOT / "logs")),
    )
