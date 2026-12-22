#!/usr/bin/env python3
"""
撿漏吧 (Deals Radar) — IsThereAnyDeal (ITAD) 遊戲慈善包／跨 30 店史低模組（待 Key 掛載）。

安全與狀態說明：
  - API Key 僅從環境變數 ITAD_API_KEY 或本機 ~/.config/deals-radar/itad.env（chmod 600）讀取。
  - 尚未申請免費 API Key 時，自動輸出 [skip-待Key] 並回傳 []，不阻斷整體排程、不造假資料。
  - 申請入口：https://isthereanydeal.com/apps/my/
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import requests

ITAD_ENV_FILE = Path.home() / ".config" / "deals-radar" / "itad.env"
ITAD_DEALS_URL = "https://api.isthereanydeal.com/deals/v2"
UA = "DealsRadar/1.0 (deals.mintung.com; contact via Threads @beigou0427)"
TIMEOUT = 20


def load_itad_api_key(env_file: Path = ITAD_ENV_FILE) -> str:
    key = os.environ.get("ITAD_API_KEY", "").strip()
    if key:
        return key
    if env_file.exists():
        for raw_line in env_file.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            if k.strip() == "ITAD_API_KEY":
                return v.strip().strip('"').strip("'")
    return ""


def fetch_itad_deals(limit: int = 6) -> list[dict[str, Any]]:
    api_key = load_itad_api_key()
    if not api_key:
        print("[skip-待Key] ITAD_API_KEY 尚未設定，跳過 IsThereAnyDeal（不影響其餘來源）")
        return []
    resp = requests.get(
        ITAD_DEALS_URL,
        headers={"User-Agent": UA, "Accept": "application/json"},
        params={"key": api_key, "country": "TW", "limit": limit, "sort": "-cut"},
        timeout=TIMEOUT,
    )
    resp.raise_for_status()
    payload = resp.json()
    rows = payload.get("list") if isinstance(payload, dict) else []
    items: list[dict[str, Any]] = []
    for row in rows[:limit]:
        title = str(row.get("title") or "").strip()
        deal = row.get("deal") or {}
        url = str(deal.get("url") or "").strip()
        price = (deal.get("price") or {}).get("amount")
        regular = (deal.get("regular") or {}).get("amount")
        cut = deal.get("cut")
        ccy = (deal.get("price") or {}).get("currency") or "TWD"
        if not title or not url:
            continue
        is_free = isinstance(price, (int, float)) and price == 0
        items.append(
            {
                "id": f"itad-{row.get('id')}",
                "title": title[:120],
                "category": "game_code",
                "original_price": f"{ccy} {regular:g}" if isinstance(regular, (int, float)) and regular > 0 else None,
                "deal_price": "免費" if is_free else f"{ccy} {price:g}",
                "code": None,
                "url": url,
                "expire_text": "IsThereAnyDeal 跨店即時折扣（點擊確認商店）",
                "source_note": f"IsThereAnyDeal 授權商店比價（-{cut}%），非灰色序號站。" if cut else "IsThereAnyDeal 授權商店比價。",
                "pinned": False,
                "image": ((row.get("assets") or {}).get("banner145")) or None,
                "action_type": "direct_link",
                "filter_pass": "IsThereAnyDeal 授權商店 API",
            }
        )
    return items


if __name__ == "__main__":
    got = fetch_itad_deals()
    print(f"[done] ITAD: {len(got)} 筆")
