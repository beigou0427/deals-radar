#!/usr/bin/env python3
"""
撿漏吧 (Deals Radar) — 台灣免費 LINE 貼圖直達領取模組。

原則：
  - 每組皆直連 LINE 官方活動頁 https://store.line.me/officialaccount/event/sticker/<id>/zh-Hant
    （亦即 line.me/S/sticker/<id> 導向之官方加好友下載頁，非首頁）。
  - 每次抓取實測 HTTP 200 並確認頁面仍含「加入好友拿貼圖／免費貼圖」字樣，
    即時解析標題、官方縮圖、下載期限與使用效期。
  - 若個別貼圖已過期或非免費活動頁，誠實跳過不收錄；絕不造假連結或期限。
"""
from __future__ import annotations

import html
import re
import time
from datetime import datetime, timezone

import requests

UA = "DealsRadar/1.0 (deals.mintung.com; contact via Threads @beigou0427)"
TIMEOUT = 15

# 已實測確認為台灣官方免費加好友貼圖活動（2026-12-22 查證）
CURATED_STICKERS: list[dict] = [
    {
        "id": "38436",
        "account": "星巴克 Starbucks",
        "extra_cond": "",
    },
    {
        "id": "38365",
        "account": "合作金庫銀行",
        "extra_cond": "",
    },
    {
        "id": "38429",
        "account": "華南銀行",
        "extra_cond": "",
    },
    {
        "id": "38437",
        "account": "信義房屋",
        "extra_cond": "",
    },
    {
        "id": "38360",
        "account": "保誠人壽e顧問",
        "extra_cond": "（可自填文字）",
    },
    {
        "id": "38381",
        "account": "JCB Taiwan",
        "extra_cond": "（限前 200,000 名）",
    },
    {
        "id": "38449",
        "account": "Cartier 卡地亞",
        "extra_cond": "",
    },
    {
        "id": "38268",
        "account": "LINE TV",
        "extra_cond": "",
    },
]


def _clean(raw: str) -> str:
    text = html.unescape(re.sub(r"<[^>]+>", " ", raw or ""))
    return re.sub(r"\s+", " ", text).strip()


def _parse_event_page(sid: str, account: str, extra_cond: str, today_ymd: str) -> dict | None:
    url = f"https://store.line.me/officialaccount/event/sticker/{sid}/zh-Hant"
    resp = requests.get(
        url,
        headers={"User-Agent": UA, "Accept-Language": "zh-TW,zh;q=0.9"},
        timeout=TIMEOUT,
    )
    if resp.status_code != 200:
        return None
    body = resp.text
    if "加入好友拿貼圖" not in body and "免費貼圖" not in body:
        return None

    plain = _clean(body)

    # 標題（優先取官方商品主標，再退回 og:title）
    title_m = re.search(r'<p class="mdCMN38Item01Ttl"[^>]*>(.*?)</p>', body, re.S)
    title = _clean(title_m.group(1)) if title_m else ""
    if not title:
        og_t = re.search(r'<meta property="og:title" content="([^"]+)"', body)
        if og_t:
            raw_og = html.unescape(og_t.group(1))
            q_m = re.search(r"「([^」]+)」", raw_og)
            title = q_m.group(1).strip() if q_m else raw_og.split("|")[0].strip()
    if not title:
        return None

    # 官方縮圖（stickershop.line-scdn.net）
    og_i = re.search(r'<meta property="og:image" content="([^"]+)"', body)
    image = html.unescape(og_i.group(1)).strip() if og_i else None

    # 下載期限（例：下載期限:至2027/01/14）
    dl_m = re.search(r"下載期限\s*[:：]?\s*至\s*(\d{4})[./年-](\d{1,2})[./月-](\d{1,2})", plain)
    if not dl_m:
        return None
    expires_at = f"{int(dl_m.group(1)):04d}-{int(dl_m.group(2)):02d}-{int(dl_m.group(3)):02d}"
    if expires_at < today_ymd:
        return None

    # 使用效期（例：使用效期 - 180天）
    valid_m = re.search(r"使用效期\s*[-－–:]?\s*(\d+)\s*天", plain)
    valid_days = valid_m.group(1) if valid_m else "依官方頁公告"
    valid_txt = f"使用效期 {valid_days} 天" if valid_days.isdigit() else f"使用效期：{valid_days}"

    return {
        "id": f"sticker-line-{sid}",
        "title": f"LINE 免費貼圖｜{title}"[:120],
        "category": "resource",
        "original_price": None,
        "deal_price": "免費貼圖",
        "code": None,
        "url": url,
        "expire_text": f"截止：{expires_at}（{valid_txt}）",
        "expires_at": expires_at,
        "source_note": (
            f"加「{account}」官方帳號好友即可免費下載{extra_cond}；"
            "依 LINE 官方頁面說明，封鎖官方帳號後將無法使用這些貼圖。"
        ),
        "pinned": False,
        "image": image,
        "baseline_note": f"領取條件：加「{account}」LINE 官方帳號好友免費下載{extra_cond}｜{valid_txt}｜截止 {expires_at}",
        "filter_pass": "LINE STORE 官方活動頁實測 HTTP 200 · 免費加好友直領",
        "direct_claim": True,
        "action_type": "direct_link",
    }


def fetch_line_free_stickers() -> list[dict]:
    """逐組實測官方 LINE 貼圖活動頁，僅回傳目前仍有效、可免費直領的貼圖。"""
    today_ymd = datetime.now(timezone.utc).astimezone().strftime("%Y-%m-%d")
    items: list[dict] = []
    network_errors = 0

    for idx, entry in enumerate(CURATED_STICKERS):
        if idx > 0:
            time.sleep(0.35)
        try:
            item = _parse_event_page(
                entry["id"],
                entry["account"],
                entry.get("extra_cond", ""),
                today_ymd,
            )
            if item:
                items.append(item)
        except Exception:  # noqa: BLE001 — 單組失敗不阻斷其他貼圖
            network_errors += 1

    if not items and network_errors == len(CURATED_STICKERS):
        raise RuntimeError("LINE STORE 官方貼圖頁全部連線失敗")
    return items


if __name__ == "__main__":
    got = fetch_line_free_stickers()
    print(f"[ok] LINE 免費貼圖直領: {len(got)} 組")
    for it in got:
        print(f"  - [{it['id']}] {it['expires_at']} | {it['title']} -> {it['url']}")
