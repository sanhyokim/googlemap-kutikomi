"""口コミ取得の抽象化レイヤー (F-3)。

アプリ本体は ReviewProvider インターフェースのみに依存する。
Phase 2 では OutscraperReviewProvider 等を実装してここだけ差し替える。
"""
from __future__ import annotations

from abc import ABC, abstractmethod

import requests

from .db import Database

PLACE_DETAILS_URL = "https://places.googleapis.com/v1/places/{place_id}"
# コスト要件 C-1: Place Details のフィールドマスクは id, reviews のみに限定
DETAILS_FIELD_MASK = "id,reviews"


class ReviewFetchError(Exception):
    """日本語メッセージ付きの口コミ取得エラー。"""


class ReviewProvider(ABC):
    """口コミ取得インターフェース。

    入力: place_id のリスト
    出力: {place_id: [{"text": 本文, "published_at": 投稿日時 or None}, ...]}
    """

    @abstractmethod
    def get_reviews(self, place_ids: list[str]) -> dict[str, list[dict]]:
        ...


class GooglePlacesReviewProvider(ReviewProvider):
    """Phase 1 実装: Place Details API の reviews フィールド(最大5件/店舗)。"""

    def __init__(self, api_key: str, timeout: float = 20.0):
        self._api_key = api_key
        self._timeout = timeout
        self.api_calls = 0  # 課金対象呼び出し数(呼び出し側が記録に使う)

    def get_reviews(self, place_ids: list[str]) -> dict[str, list[dict]]:
        result: dict[str, list[dict]] = {}
        for place_id in place_ids:
            result[place_id] = self._fetch_one(place_id)
        return result

    def _fetch_one(self, place_id: str) -> list[dict]:
        headers = {
            "X-Goog-Api-Key": self._api_key,
            "X-Goog-FieldMask": DETAILS_FIELD_MASK,
        }
        url = PLACE_DETAILS_URL.format(place_id=place_id)
        try:
            resp = requests.get(
                url, headers=headers, params={"languageCode": "ja"}, timeout=self._timeout
            )
        except requests.RequestException as e:
            raise ReviewFetchError(f"口コミ取得の接続に失敗しました ({place_id}): {e}") from e
        self.api_calls += 1
        if resp.status_code == 429:
            raise ReviewFetchError("Place Details API のレート制限に達しました。しばらく待って再実行してください。")
        if resp.status_code != 200:
            raise ReviewFetchError(
                f"Place Details API エラー (HTTP {resp.status_code}, {place_id}): {resp.text[:300]}"
            )
        data = resp.json()
        reviews = []
        for r in data.get("reviews", []):
            text_obj = r.get("text") or r.get("originalText") or {}
            text = text_obj.get("text", "").strip()
            if text:
                reviews.append({
                    "text": text,
                    "published_at": r.get("publishTime"),
                })
        return reviews


class CachedReviewProvider(ReviewProvider):
    """任意の ReviewProvider にSQLiteキャッシュ(TTL付き)を被せるラッパー (F-10)。"""

    def __init__(self, inner: ReviewProvider, db: Database, ttl_seconds: float):
        self._inner = inner
        self._db = db
        self._ttl = ttl_seconds
        self.cache_hits = 0
        self.cache_misses = 0

    def get_reviews(self, place_ids: list[str]) -> dict[str, list[dict]]:
        result: dict[str, list[dict]] = {}
        for place_id in place_ids:
            cached = self._db.get_reviews(place_id, self._ttl)
            if cached is not None:
                self.cache_hits += 1
                result[place_id] = cached
                continue
            self.cache_misses += 1
            fetched = self._inner.get_reviews([place_id])[place_id]
            self._db.put_reviews(place_id, fetched)
            result[place_id] = fetched
        return result
