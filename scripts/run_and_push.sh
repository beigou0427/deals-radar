#!/usr/bin/env bash
# 撿漏吧：MacBook 一鍵抓取 → 累積機票價格歷史 → rebase 同步後有變更才 commit + push（Cloudflare Pages 自動重新部署）
set -euo pipefail

# 切換到專案根目錄（腳本所在目錄的上一層），從哪裡執行都可以
cd "$(dirname "$0")/.."

echo "==> [$(date '+%Y-%m-%d %H:%M:%S')] 先同步遠端避免與 GitHub Actions 衝突…"
git pull --rebase --autostash origin main || echo "==> [warn] pull --rebase 暫時失敗，續跑本地抓取。"

echo "==> [$(date '+%Y-%m-%d %H:%M:%S')] 累積機票價格歷史（保留於 data/flight_history.jsonl，6 小時冷卻避免每小時重複打 API）…"
python3 scripts/fetch_flights.py --min-interval-hours 6 || echo "==> [warn] 機票歷史抓取失敗，略過不中斷主流程。"

echo "==> [$(date '+%Y-%m-%d %H:%M:%S')] 抓取最新 deals（含 PChome 歷史價雷達與遊戲序號區）…"
python3 scripts/fetch_deals.py

if git diff --quiet -- public/data/deals.json public/data/categories.json public/data/oil_price.json public/data/price_compare_watchlist.json public/data/pchome_history_summary.json public/data/flights_summary.json public/data/flights_monthly.json data/flight_history.jsonl data/pchome_price_history.jsonl public/og-image.png public/og.png index.html \
  && [ -z "$(git status --porcelain -- public/data/deals.json public/data/categories.json public/data/oil_price.json public/data/price_compare_watchlist.json public/data/pchome_history_summary.json public/data/flights_summary.json public/data/flights_monthly.json data/flight_history.jsonl data/pchome_price_history.jsonl public/og-image.png public/og.png index.html)" ]; then
  echo "==> 資料檔無變更，不 commit、不 push。"
  exit 0
fi

echo "==> 資料有變更，commit 並 rebase-safe push…"
git add public/data/deals.json public/data/categories.json public/data/oil_price.json public/data/price_compare_watchlist.json public/data/pchome_history_summary.json public/data/flights_summary.json public/data/flights_monthly.json data/flight_history.jsonl data/pchome_price_history.jsonl public/og-image.png public/og.png index.html
git commit -m "chore: update deals and flight history [auto]"
for i in 1 2 3; do
  if git pull --rebase origin main && git push origin main; then
    echo "==> 完成，託管平台會自動重新部署。"
    exit 0
  fi
  echo "==> [warn] push 衝突，第 $i 次重試…"
  sleep 2
done
echo "==> [error] 連續 3 次 push 失敗，請手動檢查。"
exit 1
