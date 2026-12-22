#!/usr/bin/env python3
"""
撿漏吧 (Deals Radar) — 自動抓取真實資料並輸出靜態 JSON。

資料來源（免 API Key）：
  A. GamerPower API  — PC 限免遊戲 / 序號
  B. GitHub Search API — 高星、MIT、多年未更新的開源工具（可撿來改的資產）
  C. MANUAL_DEALS    — 站長手動補的台灣優惠券 / 私心推薦（置頂）

輸出：public/data/deals.json
  { "updated_at": "<ISO8601>", "items": [ {...}, ... ] }
每個 item 固定欄位（前端與未來 Flutter App 共用同一份 schema）：
  id, title, category, original_price, deal_price, code, url,
  expire_text, source_note, pinned, image
category ∈ game_code | dev_tool | coupon | app_free

錯誤處理：任一來源失敗不 crash；該來源改用上次 deals.json 裡的舊資料，
其他來源照常更新。全部失敗且無舊資料時，只輸出 MANUAL_DEALS。
"""
from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent.parent
OUTPUT = ROOT / "public" / "data" / "deals.json"

GAMERPOWER_URL = (
    "https://www.gamerpower.com/api/giveaways"
    "?platform=pc&type=game&sort-by=popularity"
)
GITHUB_URL = (
    "https://api.github.com/search/repositories"
    "?q=stars:>500+pushed:<2024-06-01+archived:false+license:mit"
    "&sort=stars&order=desc&per_page=8"
)
HEADERS = {
    "User-Agent": "DealsRadar/1.0 (+https://deals.mingtung.com)",
    "Accept": "application/json",
}
TIMEOUT = 20

# ---------------------------------------------------------------------------
# 站長手動清單：隨時在這裡補序號 / 自己的推廣連結，改完重跑本腳本即可。
# code 沒有就填 None；pinned=True 會置頂並顯示「站長私心推薦」。
# ---------------------------------------------------------------------------
MANUAL_DEALS: list[dict] = [
    {
        "id": "manual-shopee-coupon-example",
        "title": "蝦皮隱藏折扣碼（範例，換成當期真碼）",
        "category": "coupon",
        "original_price": None,
        "deal_price": "折扣碼",
        "code": "EXAMPLE2026",
        "url": "https://shopee.tw/",
        "expire_text": "數量有限，領完為止",
        "source_note": "結帳前先貼碼再比價；範例碼請換成你談到／找到的當期真碼再公開。",
        "pinned": False,
        "image": None,
    },
    {
        "id": "manual-pinned-beigou",
        "title": "貝伊果屋站長私心推薦（換成你的 App／課程連結）",
        "category": "app_free",
        "original_price": None,
        "deal_price": "站長推薦",
        "code": None,
        "url": "https://www.threads.net/@beigou0427",
        "expire_text": "長期置頂",
        "source_note": "每天在 Threads 分享沒路用的冷知識，限免與序號整理在這裡一次刷完。",
        "pinned": True,
        "image": None,
    },
]


def _item(**kw) -> dict:
    """統一 schema，缺的欄位補預設值，避免前端／App 要判 undefined。"""
    base = {
        "id": "",
        "title": "",
        "category": "coupon",
        "original_price": None,
        "deal_price": None,
        "code": None,
        "url": "",
        "expire_text": "",
        "source_note": "",
        "pinned": False,
        "image": None,
    }
    base.update(kw)
    return base


def fetch_gamerpower() -> list[dict]:
    resp = requests.get(GAMERPOWER_URL, headers=HEADERS, timeout=TIMEOUT)
    resp.raise_for_status()
    data = resp.json()
    if not isinstance(data, list):
        raise ValueError(f"GamerPower 回傳非陣列: {str(data)[:200]}")

    items = []
    for g in data[:10]:
        worth = (g.get("worth") or "").strip()
        end = (g.get("end_date") or "").strip()
        expire = "限時領取，領完／到期為止" if end in ("", "N/A") else f"截止：{end}"
        platforms = (g.get("platforms") or "PC").strip()
        items.append(
            _item(
                id=f"gamerpower-{g.get('id')}",
                title=(g.get("title") or "限免遊戲").strip(),
                category="game_code",
                original_price=worth if worth and worth != "N/A" else None,
                deal_price="免費",
                code=None,
                url=g.get("open_giveaway_url") or g.get("gamerpower_url") or "",
                expire_text=expire,
                source_note=f"{platforms} 限免，點進去照步驟領取入庫，領了就是你的。",
                pinned=False,
                image=g.get("image") or g.get("thumbnail") or None,
            )
        )
    return items


def fetch_github() -> list[dict]:
    resp = requests.get(
        GITHUB_URL,
        headers={**HEADERS, "Accept": "application/vnd.github+json"},
        timeout=TIMEOUT,
    )
    resp.raise_for_status()
    repos = resp.json().get("items", [])

    items = []
    for r in repos[:8]:
        stars = r.get("stargazers_count") or 0
        pushed = (r.get("pushed_at") or "")[:10]
        lang = r.get("language") or "多語言"
        desc = (r.get("description") or "").strip()
        items.append(
            _item(
                id=f"github-{r.get('id')}",
                title=r.get("full_name") or r.get("name") or "開源工具",
                category="dev_tool",
                original_price=None,
                deal_price="免費開源",
                code=None,
                url=r.get("html_url") or "",
                expire_text=f"最後更新 {pushed}，MIT 授權可商用改造",
                source_note=(
                    f"★ {stars:,} · {lang}。{desc} "
                    "多年未更新但授權乾淨，適合撿來改版上架或當產品底座。"
                ).strip(),
                pinned=False,
                image=(r.get("owner") or {}).get("avatar_url") or None,
            )
        )
    return items


def load_previous(category: str) -> list[dict]:
    """來源失敗時，從上次的 deals.json 撈同分類舊資料頂著，不讓頁面開天窗。"""
    try:
        old = json.loads(OUTPUT.read_text(encoding="utf-8"))
        return [i for i in old.get("items", []) if i.get("category") == category]
    except Exception:
        return []


def main() -> int:
    sources = [
        ("GamerPower 遊戲限免", fetch_gamerpower, "game_code"),
        ("GitHub 開發者撿漏", fetch_github, "dev_tool"),
    ]
    items: list[dict] = [_item(**d) for d in MANUAL_DEALS]

    for name, fn, category in sources:
        try:
            got = fn()
            print(f"[ok] {name}: {len(got)} 筆")
            items.extend(got)
        except Exception as exc:  # noqa: BLE001 — 任一來源失敗都不能 crash
            old = load_previous(category)
            print(f"[warn] {name} 失敗（{exc}），保留舊資料 {len(old)} 筆",
                  file=sys.stderr)
            items.extend(old)

    # 去重（同 id 只留第一筆，MANUAL 優先）＋ 置頂排最前，其餘維持來源順序
    seen: set[str] = set()
    deduped = []
    for it in items:
        if it["id"] in seen:
            continue
        seen.add(it["id"])
        deduped.append(it)
    deduped.sort(key=lambda i: not i.get("pinned"))

    payload = {
        "updated_at": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
        "items": deduped,
    }
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    counts: dict[str, int] = {}
    for it in deduped:
        counts[it["category"]] = counts.get(it["category"], 0) + 1
    print(f"[done] 已寫入 {OUTPUT}，共 {len(deduped)} 筆 {counts}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
