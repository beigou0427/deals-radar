#!/usr/bin/env python3
"""
撿漏吧 (Deals Radar) — 台灣免費 LINE 貼圖直達領取模組（v2：擴充風傳媒週表自動解析，目標 ≥ 30 組）。

原則：
  - 自動從風傳媒本週免費貼圖表（https://www.storm.mg/article/11193276，robots.txt 允許）
    與既有人工核實清單取聯集去重，再逐組實測 LINE STORE 官方頁面。
  - 優先走 officialaccount/event/sticker/<id>/zh-Hant（免費加好友直領頁）；
    若屬任務型／隱藏版貼圖，則實測 stickershop/product/<id>/zh-Hant 並核對週表未過期期限。
  - 每組皆確認 HTTP 200 且下載期限 >= 今日台北時間；絕不造假連結、縮圖或期限。
"""
from __future__ import annotations

import html
import re
import time
from datetime import date, datetime, timedelta, timezone

import requests

UA = "DealsRadar/1.0 (deals.mintung.com; contact via Threads @beigou0427)"
TPE_TZ = timezone(timedelta(hours=8))
TIMEOUT = 12
STORM_WEEKLY_URL = "https://www.storm.mg/article/11194246"

# 既有已實測確認的台灣官方免費加好友貼圖活動（備援＋聯集）
CURATED_STICKERS: list[dict] = [
    {"id": "38471", "account": "LINE購物", "extra_cond": ""},
    {"id": "38436", "account": "星巴克 Starbucks", "extra_cond": ""},
    {"id": "38365", "account": "合作金庫銀行", "extra_cond": ""},
    {"id": "38429", "account": "華南銀行", "extra_cond": ""},
    {"id": "38437", "account": "信義房屋", "extra_cond": ""},
    {"id": "38360", "account": "保誠人壽e顧問", "extra_cond": "（可自填文字）"},
    {"id": "38381", "account": "JCB Taiwan", "extra_cond": "（限前 200,000 名）"},
    {"id": "38449", "account": "Cartier 卡地亞", "extra_cond": ""},
    {"id": "38268", "account": "LINE TV", "extra_cond": ""},
]


def _clean(raw: str) -> str:
    text = html.unescape(re.sub(r"<[^>]+>", " ", raw or ""))
    return re.sub(r"\s+", " ", text).strip()


def _parse_tw_date(raw: str, today: date) -> str | None:
    s = str(raw or "")
    m_full = re.search(r"(\d{4})[./年-](\d{1,2})[./月-](\d{1,2})", s)
    if m_full:
        try:
            d = date(int(m_full.group(1)), int(m_full.group(2)), int(m_full.group(3)))
            return d.isoformat()
        except ValueError:
            return None
    m_md = re.search(r"(?<!\d)(\d{1,2})[/月](\d{1,2})", s)
    if m_md:
        mm, dd = int(m_md.group(1)), int(m_md.group(2))
        if today.month >= 10 and mm <= 5:
            yr = today.year + 1
        elif today.month <= 2 and mm >= 10:
            yr = today.year - 1
        else:
            yr = today.year
        try:
            return date(yr, mm, dd).isoformat()
        except ValueError:
            return None
    return None


def _extract_storm_stickers_from_html(body: str, today: date, found: dict[str, dict]) -> None:
    """從單篇風傳媒免費貼圖文章 HTML 解析表格與非表格（段落型）貼圖 ID 與期限。"""
    for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", body, re.S | re.I):
        m_id = re.search(r"(?:sticker/|product/)(\d{5,8})", tr)
        if not m_id:
            continue
        sid = m_id.group(1)
        tds = [_clean(c) for c in re.findall(r"<t[hd][^>]*>(.*?)</t[hd]>", tr, re.S | re.I)]
        if not tds:
            continue
        row_txt = " ".join(tds)
        exp_iso = _parse_tw_date(row_txt, today)
        title = tds[0] if tds else ""
        cond = next((c for c in tds[1:] if any(k in c for k in ("好友", "任務", "註冊", "下載", "綁定", "問卷", "活動"))), "")
        if sid not in found or (exp_iso and not found[sid].get("expires_at")):
            found[sid] = {"id": sid, "title": title, "expires_at": exp_iso, "cond": cond}

    # 非表格段落型貼圖：往回掃描 600 字元擷取「下載期限」與「前 N 萬／加入好友／任務」條件
    for m_link in re.finditer(r"(?:sticker/|product/)(\d{5,8})", body):
        sid = m_link.group(1)
        if sid in found and found[sid].get("expires_at"):
            continue
        before_plain = _clean(body[max(0, m_link.start() - 600) : m_link.start()])
        exp_iso = None
        dl_m = re.search(r"下載期限[：:]\s*([^\n｜]{4,35})", before_plain)
        if dl_m:
            exp_iso = _parse_tw_date(dl_m.group(1), today)
        cond_parts: list[str] = []
        if re.search(r"加入好友|加好友|官方帳號好友", before_plain):
            cond_parts.append("加入官方帳號好友")
        lim_m = re.search(r"(?:限)?前\s*\d+\s*萬(?:名|份|組)?", before_plain)
        if lim_m:
            cond_parts.append(lim_m.group(0))
        if not cond_parts and re.search(r"任務|綁定|註冊|問卷", before_plain):
            cond_parts.append("依活動頁說明完成指定任務免費下載")
        cond = "，".join(cond_parts)
        prev = found.get(sid) or {"id": sid, "title": "", "expires_at": None, "cond": ""}
        found[sid] = {
            "id": sid,
            "title": prev.get("title") or "",
            "expires_at": exp_iso or prev.get("expires_at"),
            "cond": cond or prev.get("cond") or "",
        }


def _discover_from_storm(today: date) -> dict[str, dict]:
    """從風傳媒本週免費貼圖表解析 {id: {title, expires_at, cond}}；若內文連向更新文章則一併聯集。"""
    found: dict[str, dict] = {}
    base_m = re.search(r"/article/(\d+)", STORM_WEEKLY_URL)
    base_id = int(base_m.group(1)) if base_m else 0
    try:
        r = requests.get(
            STORM_WEEKLY_URL,
            headers={"User-Agent": UA, "Accept-Language": "zh-TW,zh;q=0.9"},
            timeout=15,
        )
        if r.status_code != 200:
            return found
        body = r.text
    except Exception:
        return found

    _extract_storm_stickers_from_html(body, today, found)

    # 自動偵測是否連往更新的風傳媒 LINE 免費貼圖文章 ID（聯集不漏新上架）
    newer_ids: list[int] = []
    for m_art in re.finditer(r"storm\.mg/article/(\d{7,9})", body):
        aid = int(m_art.group(1))
        if aid <= base_id or aid in newer_ids:
            continue
        ctx = body[max(0, m_art.start() - 160) : m_art.end() + 200]
        if "LINE免費貼圖" in ctx or "免費貼圖" in ctx:
            newer_ids.append(aid)
    for aid in sorted(newer_ids, reverse=True)[:1]:
        try:
            rr = requests.get(
                f"https://www.storm.mg/article/{aid}",
                headers={"User-Agent": UA, "Accept-Language": "zh-TW,zh;q=0.9"},
                timeout=15,
            )
            if rr.status_code == 200:
                _extract_storm_stickers_from_html(rr.text, today, found)
        except Exception:
            pass
    return found


def _parse_event_page(sid: str, account: str, extra_cond: str, today_ymd: str, checked_at: str) -> dict | None:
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

    og_i = re.search(r'<meta property="og:image" content="([^"]+)"', body)
    image = html.unescape(og_i.group(1)).strip() if og_i else None

    dl_m = re.search(r"下載期限\s*[:：]?\s*至\s*(\d{4})[./年-](\d{1,2})[./月-](\d{1,2})", plain)
    if not dl_m:
        return None
    expires_at = f"{int(dl_m.group(1)):04d}-{int(dl_m.group(2)):02d}-{int(dl_m.group(3)):02d}"
    if expires_at < today_ymd:
        return None

    valid_m = re.search(r"使用效期\s*[-－–:]?\s*(\d+)\s*天", plain)
    valid_days = valid_m.group(1) if valid_m else "依官方頁公告"
    valid_txt = f"使用效期 {valid_days} 天" if valid_days.isdigit() else f"使用效期：{valid_days}"
    acc_txt = f"加「{account}」官方帳號好友" if account else "加品牌官方帳號好友"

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
            f"{acc_txt}即可免費下載{extra_cond}；"
            "依 LINE 官方頁面說明，封鎖官方帳號後將無法使用這些貼圖。"
        ),
        "source_platform": "LINE 貼圖",
        "pinned": False,
        "image": image,
        "baseline_note": f"領取條件：{acc_txt}免費下載{extra_cond}｜{valid_txt}｜截止 {expires_at}",
        "filter_pass": "LINE STORE 官方活動頁實測 HTTP 200 · 免費加好友直領",
        "direct_claim": True,
        "action_type": "direct_link",
        "checked_at": checked_at,
    }


def _parse_product_page(sid: str, weekly_meta: dict, today_ymd: str, checked_at: str) -> dict | None:
    """任務型／隱藏免費貼圖：實測 stickershop/product/<id> 有效，期限須由週表核對且未過期。"""
    exp_iso = weekly_meta.get("expires_at")
    if not exp_iso or exp_iso < today_ymd:
        return None
    url = f"https://store.line.me/stickershop/product/{sid}/zh-Hant"
    resp = requests.get(
        url,
        headers={"User-Agent": UA, "Accept-Language": "zh-TW,zh;q=0.9"},
        timeout=TIMEOUT,
    )
    if resp.status_code != 200:
        return None
    body = resp.text
    og_t = re.search(r'<meta property="og:title" content="([^"]+)"', body)
    title = ""
    if og_t:
        title = html.unescape(og_t.group(1)).split("–")[0].split("|")[0].strip()
    if not title:
        title = weekly_meta.get("title") or ""
    if not title:
        return None

    og_i = re.search(r'<meta property="og:image" content="([^"]+)"', body)
    image = html.unescape(og_i.group(1)).strip() if og_i else None
    cond = (weekly_meta.get("cond") or "依活動頁說明完成指定任務或加好友免費下載").strip()
    return {
        "id": f"sticker-line-{sid}",
        "title": f"LINE 免費貼圖｜{title}"[:120],
        "category": "resource",
        "original_price": None,
        "deal_price": "免費貼圖",
        "code": None,
        "url": url,
        "expire_text": f"截止：{exp_iso}（週表核查）",
        "expires_at": exp_iso,
        "source_note": f"任務／活動型免費貼圖：{cond}；來源核查：風傳媒週表（{today_ymd}）＋ LINE STORE 官方頁實測 HTTP 200。",
        "source_platform": "LINE 貼圖",
        "pinned": False,
        "image": image,
        "baseline_note": f"領取條件：{cond[:45]}｜截止 {exp_iso}",
        "filter_pass": "LINE STORE 商品頁實測 HTTP 200 · 風傳媒週表核對期限",
        "direct_claim": True,
        "action_type": "direct_link",
        "checked_at": checked_at,
    }


def fetch_line_free_stickers() -> list[dict]:
    """逐組實測官方 LINE 貼圖頁（風傳媒週表聯集既有清單），僅回傳有效未過期貼圖。"""
    now = datetime.now(TPE_TZ)
    today = now.date()
    today_ymd = today.isoformat()
    checked_at = now.isoformat(timespec="seconds")

    curated_map = {e["id"]: e for e in CURATED_STICKERS}
    storm_map = _discover_from_storm(today)
    all_ids = list(curated_map.keys()) + [sid for sid in storm_map.keys() if sid not in curated_map]

    items: list[dict] = []
    network_errors = 0
    for idx, sid in enumerate(all_ids):
        if idx > 0:
            time.sleep(0.18)
        cur = curated_map.get(sid) or {}
        st = storm_map.get(sid) or {}
        try:
            it = _parse_event_page(
                sid,
                cur.get("account", ""),
                cur.get("extra_cond", ""),
                today_ymd,
                checked_at,
            )
            if not it and st:
                it = _parse_product_page(sid, st, today_ymd, checked_at)
            if it:
                items.append(it)
        except Exception:  # noqa: BLE001 — 單組失敗不阻斷其他貼圖
            network_errors += 1

    if not items and network_errors == len(all_ids):
        raise RuntimeError("LINE STORE 官方貼圖頁全部連線失敗")
    return items


if __name__ == "__main__":
    got = fetch_line_free_stickers()
    print(f"[ok] LINE 免費貼圖直領: {len(got)} 組")
    for it in got[:12]:
        print(f"  - [{it['id']}] {it['expires_at']} | {it['title']} -> {it['url']}")
