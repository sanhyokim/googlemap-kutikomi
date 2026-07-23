"""エンベディング計算 (F-4)。

- 最安クラスのモデル (既定: OpenAI text-embedding-3-small, $0.02/100万トークン)
- テキストのハッシュをキーにSQLiteへ永続化し再計算を避ける (F-10 / C-3)
"""
from __future__ import annotations

import hashlib

import requests

from .db import Database

OPENAI_EMBEDDINGS_URL = "https://api.openai.com/v1/embeddings"
BATCH_SIZE = 100


class EmbeddingError(Exception):
    """日本語メッセージ付きのエンベディングエラー。"""


def embedding_cache_key(model: str, text: str) -> str:
    return hashlib.sha256(f"{model}\x00{text}".encode()).hexdigest()


class EmbeddingClient:
    def __init__(self, api_key: str, model: str, db: Database, timeout: float = 60.0):
        self._api_key = api_key
        self.model = model
        self._db = db
        self._timeout = timeout
        self.api_texts = 0   # 実際にAPIへ送ったテキスト数
        self.cache_hits = 0

    def embed(self, texts: list[str]) -> dict[str, list[float]]:
        """テキスト -> ベクトル の辞書を返す。キャッシュ済みはAPIを呼ばない。"""
        unique = list(dict.fromkeys(texts))
        keys = {t: embedding_cache_key(self.model, t) for t in unique}
        cached = self._db.get_embeddings(list(keys.values()))
        result: dict[str, list[float]] = {}
        misses: list[str] = []
        for t in unique:
            if keys[t] in cached:
                result[t] = cached[keys[t]]
                self.cache_hits += 1
            else:
                misses.append(t)

        for i in range(0, len(misses), BATCH_SIZE):
            batch = misses[i : i + BATCH_SIZE]
            vectors = self._call_api(batch)
            self._db.put_embeddings({keys[t]: v for t, v in zip(batch, vectors)})
            result.update(dict(zip(batch, vectors)))
            self.api_texts += len(batch)
        return result

    def _call_api(self, batch: list[str]) -> list[list[float]]:
        try:
            resp = requests.post(
                OPENAI_EMBEDDINGS_URL,
                headers={"Authorization": f"Bearer {self._api_key}"},
                json={"model": self.model, "input": batch},
                timeout=self._timeout,
            )
        except requests.RequestException as e:
            raise EmbeddingError(f"エンベディングAPIへの接続に失敗しました: {e}") from e
        if resp.status_code == 429:
            raise EmbeddingError("エンベディングAPIのレート制限に達しました。しばらく待って再実行してください。")
        if resp.status_code != 200:
            raise EmbeddingError(
                f"エンベディングAPIエラー (HTTP {resp.status_code}): {resp.text[:300]}"
            )
        data = resp.json()["data"]
        # index順を保証して返す
        data.sort(key=lambda d: d["index"])
        return [d["embedding"] for d in data]
