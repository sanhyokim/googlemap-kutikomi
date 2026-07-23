"""類似度計算と検索実行のオーケストレーション (F-4, F-6)。

- 口コミ本文を文単位に分割し、検索ワードとのコサイン類似度を 0〜100% に換算
- 検索ワードのエンベディングは1回だけ計算(キャッシュにも乗る)
- 類似度50%以上の候補文のみLLM文脈チェック(上限 MAX_LLM_CHECKS、類似度の高い順)
- スライダーによる再フィルタはフロントエンドで行い、API再呼び出しは発生しない

類似度%はコサイン類似度を (cos+1)/2*100 で正規化した値。実装判断として、
スライダー範囲(50〜95%・初期値70%)が実用的な分布になるようこの写像を採用した。
"""
from __future__ import annotations

import hashlib
import math
import re
import time
from dataclasses import dataclass, field
from typing import Callable

from .config import Settings
from .context_check import ContextCheckError
from .db import Database
from .embeddings import EmbeddingError
from .google_places import GooglePlacesError
from .review_provider import ReviewFetchError, ReviewProvider

# 句点・感嘆・疑問・改行で文に分割
_SENTENCE_RE = re.compile(r"[^。．！？!?\n]+[。．！？!?]?")

# LLM文脈チェックの対象とする類似度の下限(%)。スライダー下限と一致させる (F-6)
CANDIDATE_THRESHOLD = 50.0


def split_sentences(text: str) -> list[str]:
    sentences = []
    for m in _SENTENCE_RE.finditer(text):
        s = m.group().strip()
        if len(s) >= 2:
            sentences.append(s)
    return sentences


def cosine(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(x * x for x in b))
    if na == 0 or nb == 0:
        return 0.0
    return dot / (na * nb)


def to_percent(cos: float) -> float:
    """コサイン類似度(-1〜1)を 0〜100% に正規化する。"""
    return round(max(0.0, min(100.0, (cos + 1.0) / 2.0 * 100.0)), 1)


def query_hash(query: str, max_places: int) -> str:
    return hashlib.sha256(f"{query}\x00{max_places}".encode()).hexdigest()


@dataclass
class Services:
    """依存の束。テストではフェイクに差し替える。"""
    settings: Settings
    db: Database
    # (query, max_places) -> (places, api_calls)
    text_search_fn: Callable[[str, int], tuple[list[dict], int]]
    review_provider: ReviewProvider  # 通常は CachedReviewProvider でラップ済み
    embedder: object                 # .embed(texts) -> {text: vector}
    checker: object                  # .check(keyword, sentences) -> {sentence: bool}
    stats_extra: dict = field(default_factory=dict)


def run_search(services: Services, region: str, industry: str, keyword: str, max_places: int) -> dict:
    """検索を実行し、店舗ごとの文単位類似度・文脈判定込みの結果を返す。

    エラー時は処理を中断し、それまでの取得分(キャッシュ済み含む)を保持したうえで
    error フィールドに日本語メッセージを入れて返す。
    """
    settings = services.settings
    db = services.db
    ttl = settings.cache_ttl_days * 86400
    max_places = max(1, min(max_places, settings.max_places))
    query = f"{region} {industry}".strip()
    started = time.time()

    stats = {
        "text_search_api_calls": 0,
        "text_search_cached": False,
        "details_api_calls": 0,
        "details_cache_hits": 0,
        "embedding_api_texts": 0,
        "embedding_cache_hits": 0,
        "llm_checked": 0,
        "llm_cache_hits": 0,
    }
    error: str | None = None

    # --- 1. 店舗検索 (Text Search / キャッシュ優先) ---
    qh = query_hash(query, max_places)
    places = db.get_text_search(qh, ttl)
    if places is not None:
        stats["text_search_cached"] = True
    else:
        try:
            places, calls = services.text_search_fn(query, max_places)
        except GooglePlacesError as e:
            return _result(query, keyword, [], stats, str(e), started)
        stats["text_search_api_calls"] = calls
        db.log_api_usage("text_search", calls)
        db.put_text_search(qh, query, places, calls)

    # --- 2. 口コミ取得 (ReviewProvider経由 / 店舗単位で逐次。途中エラーでも取得分は保持) ---
    provider = services.review_provider
    api_calls_before = _provider_api_calls(provider)
    hits_before = getattr(provider, "cache_hits", 0)
    reviews_by_place: dict[str, list[dict]] = {}
    for p in places:
        try:
            reviews_by_place.update(provider.get_reviews([p["place_id"]]))
        except ReviewFetchError as e:
            error = f"{e} (取得済み {len(reviews_by_place)}/{len(places)} 店舗までで分析を続行します)"
            break
    stats["details_api_calls"] = _provider_api_calls(provider) - api_calls_before
    stats["details_cache_hits"] = getattr(provider, "cache_hits", 0) - hits_before
    db.log_api_usage("place_details", stats["details_api_calls"])

    analyzed_places = [p for p in places if p["place_id"] in reviews_by_place]

    # --- 3. 文分割 + エンベディング ---
    all_sentences: list[str] = []
    for p in analyzed_places:
        for r in reviews_by_place[p["place_id"]]:
            all_sentences.extend(split_sentences(r["text"]))
    unique_sentences = list(dict.fromkeys(all_sentences))

    similarities: dict[str, float] = {}
    checks: dict[str, bool] = {}
    if unique_sentences and error is None:
        try:
            vectors = services.embedder.embed([keyword] + unique_sentences)
            kw_vec = vectors[keyword]  # 検索ワードのエンベディングは1回だけ計算し使い回す
            similarities = {s: to_percent(cosine(kw_vec, vectors[s])) for s in unique_sentences}
        except EmbeddingError as e:
            error = str(e)

    # --- 4. 文脈チェック (類似度50%以上、上限 MAX_LLM_CHECKS 件を類似度の高い順に) ---
    if similarities and error is None:
        candidates = sorted(
            (s for s in unique_sentences if similarities[s] >= CANDIDATE_THRESHOLD),
            key=lambda s: similarities[s],
            reverse=True,
        )[: settings.max_llm_checks]
        try:
            checks = services.checker.check(keyword, candidates)
        except ContextCheckError as e:
            error = str(e)

    stats["embedding_api_texts"] = getattr(services.embedder, "api_texts", 0)
    stats["embedding_cache_hits"] = getattr(services.embedder, "cache_hits", 0)
    stats["llm_checked"] = getattr(services.checker, "llm_checked", 0)
    stats["llm_cache_hits"] = getattr(services.checker, "cache_hits", 0)

    # --- 5. 結果組み立て ---
    result_places = []
    for p in analyzed_places:
        reviews = []
        for r in reviews_by_place[p["place_id"]]:
            sentences = []
            for s in split_sentences(r["text"]):
                pct = similarities.get(s)
                sentences.append({
                    "text": s,
                    "similarity": pct,
                    # true/false = 判定済み, null = 未判定(候補外 or 上限超過 or エラー)
                    "matched": checks.get(s) if s in checks else None,
                })
            reviews.append({
                "text": r["text"],
                "published_at": r.get("published_at"),
                "sentences": sentences,
            })
        result_places.append({
            "place_id": p["place_id"],
            "name": p["name"],
            "address": p["address"],
            "reviews": reviews,
        })

    return _result(query, keyword, result_places, stats, error, started)


def _provider_api_calls(provider) -> int:
    inner = getattr(provider, "_inner", provider)
    return getattr(inner, "api_calls", 0)


def _result(query, keyword, places, stats, error, started) -> dict:
    return {
        "query": query,
        "keyword": keyword,
        "candidate_threshold": CANDIDATE_THRESHOLD,
        "places": places,
        "stats": stats,
        "error": error,
        "elapsed_seconds": round(time.time() - started, 1),
    }
