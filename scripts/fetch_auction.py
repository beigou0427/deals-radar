#!/usr/bin/env python3
"""
撿漏吧 (Deals Radar) — 台灣政府拍賣抓取模組（P1）。

來源（免 API Key、合法公開資料、低頻禮貌抓取、遵守 robots.txt）：
  1. 臺北惜物網（shwoo.gov.taipei）公開 HTML — robots.txt Allow: /shwoo/
     篩選一般人有感標的（3C / 車輛 / 家電 / 相機 / 音響 / 珠寶等），上限 6 筆。
  2. 財政部關務署四關標售公告（web.customs.gov.tw）— robots.txt 僅 Disallow: /download/
     臺北關／臺中關／基隆關／高雄關通信標售公告，僅留截標／開標日未過場次，上限 2 筆。
  3. 法務部查扣變價專區（auction.moj.gov.tw）— robots.txt 無 disallow
     篩選拍賣日未過之公告，上限 2 筆。
  4. 法務部行政執行署動產拍賣查詢（tpkonsale.moj.gov.tw/Chattel）— 官方入口
     受圖形驗證碼保護故不繞過，僅確認 HTTP 200 後提供官方入口與下場 123 聯合拍賣日，上限 1 筆。
  5. 財政部國有財產署 OpenAPI（od.fnp.gov.tw/api/Json/9655）— 政府資料開放授權
     篩選未停標且開標日未過之標售不動產（排於動產之後），上限 2 筆。

誠實原則：不估市價、不造假折價（original_price 一律 None）。
"""
from __future__ import annotations

import hashlib
import html
import re
import time
from datetime import date, datetime, timedelta, timezone
from urllib.parse import parse_qs, urljoin, urlparse

import requests

UA = "DealsRadar/1.0 (deals.mintung.com; contact via Threads @beigou0427)"
HEADERS = {"User-Agent": UA, "Accept": "text/html,application/json;q=0.9"}
TIMEOUT = 20

SHWOO_BASE = "https://shwoo.gov.taipei"
SHWOO_LIST_URL = f"{SHWOO_BASE}/shwoo/browse/browse00/advancedQuery"
FNP_JSON_URL = "https://od.fnp.gov.tw/api/Json/9655"
CUSTOMS_BASE = "https://web.customs.gov.tw"
CUSTOMS_OFFICES = (
    ("臺北關", "taipei", f"{CUSTOMS_BASE}/taipei/multiplehtml/120"),
    ("臺中關", "taichung", f"{CUSTOMS_BASE}/taichung/multiplehtml/396"),
    ("基隆關", "keelung", f"{CUSTOMS_BASE}/keelung/multiplehtml/572"),
    ("高雄關", "kaohsiung", f"{CUSTOMS_BASE}/kaohsiung/multiplehtml/541"),
)
CUSTOMS_EXCLUDE_WORDS = ("不予開標", "結果", "停止標售", "決標", "已報廢", "無法決標")
MOJ_AUCTION_BASE = "https://auction.moj.gov.tw"
MOJ_AUCTION_LIST_URL = f"{MOJ_AUCTION_BASE}/1724/1726/"
TPK_CHATTEL_URL = "https://www.tpkonsale.moj.gov.tw/Chattel"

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


def _roc_ymd_from_text(text: str) -> str:
    s = (text or "").strip()
    m_iso = re.search(r"\b(20\d{2})-(\d{1,2})-(\d{1,2})\b", s)
    if m_iso:
        y, mo, d = int(m_iso.group(1)), int(m_iso.group(2)), int(m_iso.group(3))
        try:
            return date(y, mo, d).strftime("%Y-%m-%d")
        except ValueError:
            return ""
    m_roc = re.search(r"(\d{2,3})\s*(?:年|-|/)\s*(\d{1,2})\s*(?:月|-|/)\s*(\d{1,2})\s*日?", s)
    if m_roc:
        y = int(m_roc.group(1)) + 1911
        mo = int(m_roc.group(2))
        d = int(m_roc.group(3))
        try:
            return date(y, mo, d).strftime("%Y-%m-%d")
        except ValueError:
            return ""
    return ""


def _extract_all_roc_ymds(text: str) -> list[str]:
    found: list[str] = []
    for m in re.finditer(r"(\d{2,3})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日", text or ""):
        y = int(m.group(1)) + 1911
        mo = int(m.group(2))
        d = int(m.group(3))
        try:
            found.append(date(y, mo, d).strftime("%Y-%m-%d"))
        except ValueError:
            continue
    return found


def _extract_latest_future_date(text: str, today: str) -> str:
    """從公告內文優先抓取截標／開標附近的未來日期，避免誤抓發文日。"""
    clean = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", text or "")))
    priority: list[str] = []
    for m in re.finditer(r"(?:截標|開標)[^。；\n]{0,40}?(\d{2,3}\s*年\s*\d{1,2}\s*月\s*\d{1,2}\s*日)", clean):
        priority.extend(_extract_all_roc_ymds(m.group(1)))
    future_prio = sorted(d for d in priority if d >= today)
    if future_prio:
        return future_prio[0]
    future_all = sorted(d for d in _extract_all_roc_ymds(clean) if d >= today)
    return future_all[-1] if future_all else ""


def _next_123_date(today_date: date) -> str:
    """計算下一個「123 全國聯合拍賣日」（每月第一個星期二）。"""
    for offset in (0, 1, 2):
        y = today_date.year + (today_date.month - 1 + offset) // 12
        m = (today_date.month - 1 + offset) % 12 + 1
        first = date(y, m, 1)
        days_to_tue = (1 - first.weekday()) % 7
        first_tue = first + timedelta(days=days_to_tue)
        if first_tue >= today_date:
            return first_tue.strftime("%Y-%m-%d")
    return today_date.strftime("%Y-%m-%d")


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
                    "direct_claim": True,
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
                    "direct_claim": True,
                },
            )
        )

    candidates.sort(key=lambda x: x[0])
    return [c[1] for c in candidates[:limit]]


def fetch_customs(limit: int = 2) -> list[dict]:
    """財政部關務署四關標售公告：低頻讀公開列表，僅留近期且截標／開標日未過場次。"""
    today_dt = datetime.now(timezone.utc).astimezone().date()
    today = today_dt.strftime("%Y-%m-%d")
    cutoff = (today_dt - timedelta(days=45)).strftime("%Y-%m-%d")
    candidates: list[tuple[str, str, dict]] = []
    seen_urls: set[str] = set()

    for idx, (office, slug, list_url) in enumerate(CUSTOMS_OFFICES):
        if idx > 0:
            time.sleep(1.0)
        try:
            resp = _get_with_retry(list_url, "text/html,application/xhtml+xml")
            resp.encoding = "utf-8"
        except Exception:  # noqa: BLE001 — 單一關區失敗不影響其他關區
            continue

        rows = re.findall(
            r'<a[^>]+href="([^"]*singlehtml/\d+\?cntId=[^"]+)"[^>]*>(.*?)</a>.*?<td[^>]*發布日期[^>]*>\s*<span>([^<]+)</span>',
            resp.text,
            re.I | re.S,
        )
        for href, raw_title, raw_date in rows:
            title = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", raw_title))).strip()
            title = title.lstrip("\u200b").strip()
            if not title or any(bad in title for bad in CUSTOMS_EXCLUDE_WORDS):
                continue
            pub_ymd = _roc_ymd_from_text(raw_date)
            if not pub_ymd or pub_ymd < cutoff:
                continue

            abs_url = urljoin(f"{CUSTOMS_BASE}/", href)
            if abs_url in seen_urls:
                continue
            seen_urls.add(abs_url)

            time.sleep(0.8)
            try:
                detail = _get_with_retry(abs_url, "text/html,application/xhtml+xml")
                detail.encoding = "utf-8"
            except Exception:  # noqa: BLE001
                continue

            bid_ymd = _extract_latest_future_date(detail.text, today)
            if not bid_ymd or bid_ymd < today:
                continue

            cnt_id = (parse_qs(urlparse(abs_url).query).get("cntId") or [""])[0]
            short_id = cnt_id[:12] if cnt_id else hashlib.sha1(abs_url.encode("utf-8")).hexdigest()[:12]
            candidates.append(
                (
                    bid_ymd,
                    pub_ymd,
                    {
                        "id": f"auction-customs-{slug}-{short_id}",
                        "title": f"【關務署｜{office}】{title}"[:120],
                        "category": "auction",
                        "original_price": None,
                        "deal_price": "海關標售公告",
                        "code": None,
                        "url": abs_url,
                        "expire_text": f"截標／開標：{bid_ymd}",
                        "source_note": "財政部關務署通信標售充公私貨及逾期貨物，看貨與押標金規定詳見官方公告（未估市價）。",
                        "pinned": False,
                        "image": None,
                        "baseline_note": f"發布 {pub_ymd}｜開標／截標 {bid_ymd}｜通信投標（海關公開標售，未估市價）",
                        "filter_pass": "財政部關務署公開標售 · 已排除不予開標／結果與過期場次",
                        "direct_claim": True,
                    },
                )
            )

    candidates.sort(key=lambda x: (x[0], x[1]))
    return [c[2] for c in candidates[:limit]]


def fetch_moj_auction(limit: int = 2) -> list[dict]:
    """法務部查扣變價專區（auction.moj.gov.tw）：僅留拍賣日未過公告。"""
    today = _today_ymd()
    resp = _get_with_retry(MOJ_AUCTION_LIST_URL, "text/html,application/xhtml+xml")
    resp.encoding = "utf-8"

    candidates: list[tuple[str, dict]] = []
    seen_ids: set[str] = set()
    for block_li, block_tr in re.findall(r"<li[^>]*>(.*?)</li>|<tr[^>]*>(.*?)</tr>", resp.text, re.I | re.S):
        block = block_li or block_tr
        lm = re.search(r'<a[^>]+href="(/1724/1726/(\d+)/post)"[^>]*>(.*?)</a>', block, re.I | re.S)
        if not lm:
            continue
        href, post_id, raw_title = lm.group(1), lm.group(2), lm.group(3)
        if post_id in seen_ids:
            continue
        title = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", raw_title))).strip()
        auc_dates = _extract_all_roc_ymds(title)
        if not auc_dates:
            continue
        # 遇延期公告（如原訂 X 日延期至 Y 日）取最新日期
        auc_ymd = max(auc_dates)
        if auc_ymd < today:
            continue

        seen_ids.add(post_id)
        dm = re.search(r"(\d{3}-\d{2}-\d{2}|\d{4}-\d{2}-\d{2})", block)
        pub_ymd = _roc_ymd_from_text(dm.group(1)) if dm else ""
        pub_txt = f"發布 {pub_ymd}｜" if pub_ymd else ""
        candidates.append(
            (
                auc_ymd,
                {
                    "id": f"auction-moj-{post_id}",
                    "title": f"【法務部變價】{title}"[:120],
                    "category": "auction",
                    "original_price": None,
                    "deal_price": "檢察署拍賣公告",
                    "code": None,
                    "url": f"{MOJ_AUCTION_BASE}{href}",
                    "expire_text": f"拍賣：{auc_ymd}",
                    "source_note": "法務部所屬檢察機關查扣／沒收物變價拍賣公告，詳情請見官方原文與清冊（未估市價）。",
                    "pinned": False,
                    "image": None,
                    "baseline_note": f"{pub_txt}拍賣日 {auc_ymd}（法務部查扣變價專區，未估市價）",
                    "filter_pass": "法務部查扣變價專區公開公告 · 拍賣日未過",
                    "direct_claim": True,
                },
            )
        )

    candidates.sort(key=lambda x: x[0])
    return [c[1] for c in candidates[:limit]]


def fetch_tpk_auction(limit: int = 1) -> list[dict]:
    """法務部行政執行署動產拍賣查詢入口：確認官方頁可達，尊重驗證碼不繞過。"""
    resp = _get_with_retry(TPK_CHATTEL_URL, "text/html,application/xhtml+xml")
    if resp.status_code != 200:
        raise ValueError(f"行政執行署查詢頁回應非 200: {resp.status_code}")

    today_dt = datetime.now(timezone.utc).astimezone().date()
    next_123_ymd = _next_123_date(today_dt)
    items = [
        {
            "id": "auction-tpk-123-chattel",
            "title": "【行政執行署】全國 13 分署動產拍賣查詢（車輛／精品／股票／3C）",
            "category": "auction",
            "original_price": None,
            "deal_price": "官方查詢入口",
            "code": None,
            "url": TPK_CHATTEL_URL,
            "expire_text": f"下場 123 聯合拍賣：{next_123_ymd} 15:00",
            "source_note": "法務部行政執行署每月第一個週二 15:00 舉辦 123 全國聯合拍賣；因官方查詢頁設有圖形驗證碼，本站不繞過，請直接點官方系統依分署與動產類別檢索。",
            "pinned": False,
            "image": None,
            "baseline_note": f"每月首週二 15:00 聯拍（下場 {next_123_ymd}）｜官方動產系統免登入但須手動輸驗證碼（未估市價）",
            "filter_pass": "法務部行政執行署官方入口查證（HTTP 200）· 尊重驗證碼不繞過",
            "direct_claim": False,
            "manual_reason": "官方查詢系統含驗證碼，需手動輸入驗證碼搜尋標的",
            "action_type": "guide_modal",
            "how_to_claim": "1. 點下方連結開啟法務部行政執行署動產拍賣系統。\n2. 手動輸入圖形驗證碼並選取分署與拍賣類別（車輛／3C／精品）。\n3. 查詢下場 123 全國聯合拍賣標的與底價。",
        }
    ]
    return items[:limit]


if __name__ == "__main__":
    shwoo = fetch_shwoo()
    print(f"[ok] 臺北惜物網: {len(shwoo)} 筆")
    for it in shwoo:
        print(f"  - [{it['id']}] {it['deal_price']} | {it['expire_text']} | {it['title']}")
    customs = fetch_customs()
    print(f"[ok] 財政部關務署: {len(customs)} 筆")
    for it in customs:
        print(f"  - [{it['id']}] {it['deal_price']} | {it['expire_text']} | {it['title']}")
    moj = fetch_moj_auction()
    print(f"[ok] 法務部查扣變價: {len(moj)} 筆")
    for it in moj:
        print(f"  - [{it['id']}] {it['deal_price']} | {it['expire_text']} | {it['title']}")
    tpk = fetch_tpk_auction()
    print(f"[ok] 行政執行署動產查詢入口: {len(tpk)} 筆")
    for it in tpk:
        print(f"  - [{it['id']}] {it['deal_price']} | {it['expire_text']} | {it['title']}")
    fnp = fetch_fnp()
    print(f"[ok] 國產署 OpenAPI: {len(fnp)} 筆")
    for it in fnp:
        print(f"  - [{it['id']}] {it['deal_price']} | {it['expire_text']} | {it['title']}")
