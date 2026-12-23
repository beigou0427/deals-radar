#!/usr/bin/env python3
"""Generate daily dark radar real-time alert OG image (1200x630)
and update index.html meta tags.

Outputs:
  - public/og-image.png (primary asset referenced by og:image with ?v= hash)
  - public/og.png       (exact mirrored copy for convenience)

Zero extra Python dependencies (uses stdlib + headless Chrome/Chromium).
Strict rules:
  - Hard expiry filter on end_date/expires_at, expire_text, title, and content MM/DD (no false positives on metadata dates).
  - Single-killer selection: Priority A (largest discount >= 40% off) > Priority B (limited-time $0 / high-value freebie) > Priority C (high-heat freshly confirmed info).
  - Zero fabricated prices, discounts, deadlines, or social proof counts.
"""
from __future__ import annotations

import hashlib
import html
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEALS_PATH = ROOT / "public" / "data" / "deals.json"
INDEX_PATH = ROOT / "index.html"
OG_IMAGE_PATH = ROOT / "public" / "og-image.png"
OG_ALIAS_PATH = ROOT / "public" / "og.png"
OG_BASE_URL = "https://deals.mintung.com/public/og.png"
OG_WIDTH = 1200
OG_HEIGHT = 630
USD_TO_TWD_RATE = float(os.environ.get("OG_USD_TO_TWD", "32") or "32")

TPE_TZ = timezone(timedelta(hours=8))
HERO_EXCLUDED_CATS = {"dev_tool", "auction", "grant", "student"}

_BRAND_FIXUPS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"UberEats", re.I), "Uber Eats"),
    (re.compile(r"PizzaHut", re.I), "Pizza Hut"),
    (re.compile(r"foodPanda", re.I), "foodpanda"),
]


def format_cjk_spacing(text: str) -> str:
    """Insert half-width spaces between CJK and ASCII alphanumeric/currency tokens."""
    s = str(text or "")
    if not s:
        return ""
    for pat, repl in _BRAND_FIXUPS:
        s = pat.sub(repl, s)
    # CJK followed by currency prefix ($ / US$ / NT$) or letter/digit
    s = re.sub(r"([\u4e00-\u9fff])((?:US|NT)?\$)", r"\1 \2", s)
    s = re.sub(r"([\u4e00-\u9fff])([A-Za-z0-9])", r"\1 \2", s)
    # Letter immediately followed by digit+CJK (e.g. Eats5折 → Eats 5 折)
    s = re.sub(r"([A-Za-z])(\d+(?:\.\d+)?(?=[\u4e00-\u9fff%]))", r"\1 \2", s)
    # Letter/digit/% followed by CJK
    s = re.sub(r"([A-Za-z0-9%])([\u4e00-\u9fff])", r"\1 \2", s)
    # Clean duplicate spaces (preserve newlines if any)
    s = re.sub(r"[ \t]{2,}", " ", s)
    # Remove spaces directly inside brackets/quotes
    s = re.sub(r"([\[「（(])\s+", r"\1", s)
    s = re.sub(r"\s+([\]」），。！!?？、；：])", r"\1", s)
    return s.strip()


def _now_tpe() -> datetime:
    return datetime.now(TPE_TZ)


def _today_tpe() -> date:
    return _now_tpe().date()


def _parse_iso_datetime(raw: str | None) -> datetime | None:
    s = str(raw or "").strip()
    if not s:
        return None
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        return dt.astimezone(TPE_TZ) if dt.tzinfo else dt.replace(tzinfo=TPE_TZ)
    except ValueError:
        return None


def _parse_iso_date(raw: str | None) -> date | None:
    m = re.search(r"(\d{4})-(\d{2})-(\d{2})", str(raw or ""))
    if not m:
        return None
    try:
        return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except ValueError:
        return None


def _resolve_mmdd_near(mo: int, dy: int, today: date, *, min_delta: int = -60, max_delta: int = 60) -> date | None:
    """Resolve M/D to nearest plausible date around `today` (no cross-year flip for recent past dates)."""
    for yr in (today.year, today.year - 1, today.year + 1):
        try:
            cand = date(yr, mo, dy)
        except ValueError:
            continue
        delta = (cand - today).days
        if min_delta <= delta <= max_delta:
            return cand
    return None


def _parse_mmdd_in_text(text: str, today: date) -> date | None:
    """Parse M/D-M/D range (end date) or single M/D event date from title/content."""
    s = str(text or "")
    if not s:
        return None
    # 1) Range: 12/20-12/22, 12/20~12/25, 12/20～12/22
    m_rng = re.search(
        r"(?<!\d)(\d{1,2})/(\d{1,2})\s*[-~～–—]\s*(?:(\d{1,2})/)?(\d{1,2})(?!\d)",
        s,
    )
    if m_rng:
        end_mo = int(m_rng.group(3)) if m_rng.group(3) else int(m_rng.group(1))
        end_dy = int(m_rng.group(4))
        return _resolve_mmdd_near(end_mo, end_dy, today, min_delta=-60, max_delta=90)

    # 2) Single MM/DD (exclude ISO dates YYYY/MM/DD or ratios like 1/2 price if clearly non-date)
    for m in re.finditer(r"(?<![\d/])(\d{1,2})/(\d{1,2})(?![\d/])", s):
        mo, dy = int(m.group(1)), int(m.group(2))
        if not (1 <= mo <= 12 and 1 <= dy <= 31):
            continue
        cand = _resolve_mmdd_near(mo, dy, today, min_delta=-60, max_delta=45)
        if cand is not None:
            return cand
    return None


def _strip_metadata_dates(text: str) -> str:
    """Remove purely administrative timestamps (updated/checked/PTT post dates) before event-date scanning."""
    s = str(text or "")
    s = re.sub(r"(?:更新|查價日|最後更新|發佈|上架|來源更新)[^)\n）·｜]{0,20}", " ", s)
    s = re.sub(r"PTT\s*情報日期[：:]\s*\d{1,2}/\d{1,2}", " ", s)
    s = re.sub(r"（\s*\d{1,2}/\d{1,2}\s*[，,][^）]*）", " ", s)
    s = re.sub(r"·\s*\d{1,2}/\d{1,2}", " ", s)
    s = re.sub(r"20\d{2}-\d{2}-\d{2}", " ", s)
    return s


def _extract_post_date(it: dict, today: date) -> date | None:
    pub = _parse_iso_date(it.get("published_at") or "")
    if pub is not None:
        return pub
    m_ptt = re.search(r"PTT\s*情報日期[：:]\s*(\d{1,2})/(\d{1,2})", str(it.get("expire_text") or ""))
    if m_ptt:
        return _resolve_mmdd_near(int(m_ptt.group(1)), int(m_ptt.group(2)), today, min_delta=-90, max_delta=2)
    return None


def _deadline_info(it: dict, today: date) -> tuple[date | None, int, bool]:
    """Return (deadline_date, sort_days_left, is_expired)."""
    # 1) Explicit end_date / expires_at
    dl = _parse_iso_date(it.get("end_date") or it.get("expires_at") or "")
    if dl is None:
        exp_text = str(it.get("expire_text") or "")
        if any(k in exp_text for k in ("截止", "截標", "有效至", "期限")):
            dl = _parse_iso_date(exp_text)
    if dl is not None:
        days_left = (dl - today).days
        return dl, days_left, (days_left < 0)

    # 2) Explicit event MM/DD in title
    title = str(it.get("title") or "")
    title_dl = _parse_mmdd_in_text(title, today)
    if title_dl is not None:
        days_left = (title_dl - today).days
        return title_dl, days_left, (days_left < 0)

    # 3) Explicit event MM/DD in body/notes (after stripping metadata timestamps)
    cleaned_body = _strip_metadata_dates(f"{it.get('source_note') or ''}\n{it.get('baseline_note') or ''}")
    body_dl = _parse_mmdd_in_text(cleaned_body, today)
    if body_dl is not None:
        days_left = (body_dl - today).days
        if days_left < 0:
            return body_dl, days_left, True

    # 4) Relative "今天 / 今日 / 今晚" in title from strictly older post date
    if re.search(r"今天|今日|今晚|限今日", title):
        post_d = _extract_post_date(it, today)
        if post_d is not None and post_d < today:
            return post_d, (post_d - today).days, True

    return None, 999, False


def _is_expired(it: dict, today: date) -> bool:
    return _deadline_info(it, today)[2]


def _parse_money(raw: str | float | int | None) -> tuple[float, str]:
    """Return (amount, currency_prefix 'US$' | 'NT$' | '$') or (0.0, '')."""
    if isinstance(raw, (int, float)):
        return float(raw), "NT$"
    s = str(raw or "").strip()
    if not s:
        return 0.0, ""
    m_us = re.search(r"US\$\s*([\d,]+(?:\.\d+)?)", s, re.I)
    if m_us:
        return float(m_us.group(1).replace(",", "")), "US$"
    m_nt = re.search(r"NT\$\s*([\d,]+(?:\.\d+)?)", s, re.I)
    if m_nt:
        return float(m_nt.group(1).replace(",", "")), "NT$"
    m_d = re.search(r"\$\s*([\d,]+(?:\.\d+)?)", s)
    if m_d:
        val = float(m_d.group(1).replace(",", ""))
        # Infer US$ if decimal like $69.99 or $29.99
        return val, ("$" if "." in m_d.group(1) else "$")
    return 0.0, ""


def _fmt_price(amount: float, cur: str) -> str:
    if amount <= 0:
        return "$0"
    if cur == "US$":
        return f"US${amount:,.2f}".rstrip("0").rstrip(".") if amount % 1 else f"US${int(amount):,}"
    if cur == "NT$":
        return f"NT${int(round(amount)):,}"
    if amount % 1:
        return f"${amount:,.2f}"
    return f"${int(round(amount)):,}"


def _push_score(it: dict) -> int:
    dp = str(it.get("deal_price") or "")
    if "爆" in dp:
        return 100
    m = re.search(r"(\d+)\s*推", dp)
    return int(m.group(1)) if m else 0


def _steam_positive_pct(it: dict) -> int:
    txt = f"{it.get('source_note') or ''} {it.get('filter_pass') or ''}"
    m = re.search(r"好評\s*(\d{2,3})%", txt)
    return int(m.group(1)) if m else 0


def _is_hero_eligible(it: dict) -> bool:
    cat = str(it.get("category") or "")
    cid = str(it.get("id") or "")
    if cat in HERO_EXCLUDED_CATS:
        return False
    if cid.startswith(("course-", "ebook-")):
        return False
    if cat == "price_compare":
        url = str(it.get("url") or "")
        return (
            "s.shopee.tw/" in url
            and "an_redir" not in url
            and isinstance(it.get("shopee_price_min"), (int, float))
            and float(it.get("shopee_price_min")) > 0
        )
    if cat in {"resource", "birthday"}:
        return False
    if str(it.get("deal_price") or "") in {"看原串", "官方活動頁", "蝦皮即時比價", "官方券專區"}:
        return False
    return True


def _analyze_deal(it: dict, today: date) -> dict:
    """Extract verified discount %, anchor prices, free status, and urgency metadata."""
    cid = str(it.get("id") or "")
    cat = str(it.get("category") or "")
    title = str(it.get("title") or "").strip()
    dp = str(it.get("deal_price") or "").strip()
    op = str(it.get("original_price") or "").strip()
    anom = str(it.get("anomaly_badge") or "").strip()
    note = str(it.get("source_note") or "").strip()
    dl, days_left, _ = _deadline_info(it, today)

    orig_num, orig_cur = _parse_money(op)
    deal_num, deal_cur = _parse_money(dp)
    discount_pct = 0
    orig_str = ""
    deal_str = ""
    is_free = False

    # Check free status honestly
    if (
        dp in {"免費", "限免", "免費序號", "免費禮包", "免費貼圖", "免費自取", "Free", "100% off"}
        or cid.startswith("sticker-line-")
        or (orig_num > 0 and re.fullmatch(r"(?:US\$|NT\$|\$)?0(?:\.0+)?", dp, re.I))
    ):
        is_free = True
        deal_str = "免費 $0"
        if orig_num > 0:
            orig_str = _fmt_price(orig_num, orig_cur)
        discount_pct = 100

    # Real price_compare (Shopee vs PChome benchmark)
    elif cat == "price_compare" and isinstance(it.get("shopee_price_min"), (int, float)):
        pmin = float(it["shopee_price_min"])
        comps = it.get("competitors") or []
        comp_min = float(comps[0]["price"]) if comps and comps[0].get("price") else 0.0
        if comp_min > pmin > 0:
            orig_num, orig_cur = comp_min, "NT$"
            deal_num, deal_cur = pmin, "NT$"
            orig_str = _fmt_price(comp_min, "NT$")
            deal_str = _fmt_price(pmin, "NT$")
            discount_pct = int(round(((comp_min - pmin) / comp_min) * 100))

    # Real original_price vs deal_price (e.g. CheapShark US$74.99 -> US$5.95)
    elif orig_num > 0 and deal_num > 0 and orig_num > deal_num:
        orig_str = _fmt_price(orig_num, orig_cur)
        deal_str = _fmt_price(deal_num, deal_cur or orig_cur)
        discount_pct = int(round(((orig_num - deal_num) / orig_num) * 100))

    # Explicit fold / half-price in coupon or PTT title
    else:
        m_fold = re.search(r"(\d+(?:\.\d+)?)\s*折", dp)
        if m_fold:
            fold_val = float(m_fold.group(1))
            if 0 < fold_val < 10:
                discount_pct = int(round((1 - fold_val / 10.0) * 100))
                deal_str = f"{fold_val:g} 折"
        elif "半價" in title or "半價" in dp:
            discount_pct = 50
            deal_str = "半價"

    is_hist_low = ("史低" in anom) or ("歷史低價" in note)
    push = _push_score(it)
    steam_pct = _steam_positive_pct(it)
    has_code = bool(str(it.get("code") or "").strip())

    # Priority Tier: A (discount >= 40% non-free) > B (limited $0 freebie) > C (viral / freshly confirmed)
    if (not is_free) and discount_pct >= 40:
        tier = "A"
    elif is_free:
        tier = "B"
    else:
        tier = "C"

    # USD-equivalent rough value for ranking Priority B freebies honestly
    orig_usd_equiv = orig_num / USD_TO_TWD_RATE if orig_cur == "NT$" else orig_num
    is_usd_deal = deal_cur == "US$" or (orig_cur == "US$" and deal_num > 0) or deal_str.startswith("US$")
    is_usd_orig = orig_cur == "US$" or orig_str.startswith("US$")
    twd_approx = int(round(deal_num * USD_TO_TWD_RATE)) if (is_usd_deal and deal_num > 0 and not is_free) else None
    twd_approx_str = f"約 NT${twd_approx:,}" if twd_approx else ""
    orig_twd_approx = int(round(orig_num * USD_TO_TWD_RATE)) if (is_usd_orig and orig_num > 0) else None
    orig_twd_approx_str = f"約 NT${orig_twd_approx:,}" if orig_twd_approx else ""

    if tier == "A":
        tag_text = "史低異常低價" if is_hist_low else "疑似異常低價"
    elif tier == "B":
        tag_text = "限時 $0"
    else:
        tag_text = "雷達即時情報"

    return {
        "id": cid,
        "category": cat,
        "tier": tier,
        "tag_text": tag_text,
        "raw_title": title,
        "short_title": _compact_radar_title(it, max_len=16),
        "orig_str": orig_str,
        "orig_num": orig_num,
        "orig_cur": orig_cur,
        "orig_usd_equiv": orig_usd_equiv,
        "orig_twd_approx_str": orig_twd_approx_str,
        "deal_str": deal_str or (format_cjk_spacing(dp) if dp else "限時優惠"),
        "deal_num": deal_num,
        "deal_cur": deal_cur,
        "twd_approx": twd_approx,
        "twd_approx_str": twd_approx_str,
        "discount_pct": discount_pct,
        "is_free": is_free,
        "is_hist_low": is_hist_low,
        "has_code": has_code,
        "code": str(it.get("code") or "").strip(),
        "push_score": push,
        "steam_pct": steam_pct,
        "deadline": dl,
        "days_left": days_left,
        "checked_at": str(it.get("checked_at") or "").strip(),
        "url": str(it.get("url") or ""),
        "source_note": note,
    }


def _compact_radar_title(it: dict, max_len: int = 16) -> str:
    """Clean item title to <= 16 visible chars for punchy radar card headline."""
    raw = str(it.get("title") or "").strip()
    raw = re.sub(r"^\[[^\]]+\]\s*", "", raw)
    raw = re.sub(r"（(?:PC\s*遊戲(?:史低)?特價|限時免費遊戲|每日正版限免軟體|正版限時免費軟體|遊戲虛寶／序號禮包)）", "", raw)
    raw = re.sub(r"\([^)]*(?:IndieGala|Epic Games|itch\.io|Stove|Steam|GOG)[^)]*\)", "", raw, flags=re.I)
    raw = re.sub(r"^【[^】]+】\s*", "", raw)
    if "｜" in raw:
        raw = raw.split("｜", 1)[0].strip()
    raw = re.sub(r"\s+", " ", raw).strip(" -–—:：")
    # Remove trailing generic subtitles on very long game editions
    if len(raw) > max_len:
        if ":" in raw:
            before_colon = raw.split(":", 1)[0].strip()
            if 5 <= len(before_colon) <= max_len:
                raw = before_colon
    if len(raw) > max_len:
        cut = raw[: max_len - 1]
        if " " in cut and cut.rfind(" ") >= 8:
            cut = cut[: cut.rfind(" ")]
        raw = cut.rstrip(" ,.-–—:") + "…"
    spaced = format_cjk_spacing(raw)
    if len(spaced) > max_len:
        spaced = spaced[: max_len - 1].rstrip() + "…"
    return spaced


def pick_og_killer(items: list[dict], today: date) -> tuple[dict, int]:
    """Filter expired items strictly, then pick the single strongest deal (Priority A > B > C)."""
    active_all = [it for it in items if not _is_expired(it, today)]
    if not active_all:
        raise RuntimeError("No non-expired items available for OG generation")

    eligible = [it for it in active_all if _is_hero_eligible(it)]
    if not eligible:
        eligible = active_all

    analyzed = [_analyze_deal(it, today) for it in eligible]

    tier_a = [a for a in analyzed if a["tier"] == "A"]
    tier_b = [a for a in analyzed if a["tier"] == "B"]
    tier_c = [a for a in analyzed if a["tier"] == "C"]

    if tier_a:
        tier_a.sort(
            key=lambda a: (
                a["discount_pct"],
                1 if a["is_hist_low"] else 0,
                1 if a["orig_num"] > 0 else 0,
                a["steam_pct"],
                a["push_score"],
                -a["days_left"],
            ),
            reverse=True,
        )
        winner = tier_a[0]
    elif tier_b:
        tier_b.sort(
            key=lambda a: (
                a["orig_usd_equiv"],
                1 if a["orig_num"] > 0 else 0,
                1 if a["has_code"] else 0,
                -a["days_left"],
            ),
            reverse=True,
        )
        winner = tier_b[0]
    else:
        tier_c.sort(
            key=lambda a: (
                a["push_score"],
                1 if a["has_code"] else 0,
                -a["days_left"],
            ),
            reverse=True,
        )
        winner = tier_c[0]

    other_count = max(0, len(active_all) - 1)
    return winner, other_count


def _format_checked_badge(killer: dict, data_updated_at: str, now_dt: datetime) -> str:
    ref_dt = _parse_iso_datetime(killer.get("checked_at")) or _parse_iso_datetime(data_updated_at)
    if ref_dt is None:
        return "剛確認｜即時掃描"
    diff_min = max(0, int((now_dt - ref_dt).total_seconds() // 60))
    if diff_min < 2:
        return "剛確認｜剛剛"
    if diff_min < 60:
        return f"剛確認｜{diff_min} 分鐘前"
    diff_hr = diff_min // 60
    if diff_hr < 24:
        return f"剛確認｜{diff_hr} 小時前"
    return f"剛確認｜{diff_hr // 24} 天前"


def _urgency_subtitle(killer: dict) -> str:
    tier = killer["tier"]
    if tier == "A":
        parts = ["比基準價低一大截"]
        if killer["is_hist_low"]:
            parts = ["觸及歷史低價"]
        if killer["steam_pct"] >= 70:
            parts.append(f"Steam 好評 {killer['steam_pct']}%")
        parts.append("隨時可能調回原價")
        return format_cjk_spacing("・".join(parts))
    if tier == "B":
        if killer["has_code"]:
            return format_cjk_spacing(f"一鍵複製序號「{killer['code']}」直領・隨時失效")
        return "限時免費入庫・隨時可能恢復原價"
    if killer["push_score"] >= 15:
        return format_cjk_spacing(f"PTT 省錢板 {killer['push_score']} 推・隨時可能結束")
    return "剛剛確認有效・隨時可能結束"


def build_og_html(killer: dict, other_count: int, now_dt: datetime, data_updated_at: str = "") -> str:
    ts_label = _format_checked_badge(killer, data_updated_at, now_dt)
    tier = killer["tier"]
    is_free = killer["is_free"]

    if tier == "A":
        pill_text = killer.get("tag_text") or ("史低異常低價" if killer["is_hist_low"] else "疑似異常低價")
        pill_border = "#F97316"
        pill_bg = "rgba(249, 115, 22, 0.14)"
        pill_fg = "#FDBA74"
        accent_color = "#F97316"
        hero_metric = f"→ 便宜 {killer['discount_pct']}%"
        sub_price = f"現價 {killer['deal_str']}" if killer["deal_str"] else ""
        twd_hint = killer.get("twd_approx_str") or ""
    elif tier == "B":
        pill_text = "限時 $0 警報"
        pill_border = "#22C55E"
        pill_bg = "rgba(34, 197, 94, 0.14)"
        pill_fg = "#86EFAC"
        accent_color = "#22C55E"
        hero_metric = "→ 免費 $0"
        sub_price = ""
        twd_hint = ""
    else:
        pill_text = killer.get("tag_text") or "雷達即時情報"
        pill_border = "#F97316"
        pill_bg = "rgba(249, 115, 22, 0.14)"
        pill_fg = "#FDBA74"
        accent_color = "#F97316"
        hero_metric = f"→ {killer['deal_str']}"
        sub_price = ""
        twd_hint = killer.get("twd_approx_str") or ""

    orig_html = (
        f'<span style="font-size:32px;font-weight:700;color:#94A3B8;text-decoration:line-through;text-decoration-thickness:3px;text-decoration-color:#64748B;white-space:nowrap;">'
        f'{html.escape(format_cjk_spacing("原價 " + killer["orig_str"]))}</span>'
        if killer["orig_str"]
        else ""
    )
    twd_span = (
        f'<span style="color:#FDBA74;font-weight:900;margin-left:10px;">· {html.escape(format_cjk_spacing(twd_hint))}</span>'
        if twd_hint
        else ""
    )
    sub_price_html = (
        f'<span style="font-size:24px;font-weight:800;color:#E2E8F0;background:rgba(30,41,59,0.92);border:1px solid rgba(148,163,184,0.32);border-radius:10px;padding:7px 14px;white-space:nowrap;">'
        f'{html.escape(format_cjk_spacing(sub_price))}{twd_span}</span>'
        if sub_price
        else ""
    )
    subtitle = _urgency_subtitle(killer)
    title_text = killer["short_title"]
    title_size = "74px" if len(title_text) <= 12 else "64px"
    trust_text = format_cjk_spacing(f"已比對基準價過濾假特價・另有 {other_count} 筆有效情報")

    return f"""<!DOCTYPE html>
<html lang="zh-Hant">
<head>
<meta charset="UTF-8">
<style>
  * {{ box-sizing: border-box; margin: 0; padding: 0; }}
  html, body {{
    width: {OG_WIDTH}px;
    height: {OG_HEIGHT}px;
    overflow: hidden;
    background: #0F172A;
    font-family: "PingFang TC", "Hiragino Sans", "Noto Sans CJK TC", "Microsoft JhengHei", sans-serif;
  }}
  .radar-bg {{
    position: relative;
    width: {OG_WIDTH}px;
    height: {OG_HEIGHT}px;
    padding: 44px 68px 40px 68px;
    display: flex;
    flex-direction: column;
    justify-content: space-between;
    background-color: #0F172A;
    background-image:
      radial-gradient(circle at 82% 28%, rgba({'34,197,94' if is_free else '249,115,22'}, 0.16) 0%, transparent 46%),
      linear-gradient(to right, rgba(148, 163, 184, 0.075) 1px, transparent 1px),
      linear-gradient(to bottom, rgba(148, 163, 184, 0.075) 1px, transparent 1px);
    background-size: 100% 100%, 48px 48px, 48px 48px;
  }}
  .radar-ring {{
    position: absolute;
    right: -110px;
    top: 40px;
    width: 460px;
    height: 460px;
    border-radius: 50%;
    border: 1.5px solid rgba(148, 163, 184, 0.10);
    pointer-events: none;
  }}
  .radar-ring.inner {{
    right: -10px;
    top: 140px;
    width: 260px;
    height: 260px;
    border-color: rgba({'34,197,94' if is_free else '249,115,22'}, 0.16);
  }}
  .dot {{
    width: 14px;
    height: 14px;
    border-radius: 50%;
    background: #22C55E;
    box-shadow: 0 0 0 5px rgba(34, 197, 94, 0.22), 0 0 18px rgba(34, 197, 94, 0.9);
    display: inline-block;
  }}
</style>
</head>
<body>
  <div class="radar-bg">
    <div class="radar-ring"></div>
    <div class="radar-ring inner"></div>

    <!-- Top status bar -->
    <div style="position:relative;z-index:2;display:flex;align-items:center;justify-content:space-between;">
      <div style="display:flex;align-items:center;gap:14px;">
        <span class="dot"></span>
        <span style="font-size:26px;font-weight:800;color:#F1F5F9;letter-spacing:0.04em;">撿漏雷達即時警報</span>
      </div>
      <div style="font-size:22px;font-weight:700;color:#94A3B8;background:rgba(15,23,42,0.75);border:1px solid rgba(148,163,184,0.22);border-radius:999px;padding:7px 18px;">
        {html.escape(ts_label)}
      </div>
    </div>

    <!-- Center sole focus -->
    <div style="position:relative;z-index:2;display:flex;flex-direction:column;align-items:flex-start;gap:18px;margin:8px 0;">
      <div style="display:inline-flex;align-items:center;border:2px solid {pill_border};background:{pill_bg};color:{pill_fg};font-size:24px;font-weight:900;letter-spacing:0.05em;border-radius:999px;padding:7px 22px;">
        {html.escape(pill_text)}
      </div>

      <h1 style="font-size:{title_size};line-height:1.12;font-weight:900;color:#FFFFFF;letter-spacing:-0.015em;max-width:1020px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">
        {html.escape(title_text)}
      </h1>

      <div style="display:flex;flex-wrap:nowrap;align-items:center;gap:18px;margin-top:4px;">
        {orig_html}
        <span style="font-size:66px;line-height:1.0;font-weight:900;color:{accent_color};letter-spacing:-0.025em;white-space:nowrap;text-shadow:0 6px 30px rgba({'34,197,94' if is_free else '249,115,22'}, 0.25);">
          {html.escape(format_cjk_spacing(hero_metric))}
        </span>
        {sub_price_html}
      </div>

      <p style="font-size:29px;line-height:1.3;font-weight:700;color:#CBD5E1;letter-spacing:0.01em;margin-top:4px;">
        {html.escape(subtitle)}
      </p>
    </div>

    <!-- Bottom trust bar -->
    <div style="position:relative;z-index:2;display:flex;align-items:center;justify-content:space-between;border-top:1px solid rgba(148,163,184,0.22);padding-top:20px;">
      <div style="font-size:22px;font-weight:600;color:#94A3B8;">
        {html.escape(trust_text)}
      </div>
      <div style="font-family:'SF Mono','Menlo','Consolas',monospace;font-size:23px;font-weight:700;color:#E2E8F0;letter-spacing:0.02em;">
        deals.mintung.com
      </div>
    </div>
  </div>
</body>
</html>
"""


def _find_chrome() -> str | None:
    candidates = [
        "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
        shutil.which("google-chrome"),
        shutil.which("google-chrome-stable"),
        shutil.which("chromium"),
        shutil.which("chromium-browser"),
    ]
    for c in candidates:
        if c and Path(c).exists():
            return str(c)
    return None


def _png_size(path: Path) -> tuple[int, int]:
    data = path.read_bytes()
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise RuntimeError("Invalid PNG header")
    w, h = struct.unpack(">II", data[16:24])
    return w, h


def _render_with_node_cdp(chrome_bin: str, html_path: Path, out_png: Path) -> bool:
    node = shutil.which("node")
    if not node:
        return False
    js = r"""
const { spawn } = require('child_process');
const fs = require('fs');
const os = require('os');
const path = require('path');
const [chromeBin, htmlUrl, outPng, wStr, hStr] = process.argv.slice(2);
const W = Number(wStr), H = Number(hStr);
const port = 9440 + Math.floor(Math.random() * 200);
const udd = fs.mkdtempSync(path.join(os.tmpdir(), 'og-cdp-'));
const ch = spawn(chromeBin, [
  '--headless=new', '--disable-gpu', '--no-sandbox', '--no-first-run',
  '--no-default-browser-check', `--remote-debugging-port=${port}`,
  `--user-data-dir=${udd}`, 'about:blank'
], { stdio: 'ignore' });
const sleep = ms => new Promise(r => setTimeout(r, ms));
(async () => {
  let ws;
  try {
    let wsUrl = null;
    for (let i = 0; i < 40; i++) {
      try {
        const tabs = await (await fetch(`http://127.0.0.1:${port}/json/list`)).json();
        const p = tabs.find(t => t.type === 'page' && t.webSocketDebuggerUrl);
        if (p) { wsUrl = p.webSocketDebuggerUrl; break; }
      } catch {}
      await sleep(200);
    }
    if (!wsUrl) throw new Error('CDP did not start');
    ws = new WebSocket(wsUrl);
    await new Promise((res, rej) => { ws.onopen = res; ws.onerror = rej; });
    let id = 0; const pending = new Map();
    ws.onmessage = ev => {
      const m = JSON.parse(ev.data);
      if (m.id && pending.has(m.id)) {
        const { resolve, reject } = pending.get(m.id); pending.delete(m.id);
        m.error ? reject(new Error(JSON.stringify(m.error))) : resolve(m.result);
      }
    };
    const send = (method, params = {}) => new Promise((resolve, reject) => {
      const mid = ++id; pending.set(mid, { resolve, reject });
      ws.send(JSON.stringify({ id: mid, method, params }));
    });
    await send('Page.enable');
    await send('Emulation.setDeviceMetricsOverride', { width: W, height: H, deviceScaleFactor: 1, mobile: false });
    await send('Page.navigate', { url: htmlUrl });
    await sleep(600);
    const shot = await send('Page.captureScreenshot', {
      format: 'png',
      clip: { x: 0, y: 0, width: W, height: H, scale: 1 }
    });
    fs.writeFileSync(outPng, Buffer.from(shot.data, 'base64'));
  } finally {
    if (ws) ws.close();
    ch.kill('SIGKILL');
    await sleep(200);
    try { fs.rmSync(udd, { recursive: true, force: true }); } catch {}
  }
})();
"""
    res = subprocess.run(
        [node, "-e", js, chrome_bin, html_path.as_uri(), str(out_png), str(OG_WIDTH), str(OG_HEIGHT)],
        capture_output=True,
        text=True,
        timeout=30,
    )
    if res.returncode != 0 or not out_png.exists():
        print(f"[warn] node CDP render failed: {res.stderr.strip()}", file=sys.stderr)
        return False
    return _png_size(out_png) == (OG_WIDTH, OG_HEIGHT)


def render_png_via_chrome(html_str: str, out_path: Path) -> tuple[int, int]:
    chrome_bin = _find_chrome()
    if not chrome_bin:
        raise RuntimeError("No Chrome/Chromium binary found for OG rendering")

    with tempfile.TemporaryDirectory(prefix="deals-og-") as td:
        td_path = Path(td)
        html_path = td_path / "og.html"
        tmp_png = td_path / "og.png"
        html_path.write_text(html_str, encoding="utf-8")

        cmd = [
            chrome_bin,
            "--headless=new",
            "--disable-gpu",
            "--no-sandbox",
            "--hide-scrollbars",
            "--force-device-scale-factor=1",
            f"--window-size={OG_WIDTH},{OG_HEIGHT}",
            "--virtual-time-budget=1500",
            f"--screenshot={tmp_png}",
            html_path.as_uri(),
        ]
        subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=30)

        size_ok = False
        if tmp_png.exists():
            w, h = _png_size(tmp_png)
            size_ok = (w == OG_WIDTH and h == OG_HEIGHT)

        if not size_ok:
            if not _render_with_node_cdp(chrome_bin, html_path, tmp_png):
                raise RuntimeError(f"Failed to render exact {OG_WIDTH}x{OG_HEIGHT} OG PNG")

        w, h = _png_size(tmp_png)
        if (w, h) != (OG_WIDTH, OG_HEIGHT):
            raise RuntimeError(f"Rendered PNG dimensions mismatch: {w}x{h}")

        png_bytes = tmp_png.read_bytes()
        out_path.parent.mkdir(parents=True, exist_ok=True)
        atomic_tmp = out_path.with_suffix(".png.tmp")
        atomic_tmp.write_bytes(png_bytes)
        os.replace(atomic_tmp, out_path)
        return w, h


def build_meta_copy(killer: dict, other_count: int, now_dt: datetime | date, img_hash: str = "") -> dict[str, str]:
    if isinstance(now_dt, datetime):
        ts_ver = now_dt.strftime("%Y%m%d%H%M")
    else:
        ts_ver = now_dt.strftime("%Y%m%d")
    tier = killer["tier"]
    tag_text = killer.get("tag_text") or ("史低異常低價" if killer.get("is_hist_low") else "疑似異常低價")
    twd_str = killer.get("twd_approx_str") or ""
    if tier == "B":
        if killer["orig_str"]:
            orig_part = f"原價 {killer['orig_str']}" + (f"（{killer['orig_twd_approx_str']}）" if killer.get("orig_twd_approx_str") else "")
            raw_title = f"[限時 $0] {killer['short_title']} 突發免費領！{orig_part}，附一鍵領取連結"
        else:
            raw_title = f"[限時 $0] {killer['short_title']} 突發免費領！附一鍵領取連結"
        raw_desc = (
            f"撿漏雷達剛掃到限時 $0 免費領：{killer['short_title']}"
            f"{('（原價 ' + killer['orig_str'] + '）') if killer['orig_str'] else ''}。"
            f"已比對基準價過濾假特價，另有 {other_count} 筆有效情報點開直達。"
        )
    elif tier == "A":
        if killer["orig_str"]:
            if twd_str:
                paren = f"（{twd_str}，原價 {killer['orig_str']}）"
            else:
                paren = f"（原價 {killer['orig_str']}）"
        else:
            paren = f"（{twd_str}）" if twd_str else ""
        raw_title = f"[{tag_text}] {killer['short_title']} 便宜 {killer['discount_pct']}%！現價 {killer['deal_str']}{paren}"
        twd_desc = f"（{twd_str}）" if twd_str else ""
        anchor_desc = (
            f"原價 {killer['orig_str']} → 現價 {killer['deal_str']}{twd_desc}"
            if killer["orig_str"] and killer["deal_str"]
            else f"現價 {killer['deal_str']}{twd_desc}"
        )
        raw_desc = (
            f"撿漏雷達即時警報：{killer['short_title']}（{anchor_desc}，便宜 {killer['discount_pct']}%）。"
            f"已比對基準價過濾假特價，另有 {other_count} 筆有效情報。"
        )
    else:
        raw_title = f"[{tag_text}] {killer['short_title']} 剛確認有效！現價 {killer['deal_str']}"
        raw_desc = (
            f"撿漏雷達即時確認：{killer['short_title']}（{killer['deal_str']}）。"
            f"已比對基準價過濾假特價，另有 {other_count} 筆有效情報。"
        )

    og_title = format_cjk_spacing(raw_title)
    og_desc = format_cjk_spacing(raw_desc)
    ver = f"{ts_ver}-{img_hash}" if img_hash else ts_ver
    img_url = f"{OG_BASE_URL}?v={ver}"

    return {
        "title": og_title,
        "description": og_desc,
        "image": img_url,
        "alt": og_title,
    }


def _replace_meta(html_text: str, attr_name: str, key: str, value: str) -> str:
    esc_val = html.escape(value, quote=True)
    pattern = rf'(<meta\s+{attr_name}="{re.escape(key)}"\s+content=")[^"]*(")'
    repl = rf"\g<1>{esc_val}\g<2>"
    new_text, n = re.subn(pattern, repl, html_text, count=1)
    if n != 1:
        raise RuntimeError(f'Meta tag <meta {attr_name}="{key}"> not found in index.html')
    return new_text


def update_index_meta(index_path: Path, meta: dict[str, str]) -> None:
    text = index_path.read_text(encoding="utf-8")
    text = re.sub(r"<title>[^<]*</title>", f"<title>{html.escape(meta['title'])}</title>", text, count=1)
    text = _replace_meta(text, "name", "description", meta["description"])
    text = _replace_meta(text, "property", "og:title", meta["title"])
    text = _replace_meta(text, "property", "og:description", meta["description"])
    text = _replace_meta(text, "property", "og:image", meta["image"])
    text = _replace_meta(text, "property", "og:image:alt", meta["alt"])
    text = _replace_meta(text, "name", "twitter:title", meta["title"])
    text = _replace_meta(text, "name", "twitter:description", meta["description"])
    text = _replace_meta(text, "name", "twitter:image", meta["image"])
    index_path.write_text(text, encoding="utf-8")


def generate_og_assets(
    deals_path: Path = DEALS_PATH,
    index_path: Path = INDEX_PATH,
    og_image_path: Path = OG_IMAGE_PATH,
    og_alias_path: Path | None = OG_ALIAS_PATH,
) -> dict:
    data = json.loads(deals_path.read_text(encoding="utf-8"))
    items = data.get("items") or []
    updated_at = str(data.get("updated_at") or "")
    now_dt = _now_tpe()
    today = now_dt.date()
    killer, other_count = pick_og_killer(items, today)

    og_html = build_og_html(killer, other_count, now_dt, data_updated_at=updated_at)
    w, h = render_png_via_chrome(og_html, og_image_path)
    png_bytes = og_image_path.read_bytes()
    if og_alias_path is not None:
        og_alias_path.parent.mkdir(parents=True, exist_ok=True)
        tmp_alias = og_alias_path.with_suffix(".png.tmp")
        tmp_alias.write_bytes(png_bytes)
        os.replace(tmp_alias, og_alias_path)
    img_hash = hashlib.sha256(png_bytes).hexdigest()[:8]
    meta = build_meta_copy(killer, other_count, now_dt, img_hash=img_hash)
    update_index_meta(index_path, meta)

    return {
        "date": today.isoformat(),
        "size": f"{w}x{h}",
        "bytes": len(png_bytes),
        "other_count": other_count,
        "killer": killer,
        "meta": meta,
    }


def main() -> int:
    result = generate_og_assets()
    k = result["killer"]
    print(f"[ok] OG 圖已更新：{OG_IMAGE_PATH} + {OG_ALIAS_PATH} ({result['size']}, {result['bytes']} bytes)")
    print(f"[ok] 挑選結果（Priority {k['tier']}）：{k['id']} | {k['short_title']} | orig={k['orig_str'] or '無'} | deal={k['deal_str']} | discount={k['discount_pct']}% | hist_low={k['is_hist_low']} | OTHER_COUNT={result['other_count']}")
    print(f"[ok] og:title = {result['meta']['title']}")
    print(f"[ok] og:description = {result['meta']['description']}")
    print(f"[ok] og:image = {result['meta']['image']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
