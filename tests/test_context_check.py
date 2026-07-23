"""文脈チェックのテスト。

- パース処理はネットワークなしで検証
- 実LLM(Claude Haiku)での否定文判定は ANTHROPIC_API_KEY がある場合のみ実行
"""
import os

import pytest

from app.context_check import ContextChecker


def test_parse_verdicts():
    text = '{"results": [{"id": 0, "match": true}, {"id": 1, "match": false}]}'
    assert ContextChecker._parse_verdicts(text, 2) == [True, False]


def test_parse_verdicts_missing_ids_default_false():
    text = '{"results": [{"id": 1, "match": true}]}'
    assert ContextChecker._parse_verdicts(text, 3) == [False, True, False]


@pytest.mark.skipif(not os.getenv("ANTHROPIC_API_KEY"), reason="ANTHROPIC_API_KEY 未設定")
def test_real_llm_negation(tmp_path):
    """受け入れ基準3の実機確認: 否定表現が実LLMで非該当と判定される。"""
    from app.db import Database

    db = Database(str(tmp_path / "llm.db"))
    checker = ContextChecker(os.environ["ANTHROPIC_API_KEY"], os.getenv("LLM_MODEL", "claude-haiku-4-5"), db)
    result = checker.check("煙の問題", [
        "店内がとてもけむくて服に匂いがついた。",
        "換気がしっかりしていて全然けむくなかった。",
    ])
    assert result["店内がとてもけむくて服に匂いがついた。"] is True
    assert result["換気がしっかりしていて全然けむくなかった。"] is False
