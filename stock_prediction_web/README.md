# 株価予測システムの画面(stock_prediction_web)

[stock_prediction_batch](../stock_prediction_batch) の予測結果をブラウザーで見る画面。

## 主な画面

- トップ(市場の状態、日経平均)
- 買い候補・買い候補(業種分散)(予測日の期間を指定して、予測日ごとに表示)
- 銘柄の詳細(チャート、トレンドライン、予測)
- 保有銘柄(登録・売却、状態の確認、買い・現在・売りの金額、保有中の合計、メモ、売却済みのチャート、評価額と損益のグラフ)
- 検討中銘柄(買うか迷っている銘柄をメモ付きで残し、追加した日の予測と最新の予測を比べる)
- 的中率の推移・比較(銘柄別・業種別の的中率も。比較の表は Markdown でコピーできる)
- 業種の騰落(33業種 × 月の、実際の騰落率と予測の的中率。表は Markdown でコピーできる)
- 銘柄の検索、ランキング、実行履歴
- 銘柄の詳細の業績(通期・四半期の表、会社予想と修正の履歴、予想の配当利回り)

## 技術スタック

- API: Python 3.15 / FastAPI(ファストエーピーアイ)/ Uvicorn(ユーヴィコーン)
- 画面: React(リアクト)19 / TypeScript / Vite(ヴィート)/ Lightweight Charts(ライトウェイトチャーツ)・Recharts(リチャーツ)
- テスト: pytest / Vitest(ヴィテスト)

API は 1 つのプロセス・1 つのポート(8080)で、`/api/...` と画面をビルドした静的ファイルの両方を返す。
DB の接続などはバッチのコード(`const`・`common`・`core`)を読み込んで使う。

## 構成

```
stock_prediction_web/
├─ api/          API(FastAPI)。routers/ に画面ごとの部品
├─ frontend/     画面(React + TypeScript)
├─ screenshot/   画面イメージ(PNG)を撮る道具(架空の値。使い方は screenshot/README.md)
└─ tests/        API のテスト(pytest)
```

## 準備(PowerShell)

Node.js(ノードジェイエス)v24 と Python 3.15 が入っていること。

```powershell
cd 【プログラムへのパス】\stock_prediction\stock_prediction_web
py -3.15 -m venv .venv
.venv\Scripts\python -m pip install -r requirements-dev.txt
# バッチのコードを読み込めるようにする
Set-Content -Path .venv\Lib\site-packages\stock_prediction_batch.pth -Value "【プログラムへのパス】\stock_prediction\stock_prediction_batch" -Encoding ascii
cd frontend
npm ci
```

## 動かす

| すること | コマンド | URL |
| --- | --- | --- |
| 本番と同じ形 | `cd frontend` → `npm run build` → `cd ..` → `.venv\Scripts\python -m api` | http://localhost:8080/ |
| 開発 | `.venv\Scripts\python -m api --reload` と `cd frontend` → `npm run dev` | http://localhost:5173/ |

## テストと検査

| 対象 | コマンド |
| --- | --- |
| API | `.venv\Scripts\python -m pytest --cov`、`ruff check .`、`ruff format --check .`、`mypy` |
| 画面 | `cd frontend` → `npm run coverage`、`npm run lint`、`npm run typecheck` |
