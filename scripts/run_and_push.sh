#!/usr/bin/env bash
# 撿漏吧：MacBook 一鍵抓取 → 有變更才 commit + push（Cloudflare Pages / GitHub Pages 自動重新部署）
set -euo pipefail

# 切換到專案根目錄（腳本所在目錄的上一層），從哪裡執行都可以
cd "$(dirname "$0")/.."

echo "==> [$(date '+%Y-%m-%d %H:%M:%S')] 抓取最新 deals…"
python3 scripts/fetch_deals.py

if git diff --quiet -- public/data/deals.json && [ -z "$(git status --porcelain -- public/data/deals.json)" ]; then
  echo "==> deals.json 無變更，不 commit、不 push。"
  exit 0
fi

echo "==> deals.json 有變更，commit 並 push…"
git add public/data/deals.json
git commit -m "chore: update deals [auto]"
git push
echo "==> 完成，託管平台會自動重新部署。"
