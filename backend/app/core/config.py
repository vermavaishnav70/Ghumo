from dataclasses import dataclass
from functools import lru_cache
import os
from pathlib import Path

from dotenv import find_dotenv, load_dotenv

_BACKEND_ENV = Path(__file__).resolve().parents[2] / ".env"
_ROOT_ENV = Path(__file__).resolve().parents[3] / ".env"
if _BACKEND_ENV.exists():
    load_dotenv(_BACKEND_ENV, override=False)
if _ROOT_ENV.exists():
    load_dotenv(_ROOT_ENV, override=False)
load_dotenv(find_dotenv(usecwd=True), override=False)


def _split_csv(raw_value: str | None) -> list[str]:
    if not raw_value:
        return ["http://localhost:5173"]

    return [value.strip() for value in raw_value.split(",") if value.strip()]


@dataclass(frozen=True)
class Settings:
    api_title: str = "AI Trip Planner API"
    api_version: str = "0.1.0"
    cors_origins: list[str] | None = None
    gemini_api_key: str | None = None
    groq_api_key: str | None = None
    primary_provider: str = "gemini"
    fallback_provider: str = "groq"
    request_timeout_s: float = 35.0
    gemini_model: str = "gemini-3.5-flash-lite"
    gemini_fast_model: str = "gemini-3.5-flash-lite"
    gemini_pro_model: str = "gemini-4-hydrogen"
    groq_model: str = "openai/gpt-oss-120b"
    groq_fast_model: str = "openai/gpt-oss-120b"
    supabase_url: str | None = None
    supabase_anon_key: str | None = None
    tavily_api_key: str | None = None
    serpapi_api_key: str | None = None
    amadeus_client_id: str | None = None
    amadeus_client_secret: str | None = None
    duffel_access_token: str | None = None
    unsplash_access_key: str = ""
    pexels_api_key: str = ""
    checkpoint_db_path: str = ":memory:"
    cache_db_path: str | None = None
    upstash_redis_rest_url: str | None = None
    upstash_redis_rest_token: str | None = None
    cache_key_prefix: str = "wanderlust:"
    cache_redis_timeout_s: float = 2.0
    enable_plan_cache: bool = True
    max_tavily_calls_per_trip: int = 6
    max_tool_calls_per_trip: int = 12
    max_validation_loops: int = 2
    log_level: str = "INFO"
    log_file_path: str | None = None

    def __post_init__(self) -> None:
        if self.cors_origins is None:
            object.__setattr__(
                self,
                "cors_origins",
                _split_csv(os.getenv("CORS_ORIGINS")),
            )

    @property
    def provider_order(self) -> list[str]:
        ordered_names: list[str] = []
        for provider_name in [self.primary_provider, self.fallback_provider]:
            normalized_name = provider_name.strip().lower()
            if normalized_name and normalized_name not in ordered_names:
                ordered_names.append(normalized_name)

        return ordered_names


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings(
        gemini_api_key=os.getenv("GEMINI_API_KEY"),
        groq_api_key=os.getenv("GROQ_API_KEY"),
        primary_provider=os.getenv("PRIMARY_PROVIDER", "gemini"),
        fallback_provider=os.getenv("FALLBACK_PROVIDER", "groq"),
        request_timeout_s=float(os.getenv("REQUEST_TIMEOUT_S", "35")),
        gemini_model=os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite"),
        gemini_fast_model=os.getenv("GEMINI_FAST_MODEL", "gemini-3.5-flash-lite"),
        gemini_pro_model=os.getenv("GEMINI_PRO_MODEL", "gemini-4-hydrogen"),
        groq_model=os.getenv("GROQ_MODEL", "openai/gpt-oss-120b"),
        groq_fast_model=os.getenv("GROQ_FAST_MODEL", "openai/gpt-oss-120b"),
        supabase_url=(os.getenv("SUPABASE_URL") or os.getenv("VITE_SUPABASE_URL") or "").strip() or None,
        supabase_anon_key=(os.getenv("SUPABASE_ANON_KEY") or os.getenv("VITE_SUPABASE_ANON_KEY") or "").strip() or None,
        tavily_api_key=os.getenv("TAVILY_API_KEY"),
        serpapi_api_key=os.getenv("SERPAPI_API_KEY"),
        amadeus_client_id=os.getenv("AMADEUS_CLIENT_ID"),
        amadeus_client_secret=os.getenv("AMADEUS_CLIENT_SECRET"),
        duffel_access_token=os.getenv("DUFFEL_ACCESS_TOKEN"),
        unsplash_access_key=(os.getenv("UNSPLASH_ACCESS_KEY") or "").strip(),
        pexels_api_key=(os.getenv("PEXELS_API_KEY") or "").strip(),
        checkpoint_db_path=os.getenv("CHECKPOINT_DB_PATH", ":memory:"),
        cache_db_path=os.getenv("CACHE_DB_PATH"),
        upstash_redis_rest_url=(os.getenv("UPSTASH_REDIS_REST_URL") or "").strip() or None,
        upstash_redis_rest_token=(os.getenv("UPSTASH_REDIS_REST_TOKEN") or "").strip() or None,
        cache_key_prefix=os.getenv("CACHE_KEY_PREFIX", "wanderlust:").strip(),
        cache_redis_timeout_s=float(os.getenv("CACHE_REDIS_TIMEOUT_S", "2.0")),
        enable_plan_cache=os.getenv("ENABLE_PLAN_CACHE", "true").strip().lower()
        not in {"0", "false", "no"},
        max_tavily_calls_per_trip=int(os.getenv("MAX_TAVILY_CALLS_PER_TRIP", "6")),
        max_tool_calls_per_trip=int(os.getenv("MAX_TOOL_CALLS_PER_TRIP", "12")),
        max_validation_loops=int(os.getenv("MAX_VALIDATION_LOOPS", "2")),
        log_level=os.getenv("LOG_LEVEL", "INFO"),
        log_file_path=os.getenv("LOG_FILE_PATH"),
    )
