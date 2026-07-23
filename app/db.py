"""SQLiteキャッシュ層。

- 口コミ: place_id 単位、有効期限内は再取得しない (F-10 / C-3)
- エンベディング・文脈チェック結果: テキストのハッシュをキーに永続化
- api_usage: 課金対象APIの月間呼び出し数を記録し、無料枠内かの判定に使う (F-9)
"""
from __future__ import annotations

import json
import sqlite3
import threading
import time
from datetime import datetime, timezone

SCHEMA = """
CREATE TABLE IF NOT EXISTS text_search_cache (
    query_hash TEXT PRIMARY KEY,
    query      TEXT NOT NULL,
    places     TEXT NOT NULL,
    api_calls  INTEGER NOT NULL,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS reviews_cache (
    place_id   TEXT PRIMARY KEY,
    reviews    TEXT NOT NULL,
    fetched_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS embeddings_cache (
    key        TEXT PRIMARY KEY,
    vector     TEXT NOT NULL,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS context_check_cache (
    key        TEXT PRIMARY KEY,
    matched    INTEGER NOT NULL,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS api_usage (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    sku        TEXT NOT NULL,
    calls      INTEGER NOT NULL,
    month      TEXT NOT NULL,
    created_at REAL NOT NULL
);
"""


def _month_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m")


class Database:
    def __init__(self, path: str):
        self._conn = sqlite3.connect(path, check_same_thread=False)
        self._lock = threading.Lock()
        with self._lock:
            self._conn.executescript(SCHEMA)
            self._conn.commit()

    # --- Text Search ---
    def get_text_search(self, query_hash: str, ttl_seconds: float):
        with self._lock:
            row = self._conn.execute(
                "SELECT places, created_at FROM text_search_cache WHERE query_hash=?",
                (query_hash,),
            ).fetchone()
        if row and time.time() - row[1] <= ttl_seconds:
            return json.loads(row[0])
        return None

    def put_text_search(self, query_hash: str, query: str, places: list, api_calls: int):
        with self._lock:
            self._conn.execute(
                "INSERT OR REPLACE INTO text_search_cache VALUES (?,?,?,?,?)",
                (query_hash, query, json.dumps(places, ensure_ascii=False), api_calls, time.time()),
            )
            self._conn.commit()

    # --- Reviews ---
    def get_reviews(self, place_id: str, ttl_seconds: float):
        with self._lock:
            row = self._conn.execute(
                "SELECT reviews, fetched_at FROM reviews_cache WHERE place_id=?",
                (place_id,),
            ).fetchone()
        if row and time.time() - row[1] <= ttl_seconds:
            return json.loads(row[0])
        return None

    def has_fresh_reviews(self, place_id: str, ttl_seconds: float) -> bool:
        return self.get_reviews(place_id, ttl_seconds) is not None

    def put_reviews(self, place_id: str, reviews: list):
        with self._lock:
            self._conn.execute(
                "INSERT OR REPLACE INTO reviews_cache VALUES (?,?,?)",
                (place_id, json.dumps(reviews, ensure_ascii=False), time.time()),
            )
            self._conn.commit()

    # --- Embeddings ---
    def get_embeddings(self, keys: list[str]) -> dict[str, list[float]]:
        result: dict[str, list[float]] = {}
        with self._lock:
            for key in keys:
                row = self._conn.execute(
                    "SELECT vector FROM embeddings_cache WHERE key=?", (key,)
                ).fetchone()
                if row:
                    result[key] = json.loads(row[0])
        return result

    def put_embeddings(self, items: dict[str, list[float]]):
        now = time.time()
        with self._lock:
            self._conn.executemany(
                "INSERT OR REPLACE INTO embeddings_cache VALUES (?,?,?)",
                [(k, json.dumps(v), now) for k, v in items.items()],
            )
            self._conn.commit()

    # --- Context checks ---
    def get_context_checks(self, keys: list[str]) -> dict[str, bool]:
        result: dict[str, bool] = {}
        with self._lock:
            for key in keys:
                row = self._conn.execute(
                    "SELECT matched FROM context_check_cache WHERE key=?", (key,)
                ).fetchone()
                if row:
                    result[key] = bool(row[0])
        return result

    def put_context_checks(self, items: dict[str, bool]):
        now = time.time()
        with self._lock:
            self._conn.executemany(
                "INSERT OR REPLACE INTO context_check_cache VALUES (?,?,?)",
                [(k, int(v), now) for k, v in items.items()],
            )
            self._conn.commit()

    # --- API usage (月間の課金対象呼び出し数) ---
    def log_api_usage(self, sku: str, calls: int):
        if calls <= 0:
            return
        with self._lock:
            self._conn.execute(
                "INSERT INTO api_usage (sku, calls, month, created_at) VALUES (?,?,?,?)",
                (sku, calls, _month_now(), time.time()),
            )
            self._conn.commit()

    def month_usage(self, sku: str) -> int:
        with self._lock:
            row = self._conn.execute(
                "SELECT COALESCE(SUM(calls),0) FROM api_usage WHERE sku=? AND month=?",
                (sku, _month_now()),
            ).fetchone()
        return int(row[0])
