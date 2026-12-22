#!/usr/bin/env bash
# 撿漏吧：MacBook 一鍵抓取 → 累積本機機票價格歷史 → 有變更才 commit + push（Cloudflare Pages 自動重新部署）
set -euo pipefail

# 切換到專案根目錄（腳本所在目錄的上一層），從哪裡執行都可以
cd "$(dirname "$0")/.."

echo "==> [$(date '+%Y-%m-%d %H:%M:%S')] 累積機票價格歷史（本機 jsonl 不進 git）…"
python3 scripts/fetch_flights.py || echo "==> [warn] 機票歷史抓取失敗，略過不中斷主流程。"

echo "==> [$(date '+%Y-%m-%d %H:%M:%S')] 抓取最新 deals（含反向旅遊雷達天氣排行）…"
python3 scripts/fetch_deals.py

if git diff --quiet -- public/data/deals.json public/data/flights_summary.json \
  && [ -z "$(git status --porcelain -- public/data/deals.json public/data/flights_summary.json)" ]; then
  echo "==> deals.json 與 flights_summary.json 無變更，不 commit、不 push。"
  exit 0
fi

echo "==> 資料有變更，commit 並 push…"
git add public/data/deals.json public/data/flights_summary.json
git commit -m "chore: update deals and flight summary [auto]"
git push
echo "==> 完成，託管平台會自動重新部署。"
