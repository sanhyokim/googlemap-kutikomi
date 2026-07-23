"""類似度計算・文分割・パイプラインのテスト(ネットワーク不要)。"""
import pytest

from app.analysis import Services, cosine, run_search, split_sentences, to_percent
from app.config import Settings
from app.db import Database
from app.review_provider import CachedReviewProvider

from .fakes import FakeChecker, FakeEmbedder, FakeReviewProvider, FakeTextSearch


def make_settings(**overrides) -> Settings:
    base = dict(
        google_maps_api_key="x", openai_api_key="x", anthropic_api_key="x",
        max_places=100, max_llm_checks=300, cache_ttl_days=30,
        embedding_model="test-embed", llm_model="test-llm",
        price_text_search_per_1000=32.0, free_tier_text_search=5000,
        price_details_per_1000=20.0, free_tier_details=1000,
        usd_jpy=155.0, db_path=":memory:",
    )
    base.update(overrides)
    return Settings(**base)


def make_services(tmp_path, places, reviews, similar, keyword, max_llm_checks=300):
    settings = make_settings(max_llm_checks=max_llm_checks)
    db = Database(str(tmp_path / "test.db"))
    text_search = FakeTextSearch(places)
    inner = FakeReviewProvider(reviews)
    provider = CachedReviewProvider(inner, db, settings.cache_ttl_days * 86400)
    services = Services(
        settings=settings, db=db,
        text_search_fn=text_search,
        review_provider=provider,
        embedder=FakeEmbedder(similar, keyword),
        checker=FakeChecker(),
    )
    return services, text_search, inner


PLACES = [{"place_id": "p1", "name": "焼肉A", "address": "福岡市1"},
          {"place_id": "p2", "name": "焼肉B", "address": "福岡市2"}]

REVIEWS = {
    "p1": [{"text": "店内がとてもけむい。味は良かった。", "published_at": "2026-01-01T00:00:00Z"}],
    "p2": [{"text": "全然けむくない。快適でした。", "published_at": "2026-01-02T00:00:00Z"}],
}

KEYWORD = "煙の問題"
SIMILAR = {"店内がとてもけむい。", "全然けむくない。"}


def test_split_sentences():
    assert split_sentences("店内がけむい。味は良い!また行く?\n最高") == \
        ["店内がけむい。", "味は良い!", "また行く?", "最高"]


def test_cosine_and_percent():
    assert cosine([1, 0], [1, 0]) == pytest.approx(1.0)
    assert to_percent(1.0) == 100.0
    assert to_percent(0.0) == 50.0
    assert to_percent(-1.0) == 0.0


def test_similar_sentence_detected(tmp_path):
    """受け入れ基準2: 「煙の問題」に対し「けむい」を含む口コミが該当として検出される。"""
    services, _, _ = make_services(tmp_path, PLACES, REVIEWS, SIMILAR, KEYWORD)
    result = run_search(services, "福岡市", "焼肉店", KEYWORD, 10)
    assert result["error"] is None
    p1 = next(p for p in result["places"] if p["place_id"] == "p1")
    matched = [s for r in p1["reviews"] for s in r["sentences"] if s["matched"] is True]
    assert any("けむい" in s["text"] for s in matched)
    assert all(s["similarity"] >= 50 for s in matched)


def test_negation_excluded(tmp_path):
    """受け入れ基準3: 否定表現「全然けむくない」は類似度が高くても該当から除外される。"""
    services, _, _ = make_services(tmp_path, PLACES, REVIEWS, SIMILAR, KEYWORD)
    result = run_search(services, "福岡市", "焼肉店", KEYWORD, 10)
    p2 = next(p for p in result["places"] if p["place_id"] == "p2")
    neg = [s for r in p2["reviews"] for s in r["sentences"] if s["text"] == "全然けむくない。"]
    assert len(neg) == 1
    assert neg[0]["similarity"] >= 50      # 類似度は閾値以上(候補になった)
    assert neg[0]["matched"] is False      # だがLLM文脈チェックで非該当


def test_low_similarity_not_sent_to_llm(tmp_path):
    """類似度50%未満の文はLLM判定に送られない(コスト最小化)。"""
    services, _, _ = make_services(tmp_path, PLACES, REVIEWS, SIMILAR, KEYWORD)
    run_search(services, "福岡市", "焼肉店", KEYWORD, 10)
    checked = services.checker.checked_sentences
    assert "味は良かった。" not in checked
    assert "快適でした。" not in checked


def test_max_llm_checks_cap(tmp_path):
    """MAX_LLM_CHECKS を超える候補は類似度の高い順に切り捨てられる。"""
    services, _, _ = make_services(
        tmp_path, PLACES, REVIEWS, SIMILAR, KEYWORD, max_llm_checks=1)
    run_search(services, "福岡市", "焼肉店", KEYWORD, 10)
    assert services.checker.llm_checked == 1


def test_second_search_uses_cache(tmp_path):
    """受け入れ基準5: 同一条件の2回目の検索では Places API 呼び出しが発生しない。"""
    services, text_search, inner = make_services(tmp_path, PLACES, REVIEWS, SIMILAR, KEYWORD)
    r1 = run_search(services, "福岡市", "焼肉店", KEYWORD, 10)
    assert r1["stats"]["text_search_api_calls"] == 1
    assert r1["stats"]["details_api_calls"] == 2

    # 同じDBを使う新しいサービス一式(プロバイダのカウンタもリセット)
    services2, text_search2, inner2 = make_services(tmp_path, PLACES, REVIEWS, SIMILAR, KEYWORD)
    services2.db = services.db  # 同一DBを共有
    provider2 = CachedReviewProvider(inner2, services.db, 30 * 86400)
    services2.review_provider = provider2
    r2 = run_search(services2, "福岡市", "焼肉店", KEYWORD, 10)
    assert text_search2.calls == 0                       # Text Search 呼び出しなし
    assert inner2.api_calls == 0                         # Place Details 呼び出しなし
    assert r2["stats"]["text_search_cached"] is True
    assert r2["stats"]["details_api_calls"] == 0
    assert r2["stats"]["details_cache_hits"] == 2
