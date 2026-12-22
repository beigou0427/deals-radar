#!/usr/bin/env python3
"""
撿漏吧 (Deals Radar) — 政府補助／雲端免費額度／線上競賽獎金抓取模組。

來源（免 API Key、公開官方頁或 JSON API、實測確認才收錄、查不到不造假）：
  1. 官方補助與雲端免費額度（上限 3 筆）：
     - 臺北市產業發展獎勵補助（創業補助）— industry-incentive.taipei/about/3
     - Google Cloud 新戶免費試用額度 — cloud.google.com/free
     - AWS 新戶免費額度 / 新創 Activate Founders — aws.amazon.com/free/ & startups/credits
  2. Devpost 公開線上黑客松 JSON API（上限 3 筆）：
     - 僅篩 open、online、總獎金 ≥ US$25,000，依截止日優先排序。

歸入 category = "grant"（🎓 補助額度），前端歸「🎁 免費拿」區。
"""
from __future__ import annotations

import re
import time

import requests

UA = "DealsRadar/1.0 (deals.mintung.com; contact via Threads @beigou0427)"
TIMEOUT = 20
DEVPOST_API_URL = (
    "https://devpost.com/api/hackathons"
    "?status[]=open&challenge_type[]=online&order_by=prize-amount"
)


def _get(url: str, accept: str) -> requests.Response:
    last_exc: Exception | None = None
    for attempt in range(3):
        try:
            resp = requests.get(
                url, headers={"User-Agent": UA, "Accept": accept}, timeout=TIMEOUT
            )
            resp.raise_for_status()
            return resp
        except Exception as exc:  # noqa: BLE001
            last_exc = exc
            if attempt < 2:
                time.sleep(2 * (attempt + 1))
    raise last_exc  # type: ignore[misc]


def fetch_official_grants(limit: int = 3) -> list[dict]:
    """逐頁實測官方公告頁（HTTP 200 且關鍵金額字樣存在才納入，查不到即跳過不造假）。"""
    specs = [
        {
            "id": "grant-official-taipei-siti",
            "title": "臺北市產業發展獎勵補助：創業補助（每案最高 NT$100 萬）",
            "url": "https://www.industry-incentive.taipei/about/3",
            "verify_re": r"100\s*萬元",
            "deal_price": "最高 NT$100 萬",
            "expire_text": "常年受理（隨到隨審，以官方公告為準）",
            "threshold": "新設立 1 年內之臺北市公司或商業（以總經費 50% 為上限）",
            "source_note": "臺北市產業局官方創業補助計畫，免申請費；詳細審查與應備文件請見官方頁面。",
            "filter_pass": "官方頁面實測 HTTP 200 確認金額「100萬元」· 常年受理",
        },
        {
            "id": "grant-official-gcp-free",
            "title": "Google Cloud 新戶免費試用額度（US$300＋Always Free）",
            "url": "https://cloud.google.com/free",
            "verify_re": r"\$300",
            "deal_price": "免費 US$300",
            "expire_text": "常態開放（註冊後 90 天內使用）",
            "threshold": "新註冊 Google Cloud 帳號免公司登記（含永久免費層方案）",
            "source_note": "適合個人開發者、學生與側專案試跑雲端服務與 AI API；需綁卡驗證但試用期不自動扣款。",
            "filter_pass": "Google Cloud 官方頁實測 HTTP 200 確認「$300」· 免公司登記低門檻",
        },
        {
            "id": "grant-official-aws-free",
            "title": "AWS 新戶免費額度／Activate 新創額度",
            "url": "https://aws.amazon.com/free/",
            "verify_re": r"\$100|\$200",
            "deal_price": "免費 US$100–200",
            "expire_text": "常態開放（依官方新戶方案為準）",
            "threshold": "一般新戶免公司登記可領新戶額度；未滿 10 年自籌新創另可申 Activate Founders（最高 US$1,000）",
            "source_note": "AWS 官方免費層與新創抵用金方案（https://aws.amazon.com/startups/credits），實測公開頁確認有效。",
            "filter_pass": "AWS 官方頁實測 HTTP 200 確認「$100 / $200」· 低門檻免公司登記",
        },
    ]

    items: list[dict] = []
    for s in specs:
        try:
            resp = _get(s["url"], "text/html,application/xhtml+xml")
            if not re.search(s["verify_re"], resp.text):
                continue
        except Exception:  # noqa: BLE001 — 驗證不到就不收錄，絕不造假
            continue

        items.append(
            {
                "id": s["id"],
                "title": s["title"],
                "category": "grant",
                "original_price": None,
                "deal_price": s["deal_price"],
                "code": None,
                "url": s["url"],
                "expire_text": s["expire_text"],
                "source_note": s["source_note"],
                "pinned": False,
                "image": None,
                "baseline_note": f"額度 {s['deal_price']}｜門檻：{s['threshold']}｜{s['expire_text']}",
                "filter_pass": s["filter_pass"],
            }
        )
        if len(items) >= limit:
            break
    return items


def _urgency_rank(time_left: str) -> tuple[int, int]:
    """將 'about 14 hours left' / '5 days left' / 'about 1 month left' 轉為可排序截止急迫度。"""
    s = (time_left or "").lower()
    m = re.search(r"(\d+)\s*(minute|hour|day|week|month)", s)
    if not m:
        return (99, 9999)
    n = int(m.group(1))
    unit = m.group(2)
    weight = {"minute": 0, "hour": 1, "day": 2, "week": 3, "month": 4}.get(unit, 9)
    return (weight, n)


def fetch_devpost_grants(limit: int = 3) -> list[dict]:
    """Devpost 公開線上黑客松：僅留開放報名且總獎金 ≥ US$25,000，依截止近者優先。"""
    resp = _get(DEVPOST_API_URL, "application/json")
    payload = resp.json()
    hackathons = payload.get("hackathons") if isinstance(payload, dict) else []
    if not isinstance(hackathons, list):
        raise ValueError("Devpost API 回傳格式非預期")

    candidates: list[tuple[tuple[int, int], int, dict]] = []
    for h in hackathons:
        if h.get("open_state") != "open":
            continue
        raw_prize = re.sub(r"<[^>]+>", "", str(h.get("prize_amount") or "")).strip()
        prize_digits = re.sub(r"[^\d]", "", raw_prize)
        prize_num = int(prize_digits) if prize_digits else 0
        if prize_num < 25000:
            continue
        hid = h.get("id")
        url = str(h.get("url") or "").strip()
        title = re.sub(r"\s+", " ", str(h.get("title") or "")).strip()
        dates = str(h.get("submission_period_dates") or "").strip()
        time_left = str(h.get("time_left_to_submission") or "").strip()
        if not hid or not url or not title or "left" not in time_left.lower():
            continue

        prize_text = f"US${prize_num:,}"
        candidates.append(
            (
                _urgency_rank(time_left),
                -prize_num,
                {
                    "id": f"grant-devpost-{hid}",
                    "title": f"{title}"[:120],
                    "category": "grant",
                    "original_price": None,
                    "deal_price": f"總獎金 {prize_text}",
                    "code": None,
                    "url": url,
                    "expire_text": f"截止：{dates}（{time_left}）" if dates else f"剩餘 {time_left}",
                    "source_note": "Devpost 公開線上競賽獎金池，全球皆可免費報名組隊（無保證獲獎，請確認賽制資格）。",
                    "pinned": False,
                    "image": None,
                    "baseline_note": f"總獎金 {prize_text}｜門檻：公開線上免費報名（免公司登記）｜剩餘 {time_left}",
                    "filter_pass": "Devpost 公開 API · 線上開放報名 · 總獎金 ≥ US$25,000 · 依截止日優先",
                },
            )
        )

    candidates.sort(key=lambda x: (x[0], x[1]))
    return [c[2] for c in candidates[:limit]]


if __name__ == "__main__":
    off = fetch_official_grants()
    print(f"[ok] 官方補助與雲端免費額度: {len(off)} 筆")
    for it in off:
        print(f"  - [{it['id']}] {it['deal_price']} | {it['expire_text']} | {it['title']}")
    dp = fetch_devpost_grants()
    print(f"[ok] Devpost 線上競賽獎金: {len(dp)} 筆")
    for it in dp:
        print(f"  - [{it['id']}] {it['deal_price']} | {it['expire_text']} | {it['title']}")
