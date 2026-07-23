"""FastAPI アプリ本体。ローカルサーバーとして起動し、ブラウザから使用する。

起動: uvicorn app.main:app --port 8000
"""
from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field

from . import analysis, cost
from .config import load_settings
from .context_check import ContextChecker
from .db import Database
from .embeddings import EmbeddingClient
from .google_places import text_search
from .review_provider import CachedReviewProvider, GooglePlacesReviewProvider

app = FastAPI(title="Google口コミ・ワード類似度分析", docs_url=None, redoc_url=None)

_settings = load_settings()
_db = Database(_settings.db_path)

STATIC_DIR = Path(__file__).parent / "static"


class SearchRequest(BaseModel):
    region: str = Field(min_length=1)
    industry: str = Field(min_length=1)
    keyword: str = Field(min_length=1)
    max_places: int = 50


def _missing_keys() -> list[str]:
    missing = []
    if not _settings.google_maps_api_key:
        missing.append("GOOGLE_MAPS_API_KEY")
    if not _settings.openai_api_key:
        missing.append("OPENAI_API_KEY")
    if not _settings.anthropic_api_key:
        missing.append("ANTHROPIC_API_KEY")
    return missing


def _build_services() -> analysis.Services:
    provider = CachedReviewProvider(
        GooglePlacesReviewProvider(_settings.google_maps_api_key),
        _db,
        _settings.cache_ttl_days * 86400,
    )
    return analysis.Services(
        settings=_settings,
        db=_db,
        text_search_fn=lambda q, n: text_search(_settings.google_maps_api_key, q, n),
        review_provider=provider,
        embedder=EmbeddingClient(_settings.openai_api_key, _settings.embedding_model, _db),
        checker=ContextChecker(_settings.anthropic_api_key, _settings.llm_model, _db),
    )


@app.get("/")
def index():
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/api/config")
def get_config():
    return {
        "max_places_limit": _settings.max_places,
        "default_places": min(50, _settings.max_places),
        "missing_keys": _missing_keys(),
    }


@app.post("/api/estimate")
def post_estimate(req: SearchRequest):
    """実行前コスト確認 (F-9)。APIは一切呼ばない。"""
    return cost.estimate(_db, _settings, req.region, req.industry, req.max_places)


@app.post("/api/search")
def post_search(req: SearchRequest):
    """検索実行。フロントエンドでユーザーが承認した場合のみ呼ばれる。"""
    missing = _missing_keys()
    if missing:
        return JSONResponse(
            status_code=400,
            content={"error": f".env に次のAPIキーを設定してください: {', '.join(missing)}"},
        )
    services = _build_services()
    return analysis.run_search(services, req.region, req.industry, req.keyword, req.max_places)
