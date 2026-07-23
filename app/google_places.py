"""Google Places API (New) Text Search クライアント。

コスト要件 C-1: フィールドマスクは places.id / places.displayName /
places.formattedAddress のみ(+ページング用 nextPageToken)。
rating・reviews 等の高額SKUフィールドをここで要求してはならない。
"""
from __future__ import annotations

import math

import requests

TEXT_SEARCH_URL = "https://places.googleapis.com/v1/places:searchText"
# F-2で許可された最小フィールドのみ。nextPageTokenはページング制御用でSKUに影響しない。
TEXT_SEARCH_FIELD_MASK = "places.id,places.displayName,places.formattedAddress,nextPageToken"
PAGE_SIZE = 20  # Text Search の1リクエスト最大件数


class GooglePlacesError(Exception):
    """日本語メッセージ付きのAPIエラー。"""


def expected_text_search_calls(max_places: int) -> int:
    return max(1, math.ceil(max_places / PAGE_SIZE))


def text_search(api_key: str, query: str, max_places: int, timeout: float = 20.0):
    """「{地域} {業種}」で検索し、(店舗リスト, 実際のAPI呼び出し数) を返す。"""
    headers = {
        "Content-Type": "application/json",
        "X-Goog-Api-Key": api_key,
        "X-Goog-FieldMask": TEXT_SEARCH_FIELD_MASK,
    }
    places: list[dict] = []
    page_token = None
    api_calls = 0

    while len(places) < max_places:
        body = {
            "textQuery": query,
            "languageCode": "ja",
            "pageSize": min(PAGE_SIZE, max_places - len(places)),
        }
        if page_token:
            body["pageToken"] = page_token
        try:
            resp = requests.post(TEXT_SEARCH_URL, json=body, headers=headers, timeout=timeout)
        except requests.RequestException as e:
            raise GooglePlacesError(f"Google Places API への接続に失敗しました: {e}") from e
        api_calls += 1
        if resp.status_code == 429:
            raise GooglePlacesError("Google Places API のレート制限に達しました。しばらく待って再実行してください。")
        if resp.status_code != 200:
            raise GooglePlacesError(
                f"Google Places API エラー (HTTP {resp.status_code}): {resp.text[:300]}"
            )
        data = resp.json()
        for p in data.get("places", []):
            places.append({
                "place_id": p.get("id", ""),
                "name": (p.get("displayName") or {}).get("text", ""),
                "address": p.get("formattedAddress", ""),
            })
            if len(places) >= max_places:
                break
        page_token = data.get("nextPageToken")
        if not page_token:
            break

    return places, api_calls
