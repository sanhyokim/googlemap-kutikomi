"""実行前コスト試算 (F-9)。

APIを一切呼ばずに、キャッシュとDB上の月間使用量から見積もる。
承認前にAPI呼び出しが発生してはならない(受け入れ基準6)。
"""
from __future__ import annotations

from .analysis import query_hash
from .config import Settings
from .db import Database
from .google_places import expected_text_search_calls


def estimate(db: Database, settings: Settings, region: str, industry: str, max_places: int) -> dict:
    ttl = settings.cache_ttl_days * 86400
    max_places = max(1, min(max_places, settings.max_places))
    query = f"{region} {industry}".strip()

    cached_places = db.get_text_search(query_hash(query, max_places), ttl)

    if cached_places is not None:
        text_search_calls = 0
        text_search_cached = True
        total_places = len(cached_places)
        details_cached = sum(
            1 for p in cached_places if db.has_fresh_reviews(p["place_id"], ttl)
        )
        details_calls = total_places - details_cached
        uncertain = False
    else:
        # 検索前は店舗が未知のため最大値で見積もる(実際はこれ以下)
        text_search_calls = expected_text_search_calls(max_places)
        text_search_cached = False
        total_places = max_places
        details_cached = 0
        details_calls = max_places
        uncertain = True

    # 今月の課金対象呼び出し数(このアプリ経由分)と無料枠
    ts_used = db.month_usage("text_search")
    det_used = db.month_usage("place_details")

    def billable(used: int, planned: int, free: int) -> int:
        return max(0, used + planned - free) - max(0, used - free)

    ts_billable = billable(ts_used, text_search_calls, settings.free_tier_text_search)
    det_billable = billable(det_used, details_calls, settings.free_tier_details)

    gross_usd = (
        text_search_calls * settings.price_text_search_per_1000
        + details_calls * settings.price_details_per_1000
    ) / 1000
    net_usd = (
        ts_billable * settings.price_text_search_per_1000
        + det_billable * settings.price_details_per_1000
    ) / 1000
    within_free = ts_billable == 0 and det_billable == 0

    return {
        "query": query,
        "max_places": max_places,
        "text_search_calls": text_search_calls,
        "text_search_cached": text_search_cached,
        "details_calls": details_calls,
        "details_cached": details_cached,
        "uncertain": uncertain,
        "free_tier": {
            "text_search_used_this_month": ts_used,
            "text_search_free": settings.free_tier_text_search,
            "details_used_this_month": det_used,
            "details_free": settings.free_tier_details,
            "within_free": within_free,
        },
        "gross_cost_usd": round(gross_usd, 4),
        "net_cost_usd": round(net_usd, 4),
        "gross_cost_jpy": round(gross_usd * settings.usd_jpy, 1),
        "net_cost_jpy": round(net_usd * settings.usd_jpy, 1),
        "usd_jpy": settings.usd_jpy,
    }
