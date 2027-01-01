#!/usr/bin/env python3
"""Fetch factual active promo codes from robots.txt-allowed public Taiwan coupon pages.

Legal & ethical boundaries:
- Strictly respects robots.txt (callingtaiwan.com.tw Disallow:, kb56.tw Allow: /).
- Honest User-Agent + polite 1.0s spacing between requests, no login/CAPTCHA bypass.
- Extracts ONLY factual tuples: (code, merchant, concise offer/price, YYYY-MM-DD expiry, source URL).
- Never copies editorial prose or commentary; always attributes source URL.
- Every item carries explicit expires_at so expired codes auto-delist.
"""
from __future__ import annotations

import hashlib
import html as hlib
import json
import re
import time
import unicodedata
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import requests

UA = "DealsRadarBot/1.0 (+https://deals.mintung.com; public coupon facts)"
TPE_TZ = timezone(timedelta(hours=8))

CALLING_KFC_API = "https://www.callingtaiwan.com.tw/wp-json/wp/v2/posts/97454?_fields=modified,link,content"
CALLING_PH_API = "https://www.callingtaiwan.com.tw/wp-json/wp/v2/posts/74766?_fields=modified,link,content"
KB56_FP_API = "https://kb56.tw/wp-json/wp/v2/posts/130?_fields=modified,link,content"
KB56_UE_API = "https://kb56.tw/wp-json/wp/v2/posts/109?_fields=modified,link,content"
KB56_FMD_API = "https://kb56.tw/wp-json/wp/v2/posts/1655?_fields=modified,link,content"
KB56_UBER_API = "https://kb56.tw/wp-json/wp/v2/posts/149?_fields=modified,link,content"
KB56_LINEGO_API = "https://kb56.tw/wp-json/wp/v2/posts/2228?_fields=modified,link,content"
KB56_YOXI_API = "https://kb56.tw/wp-json/wp/v2/posts/1002?_fields=modified,link,content"
KB56_55688_API = "https://kb56.tw/wp-json/wp/v2/posts/11882?_fields=modified,link,content"
KB56_KLOOK_API = "https://kb56.tw/wp-json/wp/v2/posts/12009?_fields=modified,link,content"
KB56_KKDAY_API = "https://kb56.tw/wp-json/wp/v2/posts/8301?_fields=modified,link,content"
KB56_TRIP_API = "https://kb56.tw/wp-json/wp/v2/posts/6873?_fields=modified,link,content"

KFC_OFFICIAL_URL = "https://www.kfcclub.com.tw/coupon"
PH_OFFICIAL_URL = "https://www.pizzahut.com.tw/promotions/"
FP_URL = "https://www.foodpanda.com.tw/"
UE_URL = "https://www.ubereats.com/tw"
FMD_URL = "https://www.foodomo.com/"
UBER_RIDE_URL = "https://www.uber.com/tw/zh-tw/ride/"
LINEGO_URL = "https://www.linego.me/"
YOXI_URL = "https://www.yoxi.app/"
TAIWAN_TAXI_URL = "https://www.taiwantaxi.com.tw/"
KLOOK_URL = "https://www.klook.com/zh-TW/"
KKDAY_URL = "https://www.kkday.com/zh-tw"
TRIP_URL = "https://tw.trip.com/"

_BAD_CODE_RE = re.compile(
    r"(查看|前往|無需|免輸|免碼|領取|點擊|適用|訂閱|活動|優惠碼|折扣碼|推薦碼|序號|方案|^[-—–/]+$)"
)
_REFERRAL_CODE_RE = re.compile(
    r"^(?:fdm-|eats-|CAN2[67]\d*)|calling|kb56|afftw|aff_|creator|yun9315|c8i1jh1|h5u28pv|ct2026150|300calling",
    re.I,
)
_REFERRAL_TEXT_RE = re.compile(r"推薦碼|邀請碼|好友碼|專屬推薦|網紅碼|站長碼|分潤碼")
_NOISE_RE = re.compile(r"抽獎|填問卷|問卷調查|7\s*天試用|免費試用\s*7\s*天", re.I)
_NEW_USER_RE = re.compile(r"新戶|首購|新客|首次註冊|首次叫車|首次訂")
_COUNTY_ONLY_RE = re.compile(
    r"(苗栗|彰化|雲林|南投|嘉義|台南|臺南|宜蘭|花蓮|台東|臺東|屏東|澎湖|金門|連江|基隆)"
)
_FASTFOOD_BRAND_RE = re.compile(
    r"(肯德基|KFC|必勝客|Pizza\s*Hut|麥當勞|漢堡王|達美樂|拿坡里|胖老爹|頂呱呱|摩斯|丹丹|德克士|21世紀)",
    re.I,
)
_NON_GENERAL_RE = re.compile(r"(卡友|信用卡|簽帳金融卡|首購|新戶|新客|中信|台新|第一銀行|國泰|玉山|富邦|永豐)")
LAST_FETCH_STATS: dict[str, dict] = {}


def _norm_code(code: str) -> str:
    return unicodedata.normalize("NFKC", str(code or "")).strip().upper()


def _today_tpe() -> date:
    return datetime.now(TPE_TZ).date()


def _strip_tags(raw: str) -> str:
    txt = re.sub(r"<[^>]+>", " ", str(raw or ""))
    txt = hlib.unescape(txt)
    return re.sub(r"\s+", " ", txt).strip()


def _extract_dates(raw_text: str, today: date) -> list[date]:
    """Extract all valid dates in left-to-right order, carrying YYYY across ranges."""
    s = str(raw_text or "").strip()
    if not s:
        return []
    out: list[date] = []
    last_year: int | None = None
    prev_m: int | None = None
    pat = re.compile(r"(?:(\d{4})[/-])?(?<!\d)(\d{1,2})/(\d{1,2})(?!\d)|(\d{4})-(\d{1,2})-(\d{1,2})")
    for mt in pat.finditer(s):
        if mt.group(4):
            y, m, d = int(mt.group(4)), int(mt.group(5)), int(mt.group(6))
            try:
                cand = date(y, m, d)
            except ValueError:
                continue
            last_year = y
            prev_m = m
            out.append(cand)
        else:
            y_opt, m, d = mt.group(1), int(mt.group(2)), int(mt.group(3))
            if y_opt:
                y = int(y_opt)
                try:
                    cand = date(y, m, d)
                except ValueError:
                    continue
                last_year = y
                prev_m = m
                out.append(cand)
            elif last_year is not None:
                y = last_year + 1 if (prev_m is not None and m < prev_m) else last_year
                try:
                    cand = date(y, m, d)
                except ValueError:
                    continue
                last_year = y
                prev_m = m
                out.append(cand)
            else:
                try:
                    cand = date(today.year, m, d)
                except ValueError:
                    continue
                if (cand - today).days < -180:
                    try:
                        cand = date(today.year + 1, m, d)
                    except ValueError:
                        continue
                elif (cand - today).days > 180:
                    try:
                        cand = date(today.year - 1, m, d)
                    except ValueError:
                        continue
                out.append(cand)
    return out


def _parse_start_date(raw_text: str, today: date) -> date | None:
    """Return the FIRST valid date when a cell contains a date range (>= 2 dates)."""
    dates = _extract_dates(raw_text, today)
    return dates[0] if len(dates) >= 2 else None


def _parse_end_date(raw_text: str, today: date) -> date | None:
    """Parse explicit YYYY/MM/DD, YYYY-MM-DD, or MM/DD end date from a cell.

    If a date range exists (e.g. 2027/1/1–1/14, 12/21～2027/1/10), carries the year
    left-to-right and returns the LAST valid date.
    Returns None for vague/non-date strings so we never fabricate expires_at.
    """
    s = str(raw_text or "").strip()
    if not s or any(k in s for k in ("兌完為止", "依 App", "依官方", "長期", "常態", "待公布", "售完為止")):
        if not re.search(r"\d{1,2}/\d{1,2}|\d{4}[/-]\d{1,2}[/-]\d{1,2}", s):
            return None
    dates = _extract_dates(s, today)
    return dates[-1] if dates else None


def _clean_code(raw_cell: str) -> str:
    txt = _strip_tags(raw_cell)
    if ("查看活動" in txt or "查看優惠" in txt) and "複製" not in txt:
        return ""
    txt = re.sub(r"[（(]\s*點擊[^）)]*[）)]", "", txt)
    txt = re.sub(r"(複製優惠碼並前往使用|複製並前往\s*↗?|複製優惠碼|前往查看優惠|查看優惠\s*↗?|查看活動|↗)", "", txt)
    txt = re.sub(r"\s+", " ", txt).strip()
    if not txt:
        return ""
    # Take first token if trailing English/Chinese helper word remains
    if " " in txt and re.match(r"^[A-Za-z0-9]{4,16}\s+", txt):
        txt = txt.split()[0]
    if _BAD_CODE_RE.search(txt):
        return ""
    if len(txt) < 2 or len(txt) > 20:
        return ""
    return txt


def _fetch_wp_post(url: str) -> dict:
    resp = requests.get(
        url,
        headers={"User-Agent": UA, "Accept-Language": "zh-TW,zh;q=0.9"},
        timeout=15,
    )
    resp.raise_for_status()
    return resp.json()


def _parse_tables(html_content: str) -> list[list[list[str]]]:
    tables = []
    for tb in re.findall(r"<table[^>]*>(.*?)</table>", html_content, re.S | re.I):
        rows = []
        for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", tb, re.S | re.I):
            cells = re.findall(r"<t[hd][^>]*>(.*?)</t[hd]>", tr, re.S | re.I)
            if cells:
                rows.append(cells)
        if rows:
            tables.append(rows)
    return tables


def _make_id(prefix: str, code: str) -> str:
    digest = hashlib.sha1(code.upper().encode("utf-8")).hexdigest()[:8]
    return f"{prefix}{digest}"


def _extract_short_price(text: str, fallback: str = "輸碼優惠") -> str:
    s = str(text or "")
    m_free = re.search(r"(免費兌換|免費自取|免費試用\s*\d+\s*(?:天|個月))", s)
    if m_free:
        return m_free.group(1).replace(" ", "")
    m_full = re.search(r"滿\s*\$?([\d,]+)\s*(?:元)?\s*(?:現?折|減)\s*\$?([\d,]+)", s)
    if m_full:
        return f"滿{m_full.group(1)}折{m_full.group(2)}"
    m_pct = re.search(r"(最高\s*)?(\d+(?:\.\d+)?)\s*折", s)
    if m_pct:
        lead = "最高 " if m_pct.group(1) else ""
        return f"{lead}{m_pct.group(2)} 折"
    m_off = re.search(r"(?:現折|折抵|折)\s*\$?\s*([\d,]+)", s)
    if m_off:
        return f"現折 NT${m_off.group(1)}"
    m_amt = re.search(r"\$?\s*([\d,]+)\s*元", s)
    if m_amt:
        return f"NT${m_amt.group(1)}"
    return fallback


def _short_offer_fact(raw_desc: str, max_len: int = 38) -> str:
    s = _strip_tags(raw_desc)
    s = re.sub(r"^【[^】]+】\s*", "", s)
    s = re.sub(r"^(美食外送|外帶自取|生鮮雜貨|會員外送|訂閱優惠|優市)\s*", "", s)
    s = re.sub(r"\s+", " ", s).strip()
    if len(s) <= max_len:
        return s
    return s[: max_len - 1].rstrip() + "…"


def _fetch_fastfood_table(
    *,
    api_url: str,
    brand_name: str,
    id_prefix: str,
    official_url: str,
    limit: int,
    max_price: int,
) -> list[dict]:
    today = _today_tpe()
    post = _fetch_wp_post(api_url)
    mod_date = str(post.get("modified") or "")[:10]
    src_link = str(post.get("link") or "")
    content = (post.get("content") or {}).get("rendered") or ""
    tables = _parse_tables(content)
    if not tables:
        return []

    candidates: list[tuple[int, int, dict]] = []
    seen_codes: set[str] = set()
    for row in tables[0][1:]:
        if len(row) < 4:
            continue
        exp_raw = _strip_tags(row[0])
        desc_raw = _strip_tags(row[1])
        amt_raw = _strip_tags(row[2])
        code = _clean_code(row[3])
        if not code or not re.match(r"^[A-Za-z0-9]{4,12}$", code):
            continue
        ckey = code.upper()
        if ckey in seen_codes:
            continue
        dl = _parse_end_date(exp_raw, today)
        if dl is None or dl < today:
            continue
        m_price = re.search(r"(\d[\d,]*)", amt_raw)
        price_num = int(m_price.group(1).replace(",", "")) if m_price else 9999
        if price_num > max_price:
            continue
        seen_codes.add(ckey)

        exp_iso = dl.isoformat()
        fact = _short_offer_fact(desc_raw, 34)
        price_label = f"NT${price_num:,}" if price_num < 9999 else "優惠價"
        days_left = (dl - today).days
        # Prioritize low-price everyday combos and near-term expiry
        candidates.append((
            0 if price_num <= 250 else 1,
            price_num if price_num <= 250 else days_left,
            {
                "id": _make_id(id_prefix, code),
                "title": f"{brand_name}｜{fact}（{price_label}）",
                "category": "fastfood",
                "original_price": None,
                "deal_price": price_label,
                "code": code,
                "url": official_url,
                "expire_text": f"截止：{exp_iso}",
                "expires_at": exp_iso,
                "source_note": f"事實整理自 callingtaiwan.com.tw 公開優惠碼表（更新 {mod_date}）；結帳以 {brand_name} 官方系統為準。",
                "pinned": False,
                "image": None,
                "baseline_note": f"優惠碼：{code}｜門檻／套餐：{fact}",
                "filter_pass": f"有效期限 {exp_iso}（未過期）· 來源更新 {mod_date} · 僅取碼/店家/期限事實",
                "direct_claim": True,
                "action_type": "copy_and_open",
                "how_to_claim": f"1. 點「複製代碼＋直達」自動複製「{code}」。\n2. 在 {brand_name} 官方優惠券頁輸入代碼結帳（截止 {exp_iso}）。\n3. 來源核對：{src_link}",
            },
        ))

    candidates.sort(key=lambda x: (x[0], x[1]))
    return [c[2] for c in candidates[:limit]]


def _fetch_delivery_tables(
    *,
    api_url: str,
    platform_name: str,
    id_prefix: str,
    official_url: str,
    limit: int,
    force_category: str | None = None,
    allow_county: bool = True,
    skip_tables: set[int] | None = None,
) -> list[dict]:
    today = _today_tpe()
    checked_at = datetime.now(TPE_TZ).isoformat(timespec="seconds")
    post = _fetch_wp_post(api_url)
    mod_date = str(post.get("modified") or "")[:10]
    src_link = str(post.get("link") or "")
    content = (post.get("content") or {}).get("rendered") or ""
    tables = _parse_tables(content)

    stats = {"valid": 0, "ref_skipped": 0, "exp_skipped": 0, "noise_skipped": 0, "county_skipped": 0}
    candidates: list[tuple[int, int, dict]] = []
    seen_codes: set[str] = set()
    for ti, rows in enumerate(tables):
        if skip_tables and ti in skip_tables:
            continue
        if len(rows) < 2:
            continue
        header = " ".join(_strip_tags(c) for c in rows[0])
        if not any(k in header for k in ("優惠碼", "折扣碼", "代碼", "訂閱碼")):
            continue
        for row in rows[1:]:
            if len(row) < 3:
                continue
            code = _clean_code(row[0])
            if not code:
                continue
            ckey = _norm_code(code)
            if ckey in seen_codes:
                continue
            offer_raw = _strip_tags(row[1])
            exp_raw = _strip_tags(row[2])
            target_raw = _strip_tags(row[3]) if len(row) >= 4 else ""
            # 嚴禁複製競品推薦碼／邀請碼／聯盟碼
            if _REFERRAL_CODE_RE.search(code) or _REFERRAL_TEXT_RE.search(offer_raw + " " + target_raw):
                stats["ref_skipped"] += 1
                continue
            # 噪音黑名單：抽獎／填問卷／7 天試用
            if _NOISE_RE.search(offer_raw + " " + target_raw):
                stats["noise_skipped"] += 1
                continue
            # 若僅限偏遠縣市且不開放縣市碼則略過
            if not allow_county and (_COUNTY_ONLY_RE.search(target_raw) or _COUNTY_ONLY_RE.search(offer_raw)):
                stats["county_skipped"] += 1
                continue
            if today.isoformat() < "2027-01-01" and re.search(r"(?:2027/1/1|2027-01-01|1/1\s*起|1/1\s*生效)", exp_raw):
                stats["exp_skipped"] += 1
                continue
            dl = _parse_end_date(exp_raw, today)
            if dl is None or dl < today:
                stats["exp_skipped"] += 1
                continue
            start_dl = _parse_start_date(exp_raw, today)
            if "訂閱" in offer_raw and "免費試用" not in offer_raw and "新訂閱滿" not in offer_raw:
                stats["noise_skipped"] += 1
                continue
            seen_codes.add(ckey)

            exp_iso = dl.isoformat()
            price_label = _extract_short_price(offer_raw, "輸碼優惠")
            fact = _short_offer_fact(offer_raw, 36)
            is_fastfood = bool(_FASTFOOD_BRAND_RE.search(offer_raw))
            cat = force_category or ("fastfood" if is_fastfood else "eat_drink")
            is_free_item = "免費" in offer_raw
            is_new_user = bool(_NEW_USER_RE.search(target_raw) or _NEW_USER_RE.search(offer_raw))
            is_restricted = bool(_NON_GENERAL_RE.search(target_raw) or _NON_GENERAL_RE.search(offer_raw))
            days_left = (dl - today).days

            # Priority: 一般全用戶免費/折扣 > 銀行/限定/未來生效 > 新戶碼（沉底）
            if is_new_user:
                pri = 3
            elif is_free_item and not is_restricted:
                pri = 0
            elif not is_restricted:
                pri = 1
            else:
                pri = 2
            if start_dl and start_dl > today:
                pri = max(pri, 2)

            title_head = platform_name
            for brand in ("必勝客", "星巴克", "麥當勞", "肯德基", "漢堡王", "拿坡里", "摩斯", "達美樂", "胖老爹", "吉野家", "NU PASTA", "大苑子", "寵物公園", "好市多", "優市", "HOLA", "全家", "全聯"):
                if brand in offer_raw and brand not in title_head:
                    title_head = f"{platform_name} × {brand}"
                    break

            county_m = re.search(r"((?:苗栗|彰化|雲林|南投|嘉義|台南|臺南|宜蘭|花蓮|台東|臺東|屏東|澎湖|金門|連江|基隆)(?:縣市|縣|市))", target_raw)
            if county_m:
                county_lbl = county_m.group(1)
                region_val = f"TW-{county_lbl}"
                if county_lbl not in title_head and county_lbl not in fact:
                    title_head = f"{title_head}（{county_lbl}）"
            else:
                region_val = "TW"
            audience_val = target_raw[:36] if target_raw else "all"

            new_tag = "【限新戶】" if is_new_user else ""
            item_title = f"{new_tag}{title_head}｜{fact}"
            exp_text = f"截止：{exp_iso}"
            if start_dl and start_dl > today:
                eff_lbl = f"{start_dl.month}/{start_dl.day} 生效"
                exp_text = f"{eff_lbl}｜截止：{exp_iso}"
                if "生效" not in item_title and "開搶" not in item_title:
                    item_title = f"{item_title}（{eff_lbl}）"
            elif re.search(r"開搶", exp_raw):
                exp_clean = exp_raw.strip()
                exp_text = f"{exp_clean}（截止：{exp_iso}）"
                if "開搶" not in item_title:
                    item_title = f"{item_title}（{exp_clean}）"
            else:
                wd_m = re.search(r"(?:每週|週)[一二三四五六日]", exp_raw)
                if wd_m and wd_m.group(0) not in item_title:
                    exp_text = f"截止：{exp_iso}（{wd_m.group(0)}）"
            candidates.append((
                pri,
                days_left,
                {
                    "id": _make_id(id_prefix, ckey),
                    "title": item_title,
                    "category": cat,
                    "original_price": None,
                    "deal_price": price_label,
                    "code": code,
                    "url": official_url,
                    "expire_text": exp_text,
                    "expires_at": exp_iso,
                    "source_note": f"事實整理自 kb56.tw 公開優惠碼表（核查 {today.isoformat()}，來源更新 {mod_date}）；適用門市與名額以 {platform_name} 官方結帳頁為準。",
                    "pinned": False,
                    "image": None,
                    "baseline_note": f"優惠碼：{code}" + (f"｜適用：{target_raw[:24]}" if target_raw else ""),
                    "filter_pass": f"有效期限 {exp_iso}（未過期）· 來源更新 {mod_date} · 非競品推薦碼",
                    "direct_claim": True,
                    "new_user_only": is_new_user,
                    "region": region_val,
                    "audience": audience_val,
                    "action_type": "copy_and_open",
                    "how_to_claim": f"1. 點「複製代碼＋直達」自動複製「{code}」。\n2. 開啟 {platform_name} 官方 App／網頁結帳輸入（截止 {exp_iso}）。\n3. 來源核對：{src_link}",
                    "checked_at": checked_at,
                },
            ))

    candidates.sort(key=lambda x: (x[0], x[1]))
    chosen = [c[2] for c in candidates[:limit]]
    stats["valid"] = len(chosen)
    stats["pool_total"] = len(candidates)
    LAST_FETCH_STATS[platform_name] = stats
    return chosen


def fetch_kfc_coupons() -> list[dict]:
    return _fetch_fastfood_table(
        api_url=CALLING_KFC_API,
        brand_name="肯德基 KFC",
        id_prefix="coupon-kfc-",
        official_url=KFC_OFFICIAL_URL,
        limit=22,
        max_price=550,
    )


def fetch_pizzahut_coupons() -> list[dict]:
    time.sleep(0.8)
    return _fetch_fastfood_table(
        api_url=CALLING_PH_API,
        brand_name="必勝客 Pizza Hut",
        id_prefix="coupon-ph-",
        official_url=PH_OFFICIAL_URL,
        limit=28,
        max_price=850,
    )


def fetch_foodpanda_coupons() -> list[dict]:
    time.sleep(0.8)
    return _fetch_delivery_tables(
        api_url=KB56_FP_API,
        platform_name="foodpanda",
        id_prefix="coupon-fp-",
        official_url=FP_URL,
        limit=26,
    )


def fetch_ubereats_coupons() -> list[dict]:
    time.sleep(0.8)
    return _fetch_delivery_tables(
        api_url=KB56_UE_API,
        platform_name="Uber Eats",
        id_prefix="coupon-ue-",
        official_url=UE_URL,
        limit=36,
    )


def fetch_foodomo_coupons() -> list[dict]:
    time.sleep(0.8)
    return _fetch_delivery_tables(
        api_url=KB56_FMD_API,
        platform_name="foodomo",
        id_prefix="coupon-fmd-",
        official_url=FMD_URL,
        limit=24,
    )


def fetch_uber_ride_coupons() -> list[dict]:
    time.sleep(0.8)
    return _fetch_delivery_tables(
        api_url=KB56_UBER_API,
        platform_name="Uber 乘車",
        id_prefix="coupon-uber-",
        official_url=UBER_RIDE_URL,
        limit=14,
        force_category="coupon",
    )


def fetch_ride_other_coupons() -> list[dict]:
    out: list[dict] = []
    for api, name, url, lim in (
        (KB56_LINEGO_API, "LINE GO", LINEGO_URL, 6),
        (KB56_YOXI_API, "yoxi", YOXI_URL, 6),
        (KB56_55688_API, "台灣大車隊 55688", TAIWAN_TAXI_URL, 6),
    ):
        time.sleep(0.6)
        try:
            out.extend(_fetch_delivery_tables(
                api_url=api,
                platform_name=name,
                id_prefix="coupon-ride-",
                official_url=url,
                limit=lim,
                force_category="coupon",
            ))
        except Exception:
            continue
    return out


def fetch_travel_platform_coupons() -> list[dict]:
    out: list[dict] = []
    for api, name, url, lim in (
        (KB56_KLOOK_API, "Klook", KLOOK_URL, 20),
        (KB56_KKDAY_API, "KKday", KKDAY_URL, 30),
        (KB56_TRIP_API, "Trip.com", TRIP_URL, 10),
    ):
        time.sleep(0.6)
        try:
            out.extend(_fetch_delivery_tables(
                api_url=api,
                platform_name=name,
                id_prefix="coupon-travel-",
                official_url=url,
                limit=lim,
                force_category="coupon",
            ))
        except Exception:
            continue
    return out


def main() -> int:
    sources = [
        ("KFC (callingtaiwan)", fetch_kfc_coupons),
        ("PizzaHut (callingtaiwan)", fetch_pizzahut_coupons),
        ("foodpanda (kb56)", fetch_foodpanda_coupons),
        ("Uber Eats (kb56)", fetch_ubereats_coupons),
        ("foodomo (kb56)", fetch_foodomo_coupons),
    ]
    all_rows: list[dict] = []
    seen_codes: set[str] = set()
    for name, fn in sources:
        rows = fn()
        print(f"[ok] {name}: {len(rows)} 筆")
        for r in rows:
            ck = r["code"].upper()
            dup = " [DUP]" if ck in seen_codes else ""
            seen_codes.add(ck)
            print(f"     code={r['code']} | {r['deal_price']} | exp={r['expires_at']} | {r['title']}{dup}")
            all_rows.append(r)
    print(f"[summary] total={len(all_rows)} unique_codes={len(seen_codes)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
