"""環境変数からの設定読み込み。APIキー等はすべて .env で管理する(非機能要件)。"""
from __future__ import annotations

import os
from dataclasses import dataclass

from dotenv import load_dotenv

load_dotenv()


@dataclass(frozen=True)
class Settings:
    google_maps_api_key: str
    openai_api_key: str
    anthropic_api_key: str

    max_places: int
    max_llm_checks: int
    cache_ttl_days: int

    embedding_model: str
    llm_model: str

    price_text_search_per_1000: float
    free_tier_text_search: int
    price_details_per_1000: float
    free_tier_details: int
    usd_jpy: float

    db_path: str


def load_settings() -> Settings:
    return Settings(
        google_maps_api_key=os.getenv("GOOGLE_MAPS_API_KEY", ""),
        openai_api_key=os.getenv("OPENAI_API_KEY", ""),
        anthropic_api_key=os.getenv("ANTHROPIC_API_KEY", ""),
        max_places=int(os.getenv("MAX_PLACES", "100")),
        max_llm_checks=int(os.getenv("MAX_LLM_CHECKS", "300")),
        cache_ttl_days=int(os.getenv("CACHE_TTL_DAYS", "30")),
        embedding_model=os.getenv("EMBEDDING_MODEL", "text-embedding-3-small"),
        llm_model=os.getenv("LLM_MODEL", "claude-haiku-4-5"),
        price_text_search_per_1000=float(os.getenv("PRICE_TEXT_SEARCH_PER_1000", "32.0")),
        free_tier_text_search=int(os.getenv("FREE_TIER_TEXT_SEARCH", "5000")),
        price_details_per_1000=float(os.getenv("PRICE_DETAILS_PER_1000", "20.0")),
        free_tier_details=int(os.getenv("FREE_TIER_DETAILS", "1000")),
        usd_jpy=float(os.getenv("USD_JPY", "155")),
        db_path=os.getenv("DB_PATH", "kutikomi.db"),
    )
