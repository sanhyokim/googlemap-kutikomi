"""LLMによる文脈チェック (F-5)。

- 検索ワードの示す事象を「実際に肯定的に指摘している」文だけを該当とする
  (否定文「全然けむくない」や無関係な文脈は非該当)
- 最安クラスのモデル(既定: claude-haiku-4-5)、複数文を1リクエストにまとめてバッチ判定
- 判定結果は (モデル, 検索ワード, 文) のハッシュをキーに永続化 (F-10)
"""
from __future__ import annotations

import hashlib
import json

import anthropic

from .db import Database

BATCH_SIZE = 40

RESULT_SCHEMA = {
    "type": "object",
    "properties": {
        "results": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "id": {"type": "integer"},
                    "match": {"type": "boolean"},
                },
                "required": ["id", "match"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["results"],
    "additionalProperties": False,
}

SYSTEM_PROMPT = (
    "あなたは口コミ分析の判定器です。与えられた検索ワードについて、"
    "各文がその事象を実際に肯定的に指摘しているかを判定します。"
    "否定している文(例: 検索ワード「煙の問題」に対し「全然けむくなかった」)、"
    "無関係な文脈、事象が起きていないことを示す文はすべて false としてください。"
    "指定されたJSON形式のみで回答してください。"
)


class ContextCheckError(Exception):
    """日本語メッセージ付きの文脈チェックエラー。"""


def check_cache_key(model: str, keyword: str, sentence: str) -> str:
    return hashlib.sha256(f"{model}\x00{keyword}\x00{sentence}".encode()).hexdigest()


class ContextChecker:
    def __init__(self, api_key: str, model: str, db: Database, batch_size: int = BATCH_SIZE):
        self._client = anthropic.Anthropic(api_key=api_key) if api_key else anthropic.Anthropic()
        self.model = model
        self._db = db
        self._batch_size = batch_size
        self.llm_checked = 0   # 実際にLLMで判定した文数
        self.cache_hits = 0

    def check(self, keyword: str, sentences: list[str]) -> dict[str, bool]:
        """文 -> 該当か の辞書を返す。キャッシュ済みはLLMを呼ばない。"""
        unique = list(dict.fromkeys(sentences))
        keys = {s: check_cache_key(self.model, keyword, s) for s in unique}
        cached = self._db.get_context_checks(list(keys.values()))
        result: dict[str, bool] = {}
        misses: list[str] = []
        for s in unique:
            if keys[s] in cached:
                result[s] = cached[keys[s]]
                self.cache_hits += 1
            else:
                misses.append(s)

        for i in range(0, len(misses), self._batch_size):
            batch = misses[i : i + self._batch_size]
            verdicts = self._judge_batch(keyword, batch)
            self._db.put_context_checks({keys[s]: v for s, v in zip(batch, verdicts)})
            result.update(dict(zip(batch, verdicts)))
            self.llm_checked += len(batch)
        return result

    def _judge_batch(self, keyword: str, batch: list[str]) -> list[bool]:
        numbered = "\n".join(f"{i}: {s}" for i, s in enumerate(batch))
        user_prompt = (
            f"検索ワード:「{keyword}」\n\n"
            "以下の各文について、この検索ワードの示す事象を実際に肯定的に指摘しているか判定し、"
            'JSON {"results": [{"id": 文番号, "match": true/false}, ...]} で全文分を返してください。\n\n'
            f"文一覧:\n{numbered}"
        )
        try:
            response = self._client.messages.create(
                model=self.model,
                max_tokens=4096,
                system=SYSTEM_PROMPT,
                output_config={"format": {"type": "json_schema", "schema": RESULT_SCHEMA}},
                messages=[{"role": "user", "content": user_prompt}],
            )
        except anthropic.RateLimitError as e:
            raise ContextCheckError("文脈チェックAPIのレート制限に達しました。しばらく待って再実行してください。") from e
        except anthropic.APIStatusError as e:
            raise ContextCheckError(f"文脈チェックAPIエラー (HTTP {e.status_code}): {e.message}") from e
        except anthropic.APIConnectionError as e:
            raise ContextCheckError(f"文脈チェックAPIへの接続に失敗しました: {e}") from e

        text = next((b.text for b in response.content if b.type == "text"), "")
        return self._parse_verdicts(text, len(batch))

    @staticmethod
    def _parse_verdicts(text: str, batch_len: int) -> list[bool]:
        try:
            data = json.loads(text)
        except json.JSONDecodeError as e:
            raise ContextCheckError(f"文脈チェック結果のJSON解析に失敗しました: {e}") from e
        verdicts = [False] * batch_len
        for item in data.get("results", []):
            idx = item.get("id")
            if isinstance(idx, int) and 0 <= idx < batch_len:
                verdicts[idx] = bool(item.get("match"))
        return verdicts
