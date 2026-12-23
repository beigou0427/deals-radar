#!/usr/bin/env python3
"""
撿漏吧 (Deals Radar) — v3 合法公開來源擴充模組。

遵守規範（DISPATCH-true-code.md v3）：
  - 全數合法公開 API / RSS / 頁面，遵守 robots.txt，誠實 UA，不繞反爬／登入驗證。
  - 已誠實排除：
      * Dcard 省錢版：Cloudflare HTTP 403，不硬闖。
      * momo 公開活動頁：robots.txt 明確 Disallow /event/*, /ajax/*, /contents/*。
      * VideoProc Advent Calendar / SoftOrbits / DoYourData 舊網址：實測 HTTP 404。
  - 付費增量 NT$0，單來源失敗不中斷整體 pipeline。
"""
from __future__ import annotations

import hashlib
import html as html_mod
import json
import re
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from urllib.parse import quote

import requests

TPE_TZ = timezone(timedelta(hours=8))
HEADERS = {
    "User-Agent": "DealsRadarBot/1.0 (+https://deals.mintung.com; public deals facts)",
    "Accept-Language": "zh-TW,zh;q=0.9,en;q=0.8",
}
TIMEOUT = 15
OLLAMA_URL = "http://127.0.0.1:11434/api/generate"
OLLAMA_MODEL = "qwen2.5:7b"

_CJK_RE = re.compile(r"[\u4e00-\u9fff]")
_NOISE_RE = re.compile(r"抽獎|填問卷|問卷調查|7\s*天試用|免費試用\s*7\s*天", re.I)


def _slug(*parts: str) -> str:
    raw = "|".join(str(p) for p in parts if p)
    return hashlib.sha1(raw.encode("utf-8", errors="ignore")).hexdigest()[:10]


def _ensure_zh_title(raw_title: str, zh_suffix: str) -> str:
    t = re.sub(r"\s+", " ", str(raw_title or "")).strip()
    if not t:
        return zh_suffix
    if _CJK_RE.search(t):
        return t[:120]
    suffix = f"（{zh_suffix}）"
    return t[: max(1, 120 - len(suffix))] + suffix


def _now_iso() -> str:
    return datetime.now(TPE_TZ).isoformat(timespec="seconds")


def fetch_hn_show_deals(min_points: int = 120, cap: int = 8) -> list[dict]:
    """Hacker News Algolia API：Show HN + open source/self-hosted/free tier，分數門檻寫死。"""
    now_iso = _now_iso()
    seen: set[str] = set()
    hits_all: list[dict] = []
    for kw in ("open source", "self-hosted", "free tier"):
        url = (
            "https://hn.algolia.com/api/v1/search"
            f"?tags=show_hn&query={quote(kw)}&numericFilters=points>{min_points}&hitsPerPage=10"
        )
        try:
            r = requests.get(url, headers=HEADERS, timeout=TIMEOUT)
            if r.status_code != 200:
                continue
            for h in r.json().get("hits", []):
                oid = str(h.get("objectID") or "").strip()
                if not oid or oid in seen:
                    continue
                seen.add(oid)
                hits_all.append(h)
        except Exception:
            continue
        time.sleep(0.3)

    hits_all.sort(key=lambda h: int(h.get("points") or 0), reverse=True)
    items: list[dict] = []
    for h in hits_all[:cap]:
        oid = str(h.get("objectID") or "")
        title = str(h.get("title") or "").strip()
        target_url = str(h.get("url") or f"https://news.ycombinator.com/item?id={oid}").strip()
        pts = int(h.get("points") or 0)
        created = str(h.get("created_at") or "")[:10]
        items.append(
            {
                "id": f"hn-show-{oid}",
                "title": _ensure_zh_title(title, "HN 熱門開源免費工具"),
                "category": "dev_tool",
                "original_price": None,
                "deal_price": f"{pts} 推",
                "code": None,
                "url": target_url,
                "expire_text": f"發佈：{created}（常駐開源／免費專案）" if created else "常駐開源專案",
                "source_note": f"來源：Hacker News Algolia Show HN API（{pts} points ≥ {min_points} 門檻）。",
                "source_platform": "Hacker News",
                "pinned": False,
                "image": None,
                "filter_pass": f"HN Show HN 實測 {pts} 分（門檻 ≥ {min_points}）",
                "direct_claim": True,
                "action_type": "direct_link",
                "published_at": created or datetime.now(TPE_TZ).strftime("%Y-%m-%d"),
                "checked_at": now_iso,
            }
        )
    return items


def fetch_ffd_diff_deals(cap: int = 6) -> list[dict]:
    """free-for.dev GitHub repo 最新 commit diff：僅收新增免費額度／DB／API 條目。"""
    now_iso = _now_iso()
    existing_urls = {
        "https://tailscale.com",
        "https://pages.cloudflare.com",
        "https://www.oracle.com/cloud/free/",
        "https://supabase.com",
        "https://resend.com",
        "https://uptimerobot.com",
        "https://www.figma.com",
        "https://aistudio.google.com/",
    }
    gh_headers = {**HEADERS, "Accept": "application/vnd.github+json"}
    r = requests.get(
        "https://api.github.com/repos/ripienaar/free-for-dev/commits?per_page=12",
        headers=gh_headers,
        timeout=TIMEOUT,
    )
    r.raise_for_status()
    commits = r.json()
    if not isinstance(commits, list):
        return []

    items: list[dict] = []
    seen_urls: set[str] = {u.rstrip("/").lower() for u in existing_urls}
    for cm in commits:
        if len(items) >= cap:
            break
        sha = str(cm.get("sha") or "")
        cdate = str(((cm.get("commit") or {}).get("author") or {}).get("date") or "")[:10]
        if not sha:
            continue
        try:
            cr = requests.get(
                f"https://api.github.com/repos/ripienaar/free-for-dev/commits/{sha}",
                headers=gh_headers,
                timeout=TIMEOUT,
            )
            if cr.status_code != 200:
                continue
            files = cr.json().get("files") or []
        except Exception:
            continue
        time.sleep(0.25)

        patch = "".join(str(f.get("patch") or "") for f in files if f.get("filename", "").endswith(".md"))
        for name, url, desc in re.findall(
            r"^\+\s*[\*\-]\s*\[([^\]]+)\]\((https?://[^)\s]+)\)\s*[-–—:]?\s*(.*)",
            patch,
            re.M,
        ):
            norm_u = url.rstrip("/").lower()
            if norm_u in seen_urls or _NOISE_RE.search(name + " " + desc):
                continue
            if "free" not in (name + " " + desc).lower() and "api" not in desc.lower() and "tier" not in desc.lower():
                continue
            seen_urls.add(norm_u)
            short_desc = re.sub(r"\s+", " ", desc).strip()[:90]
            items.append(
                {
                    "id": f"grant-ffd-diff-{_slug(norm_u)}",
                    "title": _ensure_zh_title(f"{name.strip()} — {short_desc[:50]}", "free-for.dev 新增免費額度"),
                    "category": "grant",
                    "original_price": None,
                    "deal_price": "免費層",
                    "code": None,
                    "url": url.strip(),
                    "expire_text": f"free-for.dev 新增：{cdate}（常駐免費層）",
                    "source_note": f"來源：GitHub ripienaar/free-for-dev commit {sha[:7]} diff（{cdate}）：{short_desc}",
                    "source_platform": "free-for.dev",
                    "pinned": False,
                    "image": None,
                    "filter_pass": f"free-for.dev commit diff 新增條目（{cdate}）",
                    "direct_claim": True,
                    "action_type": "direct_link",
                    "published_at": cdate or datetime.now(TPE_TZ).strftime("%Y-%m-%d"),
                    "checked_at": now_iso,
                }
            )
            if len(items) >= cap:
                break
    return items


def fetch_producthunt_free(cap: int = 6) -> list[dict]:
    """Product Hunt 公開 Atom RSS：篩選 open source / free / lifetime / beta / self-hosted。"""
    now_iso = _now_iso()
    r = requests.get("https://www.producthunt.com/feed", headers=HEADERS, timeout=TIMEOUT)
    r.raise_for_status()
    root = ET.fromstring(r.content)
    ns = {"a": "http://www.w3.org/2005/Atom"}
    kw_re = re.compile(r"\b(lifetime\s+free|free\s+for|free\s+tier|open[- ]source|self[- ]hosted|free\s+beta|beta)\b", re.I)

    items: list[dict] = []
    for entry in root.findall("a:entry", ns):
        title = html_mod.unescape((entry.findtext("a:title", "", ns) or "").strip())
        content = html_mod.unescape(re.sub(r"<[^>]+>", " ", entry.findtext("a:content", "", ns) or ""))
        if not kw_re.search(title + " " + content):
            continue
        if _NOISE_RE.search(title + " " + content):
            continue
        link_el = entry.find("a:link", ns)
        link = (link_el.get("href") if link_el is not None else "") or ""
        pub = (entry.findtext("a:published", "", ns) or "")[:10]
        if not link:
            continue
        summary = re.sub(r"\s+", " ", content).strip()[:90]
        items.append(
            {
                "id": f"ph-free-{_slug(link)}",
                "title": _ensure_zh_title(title, "Product Hunt 免費／開源新品"),
                "category": "dev_tool",
                "original_price": None,
                "deal_price": "免費／Beta",
                "code": None,
                "url": link,
                "expire_text": f"發佈：{pub}（新品免費／開源層）" if pub else "新品免費／開源層",
                "source_note": f"來源：Product Hunt 官方 RSS（{pub}）｜{summary}",
                "source_platform": "Product Hunt",
                "pinned": False,
                "image": None,
                "filter_pass": "Product Hunt RSS 關鍵字篩選（開源／免費／Beta）",
                "direct_claim": True,
                "action_type": "direct_link",
                "published_at": pub or datetime.now(TPE_TZ).strftime("%Y-%m-%d"),
                "checked_at": now_iso,
            }
        )
        if len(items) >= cap:
            break
    return items


def fetch_gog_free_games(cap: int = 6) -> list[dict]:
    """GOG 公開 Catalog API：嚴格濾掉 Demo/Prologue/DLC/Trial/Soundtrack，只收完整免費遊戲。"""
    now_iso = _now_iso()
    url = "https://catalog.gog.com/v1/catalog?limit=40&price=between:0,0&productType=in:game&order=desc:bestselling"
    r = requests.get(url, headers=HEADERS, timeout=TIMEOUT)
    r.raise_for_status()
    products = r.json().get("products", [])
    bad_re = re.compile(r"\b(demo|prologue|dlc|trial|soundtrack|artbook|beta|playtest|teaser|patch|editor|tool|sdk)\b", re.I)

    items: list[dict] = []
    for p in products:
        if not isinstance(p, dict):
            continue
        title = str(p.get("title") or "").strip()
        slug = str(p.get("slug") or "").strip()
        store_url = str(p.get("storeLink") or (f"https://www.gog.com/en/game/{slug}" if slug else "")).strip()
        if not title or not store_url or bad_re.search(title):
            continue
        price_obj = p.get("price") or {}
        if str(price_obj.get("final") or "").strip() not in ("$0.00", "0", "0.00", "FREE", ""):
            if float(str(price_obj.get("finalMoney", {}).get("amount") or "1")) > 0:
                continue
        img = str(p.get("coverHorizontal") or p.get("coverVertical") or "").strip() or None
        if img and img.startswith("//"):
            img = "https:" + img
        items.append(
            {
                "id": f"gog-free-{_slug(slug or store_url)}",
                "title": _ensure_zh_title(title, "GOG 免 DRM 免費完整版"),
                "category": "game_code",
                "original_price": None,
                "deal_price": "免費",
                "code": None,
                "url": store_url,
                "expire_text": "GOG 常駐免費完整版（永久入庫）",
                "source_note": "來源：GOG 公開 Catalog API（price=0），已排除 Demo／Prologue／DLC／Trial。",
                "source_platform": "GOG",
                "pinned": False,
                "image": img,
                "filter_pass": "GOG 完整版 100% 免費 · 免 DRM 永久入庫",
                "direct_claim": True,
                "action_type": "direct_link",
                "checked_at": now_iso,
            }
        )
        if len(items) >= cap:
            break
    return items


def fetch_pchome_onsale(cap: int = 6) -> list[dict]:
    """PChome 24h 公開每日特殺 API（ecapi-cdn）：僅收真實折價 >= 20% 且規格明確品。"""
    now_iso = _now_iso()
    r = requests.get("https://ecapi-cdn.pchome.com.tw/fsapi/cms/onsale", headers=HEADERS, timeout=TIMEOUT)
    r.raise_for_status()
    slots = r.json().get("data", [])
    now_slot = next((s for s in slots if s.get("status") == "now"), slots[0] if slots else None)
    if not now_slot:
        return []
    end_raw = str(now_slot.get("endTime") or "").strip()
    expires_at = end_raw[:10] if re.match(r"^\d{4}-\d{2}-\d{2}", end_raw) else None
    today_iso = datetime.now(TPE_TZ).strftime("%Y-%m-%d")
    if expires_at and expires_at < today_iso:
        return []

    candidates: list[tuple[int, dict]] = []
    for p in now_slot.get("products", []):
        pid = str(p.get("id") or "").strip()
        name = re.sub(r"\s+", " ", str(p.get("name") or "")).strip()
        pr = p.get("price") or {}
        orig = int(float(pr.get("origin") or 0))
        sale = int(float(pr.get("onsale") or 0))
        if not pid or not name or orig <= 0 or sale <= 0 or sale >= orig:
            continue
        disc_pct = round(((orig - sale) / orig) * 100)
        if disc_pct < 20 or disc_pct > 95:
            continue
        if _NOISE_RE.search(name):
            continue
        img = str(p.get("image") or "").strip() or None
        if img and img.startswith("/"):
            img = "https://cs-a.ecimg.tw" + img
        candidates.append(
            (
                disc_pct,
                {
                    "id": f"pchome-onsale-{pid}",
                    "title": f"PChome 24h 特殺｜{name[:68]}（-{disc_pct}%）",
                    "category": "eat_drink",
                    "original_price": f"NT${orig:,}",
                    "deal_price": f"NT${sale:,}",
                    "code": None,
                    "url": f"https://24h.pchome.com.tw/prod/{pid}",
                    "expire_text": f"截止：{end_raw[:16]}" if end_raw else "當檔限時特殺",
                    "expires_at": expires_at,
                    "source_note": f"來源：PChome 24h 官方限時瘋搶 API（原價 NT${orig:,} → 特殺 NT${sale:,}，省 {disc_pct}%）。",
                    "source_platform": "PChome 24h",
                    "pinned": False,
                    "image": img,
                    "baseline_note": f"PChome 原價 NT${orig:,} → 現殺 NT${sale:,}（省 NT${orig-sale:,} / -{disc_pct}%）",
                    "filter_pass": f"官方公開 API 實測折扣 {disc_pct}%（≥ 20%）",
                    "direct_claim": True,
                    "action_type": "direct_link",
                    "published_at": today_iso,
                    "checked_at": now_iso,
                },
            )
        )
    candidates.sort(key=lambda x: x[0], reverse=True)
    return [c[1] for c in candidates[:cap]]


def fetch_official_software_giveaways() -> list[dict]:
    """官方正版限免活動頁（VideoProc / Ashampoo，實測 HTTP 200；Email 領碼不造假碼）。"""
    now_iso = _now_iso()
    today_iso = datetime.now(TPE_TZ).strftime("%Y-%m-%d")
    out: list[dict] = []

    # 1) VideoProc official giveaway page
    try:
        r = requests.get("https://www.videoproc.com/giveaway/", headers=HEADERS, timeout=TIMEOUT)
        if r.status_code == 200 and "Giveaway Version" in r.text:
            m_ver = re.search(r"Giveaway Version\s+(V[\d.]+)", r.text, re.I)
            ver = m_ver.group(1) if m_ver else "限免版"
            out.append(
                {
                    "id": "soft-giveaway-videoproc",
                    "title": f"VideoProc Converter AI {ver}（官方頁領取序號・影片轉檔壓縮工具）",
                    "category": "app_free",
                    "original_price": None,
                    "deal_price": "官方限免領碼",
                    "code": None,
                    "url": "https://www.videoproc.com/giveaway/",
                    "expire_text": "限時官方限免（點擊確認活動頁）",
                    "source_note": f"來源：VideoProc 官方 giveaway 頁實測 HTTP 200（核查日 {today_iso}）；需於官方頁填 Email 領取個人合法序號，不含免費跨大版本升級。",
                    "source_platform": "VideoProc 官方",
                    "pinned": False,
                    "image": None,
                    "filter_pass": "官方正版限免活動頁 · Email 發碼不共用序號",
                    "direct_claim": True,
                    "action_type": "direct_link",
                    "checked_at": now_iso,
                }
            )
    except Exception:
        pass

    # 2) Ashampoo official free downloads page
    try:
        r = requests.get("https://www.ashampoo.com/en-us/free-downloads", headers=HEADERS, timeout=TIMEOUT)
        if r.status_code == 200:
            # Find Ashampoo product names in free downloads page
            found_prods = []
            for m in re.findall(r"Ashampoo\s+[A-Z][A-Za-z0-9\s-]{2,28}\b(?:FREE|Free|\d{1,2})\b", html_mod.unescape(r.text)):
                clean = re.sub(r"\s+", " ", m).strip()
                if clean not in found_prods:
                    found_prods.append(clean)
            if found_prods:
                sample = "、".join(found_prods[:3])
                out.append(
                    {
                        "id": "soft-giveaway-ashampoo-hub",
                        "title": f"Ashampoo 官方免費完整版軟體專區（含 {sample} 等）",
                        "category": "app_free",
                        "original_price": None,
                        "deal_price": "官方免費領碼",
                        "code": None,
                        "url": "https://www.ashampoo.com/en-us/free-downloads",
                        "expire_text": "常駐官方免費完整版",
                        "source_note": f"來源：Ashampoo 官方免費下載專區實測 HTTP 200（核查日 {today_iso}）；註冊免費帳號即可取得個人正版啟用授權。",
                        "source_platform": "Ashampoo 官方",
                        "pinned": False,
                        "image": None,
                        "filter_pass": "廠商官方免費授權專區 · 非破解非共用碼",
                        "direct_claim": True,
                        "action_type": "direct_link",
                        "checked_at": now_iso,
                    }
                )
    except Exception:
        pass

    return out


def _ollama_extract_promo_code(text: str) -> str | None:
    if not re.search(r"折扣碼|優惠碼|代碼|序號|輸入", text):
        return None
    prompt = (
        "請從以下台灣網購情報文字中，找出『單一公開可用的折扣碼/優惠碼』（排除推薦碼、邀請碼、個人分潤碼）。"
        "若無明確公開碼請回傳 {\"code\": \"\"}。只能輸出 JSON 物件 {\"code\": \"...\"}：\n\n"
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
        code = str(json.loads(resp.json().get("response") or "{}").get("code") or "").strip()
        if 3 <= len(code) <= 20 and code in text and not re.search(r"推薦|邀請|aff", code, re.I):
            return code
    except Exception:
        return None
    return None


def fetch_ptt_eshopping_codes(max_pages: int = 2, cap: int = 5) -> list[dict]:
    """PTT e-shopping 板近期 [情報] 貼文抽碼（嚴格驗證原文存在、無碼不灌水）。"""
    now = datetime.now(TPE_TZ)
    today_d = now.date()
    checked_at = now.isoformat(timespec="seconds")
    session = requests.Session()
    session.headers.update(HEADERS)
    session.cookies.set("over18", "1", domain="www.ptt.cc")

    pages = ["https://www.ptt.cc/bbs/e-shopping/index.html"]
    cands: list[dict] = []
    for idx in range(max_pages):
        if idx >= len(pages):
            break
        if idx > 0:
            time.sleep(0.8)
        r = session.get(pages[idx], timeout=12)
        if r.status_code != 200:
            continue
        if idx == 0:
            mp = re.search(r'href="(/bbs/e-shopping/index\d+\.html)"[^>]*>&lsaquo;\s*上頁', r.text)
            if mp:
                pages.append("https://www.ptt.cc" + mp.group(1))
        for blk in r.text.split('<div class="r-ent">')[1:]:
            mt = re.search(r'<a href="(/bbs/e-shopping/M\.[^"]+)">([^<]+)</a>', blk)
            md = re.search(r'<div class="date">\s*(\d{1,2})/(\d{1,2})\s*</div>', blk)
            if not mt or not md:
                continue
            title = html_mod.unescape(mt.group(2)).strip()
            if not re.search(r"\[(?:情報|省錢|折扣|優惠)\]|折扣碼|優惠碼", title):
                continue
            if _NOISE_RE.search(title) or re.search(r"抽獎|問卷|團購|合購|徵求", title):
                continue
            mm, dd = int(md.group(1)), int(md.group(2))
            yr = now.year - 1 if (now.month == 1 and mm == 12) else now.year
            try:
                pdate = datetime(yr, mm, dd, tzinfo=TPE_TZ).date()
            except ValueError:
                continue
            if not (0 <= (today_d - pdate).days <= 5):
                continue
            cands.append({"title": title, "url": "https://www.ptt.cc" + mt.group(1), "date": pdate.isoformat()})

    out: list[dict] = []
    for c in cands[:8]:
        if len(out) >= cap:
            break
        time.sleep(0.7)
        try:
            pr = session.get(c["url"], timeout=12)
            if pr.status_code != 200:
                continue
        except Exception:
            continue
        main_m = re.search(r'id="main-content"[^>]*>(.*?)(?:<span class="f2">※ 發信站|</div>\s*<div id="article-polling")', pr.text, re.S)
        main_txt = html_mod.unescape(re.sub(r"<[^>]+>", " ", main_m.group(1) if main_m else pr.text))
        if re.search(r"推薦碼|邀請碼|好友碼", main_txt):
            continue
        code = _ollama_extract_promo_code(main_txt)
        if not code:
            continue
        out.append(
            {
                "id": f"ptt-eshop-{_slug(c['url'], code)}",
                "title": f"PTT 網購｜{c['title'][:65]}",
                "category": "coupon",
                "original_price": None,
                "deal_price": "輸碼優惠",
                "code": code,
                "url": c["url"],
                "expire_text": "期限未明（點擊查看原文說明）",
                "expires_at": None,
                "source_note": f"來源：PTT e-shopping 板 {c['date']}（Ollama 輔助抽碼並驗證原文存在）。",
                "source_platform": "PTT e-shopping",
                "pinned": False,
                "image": None,
                "filter_pass": "PTT 網購近期情報 · 原文核對有公開代碼",
                "direct_claim": True,
                "action_type": "copy_and_open",
                "published_at": c["date"],
                "checked_at": checked_at,
            }
        )
    return out


if __name__ == "__main__":
    for nm, fn in [
        ("HN Show", fetch_hn_show_deals),
        ("FFD Diff", fetch_ffd_diff_deals),
        ("ProductHunt", fetch_producthunt_free),
        ("GOG Free", fetch_gog_free_games),
        ("PChome Onsale", fetch_pchome_onsale),
        ("Soft Giveaways", fetch_official_software_giveaways),
        ("PTT e-shopping", fetch_ptt_eshopping_codes),
    ]:
        try:
            rows = fn()
            print(f"[ok] {nm}: {len(rows)} -> {[r['id'] for r in rows[:3]]}")
        except Exception as e:
            print(f"[err] {nm}: {e}")
