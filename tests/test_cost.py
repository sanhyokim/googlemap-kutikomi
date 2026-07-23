"""コスト試算のテスト(F-9)。APIを一切呼ばないことが前提。"""
from app import cost
from app.analysis import query_hash
from app.db import Database

from .test_analysis import make_settings


def test_estimate_first_time(tmp_path):
    settings = make_settings()
    db = Database(str(tmp_path / "c.db"))
    est = cost.estimate(db, settings, "福岡市", "焼肉店", 100)
    assert est["text_search_calls"] == 5          # ceil(100/20)
    assert est["details_calls"] == 100
    assert est["uncertain"] is True
    # 100件+5回は無料枠(5000/1000)内
    assert est["free_tier"]["within_free"] is True
    assert est["net_cost_usd"] == 0
    # 定価ベース: 5*32/1000 + 100*20/1000 = 0.16 + 2.0
    assert abs(est["gross_cost_usd"] - 2.16) < 1e-6


def test_estimate_with_cache(tmp_path):
    settings = make_settings()
    db = Database(str(tmp_path / "c.db"))
    places = [{"place_id": f"p{i}", "name": "n", "address": "a"} for i in range(3)]
    db.put_text_search(query_hash("福岡市 焼肉店", 50), "福岡市 焼肉店", places, 1)
    db.put_reviews("p0", [])
    db.put_reviews("p1", [])
    est = cost.estimate(db, settings, "福岡市", "焼肉店", 50)
    assert est["text_search_cached"] is True
    assert est["text_search_calls"] == 0
    assert est["details_cached"] == 2
    assert est["details_calls"] == 1
    assert est["uncertain"] is False


def test_free_tier_exceeded(tmp_path):
    settings = make_settings(free_tier_details=50)
    db = Database(str(tmp_path / "c.db"))
    db.log_api_usage("place_details", 40)
    est = cost.estimate(db, settings, "福岡市", "焼肉店", 100)
    # 40 + 100 = 140 > 50 → 90件が課金対象
    assert est["free_tier"]["within_free"] is False
    assert abs(est["net_cost_usd"] - 90 * 20 / 1000) < 1e-6
