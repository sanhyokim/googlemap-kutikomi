# Google口コミ・ワード類似度分析WEBアプリ(Phase 1)

指定した地域×業種の店舗をGoogle上で検索し、各店舗の口コミの中から、入力した抽象的な検索ワード
(例:「煙の問題」)と**意味的に近い表現**(例:「けむい」「店内真っ白」)を自動検出して
店舗をリスト化する、個人利用のローカルWEBアプリです。

## 技術スタックと選定理由

| 要素 | 採用 | 理由 |
|---|---|---|
| バックエンド | Python + FastAPI + SQLite | 軽量・単一ユーザー・ローカル実行に十分。デプロイ不要 |
| フロントエンド | 素朴なHTML + Vanilla JS 1ファイル | ビルド工程なし。スライダー再フィルタはクライアント側のみで完結 |
| 店舗検索・口コミ | Google Places API (New) 公式ルート | Phase 1要件。口コミは最大5件/店舗 |
| エンベディング | OpenAI `text-embedding-3-small`($0.02/100万トークン) | 最安クラス。`.env` でモデル変更可 (C-4) |
| 文脈チェックLLM | Anthropic `claude-haiku-4-5`($1/100万入力トークン) | 最安クラスのClaude。`.env` でモデル変更可 (C-4) |

## セットアップ

```bash
pip install -r requirements.txt
cp .env.example .env   # 各APIキーを設定
uvicorn app.main:app --port 8000
# ブラウザで http://localhost:8000 を開く
```

必要なAPIキー(すべて `.env` で管理。コードへのハードコード禁止):

- `GOOGLE_MAPS_API_KEY` — Google Cloud で **Places API (New)** を有効化したキー
- `OPENAI_API_KEY` — エンベディング用
- `ANTHROPIC_API_KEY` — 文脈チェック用

## 使い方

1. 地域・業種・検索ワード・取得店舗数上限(既定50、最大は `MAX_PLACES`)を入力
2. **実行前コスト確認**画面で、予定API呼び出し数・キャッシュによる省略数・概算費用(円)・
   無料枠内に収まる見込みかを確認し、「承認して実行」を押した場合のみAPIが呼ばれます
3. 結果リストで類似度閾値スライダー(50〜95%、初期70%)を動かすと表示が即時に再フィルタ
   されます(**API・エンベディング・LLMの再呼び出しは一切発生しません**)
4. 店舗行をクリックすると該当口コミが展開され、該当した文がハイライト+類似度%付きで表示されます

同一条件での再検索は、Text Search・Place Details・エンベディング・LLM判定のすべてが
キャッシュ(SQLite、口コミは既定30日 `CACHE_TTL_DAYS`)から返るため、原則コストゼロです。

## コスト管理(C-5: 必ず実施すること)

課金の支配要因は **Google Places API** です。以下をGoogle Cloud側で設定してください。

### 1. APIキーの制限(API単位)

1. [Google Cloud Console → APIとサービス → 認証情報](https://console.cloud.google.com/apis/credentials) でキーを選択
2. 「APIの制限」→「キーを制限」→ **Places API (New)** のみを許可
3. 「アプリケーションの制限」は、ローカル利用なら「IPアドレス」で自宅の固定IP、または「なし」
   (キーを絶対に公開しないこと。`.env` はコミット対象外です)

### 2. クォータ設定(1日あたり呼び出し上限)— 最重要

アラートは使用を止めないため、**クォータでの上限設定を主とします**。

1. [APIとサービス → Places API (New) → 割り当てとシステム上限](https://console.cloud.google.com/apis/api/places.googleapis.com/quotas)
2. 「Requests per day」等の割り当てを編集し、上限を設定
   - 推奨: **1日 500リクエスト**(100店舗検索 ≒ 105リクエストの約5回分)
3. これにより誤操作・暴走時でも課金が物理的に頭打ちになります

### 3. 予算アラート(補助)

1. [お支払い → 予算とアラート](https://console.cloud.google.com/billing/budgets) → 「予算を作成」
2. 対象プロジェクトを選び、月額予算(例: 1,000円)を設定
3. しきい値 50% / 90% / 100% でメール通知
4. **注意: アラートは通知のみで使用を止めません。**上限制御はクォータ(上記2)が担います

OpenAI / Anthropic 側も、各ダッシュボードで月額上限(Usage limits)の設定を推奨します
(本アプリの規模では合計数円〜数十円程度です)。

## コスト内訳表(C-7: 店舗100件を1回検索した場合の理論値)

前提: 100店舗、口コミ5件/店舗、1口コミ平均5文(≒2,500文、1文平均30トークン)、
料金は2026年7月時点の公式価格(1ドル155円換算)。

| 項目 | SKU/モデル | 単価 | 使用量 | 定価コスト | 月間無料枠 | 無料枠内なら |
|---|---|---|---|---|---|---|
| 店舗検索 | Text Search Pro | $32/1,000リクエスト | 5リクエスト(20件×5ページ) | $0.16 (約25円) | 5,000回/月 | **$0** |
| 口コミ取得 | Place Details Enterprise(reviewsフィールド) | $20/1,000リクエスト | 100リクエスト | $2.00 (約310円) | 1,000回/月 | **$0** |
| エンベディング | text-embedding-3-small | $0.02/100万トークン | 約7.5万トークン(2,500文+検索ワード1回) | $0.0015 (約0.2円) | なし | $0.0015 |
| LLM文脈チェック | claude-haiku-4-5 | 入力$1/出力$5 per 100万トークン | 入力約1.5万+出力約0.5万トークン(300文上限をバッチ判定) | 約$0.04 (約6円) | なし | 約$0.04 |
| **合計** | | | | **約$2.20(約341円)** | | **約$0.04(約6円)** |

- 支配的コストはPlaces APIで、**月1〜数回の単発利用なら無料枠内に収まり、実質コストは数円**です
- 同一条件の2回目以降はキャッシュにより**ほぼ0円**
- 実行前のコスト確認画面には、本アプリ経由の当月使用量と無料枠(Text Search 5,000回/
  Place Details 1,000回)に基づく「無料枠内に収まる見込みか」が表示されます

> **公式料金の確認結果(C-6)**: 指示書の目安「reviews含むPlace Detailsは$20前後/1,000件」は
> 現行の Place Details Enterprise SKU($20/1,000件・無料枠1,000回/月)と一致。
> Text Search は displayName/formattedAddress を要求するため Pro SKU($32/1,000件・
> 無料枠5,000回/月)が適用されます。料金は `.env` の `PRICE_*` / `FREE_TIER_*` で更新可能です。

## コスト最小化の実装ポイント

- **フィールドマスク厳守 (C-1)**: Text Search は `places.id,places.displayName,places.formattedAddress`
  のみ、Place Details は `id,reviews` のみ。「念のため」のフィールドは一切追加していません
- **店舗数上限 (C-2)**: 画面の上限入力 + `MAX_PLACES`(既定100)の二重制御
- **キャッシュ必須 (C-3)**: place_id単位の口コミ(TTL 30日)、テキストハッシュ単位の
  エンベディング・文脈チェック結果、検索クエリ単位のText Search結果をSQLiteに永続化
- **LLM呼び出しの抑制**: 類似度50%以上の文のみ判定対象、1回の検索あたり `MAX_LLM_CHECKS`
  (既定300文)を上限に類似度の高い順で判定、複数文を1リクエストにバッチ

## アーキテクチャと Phase 2 への差し替え

```
app/
  main.py            # FastAPI エンドポイント (/, /api/config, /api/estimate, /api/search)
  analysis.py        # 文分割・類似度計算・検索オーケストレーション
  cost.py            # 実行前コスト試算(API呼び出しなし)
  google_places.py   # Text Search クライアント
  review_provider.py # ★ ReviewProvider 抽象化レイヤー
  embeddings.py      # エンベディング + キャッシュ
  context_check.py   # LLM文脈チェック(バッチ) + キャッシュ
  db.py              # SQLite キャッシュ/使用量記録
  static/index.html  # フロントエンド(日本語UI)
```

口コミ取得は `app/review_provider.py` の `ReviewProvider` インターフェース
(`get_reviews(place_ids) -> {place_id: [{"text", "published_at"}]}`)のみに依存しています。
Phase 2 で全件取得に切り替える場合は、`OutscraperReviewProvider(ReviewProvider)` を実装し、
`app/main.py` の `_build_services()` で `GooglePlacesReviewProvider` と差し替えるだけです
(キャッシュラッパー `CachedReviewProvider` はそのまま流用できます)。

## 類似度%の定義

コサイン類似度(-1〜1)を `(cos+1)/2×100` で 0〜100% に正規化した値です。
スライダー範囲(50〜95%・初期値70%)が実用的な分布になるようにこの写像を採用しています。
「該当」は **類似度が閾値以上、かつLLM文脈チェックで肯定的指摘と判定された文** を指します
(文脈チェックは初回実行時に類似度50%以上の全候補へ実施済みのため、スライダー操作は
保存済みデータの再フィルタのみで完結します)。

## テスト

```bash
python -m pytest tests/ -q
```

- 文分割・類似度換算・該当検出(受け入れ基準2)
- 否定表現「全然けむくない」の除外(受け入れ基準3)— フェイクLLMによる配管テスト。
  `ANTHROPIC_API_KEY` を設定して実行すると、実際の Claude Haiku での否定判定テスト
  (`tests/test_context_check.py::test_real_llm_negation`)も走ります
- 2回目検索でPlaces API呼び出しが発生しないこと(受け入れ基準5)
- コスト試算がAPIを呼ばず、無料枠判定を含むこと(受け入れ基準6の前提)
