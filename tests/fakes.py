"""ネットワークを使わないテスト用フェイク実装。"""
from __future__ import annotations

from app.review_provider import ReviewProvider


class FakeTextSearch:
    def __init__(self, places: list[dict]):
        self.places = places
        self.calls = 0

    def __call__(self, query: str, max_places: int):
        self.calls += 1
        return self.places[:max_places], 1


class FakeReviewProvider(ReviewProvider):
    def __init__(self, reviews_by_place: dict[str, list[dict]]):
        self._reviews = reviews_by_place
        self.api_calls = 0

    def get_reviews(self, place_ids):
        result = {}
        for pid in place_ids:
            self.api_calls += 1
            result[pid] = self._reviews.get(pid, [])
        return result


class FakeEmbedder:
    """指定テキストには類似ベクトル、それ以外には直交ベクトルを返す。"""

    def __init__(self, similar_texts: set[str], keyword: str):
        self._similar = similar_texts
        self._keyword = keyword
        self.api_texts = 0
        self.cache_hits = 0

    def embed(self, texts):
        result = {}
        for t in texts:
            self.api_texts += 1
            if t == self._keyword or t in self._similar:
                result[t] = [1.0, 0.0]      # cos=1.0 -> 100%
            else:
                result[t] = [-1.0, 0.0]     # cos=-1.0 -> 0% (候補外)
        return result


class FakeChecker:
    """否定文パターンを非該当と判定するフェイクLLM。"""

    def __init__(self, negative_markers=("ない", "なかった")):
        self._neg = negative_markers
        self.llm_checked = 0
        self.cache_hits = 0
        self.checked_sentences: list[str] = []

    def check(self, keyword, sentences):
        result = {}
        for s in sentences:
            self.llm_checked += 1
            self.checked_sentences.append(s)
            result[s] = not any(n in s for n in self._neg)
        return result
