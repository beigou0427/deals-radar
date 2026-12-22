#!/usr/bin/env python3
"""
撿漏吧 (Deals Radar) — 台灣政府拍賣抓取模組（P1）。

來源（免 API Key、合法公開資料、低頻禮貌抓取、遵守 robots.txt）：
  1. 臺北惜物網（shwoo.gov.taipei）公開 HTML — robots.txt Allow: /shwoo/
     篩選一般人有感標的（3C / 車輛 / 家電 / 相機 / 音響 / 珠寶等），上限 6 筆。
  2. 財政部國有財產署 OpenAPI（od.fnp.gov.tw/api/Json/9655）— 政府資料開放授權
     篩選未停標且開標日未過之標售不動產（排於動產之後），上限 2 筆。

誠實原則：不估市價、不造假折價（original_price 一律 None）。
"""
from __future__ import annotations

import hashlib
import html
import re
import time
from datetime import datetime, timezone
from urllib.parse import urljoin

import requests

UA = "DealsRadar/1.0 (deals.mintung.com; contact via Threads @beigou0427)"
HEADERS = {"User-Agent": UA, "Accept": "text/html,application/json;q=0.9"}
TIMEOUT = 20

SHWOO_BASE = "https://shwoo.gov.taipei"
SHWOO_LIST_URL = f"{SHWOO_BASE}/shwoo/browse/browse00/advancedQuery"
FNP_JSON_URL = "https://od.fnp.gov.tw/api/Json/9655"

SHWOO_EXCLUDE_WORDS = (
    "電容器", "鐵捲門", "千斤頂", "報廢無法再領牌", "氣體測定器", "護貝機", "扭力扳手",
)
SHWOO_INTEREST_WORDS = (
    "ipad", "平板", "筆電", "筆記型電腦", "電腦", "螢幕", "相機", "照相機", "鏡頭",
    "手機", "iphone", "記憶體", "投影機", "擴大機", "音響", "耳機", "喇叭",
    "汽車", "機車", "重機", "自行車", "腳踏車", "電動車", "冷氣", "冰箱", "洗衣機",
    "電視", "家電", "飲水機", "珠寶", "黃金", "手錶", "鋼琴", "吉他", "模特兒",
)


def _today_ymd() -> str:
    return datetime.now(timezone.utc).astimezone().strftime("%Y-%m-%d")


def _roc_to_ymd(roc_str: str) -> str:
    m = re.match(r"(\d{2,3})/(\d{1,2})/(\d{1,2})", (roc_str or "").strip())
    if not m:
        return ""
    year = int(m.group(1)) + 1911
    month = int(m.group(2))
    day = int(m.group(3))
    return f"{year:04d}-{month:02d}-{day:02d}"


def _parse_int(raw: str | None) -> int:
    digits = re.sub(r"[^\d]", "", str(raw or ""))
    return int(digits) if digits else 0


def _get_with_retry(url: str, accept: str) -> requests.Response:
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


def fetch_shwoo(limit: int = 6) -> list[dict]:
    """臺北惜物網：低頻讀公開列表（熱門出價＋最新上架），僅留截止未過且一般人有感標的。"""
    today = _today_ymd()
    seen_auid: set[str] = set()
    items: list[dict] = []

    for idx, q_order in enumerate(("7", "5")):
        if idx > 0:
            time.sleep(1.2)
        resp = _get_with_retry(
            f"{SHWOO_LIST_URL}?q_order={q_order}", "text/html,application/xhtml+xml"
        )
        blocks = re.findall(
            r'<div class="col-md-9 vacancies logo_a">(.*?)</ul>', resp.text, re.S
        )
        for b in blocks:
            auid_m = re.search(r"AUID=(\d+)", b)
            title_m = re.search(r"<h3[^>]*>.*?<a[^>]*>(.*?)</a>", b, re.S)
            if not auid_m or not title_m:
                continue
            auid = auid_m.group(1)
            if auid in seen_auid:
                continue

            title = re.sub(r"\s+", " ", html.unescape(title_m.group(1))).strip()
            tl = title.lower()
            if any(bad in tl for bad in SHWOO_EXCLUDE_WORDS):
                continue
            if not any(good in tl for good in SHWOO_INTEREST_WORDS):
                continue

            end_m = re.search(r"截止\s*[:：]\s*(\d{2,3}/\d{1,2}/\d{1,2})", b)
            end_ymd = _roc_to_ymd(end_m.group(1)) if end_m else ""
            if end_ymd and end_ymd < today:
                continue

            base_m = re.search(r"底價\s*[:：]\s*<span[^>]*>([\d,]+)</span>", b)
            bid_m = re.search(r"出價\s*<span[^>]*>([\d,]+)</span>", b)
            base_price = _parse_int(base_m.group(1) if base_m else "")
            cur_bid = _parse_int(bid_m.group(1) if bid_m else "")
            if base_price <= 0 and cur_bid <= 0:
                continue

            seen_auid.add(auid)
            deal_price = f"出價 NT${cur_bid:,}" if cur_bid > 0 else f"底價 NT${base_price:,}"
            bid_note = f"目前出價 NT${cur_bid:,}" if cur_bid > 0 else "尚未出價"
            expire_text = f"截標：{end_ymd}" if end_ymd else "截標日詳見原頁"
            items.append(
                {
                    "id": f"auction-shwoo-{auid}",
                    "title": title[:120],
                    "category": "auction",
                    "original_price": None,
                    "deal_price": deal_price,
                    "code": None,
                    "url": f"{SHWOO_BASE}/shwoo/newproduct/newproduct00/product?AUID={auid}",
                    "expire_text": expire_text,
                    "source_note": f"臺北惜物網公開拍賣標的，須依原站規定註冊與競標（未估市價、不宣稱折數）。",
                    "pinned": False,
                    "image": None,
                    "baseline_note": f"起標底價 NT${base_price:,}｜{bid_note}｜{expire_text}（政府公開標售，未估市價）",
                    "filter_pass": "臺北惜物網公開拍賣 · 截止日未過 · 篩選 3C／車輛／家電等一般人有感標的",
                }
            )
            if len(items) >= limit:
                return items
    return items


def fetch_fnp(limit: int = 2) -> list[dict]:
    """財政部國有財產署 OpenAPI（od.fnp.gov.tw）：未停標且開標日未過之標售公告（排後）。"""
    today = _today_ymd()
    resp = _get_with_retry(FNP_JSON_URL, "application/json")
    rows = resp.json()
    if not isinstance(rows, list):
        raise ValueError("國產署 OpenAPI 回傳非陣列")

    candidates: list[tuple[int, dict]] = []
    seen: set[str] = set()
    for r in rows:
        if str(r.get("stop") or "0").strip() != "0":
            continue
        bid_date = str(r.get("bid-date") or "").strip()[:10]
        if not bid_date or bid_date < today:
            continue
        base_price = _parse_int(r.get("base-price"))
        mark = re.sub(r"\s+", " ", str(r.get("mark") or "")).strip()
        if base_price <= 0 or not mark:
            continue

        office = str(r.get("name") or "").strip()
        year = str(r.get("year") or "").strip()
        batch = str(r.get("batch-no") or "").strip()
        number = str(r.get("number") or "").strip()
        key = f"{office}-{year}-{batch}-{number}"
        if key in seen:
            continue
        seen.add(key)

        area = str(r.get("area") or "").strip()
        use = str(r.get("use") or "").strip()
        earnest = _parse_int(r.get("earnest"))
        bulletin_url = str(r.get("bulletin-url") or "").strip()
        if bulletin_url and not bulletin_url.startswith("http"):
            bulletin_url = urljoin("https://esvc.fnp.gov.tw/", bulletin_url)
        if not bulletin_url:
            bulletin_url = "https://esvc.fnp.gov.tw/"

        h6 = hashlib.sha1(key.encode("utf-8")).hexdigest()[:6]
        detail_parts = [p for p in (f"{area}㎡" if area else "", use) if p]
        detail_suffix = f"（{' · '.join(detail_parts)}）" if detail_parts else ""
        title = f"【國產署｜{office}】{mark}{detail_suffix}"[:120]
        earnest_txt = f"NT${earnest:,}" if earnest > 0 else "詳見公告"
        candidates.append(
            (
                base_price,
                {
                    "id": f"auction-fnp-{year}-{batch}-{number}-{h6}",
                    "title": title,
                    "category": "auction",
                    "original_price": None,
                    "deal_price": f"底價 NT${base_price:,}",
                    "code": None,
                    "url": bulletin_url,
                    "expire_text": f"開標：{bid_date}",
                    "source_note": "財政部國有財產署標售公告（不動產／土地，詳細條件請見官方 PDF 公告，未估市價）。",
                    "pinned": False,
                    "image": None,
                    "baseline_note": f"標售底價 NT${base_price:,}｜保證金 {earnest_txt}｜開標 {bid_date}（政府標售公告，未估市價）",
                    "filter_pass": "財政部國有財產署 OpenAPI（od.fnp.gov.tw）· 未停標且開標日未過 · 不動產排於動產之後",
                },
            )
        )

    candidates.sort(key=lambda x: x[0])
    return [c[1] for c in candidates[:limit]]


if __name__ == "__main__":
    shwoo = fetch_shwoo()
    print(f"[ok] 臺北惜物網: {len(shwoo)} 筆")
    for it in shwoo:
        print(f"  - [{it['id']}] {it['deal_price']} | {it['expire_text']} | {it['title']}")
    fnp = fetch_fnp()
    print(f"[ok] 國產署 OpenAPI: {len(fnp)} 筆")
    for it in fnp:
        print(f"  - [{it['id']}] {it['deal_price']} | {it['expire_text']} | {it['title']}")
