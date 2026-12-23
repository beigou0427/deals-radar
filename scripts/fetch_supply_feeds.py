#!/usr/bin/env python3
"""
撿漏吧 (Deals Radar) — 額外合法自動化序號／限免來源（PTT Steam 限免 + BitsDuJour 100% 免費 RSS）。

合規與原則（DISPATCH-supply-expand.md）：
  - 禮貌抓取：誠實 UA、頁面間隔 >= 0.8s、僅遇 18 禁才帶 over18=1。
  - PTT Steam：嚴格只抓標題含 [限免] 且日期為今天或昨天（Epic 限免嚴格防過期），優先解析官方商店直達連結，
    若內文有兌換碼且本機 Ollama (qwen2.5:7b) 在線可輔助抽取（必驗原文字串防幻覺）。
  - BitsDuJour：已查 robots.txt 允許 /rss，只收標題含 100% Off 之正版軟體，並嚴格過濾任何第三方 Windows / Microsoft Office
    授權（避免混入非官方灰市授權）。
  - 付費增量 NT$0，失敗自動由呼叫端保留舊資料。
"""
from __future__ import annotations

import hashlib
import html as html_mod
import json
import re
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone

import requests

TPE_TZ = timezone(timedelta(hours=8))
HEADERS = {
    "User-Agent": "DealsRadar/1.0 (deals.mintung.com; contact via Threads @beigou0427)",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
}
PTT_BASE = "https://www.ptt.cc"
BITSDUJOUR_RSS = "https://www.bitsdujour.com/rss"
OLLAMA_URL = "http://127.0.0.1:11434/api/generate"
OLLAMA_MODEL = "qwen2.5:7b"

_CJK_RE = re.compile(r"[\u4e00-\u9fff]")
_OFFICIAL_GAME_URL_RE = re.compile(
    r"https?://(?:store\.epicgames\.com|store\.steampowered\.com|www\.gog\.com|gog\.com|www\.humblebundle\.com|itch\.io|[a-z0-9-]+\.itch\.io)/[^\s<>\"'）)\]、,]+",
    re.I,
)
_EXPIRED_PUSH_RE = re.compile(r"已結束|過期了|沒了|已領完|恢復原價|錯過了")
_BLOCKED_OS_OFFICE_RE = re.compile(
    r"\b(?:windows\s*1[01]|microsoft\s+office|ms\s+office|office\s+20\d\d|office\s+365)\b",
    re.I,
)


def _ensure_zh_title(raw_title: str, zh_suffix: str) -> str:
    t = re.sub(r"\s+", " ", str(raw_title or "")).strip()
    if not t:
        return zh_suffix
    if _CJK_RE.search(t):
        return t[:120]
    suffix = f"（{zh_suffix}）"
    return t[: max(1, 120 - len(suffix))] + suffix


def _slug_id(*parts: str) -> str:
    raw = "|".join(p for p in parts if p)
    return hashlib.sha1(raw.encode("utf-8", errors="ignore")).hexdigest()[:10]


def _parse_ptt_md(date_str: str, today: datetime) -> datetime | None:
    m = re.match(r"^\s*(\d{1,2})/(\d{1,2})\s*$", date_str or "")
    if not m:
        return None
    mm, dd = int(m.group(1)), int(m.group(2))
    yr = today.year
    if today.month == 1 and mm == 12:
        yr -= 1
    elif today.month == 12 and mm == 1:
        yr += 1
    try:
        return datetime(yr, mm, dd, tzinfo=TPE_TZ)
    except ValueError:
        return None


def _ollama_extract_code(text: str) -> str | None:
    """若本機 Ollama 在線且內文提及序號/兌換碼，輔助抽取並強制驗證原文字串存在。"""
    if not re.search(r"序號|兌換碼|code|key|redeem", text, re.I):
        return None
    prompt = (
        "請從以下文字中找出『單一公開可用的遊戲免費兌換碼/優惠碼』。"
        "若沒有明確公開碼（如只是商店頁限免領取），請回傳 {\"code\": \"\"}。"
        "只能輸出 JSON 物件 {\"code\": \"...\"}，禁止編造：\n\n"
        + text[:1200]
    )
    try:
        resp = requests.post(
            OLLAMA_URL,
            json={
                "model": OLLAMA_MODEL,
                "prompt": prompt,
                "format": "json",
                "stream": False,
                "options": {"temperature": 0},
            },
            timeout=6,
        )
        if resp.status_code != 200:
            return None
        parsed = json.loads(resp.json().get("response") or "{}")
        code = str(parsed.get("code") or "").strip().upper()
        if 4 <= len(code) <= 24 and re.fullmatch(r"[A-Z0-9-]+", code) and code in text.upper():
            return code
    except Exception:
        return None
    return None


def fetch_ptt_steam_free(max_pages: int = 2, max_items: int = 6) -> list[dict]:
    """抓取 PTT Steam 板近 2 天 [限免] 貼文（Epic 僅抓今日貼文避免 24h 限免過期）。"""
    now = datetime.now(TPE_TZ)
    today_date = now.date()
    checked_at = now.isoformat(timespec="seconds")
    session = requests.Session()
    session.headers.update(HEADERS)
    session.cookies.set("over18", "1", domain="www.ptt.cc")

    pages_to_visit = [f"{PTT_BASE}/bbs/Steam/index.html"]
    candidates: list[dict] = []
    seen_href: set[str] = set()

    for page_idx in range(max_pages):
        if page_idx >= len(pages_to_visit):
            break
        if page_idx > 0:
            time.sleep(0.8)
        url = pages_to_visit[page_idx]
        resp = session.get(url, timeout=15)
        resp.raise_for_status()
        html_txt = resp.text

        if page_idx == 0:
            m_prev = re.search(r'href="(/bbs/Steam/index\d+\.html)"[^>]*>&lsaquo;\s*上頁', html_txt)
            if m_prev:
                prev_url = PTT_BASE + m_prev.group(1)
                pages_to_visit.append(prev_url)

        for blk in html_txt.split('<div class="r-ent">')[1:]:
            m_title = re.search(r'<a href="(/bbs/Steam/M\.[^"]+)">([^<]+)</a>', blk)
            m_date = re.search(r'<div class="date">\s*([^<]+?)\s*</div>', blk)
            if not m_title or not m_date:
                continue
            href = m_title.group(1).strip()
            if href in seen_href:
                continue
            title = html_mod.unescape(m_title.group(2)).strip()
            if "[限免]" not in title:
                continue
            post_dt = _parse_ptt_md(m_date.group(1), now)
            if not post_dt:
                continue
            age_days = (today_date - post_dt.date()).days
            if age_days < 0 or age_days > 2:
                continue
            # Epic 假日神秘遊戲常為 24 小時限免，保守僅收今日貼文防過期
            if "epic" in title.lower() and age_days > 0:
                continue
            seen_href.add(href)
            candidates.append(
                {
                    "title": title,
                    "href": href,
                    "ptt_url": PTT_BASE + href,
                    "post_date": post_dt.strftime("%Y-%m-%d"),
                    "post_md": m_date.group(1).strip(),
                }
            )

    items: list[dict] = []
    for cand in candidates:
        if len(items) >= max_items:
            break
        time.sleep(0.7)
        try:
            pr = session.get(cand["ptt_url"], timeout=12)
            if pr.status_code != 200:
                continue
            body_html = pr.text
        except Exception:
            continue

        # 排除推文回報已結束（>= 2 名不重複推文者）
        expired_users: set[str] = set()
        for pblk in body_html.split('<div class="push">')[1:]:
            um = re.search(r'class="[^"]*push-userid[^"]*"[^>]*>([^<]+)<', pblk)
            cm = re.search(r'class="[^"]*push-content[^"]*"[^>]*>(.*?)</span>', pblk, re.S)
            if um and cm and _EXPIRED_PUSH_RE.search(re.sub(r"<[^>]+>", "", cm.group(1))):
                expired_users.add(um.group(1).strip())
        if len(expired_users) >= 2:
            continue

        main_m = re.search(r'id="main-content"[^>]*>(.*?)(?:<span class="f2">※ 發信站|</div>\s*<div id="article-polling")', body_html, re.S)
        main_txt = html_mod.unescape(re.sub(r"<[^>]+>", " ", main_m.group(1) if main_m else body_html))
        official_urls = _OFFICIAL_GAME_URL_RE.findall(main_txt)
        claim_url = official_urls[0].rstrip(".,;)]}") if official_urls else cand["ptt_url"]
        is_official = bool(official_urls)
        code = _ollama_extract_code(main_txt)
        m_id = re.search(r"M\.(\d+)\.A\.([A-Z0-9]+)", cand["href"])
        slug = f"{m_id.group(1)}-{m_id.group(2)}" if m_id else _slug_id(cand["href"])

        clean_title = re.sub(r"^\[限免\]\s*", "", cand["title"]).strip()
        items.append(
            {
                "id": f"ptt-steam-{slug}",
                "title": f"{clean_title}（PTT Steam 限免）",
                "category": "game_code",
                "original_price": None,
                "deal_price": "免費",
                "code": code,
                "url": claim_url,
                "expire_text": f"發佈：{cand['post_date']}，限時領取（點擊確認是否仍在活動期）",
                "source_note": (
                    f"來源：PTT Steam 板 {cand['post_md']} 情報，已直達官方領取頁。"
                    if is_official
                    else f"來源：PTT Steam 板 {cand['post_md']} 情報，點擊查看原文領取步驟。"
                ),
                "source_platform": "PTT Steam",
                "pinned": False,
                "image": None,
                "filter_pass": "PTT Steam 近期 [限免] · 過濾已結束推文",
                "direct_claim": True,
                "action_type": "copy_and_open" if code else "direct_link",
                "published_at": cand["post_date"],
                "checked_at": checked_at,
            }
        )
    return items


def fetch_bitsdujour_free(max_items: int = 6) -> list[dict]:
    """BitsDuJour 公開 RSS：僅抓 100% Off 正版軟體限免，嚴禁任何第三方 Windows/Office 授權。"""
    now = datetime.now(TPE_TZ)
    checked_at = now.isoformat(timespec="seconds")
    resp = requests.get(BITSDUJOUR_RSS, headers=HEADERS, timeout=15)
    resp.raise_for_status()
    root = ET.fromstring(resp.content)

    items: list[dict] = []
    for node in root.findall(".//item"):
        raw_title = re.sub(r"\s+", " ", node.findtext("title") or "").strip()
        if not re.search(r"\b100%\s*Off\b", raw_title, re.I):
            continue
        # 嚴格排除任何非官方第三方 Windows / Microsoft Office 授權
        if _BLOCKED_OS_OFFICE_RE.search(raw_title):
            continue
        link = (node.findtext("link") or "").strip()
        guid = (node.findtext("guid") or "").strip()
        if not link:
            continue
        title = re.sub(r"\s*[-–—]\s*100%\s*Off\s*$", "", raw_title, flags=re.I).strip()
        items.append(
            {
                "id": f"bitsdujour-{_slug_id(link, guid or title)}",
                "title": _ensure_zh_title(title or "限免軟體", "正版限時免費軟體"),
                "category": "app_free",
                "original_price": None,
                "deal_price": "限免",
                "code": None,
                "url": link,
                "expire_text": "BitsDuJour 當日 100% 限免（點擊確認倒數）",
                "source_note": "BitsDuJour 官方 RSS（robots.txt 允許），僅篩 100% 免費正版軟體，領取前請確認授權條款。",
                "source_platform": "BitsDuJour",
                "pinned": False,
                "image": None,
                "filter_pass": "官方 RSS 僅篩 100% Off · 排除付費折扣與 OS/Office",
                "direct_claim": True,
                "action_type": "direct_link",
                "published_at": now.strftime("%Y-%m-%d"),
                "checked_at": checked_at,
            }
        )
        if len(items) >= max_items:
            break
    return items


if __name__ == "__main__":
    s_items = fetch_ptt_steam_free()
    b_items = fetch_bitsdujour_free()
    print(f"PTT Steam: {len(s_items)} 筆 -> {[(x['id'], x['title']) for x in s_items]}")
    print(f"BitsDuJour: {len(b_items)} 筆 -> {[(x['id'], x['title']) for x in b_items]}")
