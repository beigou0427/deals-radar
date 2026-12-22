#!/usr/bin/env python3
"""信息差分類抓取模組（合法邊界：不直爬 Threads / 蝦皮 / 酷澎，不造假）。

資料來源：
1. PTT Lifeismoney 貼文機制篩選（直接接收 fetch_deals.py 已抓回之結果，不重複打 PTT）：
   - 依標題關鍵字歸類 4 種機制：
     🚨 錯價／破盤價、🪙 隱藏點數／領金、💳 卡友名額／登錄、⏱️ 限時價差／快閃
   - 回傳 (info_gap_items, consumed_ptt_ids) 供主流程去重，絕不同時出現在 eat_drink 與 info_gap
2. Google News 公開 RSS 近 7 天監控 Threads 錯價／信息差報導（排除詐騙／釣魚假冒新聞，最多 3 筆）
3. data/info_gap_manual.json（站長手動同步之 Threads 原帖，自動過濾 expires_at < today）
"""
from __future__ import annotations

import email.utils
import hashlib
import json
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import quote

import requests

ROOT = Path(__file__).resolve().parent.parent
MANUAL_PATH = ROOT / "data" / "info_gap_manual.json"
TPE_TZ = timezone(timedelta(hours=8))
HEADERS = {
    "User-Agent": "DealsRadar/1.0 (deals.mintung.com; contact via Threads @beigou0427)",
    "Accept": "application/rss+xml, application/xml, text/xml, */*",
}

GNEWS_QUERY = "Threads 標錯價 OR 錯價 OR BUG價 OR 信息差"
GNEWS_RSS_URL = (
    f"https://news.google.com/rss/search?q={quote(GNEWS_QUERY)}"
    "&hl=zh-TW&gl=TW&ceid=TW:zh-Hant"
)

_SCAM_EXCLUDE_RE = re.compile(r"詐騙|假冒|釣魚|冒用|警政|反詐|報案|騙局")
_DEAL_NEWS_RE = re.compile(r"錯價|標錯|bug價|BUG價|信息差|破盤|免費|半價|折|優惠|省錢|認賠|認單", re.I)

_FASTFOOD_EXCLUDE_RE = re.compile(
    r"肯德基|KFC|必勝客|Pizza\s*Hut|漢堡王|麥當勞|摩斯|拿坡里|21世紀|達美樂|繼光香香雞|頂呱呱",
    re.I,
)
_MECH_RULES: list[tuple[str, re.Pattern[str]]] = [
    ("🚨 錯價／破盤價", re.compile(r"錯價|標錯|bug價|異常價|骨折|破盤|半價|\b49元\b|\b2608元\b|超低價|省\d+元", re.I)),
    ("🪙 隱藏點數／領金", re.compile(r"蝦幣|簽到|騎乘金|美食金|購物金|註冊送|集章|點數|回饋金|折抵金", re.I)),
    ("💳 卡友名額／登錄", re.compile(r"登錄|自動加值|10%回饋|加碼回饋|名額|疊加|悠遊聯名卡|信用卡回饋", re.I)),
    ("⏱️ 限時價差／快閃", re.compile(r"即期|esim|1\+1|限時兌換|快閃|買一送一", re.I)),
]


def _classify_mechanism(title: str) -> str | None:
    if _FASTFOOD_EXCLUDE_RE.search(title):
        # 速食品牌券維持在 fastfood，除非明確標錯價／BUG價
        if re.search(r"錯價|標錯|bug價|異常價|0元", title, re.I):
            return "🚨 錯價／破盤價"
        return None
    for label, pat in _MECH_RULES:
        if pat.search(title):
            return label
    return None


def _extract_explicit_expires(title: str, now_dt: datetime) -> str | None:
    """僅在標題出現明確單日 MM/DD（如 12/22買一送一）且距今 -1～+60 天時轉 ISO 日期，不杜撰假期限。"""
    m = re.search(r"(?<!\d)(\d{1,2})/(\d{1,2})(?!\d)", title)
    if not m:
        return None
    mo, day = int(m.group(1)), int(m.group(2))
    if not (1 <= mo <= 12 and 1 <= day <= 31):
        return None
    try:
        cand = datetime(now_dt.year, mo, day, tzinfo=TPE_TZ)
    except ValueError:
        return None
    if cand < now_dt - timedelta(days=30):
        try:
            cand = datetime(now_dt.year + 1, mo, day, tzinfo=TPE_TZ)
        except ValueError:
            return None
    delta_days = (cand.date() - now_dt.date()).days
    if -1 <= delta_days <= 60:
        return cand.strftime("%Y-%m-%d")
    return None


def _ptt_post_date_iso(ptt_id: str, fallback_dt: datetime) -> str:
    m = re.search(r"m-(\d{9,11})-", ptt_id)
    if m:
        try:
            return datetime.fromtimestamp(int(m.group(1)), tz=TPE_TZ).strftime("%Y-%m-%d")
        except Exception:
            pass
    return fallback_dt.strftime("%Y-%m-%d")


def _extract_from_ptt_items(ptt_items: list[dict], now_dt: datetime) -> tuple[list[dict], set[str]]:
    out: list[dict] = []
    consumed: set[str] = set()
    today_iso = now_dt.strftime("%Y-%m-%d")
    for it in ptt_items:
        pid = str(it.get("id") or "")
        if not pid.startswith("ptt-life-"):
            continue
        title = str(it.get("title") or "").strip()
        mech = _classify_mechanism(title)
        if not mech:
            continue
        expires_at = _extract_explicit_expires(title, now_dt)
        if expires_at and expires_at < today_iso:
            continue
        pub_at = _ptt_post_date_iso(pid, now_dt)
        consumed.add(pid)
        short_date = str(it.get("expire_text") or "").replace("PTT 情報日期：", "").strip()
        expire_text = (
            f"截止：{expires_at}（PTT 情報，隨時可能修復／額滿）"
            if expires_at
            else (f"PTT 情報日期：{short_date}（隨時可能修復／額滿）" if short_date else "PTT 情報（隨時可能修復／額滿）")
        )
        new_id = "infogap-ptt-" + pid.removeprefix("ptt-life-")
        card = {
            "id": new_id,
            "title": title,
            "category": "info_gap",
            "original_price": it.get("original_price"),
            "deal_price": it.get("deal_price"),
            "code": it.get("code"),
            "url": it.get("url") or "",
            "expire_text": expire_text,
            "source_note": f"信息差機制：{mech} · 來源：PTT Lifeismoney，點入確認最新回報與名額。",
            "pinned": False,
            "image": it.get("image"),
            "mechanism_type": mech,
            "source_platform": "PTT Lifeismoney",
            "published_at": pub_at,
            "direct_claim": True,
            "action_type": "copy_and_open" if it.get("code") else "direct_link",
        }
        if expires_at:
            card["expires_at"] = expires_at
        if it.get("anomaly_badge"):
            card["anomaly_badge"] = it["anomaly_badge"]
        if it.get("baseline_note"):
            card["baseline_note"] = it["baseline_note"]
        if it.get("filter_pass"):
            card["filter_pass"] = f"信息差自動分類（{mech}）· {it['filter_pass']}"
        out.append(card)
    return out, consumed


def _fetch_threads_news_rss(now_dt: datetime) -> list[dict]:
    """透過 Google News 公開 RSS 監控近 7 天台灣 Threads 錯價／信息差新聞（不直爬 Threads）。"""
    out: list[dict] = []
    try:
        resp = requests.get(GNEWS_RSS_URL, headers=HEADERS, timeout=15)
        resp.raise_for_status()
        root = ET.fromstring(resp.content)
    except Exception as exc:  # noqa: BLE001
        print(f"[warn] Google News Threads 信息差 RSS 讀取失敗（略過不中斷）: {exc}")
        return []

    cutoff = now_dt - timedelta(days=7)
    for node in root.findall(".//item"):
        title = re.sub(r"\s+", " ", (node.findtext("title") or "")).strip()
        link = (node.findtext("link") or "").strip()
        pub_raw = (node.findtext("pubDate") or "").strip()
        if not title or not link.startswith("http"):
            continue
        if _SCAM_EXCLUDE_RE.search(title):
            continue
        if not _DEAL_NEWS_RE.search(title):
            continue
        try:
            pub_dt = email.utils.parsedate_to_datetime(pub_raw).astimezone(TPE_TZ)
        except Exception:
            continue
        if pub_dt < cutoff:
            continue
        mech = _classify_mechanism(title) or "🚨 錯價／破盤價"
        slug = hashlib.sha1(link.encode("utf-8")).hexdigest()[:10]
        pub_iso = pub_dt.strftime("%Y-%m-%d")
        out.append({
            "id": f"infogap-news-{slug}",
            "title": title[:120],
            "category": "info_gap",
            "original_price": None,
            "deal_price": "快訊",
            "code": None,
            "url": link,
            "expire_text": f"發佈：{pub_iso}（Threads 相關快訊，時效請看原文）",
            "source_note": f"信息差快訊：{mech} · 透過公開新聞 RSS 監控近 7 天 Threads 討論，非直爬 Threads。",
            "pinned": False,
            "image": None,
            "mechanism_type": mech,
            "source_platform": "Threads 快訊",
            "published_at": pub_iso,
            "direct_claim": True,
            "action_type": "direct_link",
            "filter_pass": "Google News 公開 RSS 近 7 天 · 已排除詐騙新聞",
        })
        if len(out) >= 3:
            break
    return out


def _load_manual_threads(now_dt: datetime) -> list[dict]:
    if not MANUAL_PATH.exists():
        return []
    try:
        raw = json.loads(MANUAL_PATH.read_text(encoding="utf-8"))
        rows = raw.get("items") if isinstance(raw, dict) else []
        if not isinstance(rows, list):
            return []
    except Exception:
        return []

    today_iso = now_dt.strftime("%Y-%m-%d")
    out: list[dict] = []
    for r in rows:
        if not isinstance(r, dict):
            continue
        url = str(r.get("url") or "").strip()
        title = str(r.get("title") or "").strip()
        if not url.startswith("http") or not title:
            continue
        exp_iso = str(r.get("expires_at") or "").strip() or None
        if exp_iso and exp_iso < today_iso:
            continue
        mech = str(r.get("mechanism_type") or "").strip() or (_classify_mechanism(title) or "⏱️ 限時價差／快閃")
        pub_at = str(r.get("published_at") or today_iso).strip()[:10]
        slug = str(r.get("id") or "").strip() or ("infogap-threads-" + hashlib.sha1(url.encode("utf-8")).hexdigest()[:10])
        card = {
            "id": slug,
            "title": title[:120],
            "category": "info_gap",
            "original_price": r.get("original_price"),
            "deal_price": r.get("deal_price") or "情報",
            "code": r.get("code"),
            "url": url,
            "expire_text": (
                f"截止：{exp_iso}（Threads 情報，隨時可能修復／額滿）"
                if exp_iso
                else f"發佈：{pub_at}（Threads 情報，時效以原帖為準）"
            ),
            "source_note": str(r.get("source_note") or f"信息差機制：{mech} · 站長核實 Threads 原帖直達連結。"),
            "pinned": bool(r.get("pinned", False)),
            "image": r.get("image"),
            "mechanism_type": mech,
            "source_platform": "Threads",
            "published_at": pub_at,
            "direct_claim": True,
            "action_type": "copy_and_open" if r.get("code") else "direct_link",
        }
        if exp_iso:
            card["expires_at"] = exp_iso
        out.append(card)
    return out


def fetch_info_gap(ptt_items: list[dict] | None = None) -> tuple[list[dict], set[str]]:
    now_dt = datetime.now(TPE_TZ)
    manual = _load_manual_threads(now_dt)
    from_ptt, consumed = _extract_from_ptt_items(ptt_items or [], now_dt)
    from_news = _fetch_threads_news_rss(now_dt)
    combined = manual + from_ptt + from_news
    print(
        f"[info_gap] manual_threads={len(manual)}, ptt_life={len(from_ptt)}, "
        f"gnews_threads_7d={len(from_news)}, total={len(combined)}"
    )
    return combined, consumed


if __name__ == "__main__":
    deals_path = ROOT / "public" / "data" / "deals.json"
    ptt_seed: list[dict] = []
    if deals_path.exists():
        data = json.loads(deals_path.read_text(encoding="utf-8"))
        ptt_seed = [x for x in data.get("items", []) if str(x.get("id", "")).startswith("ptt-life-")]
    items, consumed_ids = fetch_info_gap(ptt_seed)
    print(f"consumed_ptt_ids={len(consumed_ids)}")
    for it in items:
        print(f"  {it['id']} | {it['mechanism_type']} | {it['source_platform']} | exp={it.get('expires_at')} | {it['title']}")
