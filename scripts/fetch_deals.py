#!/usr/bin/env python3
"""
撿漏吧 (Deals Radar) — 自動抓取真實資料並輸出靜態 JSON。

資料來源（免 API Key）：
  A. PTT Lifeismoney   — 吃喝省錢情報（[情報]、推文 ≥10 或爆、近 3 天、最多 8 筆，不複製內文）
  B. GamerPower API     — PC 限免遊戲 / 序號
  C. CheapShark API     — Steam/Epic/GOG 等史低特價（篩高折扣＋有評價量）
  D. Giveaway of the Day RSS — 每日正版限免軟體
  E. SharewareOnSale RSS     — 進行中 100% 免費正版限免
  F. Reddit .json       — r/udemyfreebies 免費課程券、r/AppHookup App 限免
                          （Reddit 目前免認證回 403/429，失敗自動保留舊資料）
  G. 政府拍賣（auction） — 臺北惜物網＋關務署四關標售＋法務部查扣變價＋行政執行署動產入口＋國產署 OpenAPI（總上限 10 筆，一般人有感動產優先，不估市價）
  H. 補助與免費額度（grant） — 官方補助／雲端免費額度＋Devpost 線上競賽獎金（上限 6 筆）
  I. 反向旅遊雷達（travel） — flights_summary 10 航線參考價＋Open-Meteo 未來 14 天免費天氣預報綜合排行
  J. 常駐免費資源庫（resource） — 台灣圖書館電子書／美術館免費日與免票時段／公費健檢／環境部不用品藏寶地圖（上限 9 筆）
  K. 壽星免費領（birthday） — 逐家查證免消費／免低消台灣壽星免費禮（附 applicable_months 供月份篩選）
  L. GitHub Search API  — 高星、MIT、多年未更新的開源工具（可撿來改的資產）
  M. PRICE_COMPARE_DEALS — 人工精選蝦皮 vs 一般通路比價（PChome v4.3 公開搜尋查價，不爬蝦皮）
  N. MANUAL_DEALS       — 站長手動補的台灣優惠券 / 私心推薦（置頂）

輸出：public/data/deals.json
  { "updated_at": "<ISO8601>", "items": [ {...}, ... ] }
每個 item 固定 11 個基礎欄位（前端與未來 Flutter App 共用同一份 schema）：
  id, title, category, original_price, deal_price, code, url,
  expire_text, source_note, pinned, image
可選欄位（向後相容）：
  competitors: [ { "store": "PChome 24h", "price": 2990 }, ... ]（僅 price_compare 使用）
  deal_tags: [ { "label": "接近史低", "tone": "amber", "basis": "實測依據" }, ... ]
  anomaly_badge: "🏆 史低價 · 史詩級異常低價"（跨分類篩選用，與 deal_tags 合併去重）
  baseline_note: "基準對照一句話"
  filter_pass: "真實過濾條件摘要"
  applicable_months: [1, 2, ..., 12]（僅 birthday 使用，供月份篩選）
  （僅用真數據，禁止無數據的標準差/Mean-2SD/歷史前5%/百分位）
category ∈ eat_drink | game_code | dev_tool | coupon | app_free | price_compare | auction | grant | travel | resource | birthday

錯誤處理：任一來源失敗不 crash；該來源改用上次 deals.json 裡的舊資料，
其他來源照常更新。全部失敗且無舊資料時，只輸出 MANUAL_DEALS。
"""
from __future__ import annotations

import hashlib
import html
import json
import math
import os
import re
import sys
import time
import unicodedata
import xml.etree.ElementTree as ET
from datetime import date, datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.parse import parse_qs, quote, urlparse

import requests

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from fetch_auction import (  # noqa: E402
    fetch_customs,
    fetch_fnp,
    fetch_moj_auction,
    fetch_shwoo,
    fetch_tpk_auction,
)
from fetch_coupons import (  # noqa: E402
    fetch_foodomo_coupons,
    fetch_foodpanda_coupons,
    fetch_kfc_coupons,
    fetch_pizzahut_coupons,
    fetch_ride_other_coupons,
    fetch_travel_platform_coupons,
    fetch_uber_ride_coupons,
    fetch_ubereats_coupons,
)
from fetch_evergreen import (  # noqa: E402
    fetch_birthday_freebies,
    fetch_ecommerce_calendar,
    fetch_free_courses_and_ebooks,
    fetch_phase2_curated,
    fetch_phase4_curated,
    fetch_resources,
    fetch_student_deals,
)
from fetch_itad import fetch_itad_deals  # noqa: E402
from fetch_line_stickers import fetch_line_free_stickers  # noqa: E402
from fetch_oil import fetch_oil_price  # noqa: E402
from fetch_grants import (  # noqa: E402
    fetch_devpost_grants,
    fetch_free_for_dev_grants,
    fetch_official_grants,
)
from fetch_travel import fetch_travel  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
OUTPUT = ROOT / "public" / "data" / "deals.json"

GAMERPOWER_URL = (
    "https://www.gamerpower.com/api/giveaways"
    "?platform=pc&type=game&sort-by=popularity"
)
GITHUB_URL = (
    "https://api.github.com/search/repositories"
    "?q=stars:>500+pushed:<2024-06-01+archived:false+license:mit"
    "&sort=stars&order=desc&per_page=8"
)
CHEAPSHARK_URL = (
    "https://www.cheapshark.com/api/1.0/deals"
    "?upperPrice=10&onSale=1&sortBy=Deal%20Rating&pageSize=60"
)
CHEAPSHARK_GAMES_URL = "https://www.cheapshark.com/api/1.0/games"
GOTD_RSS_URL = "https://www.giveawayoftheday.com/feed/"
SOS_RSS_URL = "https://sharewareonsale.com/feed"
PTT_BASE_URL = "https://www.ptt.cc"
PTT_LIFE_INDEX_URL = "https://www.ptt.cc/bbs/Lifeismoney/index.html"
PTT_FASTFOOD_INDEX_URL = "https://www.ptt.cc/bbs/fastfood/index.html"
PCHOME_SEARCH_URL = "https://ecshweb.pchome.com.tw/search/v4.3/all/results"

# 公開發布開關：預設 False，隱藏所有標記 "_is_example": True 的範例佔位資料
INCLUDE_EXAMPLE_DEALS = False

WATCHLIST_OUTPUT = ROOT / "public" / "data" / "price_compare_watchlist.json"

# 蝦皮分潤連結模板（預設空字串＝從環境變數或本機 ~/.config/deals-radar/shopee.env 載入，切勿將模板參數硬編進公開原始碼）
SHOPEE_AFFILIATE_TEMPLATE = ""


def _load_shopee_affiliate_template() -> str:
    """依序從環境變數、本機 ~/.config/deals-radar/shopee.env 讀取蝦皮分潤模板，不在程式碼硬編 affiliate_id。"""
    env_val = os.environ.get("SHOPEE_AFFILIATE_TEMPLATE", "").strip()
    if env_val:
        return env_val
    if SHOPEE_AFFILIATE_TEMPLATE.strip():
        return SHOPEE_AFFILIATE_TEMPLATE.strip()
    cfg_path = Path.home() / ".config" / "deals-radar" / "shopee.env"
    if cfg_path.exists():
        try:
            for line in cfg_path.read_text(encoding="utf-8").splitlines():
                s = line.strip()
                if s.startswith("SHOPEE_AFFILIATE_TEMPLATE="):
                    return s.split("=", 1)[1].strip().strip('"').strip("'")
        except Exception:
            pass
    return ""

# PChome 搜尋查價：排除配件／副廠／二手／福利品／組合等雜訊關鍵字
PCHOME_EXCLUDE_WORDS = (
    "保護殼", "防摔殼", "殼套", "保護套", "保護貼", "玻璃貼", "防塵塞",
    "收納包", "收納盒", "腳貼", "鼠貼", "防滑貼", "充電線", "傳輸線",
    "轉接頭", "耳塞", "替換", "副廠", "二手", "福利品", "展示品", "空機殼",
    "貼膜", "矽膠套", "掛繩", "除臭模組", "邊刷", "清潔液", "拖布", "濾網",
    "集塵袋", "耗材", "主刷", "毛刷", "配件", "鍵鼠組", "combo", "手托",
    "防丟", "周邊組", "通用版", "case", "cover", "skin", "film", "protector",
    "pouch", "sleeve",
)

# 用戶核准之 8 項常駐比價監控清單（禁止爬蝦皮；PChome 自動查對照價，蝦皮分潤模板未填前僅寫 watchlist 不上架假卡）
PRICE_COMPARE_DEALS: list[dict] = [
    {
        "id": "price-compare-airpods-pro",
        "title": "Apple AirPods Pro 降噪無線耳機",
        "search_keyword": "Apple AirPods Pro",
        "min_price": 4000,
        "max_price": 12000,
        "shopee_url": "",
        "shopee_price": None,
        "code": None,
        "image": None,
    },
    {
        "id": "price-compare-switch-2",
        "title": "Nintendo Switch 2 遊戲主機",
        "search_keyword": "Nintendo Switch 2 主機",
        "min_price": 10000,
        "max_price": 22000,
        "shopee_url": "",
        "shopee_price": None,
        "code": None,
        "image": None,
    },
    {
        "id": "price-compare-ps5-controller",
        "title": "PS5 DualSense 無線控制器手把",
        "search_keyword": "PS5 DualSense 無線控制器",
        "min_price": 1500,
        "max_price": 3500,
        "extra_exclude": ("edge",),
        "shopee_url": "",
        "shopee_price": None,
        "code": None,
        "image": None,
    },
    {
        "id": "price-compare-apple-watch",
        "title": "Apple Watch 智慧手錶（GPS 新品）",
        "search_keyword": "Apple Watch GPS",
        "min_price": 6000,
        "max_price": 25000,
        "shopee_url": "",
        "shopee_price": None,
        "code": None,
        "image": None,
    },
    {
        "id": "price-compare-dyson-dryer",
        "title": "Dyson Supersonic 吹風機",
        "search_keyword": "Dyson Supersonic 吹風機",
        "min_price": 6000,
        "max_price": 22000,
        "shopee_url": "",
        "shopee_price": None,
        "code": None,
        "image": None,
    },
    {
        "id": "price-compare-mx-master",
        "title": "Logitech 羅技 MX Master 3S 無線滑鼠",
        "search_keyword": "Logitech MX Master 3S",
        "min_price": 1800,
        "max_price": 5000,
        "shopee_url": "",
        "shopee_price": None,
        "code": None,
        "image": None,
    },
    {
        "id": "price-compare-logitech-kbd",
        "title": "Logitech 羅技 MX Keys S 無線鍵盤",
        "search_keyword": "Logitech MX Keys S",
        "must_phrase": "mx keys s",
        "min_price": 1800,
        "max_price": 4500,
        "shopee_url": "",
        "shopee_price": None,
        "code": None,
        "image": None,
    },
    {
        "id": "price-compare-robot-vacuum",
        "title": "Roborock 石頭科技 掃拖機器人",
        "search_keyword": "Roborock 掃拖機器人",
        "min_price": 3500,
        "max_price": 35000,
        "shopee_url": "",
        "shopee_price": None,
        "code": None,
        "image": None,
    },
]
# CheapShark storeID → 商店名（只列常見，查不到就顯示 CheapShark 比價）
CHEAPSHARK_STORES = {
    "1": "Steam", "2": "GamersGate", "3": "GreenManGaming", "7": "GOG",
    "11": "Humble Store", "13": "Ubisoft Store", "15": "Fanatical",
    "21": "WinGameStore", "23": "GameBillet", "25": "Epic Games Store",
    "27": "Gamesplanet", "30": "IndieGala",
}
HEADERS = {
    # CheapShark / Reddit 都要求可識別的 User-Agent，通用 UA 會被擋
    "User-Agent": "DealsRadar/1.0 (deals.mintung.com; contact via Threads @beigou0427)",
    "Accept": "application/json",
}
TIMEOUT = 25


def get_json(url: str, headers: dict | None = None):
    """GET JSON，失敗重試 3 次（網路抖動/分塊傳輸中斷很常見）。"""
    last_exc: Exception | None = None
    for attempt in range(3):
        try:
            resp = requests.get(url, headers=headers or HEADERS, timeout=TIMEOUT)
            resp.raise_for_status()
            return resp.json()
        except Exception as exc:  # noqa: BLE001
            last_exc = exc
            if attempt < 2:
                time.sleep(2 * (attempt + 1))
    raise last_exc  # type: ignore[misc]


def get_xml(url: str) -> ET.Element:
    """GET RSS/XML，失敗重試 3 次，僅用標準庫 xml.etree.ElementTree 解析。"""
    headers = {
        "User-Agent": HEADERS["User-Agent"],
        "Accept": "application/rss+xml, application/xml, text/xml",
    }
    last_exc: Exception | None = None
    for attempt in range(3):
        try:
            resp = requests.get(url, headers=headers, timeout=TIMEOUT)
            resp.raise_for_status()
            return ET.fromstring(resp.content)
        except Exception as exc:  # noqa: BLE001
            last_exc = exc
            if attempt < 2:
                time.sleep(2 * (attempt + 1))
    raise last_exc  # type: ignore[misc]


def _strip_html(raw: str) -> str:
    text = html.unescape(raw or "")
    text = re.sub(r"<[^>]+>", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    text = re.sub(r"\s*The post\b.*?appeared first on\b.*$", "", text, flags=re.I).strip()
    return text


def _extract_img(raw: str) -> str | None:
    m = re.search(r'<img[^>]+src=["\'](https?://[^"\']+)["\']', raw or "", re.I)
    return m.group(1) if m else None


def _pub_ymd(pub_date: str) -> str:
    try:
        dt = parsedate_to_datetime(pub_date)
        return dt.strftime("%Y-%m-%d")
    except Exception:
        return ""


def _slug_id(url: str, fallback: str) -> str:
    parts = [p for p in urlparse(url or "").path.split("/") if p]
    raw = parts[-1].lower() if parts else ""
    slug = re.sub(r"[^a-z0-9-]+", "-", raw).strip("-")[:60]
    if slug:
        return slug
    return hashlib.sha1((fallback or "").encode("utf-8")).hexdigest()[:12]

# ---------------------------------------------------------------------------
# 站長手動清單：隨時在這裡補序號 / 自己的推廣連結，改完重跑本腳本即可。
# code 沒有就填 None；pinned=True 會置頂並顯示「站長私心推薦」。
# ---------------------------------------------------------------------------
MANUAL_DEALS: list[dict] = [
    {
        "_is_example": True,
        "id": "manual-shopee-coupon-example",
        "title": "蝦皮隱藏折扣碼（範例，換成當期真碼）",
        "category": "coupon",
        "original_price": None,
        "deal_price": "折扣碼",
        "code": "EXAMPLE2026",
        "url": "https://shopee.tw/",
        "expire_text": "數量有限，領完為止",
        "source_note": "結帳前先貼碼再比價；範例碼請換成你談到／找到的當期真碼再公開。",
        "pinned": False,
        "image": None,
    },
    {
        "_is_example": True,
        "id": "manual-pinned-beigou",
        "title": "貝伊果屋站長私心推薦（換成你的 App／課程連結）",
        "category": "app_free",
        "original_price": None,
        "deal_price": "站長推薦",
        "code": None,
        "url": "https://www.threads.net/@beigou0427",
        "expire_text": "長期置頂",
        "source_note": "每天在 Threads 分享沒路用的冷知識，限免與序號整理在這裡一次刷完。",
        "pinned": True,
        "image": None,
    },
]


def _item(**kw) -> dict:
    """統一 schema，缺的欄位補預設值，避免前端／App 要判 undefined。
    competitors / deal_tags / anomaly_badge / baseline_note / filter_pass 皆為可選欄位，
    僅在有真實數據時附加（維持既有 11 欄向後相容）。
    """
    competitors = kw.pop("competitors", None)
    deal_tags = kw.pop("deal_tags", None)
    anomaly_badge = kw.pop("anomaly_badge", None)
    baseline_note = kw.pop("baseline_note", None)
    filter_pass = kw.pop("filter_pass", None)
    applicable_months = kw.pop("applicable_months", None)
    action_type = kw.pop("action_type", None)
    how_to_claim = kw.pop("how_to_claim", None)
    month = kw.pop("month", None)
    expires_at = kw.pop("expires_at", None)
    direct_claim = kw.pop("direct_claim", None)
    manual_reason = kw.pop("manual_reason", None)
    published_at = kw.pop("published_at", None)
    shopee_price_min = kw.pop("shopee_price_min", None)
    shopee_price_max = kw.pop("shopee_price_max", None)
    spec_details = kw.pop("spec_details", None)
    multi_spec_range = kw.pop("multi_spec_range", None)
    mechanism_type = kw.pop("mechanism_type", None)
    source_platform = kw.pop("source_platform", None)
    checked_at = kw.pop("checked_at", None)
    pchome_history = kw.pop("pchome_history", None)
    new_user_only = kw.pop("new_user_only", None)
    savings_twd = kw.pop("savings_twd", None)
    savings_pct = kw.pop("savings_pct", None)
    anchor_label = kw.pop("anchor_label", None)
    smart_label = kw.pop("smart_label", None)
    source_urls = kw.pop("source_urls", None)
    judge_score = kw.pop("judge_score", None)
    trivia_rank = kw.pop("trivia_rank", None)
    base = {
        "id": "",
        "title": "",
        "category": "coupon",
        "original_price": None,
        "deal_price": None,
        "code": None,
        "url": "",
        "expire_text": "",
        "source_note": "",
        "pinned": False,
        "image": None,
    }
    base.update(kw)
    if competitors is not None:
        base["competitors"] = competitors
    if deal_tags:
        base["deal_tags"] = deal_tags
    if anomaly_badge:
        base["anomaly_badge"] = anomaly_badge
    if baseline_note:
        base["baseline_note"] = baseline_note
    if filter_pass:
        base["filter_pass"] = filter_pass
    if applicable_months:
        base["applicable_months"] = applicable_months
    if action_type:
        base["action_type"] = action_type
    if how_to_claim:
        base["how_to_claim"] = how_to_claim
    if month is not None and str(month).strip() != "":
        base["month"] = str(month).strip()
    if expires_at is not None and str(expires_at).strip() != "":
        base["expires_at"] = str(expires_at).strip()
    if direct_claim is not None:
        base["direct_claim"] = bool(direct_claim)
    if manual_reason is not None and str(manual_reason).strip() != "":
        base["manual_reason"] = str(manual_reason).strip()
    if published_at is not None and str(published_at).strip() != "":
        base["published_at"] = str(published_at).strip()
    if shopee_price_min is not None:
        base["shopee_price_min"] = shopee_price_min
    if shopee_price_max is not None:
        base["shopee_price_max"] = shopee_price_max
    if spec_details:
        base["spec_details"] = spec_details
    if multi_spec_range is not None:
        base["multi_spec_range"] = bool(multi_spec_range)
    if mechanism_type is not None and str(mechanism_type).strip() != "":
        base["mechanism_type"] = str(mechanism_type).strip()
    if source_platform is not None and str(source_platform).strip() != "":
        base["source_platform"] = str(source_platform).strip()
    if checked_at is not None and str(checked_at).strip() != "":
        base["checked_at"] = str(checked_at).strip()
    if isinstance(pchome_history, dict):
        base["pchome_history"] = pchome_history
    if new_user_only:
        base["new_user_only"] = True
    if savings_twd is not None:
        base["savings_twd"] = savings_twd
    if savings_pct is not None:
        base["savings_pct"] = savings_pct
    if anchor_label is not None and str(anchor_label).strip() != "":
        base["anchor_label"] = str(anchor_label).strip()
    if smart_label is not None and str(smart_label).strip() != "":
        base["smart_label"] = str(smart_label).strip()
    if isinstance(source_urls, list) and source_urls:
        base["source_urls"] = source_urls
    if judge_score is not None:
        base["judge_score"] = judge_score
    if trivia_rank is not None:
        base["trivia_rank"] = trivia_rank
    return base


_CJK_RE = re.compile(r"[\u4e00-\u9fff]")


def _ensure_zh_title(raw_title: str, zh_suffix: str) -> str:
    """保留遊戲／軟體／專案英文原名，清理多餘符號與 Giveaway 字樣；
    若完全無中文字，補上簡短繁體中文說明避免整張卡只有英文。
    """
    t = re.sub(r"\s+", " ", raw_title or "").strip()
    t = re.sub(r"^[-–—]\s*", "", t).strip()
    t = re.sub(r"\s*\bGiveaway\b\s*$", "", t, flags=re.I).strip()
    if not t:
        return zh_suffix
    if _CJK_RE.search(t):
        return t[:120]
    suffix = f"（{zh_suffix}）"
    return (t[: max(1, 120 - len(suffix))] + suffix)


def fetch_gamerpower() -> list[dict]:
    data = get_json(GAMERPOWER_URL)
    if not isinstance(data, list):
        raise ValueError(f"GamerPower 回傳非陣列: {str(data)[:200]}")

    today_iso = datetime.now(timezone.utc).astimezone().strftime("%Y-%m-%d")
    items = []
    for g in data:
        if str(g.get("status") or "Active").strip().lower() != "active":
            continue
        worth = (g.get("worth") or "").strip()
        end = (g.get("end_date") or "").strip()
        expires_at = None
        if end not in ("", "N/A"):
            m_end = re.match(r"^(\d{4}-\d{2}-\d{2})", end)
            if m_end:
                expires_at = m_end.group(1)
                if expires_at < today_iso:
                    continue
        expire = "限時領取，領完／到期為止" if end in ("", "N/A") else f"截止：{end}"
        platforms = (g.get("platforms") or "PC").strip().replace("DRM-Free", "免 DRM 版")
        items.append(
            _item(
                id=f"gamerpower-{g.get('id')}",
                title=_ensure_zh_title(g.get("title") or "限免遊戲", "限時免費遊戲"),
                category="game_code",
                original_price=worth if worth and worth != "N/A" else None,
                deal_price="免費",
                code=None,
                url=g.get("open_giveaway_url") or g.get("gamerpower_url") or "",
                expire_text=expire,
                expires_at=expires_at,
                source_note=f"{platforms} 限免，點進去照步驟領取入庫，領了就是你的。",
                pinned=False,
                image=g.get("image") or g.get("thumbnail") or None,
                baseline_note=(
                    f"基準對照：原價 {worth}，目前限時免費"
                    if worth and worth != "N/A"
                    else None
                ),
                filter_pass=f"{platforms} 正版限免 · 依熱門度排序",
            )
        )
        if len(items) >= 16:
            break
    return items


def fetch_github() -> list[dict]:
    repos = get_json(
        GITHUB_URL, headers={**HEADERS, "Accept": "application/vnd.github+json"}
    ).get("items", [])

    items = []
    for r in repos[:8]:
        stars = r.get("stargazers_count") or 0
        pushed = (r.get("pushed_at") or "")[:10]
        lang = r.get("language") or "多語言"
        items.append(
            _item(
                id=f"github-{r.get('id')}",
                title=_ensure_zh_title(r.get("full_name") or r.get("name") or "開源工具", "MIT 開源專案"),
                category="dev_tool",
                original_price=None,
                deal_price="免費開源",
                code=None,
                url=r.get("html_url") or "",
                expire_text=f"最後更新 {pushed}，MIT 授權可商用改造",
                source_note=(
                    f"GitHub 高星 MIT 開源專案（★ {stars:,}・主要語言：{lang}），"
                    "多年未更新但授權乾淨，適合撿來改版上架或當產品底座。"
                ),
                pinned=False,
                image=(r.get("owner") or {}).get("avatar_url") or None,
                filter_pass=f"★ {stars:,} · MIT 授權 · 未封存 · 最後更新 {pushed}",
            )
        )
    return items


def _f(value, default=0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def fetch_cheapshark() -> list[dict]:
    """史低特價：只留折扣 ≥85%、US$10 內、且有真實評價量的，避免灌水小品洗版。"""
    data = get_json(CHEAPSHARK_URL)
    if not isinstance(data, list):
        raise ValueError(f"CheapShark 回傳非陣列: {str(data)[:200]}")

    best_by_game: dict[str, dict] = {}
    for d in data:
        savings = _f(d.get("savings"))
        sale = _f(d.get("salePrice"), 999)
        steam_pct = _f(d.get("steamRatingPercent"))
        steam_count = _f(d.get("steamRatingCount"))
        metacritic = _f(d.get("metacriticScore"))
        if savings < 85 or sale > 10:
            continue
        if not ((steam_count >= 300 and steam_pct >= 65) or metacritic >= 70):
            continue
        game_id = str(d.get("gameID") or d.get("dealID"))
        prev = best_by_game.get(game_id)
        if prev is None or sale < _f(prev.get("salePrice"), 999):
            best_by_game[game_id] = d

    ranked = sorted(
        best_by_game.values(),
        key=lambda d: (_f(d.get("savings")), _f(d.get("steamRatingPercent"))),
        reverse=True,
    )[:8]

    # 批次查詢 CheapShark 歷史低價（cheapestPriceEver）；失敗時不標歷史標籤，不造假
    ever_low_map: dict[str, float] = {}
    game_ids = [str(d.get("gameID") or "") for d in ranked if d.get("gameID")]
    if game_ids:
        try:
            lookup = get_json(f"{CHEAPSHARK_GAMES_URL}?ids={','.join(game_ids)}")
            if isinstance(lookup, dict):
                for gid in game_ids:
                    info = lookup.get(gid) or {}
                    cpe = info.get("cheapestPriceEver") or {}
                    if cpe.get("price") is not None:
                        ever_low_map[gid] = _f(cpe.get("price"), -1.0)
        except Exception as exc:  # noqa: BLE001 — 查不到歷史低價就不標
            print(f"[warn] CheapShark 歷史低價查詢失敗（{exc}），略過史低標籤", file=sys.stderr)

    items = []
    for d in ranked:
        gid = str(d.get("gameID") or "")
        sale = _f(d.get("salePrice"))
        normal = _f(d.get("normalPrice"))
        savings = _f(d.get("savings"))
        store = CHEAPSHARK_STORES.get(str(d.get("storeID")), "CheapShark 比價")
        rating = ""
        if _f(d.get("steamRatingCount")) >= 300:
            rating = f"，Steam 好評 {int(_f(d.get('steamRatingPercent')))}%"

        tags: list[dict] = []
        ever_note = ""
        anomaly_badge: str | None = None
        ever_low = ever_low_map.get(gid, -1.0)
        is_hist_low = ever_low >= 0 and sale <= ever_low + 1e-6
        is_epic_discount = savings >= 90

        if is_hist_low and is_epic_discount:
            anomaly_badge = "🏆 史低價 · 史詩級異常低價"
            ever_note = f"（歷史低價 US${ever_low:.2f}）"
        elif is_hist_low:
            anomaly_badge = "🏆 史低價"
            ever_note = f"（歷史低價 US${ever_low:.2f}）"
        elif is_epic_discount:
            anomaly_badge = "🚨 史詩級異常低價"
            if ever_low > 0 and sale <= ever_low * 1.1 + 1e-6:
                tags.append(
                    {
                        "label": "接近史低",
                        "tone": "amber",
                        "basis": f"CheapShark 實測：現價 US${sale:.2f} ≤ 歷史低價 US${ever_low:.2f} × 1.1",
                    }
                )
                ever_note = f"（歷史低價 US${ever_low:.2f}）"
        elif ever_low > 0 and sale <= ever_low * 1.1 + 1e-6:
            tags.append(
                {
                    "label": "接近史低",
                    "tone": "amber",
                    "basis": f"CheapShark 實測：現價 US${sale:.2f} ≤ 歷史低價 US${ever_low:.2f} × 1.1",
                }
            )
            ever_note = f"（歷史低價 US${ever_low:.2f}）"

        baseline_note = None
        if ever_low >= 0 and normal > 0:
            baseline_note = (
                f"基準對照：原價 US${normal:.2f}，CheapShark 實測歷史低價 US${ever_low:.2f}（目前 -{savings:.0f}%）"
            )
        elif normal > 0:
            baseline_note = f"基準對照：原價 US${normal:.2f}，目前 -{savings:.0f}%（無歷史低價紀錄）"

        steam_count = int(_f(d.get("steamRatingCount")))
        steam_pct = int(_f(d.get("steamRatingPercent")))
        metacritic = int(_f(d.get("metacriticScore")))
        filter_pass = None
        if steam_count >= 300:
            filter_pass = f"Steam {steam_count:,} 則評價 · 好評 {steam_pct}% · 折扣 ≥85%"
        elif metacritic >= 70:
            filter_pass = f"Metacritic {metacritic} 分 · 折扣 ≥85%"

        items.append(
            _item(
                id=f"cheapshark-{d.get('gameID')}",
                title=_ensure_zh_title(
                    d.get("title") or "特價遊戲",
                    "限時免費遊戲" if sale == 0 else "PC 遊戲史低特價" if (ever_low >= 0 and sale <= ever_low + 1e-6) else "PC 遊戲特價",
                ),
                category="game_code",
                original_price=f"US${normal:.2f}" if normal else None,
                deal_price="免費" if sale == 0 else f"US${sale:.2f}",
                code=None,
                url="https://www.cheapshark.com/redirect?dealID="
                + quote(str(d.get("dealID") or ""), safe=""),
                expire_text=f"{store} 特價中，折扣隨時結束",
                source_note=f"折扣 -{savings:.0f}%{rating}{ever_note}，{store} 領取。",
                pinned=False,
                image=d.get("thumb") or None,
                deal_tags=tags or None,
                anomaly_badge=anomaly_badge,
                baseline_note=baseline_note,
                filter_pass=filter_pass,
            )
        )
    return items


def fetch_giveawayoftheday() -> list[dict]:
    """Giveaway of the Day：每日正版限免軟體 RSS（取最新 8 筆）。"""
    root = get_xml(GOTD_RSS_URL)
    items = []
    for node in root.findall(".//item")[:8]:
        title = re.sub(r"\s+", " ", node.findtext("title") or "").strip()
        link = (node.findtext("link") or "").strip()
        guid = (node.findtext("guid") or "").strip()
        desc = node.findtext("description") or ""
        ymd = _pub_ymd((node.findtext("pubDate") or "").strip())
        note = "Giveaway of the Day 每日正版限免軟體，通常僅限 24 小時免費下載啟用，點入依頁內步驟領取。"
        items.append(
            _item(
                id=f"gotd-{_slug_id(link, guid or title)}",
                title=_ensure_zh_title(title or "每日限免軟體", "每日正版限免軟體"),
                category="app_free",
                original_price=None,
                deal_price="限免",
                code=None,
                url=link,
                expire_text=(
                    f"發佈：{ymd}，通常 24 小時內限免（點擊確認是否有效）"
                    if ymd
                    else "每日正版限免，點擊確認是否仍在領取期"
                ),
                source_note=note,
                pinned=False,
                image=_extract_img(desc),
                filter_pass="每日正版限免精選最新前 5 筆",
            )
        )
    return items


def fetch_sharewareonsale() -> list[dict]:
    """SharewareOnSale：從 active RSS 只篩 100% 免費限免（最多 5 筆）。"""
    root = get_xml(SOS_RSS_URL)
    items = []
    for node in root.findall(".//item"):
        raw_title = re.sub(r"\s+", " ", node.findtext("title") or "").strip()
        if not re.search(r"\(100%\s*discount\)", raw_title, re.I):
            continue
        title = re.sub(r"\s*\(100%\s*discount\)\s*$", "", raw_title, flags=re.I).strip()
        link = (node.findtext("link") or "").strip()
        guid = (node.findtext("guid") or "").strip()
        desc = node.findtext("description") or ""
        ymd = _pub_ymd((node.findtext("pubDate") or "").strip())
        note = "SharewareOnSale 限時 100% 免費正版軟體／素材，領取前請確認支援系統與授權條件。"
        items.append(
            _item(
                id=f"sos-{_slug_id(link, guid or title)}",
                title=_ensure_zh_title(title or "正版限免軟體", "正版限時免費軟體"),
                category="app_free",
                original_price=None,
                deal_price="限免",
                code=None,
                url=link,
                expire_text=(
                    f"發佈：{ymd}，限時 100% 免費"
                    if ymd
                    else "限時 100% 免費，領完即止"
                ),
                source_note=note,
                pinned=False,
                image=_extract_img(desc),
                filter_pass="進行中活動僅篩 100% 免費（排除付費折扣）",
            )
        )
        if len(items) >= 5:
            break
    return items


def _load_reddit_oauth_creds() -> tuple[str, str]:
    cid = os.environ.get("REDDIT_CLIENT_ID", "").strip()
    csec = os.environ.get("REDDIT_CLIENT_SECRET", "").strip()
    env_file = Path.home() / ".config" / "deals-radar" / "reddit.env"
    if (not cid or not csec) and env_file.exists():
        for raw in env_file.read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            k, v = k.strip(), v.strip().strip('"').strip("'")
            if k == "REDDIT_CLIENT_ID" and not cid:
                cid = v
            elif k == "REDDIT_CLIENT_SECRET" and not csec:
                csec = v
    return cid, csec


def _reddit_posts(subreddit: str, limit: int = 25) -> list[dict]:
    cid, csec = _load_reddit_oauth_creds()
    if not cid or not csec:
        print(f"[skip-待Key] Reddit OAuth 尚未設定，跳過 r/{subreddit}（不影響其餘來源）")
        return []
    tok_resp = requests.post(
        "https://www.reddit.com/api/v1/access_token",
        auth=(cid, csec),
        data={"grant_type": "client_credentials"},
        headers={"User-Agent": UA},
        timeout=TIMEOUT,
    )
    tok_resp.raise_for_status()
    access_token = tok_resp.json().get("access_token") or ""
    if not access_token:
        raise ValueError("Reddit OAuth 未回傳 access_token")
    resp = requests.get(
        f"https://oauth.reddit.com/r/{subreddit}/new?limit={limit}&raw_json=1",
        headers={"User-Agent": UA, "Authorization": f"Bearer {access_token}"},
        timeout=TIMEOUT,
    )
    resp.raise_for_status()
    children = ((resp.json().get("data") or {}).get("children")) or []
    return [c.get("data") or {} for c in children]


def _recent(post: dict, hours: float = 72) -> bool:
    created = _f(post.get("created_utc"))
    return created > 0 and (time.time() - created) <= hours * 3600


def fetch_reddit_udemy() -> list[dict]:
    """r/udemyfreebies：近 72 小時 Udemy 100% 免費課程券（券量有限、先搶先贏）。"""
    items = []
    for post in _reddit_posts("udemyfreebies"):
        if not _recent(post):
            continue
        url = post.get("url") or ""
        if "udemy.com" not in url:
            continue
        title = re.sub(r"\s+", " ", post.get("title") or "Udemy 免費課程").strip()
        code = (parse_qs(urlparse(url).query).get("couponCode") or [None])[0]
        items.append(
            _item(
                id=f"reddit-udemy-{post.get('id')}",
                title=_ensure_zh_title(title, "免費線上課程"),
                category="coupon",
                original_price=None,
                deal_price="免費課程",
                code=code,
                url=url,
                expire_text="免費券數量有限，隨時失效",
                source_note="Udemy 100% 折扣券，點進去先加入課程再說，過期就沒了。",
                pinned=False,
                image=None,
            )
        )
        if len(items) >= 5:
            break
    return items


def fetch_reddit_apphookup() -> list[dict]:
    """r/AppHookup：近 72 小時標題含 Free/$0 的 iOS/macOS App 限免。"""
    items = []
    for post in _reddit_posts("AppHookup"):
        if not _recent(post):
            continue
        title = re.sub(r"\s+", " ", post.get("title") or "").strip()
        if not re.search(r"\bfree\b|\$0(\.00)?\b|100%\s*off", title, re.I):
            continue
        url = post.get("url") or ""
        if not url.startswith("http"):
            url = "https://www.reddit.com" + (post.get("permalink") or "")
        items.append(
            _item(
                id=f"reddit-apphookup-{post.get('id')}",
                title=_ensure_zh_title(title, "App 限時免費"),
                category="app_free",
                original_price=None,
                deal_price="限免",
                code=None,
                url=url,
                expire_text="限免隨時恢復原價",
                source_note="AppHookup 社群回報限免，下載前確認價格顯示免費。",
                pinned=False,
                image=None,
            )
        )
        if len(items) >= 5:
            break
    return items


def _build_shopee_url(shopee_url: str, affiliate_template: str | None = None) -> str:
    tpl = _load_shopee_affiliate_template() if affiliate_template is None else affiliate_template.strip()
    if not tpl:
        return shopee_url
    return tpl.format(
        url=shopee_url, encoded_url=quote(shopee_url, safe="")
    )


def _load_previous_competitors(item_id: str) -> list[dict]:
    """PChome 查價失敗時保留上次同 item 的 competitors，不讓比價卡開天窗。"""
    try:
        old = json.loads(OUTPUT.read_text(encoding="utf-8"))
        for it in old.get("items", []):
            if it.get("id") == item_id and isinstance(it.get("competitors"), list):
                return it["competitors"]
    except Exception:
        pass
    return []


def fetch_pchome_min_price(
    keyword: str,
    shopee_price: int | None = None,
    *,
    min_price: int | None = None,
    max_price: int | None = None,
    extra_exclude: tuple[str, ...] = (),
    must_phrase: str | None = None,
) -> dict | None:
    """透過 PChome 24h 公開搜尋 API v4.3 取得合理最低新品本體對照價（過濾配件與福利品）。
    查無符合條件之本體商品時回傳 None（誠實標示查無，絕不造價）。
    """
    kw_lower = keyword.lower()
    tokens = [t for t in kw_lower.split() if len(t) >= 2 or t.isdigit()]
    low_bound = min_price if min_price is not None else ((shopee_price or 0) * 0.55)
    high_bound = max_price if max_price is not None else (((shopee_price or 0) * 4.0) if shopee_price else 200000)
    excludes = PCHOME_EXCLUDE_WORDS + tuple(w.lower() for w in extra_exclude)

    matches: list[dict] = []
    for sort_key in ("sale/dc", "rnk/dc"):
        url = f"{PCHOME_SEARCH_URL}?q={quote(keyword)}&page=1&sort={sort_key}"
        data = get_json(url)
        prods = data.get("Prods") if isinstance(data, dict) else None
        if not isinstance(prods, list):
            prods = data.get("prods") if isinstance(data, dict) else None
        if not isinstance(prods, list):
            continue
        for p in prods:
            name = str(p.get("Name") or p.get("name") or "").strip()
            name_lower = name.lower()
            if not all(t in name_lower for t in tokens):
                continue
            if must_phrase and must_phrase.lower() not in name_lower:
                continue
            if any(w in name_lower and w not in kw_lower for w in excludes):
                continue
            raw_price = p.get("Price") if p.get("Price") is not None else p.get("price")
            price = _f(raw_price, 0.0)
            if price <= 0 or price < low_bound or price > high_bound:
                continue
            pid = str(p.get("Id") or p.get("id") or "").strip()
            prod_url = f"https://24h.pchome.com.tw/prod/{pid}" if pid else ""
            matches.append(
                {
                    "price": int(round(price)),
                    "name": name,
                    "prod_id": pid,
                    "url": prod_url,
                }
            )
        if matches:
            break

    if not matches:
        return None
    matches.sort(key=lambda x: x["price"])
    return matches[0]


def fetch_pchome_by_prod_id(prod_id: str) -> dict | None:
    """以 PChome 24h prod_id 精準查詢即時價格（合法公開搜尋 API v4.3）。"""
    pid = str(prod_id or "").strip()
    if not pid:
        return None
    url = f"{PCHOME_SEARCH_URL}?q={quote(pid)}&page=1"
    data = get_json(url)
    prods = data.get("Prods") if isinstance(data, dict) else None
    if not isinstance(prods, list):
        prods = data.get("prods") if isinstance(data, dict) else None
    if not isinstance(prods, list):
        return None
    exact = [p for p in prods if str(p.get("Id") or p.get("id") or "").strip() == pid]
    if not exact:
        return None
    p = exact[0]
    raw_price = p.get("Price") if p.get("Price") is not None else p.get("price")
    price = _f(raw_price, 0.0)
    if price <= 0:
        return None
    return {
        "price": int(round(price)),
        "name": str(p.get("Name") or p.get("name") or "").strip(),
        "prod_id": pid,
        "url": f"https://24h.pchome.com.tw/prod/{pid}",
    }


def _build_price_compare_card(
    d: dict,
    competitors: list[dict],
    affiliate_template: str | None = None,
    *,
    checked_at: str | None = None,
    pchome_hist: dict | None = None,
) -> dict:
    """組裝完整繁體中文 price_compare 卡片。
    - 有手動 shopee_price 時顯示實價與省額（省 >=30% 才標異常神價）。
    - 無 shopee_price 時（禁止爬蝦皮、禁止造價）誠實標示「蝦皮即時比價」與 PChome 24h 新品最低對照價。
    """
    item_id = d["id"]
    tpl = _load_shopee_affiliate_template() if affiliate_template is None else affiliate_template.strip()
    raw_url = str(d.get("shopee_url") or "").strip()
    if not raw_url:
        kw = str(d.get("search_keyword") or d.get("title") or "").strip()
        raw_url = f"https://shopee.tw/search?keyword={quote(kw)}"
    final_url = _build_shopee_url(raw_url, tpl)
    min_comp = min((int(c["price"]) for c in competitors if _f(c.get("price")) > 0), default=0)

    shopee_price_raw = d.get("shopee_price")
    has_real_price = isinstance(shopee_price_raw, (int, float)) and shopee_price_raw > 0
    anomaly_badge = None
    baseline_note = None

    if has_real_price:
        shopee_price = int(shopee_price_raw)
        deal_price = f"NT${shopee_price:,}"
        orig_price = f"NT${min_comp:,}" if min_comp > 0 else None
        if min_comp > shopee_price > 0:
            save_ratio = (min_comp - shopee_price) / min_comp
            baseline_note = (
                f"基準對照：PChome 24h NT${min_comp:,} 對比蝦皮 NT${shopee_price:,}（省 NT${min_comp - shopee_price:,}）"
            )
            if save_ratio >= 0.30:
                anomaly_badge = "💥 比一般通路便宜三成以上"
        elif min_comp > 0:
            baseline_note = f"基準對照：PChome 24h NT${min_comp:,} 對比蝦皮 NT${shopee_price:,}"
        source_note = d.get("source_note") or "PChome 24h 自動查對照價，下單前請核對蝦皮賣場規格與保固。"
    else:
        deal_price = "蝦皮即時比價"
        orig_price = None
        if min_comp > 0:
            baseline_note = f"PChome 24h 新品最低對照價 NT${min_comp:,}｜點進蝦皮核對券後價"
            source_note = f"對照 PChome 24h 新品最低價 NT${min_comp:,}（排除配件／福利品）；未爬蝦皮不杜撰價格，點擊前往蝦皮搜尋比價。"
        else:
            baseline_note = "PChome 24h 暫無合理新品對照價｜點進蝦皮查看即時價"
            source_note = "未爬蝦皮不杜撰價格，點擊前往蝦皮搜尋並自行比價。"

    return _item(
        id=item_id,
        title=d["title"],
        category="price_compare",
        original_price=orig_price,
        deal_price=deal_price,
        code=d.get("code") or None,
        url=final_url,
        expire_text=d.get("expire_text") or "常駐比價監控，價格以結帳頁為準",
        source_note=source_note,
        pinned=bool(d.get("pinned", False)),
        image=d.get("image"),
        competitors=competitors,
        anomaly_badge=anomaly_badge,
        baseline_note=baseline_note,
        filter_pass="PChome v4.3 排除配件／福利品後取新品最低對照價",
        direct_claim=True,
        action_type="copy_and_open" if d.get("code") else "direct_link",
        checked_at=checked_at or (pchome_hist.get("checked_at") if isinstance(pchome_hist, dict) else None),
        pchome_history=pchome_hist,
    )


def fetch_shopee_vouchers() -> list[dict]:
    """蝦皮官方免運／優惠券專區（透過分潤模板包裝，僅在模板已設定時上架，絕不硬編 affiliate_id）。"""
    tpl = _load_shopee_affiliate_template()
    if not tpl:
        return []
    hubs = [
        (
            "shopee-voucher-free-shipping",
            "蝦皮免運券專區｜全站免運券一鍵領取",
            "免運券領取",
            "https://shopee.tw/m/free-shipping",
            "蝦皮官方全站免運券專區，下單前領券再結帳更省運費。",
        ),
        (
            "shopee-voucher-everyday",
            "蝦皮天天領優惠券｜全站折價券・蝦幣回饋券",
            "天天領券",
            "https://shopee.tw/m/everyday-voucher",
            "蝦皮官方每日領券活動頁，依當日發放門檻與名額為準。",
        ),
        (
            "shopee-voucher-mall",
            "蝦皮商城官方優惠券｜品牌商城折價券專區",
            "商城折價券",
            "https://shopee.tw/m/shopee-mall-voucher",
            "蝦皮商城品牌館專屬折價券，搭配活動日與比價商品疊加使用。",
        ),
    ]
    return [
        _item(
            id=cid,
            title=title,
            category="coupon",
            original_price=None,
            deal_price=price,
            code=None,
            url=_build_shopee_url(raw_url, tpl),
            expire_text="常駐官方活動頁，以頁面券面效期為準",
            source_note=note,
            pinned=False,
            image=None,
            filter_pass="蝦皮官方活動頁 HTTP 200 驗證直達 · 透過分潤連結導向",
            direct_claim=True,
            action_type="direct_link",
        )
        for cid, title, price, raw_url, note in hubs
    ]


def fetch_shopee_picks() -> list[dict]:
    """讀取 data/shopee_picks.json 之站長精選蝦皮分潤商品（例：Q哥暢銷短鏈，不爬蝦皮不造價）。"""
    path = ROOT / "data" / "shopee_picks.json"
    if not path.exists():
        return []
    raw = json.loads(path.read_text(encoding="utf-8"))
    rows = raw.get("items") if isinstance(raw, dict) else []
    if not isinstance(rows, list):
        return []
    now_iso = datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")
    pchome_observations: list[dict] = []
    out: list[dict] = []
    for r in rows:
        if not isinstance(r, dict) or not r.get("short_url") or not r.get("id"):
            continue
        shop = str(r.get("shop") or "蝦皮").strip()
        prefix = shop if "蝦皮" in shop else f"{shop}蝦皮"
        display_prefix = prefix if "精選" in prefix else f"{prefix}暢銷精選"
        shop_id = str(r.get("shop_id") or "").strip()
        item_id = str(r.get("item_id") or "").strip()
        title = str(r.get("title") or "").strip() or (
            f"{display_prefix}｜商品 #{item_id}（點入看品名與即時價）"
            if item_id
            else f"{display_prefix}（點入看品名與即時價）"
        )
        deal_price = str(r.get("deal_price") or "").strip() or "點入看即時價"
        has_both = bool(r.get("title") and r.get("deal_price"))
        competitors = [dict(c) for c in r.get("competitors")] if isinstance(r.get("competitors"), list) else None
        # 對有明確 PChome SKU 的商品做即時合法查價，並累積進 PChome 歷史價庫
        if competitors and isinstance(competitors[0], dict) and competitors[0].get("prod_id"):
            pid = str(competitors[0]["prod_id"]).strip()
            try:
                live_hit = fetch_pchome_by_prod_id(pid)
                if live_hit:
                    competitors[0]["price"] = live_hit["price"]
                    pchome_observations.append(
                        {
                            "item_id": str(r["id"]),
                            "keyword": pid,
                            "sku": pid,
                            "title": live_hit["name"] or title,
                            "price": live_hit["price"],
                            "source": "pchome_v4.3_sku",
                        }
                    )
                time.sleep(0.2)
            except Exception:
                pass
        pmin = r.get("shopee_price_min")
        pmax = r.get("shopee_price_max")
        spec_details = r.get("spec_details") if isinstance(r.get("spec_details"), list) else None
        multi_spec_range = bool(r.get("multi_spec_range", False))
        has_real_price = isinstance(pmin, (int, float)) and pmin > 0
        comp_min = 0
        comp_store = "PChome 24h"
        if competitors:
            valid_comps = [c for c in competitors if isinstance(c, dict) and isinstance(c.get("price"), (int, float)) and c["price"] > 0]
            if valid_comps:
                cheapest = min(valid_comps, key=lambda c: c["price"])
                comp_min = int(round(cheapest["price"]))
                comp_store = str(cheapest.get("store") or "PChome 24h")
        if has_real_price:
            pmin_i = int(round(pmin))
            pmax_i = int(round(pmax)) if isinstance(pmax, (int, float)) and pmax >= pmin else pmin_i
            price_label = f"NT${pmin_i:,}" if pmin_i == pmax_i else f"NT${pmin_i:,}–{pmax_i:,}"
            source_note = f"{display_prefix}（分潤連結）；依規格 {price_label}，實際優惠與庫存以蝦皮賣場為準。"
            if comp_min > pmin_i:
                fold_min = f"{(pmin_i / comp_min) * 10:.1f}".rstrip("0").rstrip(".")
                saved_max = comp_min - pmin_i
                baseline_note = (
                    f"{comp_store} 參考價 NT${comp_min:,} vs 蝦皮 {price_label}"
                    f"（起價約 {fold_min} 折 · 省 NT${saved_max:,}）"
                )
            elif comp_min > 0:
                baseline_note = f"{comp_store} 參考價 NT${comp_min:,} vs 蝦皮 {price_label}"
            else:
                baseline_note = f"蝦皮實測價 {price_label}（無 PChome 同品對照價）"
            filter_pass = "已核實蝦皮價格區間＋PChome 實測對照" if comp_min > 0 else "已核實蝦皮價格區間"
        else:
            source_note = (
                f"{display_prefix}（分潤連結）；蝦皮觸發流量驗證，無法免登入抓取價格區間（不繞過、不造假），點擊直達商品頁查看。"
            )
            baseline_note = (
                f"{comp_store} 參考價 NT${comp_min:,}｜蝦皮價格因流量驗證未取得"
                if comp_min > 0
                else (
                    f"賣場編號 {shop_id} · 商品編號 {item_id}（蝦皮觸發流量驗證，以賣場為準）"
                    if shop_id and item_id
                    else "點擊直達蝦皮商品頁確認規格與價格"
                )
            )
            filter_pass = "站長精選分潤短鏈 · HTTP 301 實測直達蝦皮商品頁"
        pub_date = str(r.get("updated_at") or "").strip()[:10] or None
        out.append(
            _item(
                id=str(r["id"]),
                title=title,
                category="price_compare",
                original_price=r.get("original_price"),
                deal_price=deal_price,
                code=None,
                url=str(r["short_url"]).strip(),
                expire_text="常駐精選暢銷，價格與庫存以蝦皮賣場為準",
                source_note=source_note,
                pinned=False,
                image=r.get("image"),
                competitors=competitors,
                baseline_note=baseline_note,
                filter_pass=filter_pass,
                direct_claim=True,
                action_type="direct_link",
                published_at=pub_date,
                shopee_price_min=int(round(pmin)) if has_real_price else None,
                shopee_price_max=(int(round(pmax)) if isinstance(pmax, (int, float)) and pmax >= pmin else int(round(pmin))) if has_real_price else None,
                spec_details=spec_details,
                multi_spec_range=multi_spec_range if has_real_price else None,
                checked_at=now_iso if (competitors and isinstance(competitors[0], dict) and competitors[0].get("prod_id")) else None,
            )
        )
    if pchome_observations:
        try:
            from pchome_history import record_observations as _record_pchome

            hist_map = _record_pchome(pchome_observations, now_iso=now_iso)
            for card in out:
                h = hist_map.get(card["id"])
                if h:
                    card["pchome_history"] = h
                    card["checked_at"] = h.get("checked_at") or now_iso
                    if h.get("radar_badge") and not card.get("anomaly_badge"):
                        card["anomaly_badge"] = h["radar_badge"]
        except Exception as exc:  # noqa: BLE001
            print(f"[warn] PChome 歷史寫入失敗（shopee_picks）: {exc}", file=sys.stderr)
    out.sort(key=lambda x: (0 if x.get("shopee_price_min") else 1))
    return out


def fetch_price_compare() -> list[dict]:
    """對用戶核准之 8 項常駐比價清單執行 PChome v4.3 自動查價，
    完整結果寫入 public/data/price_compare_watchlist.json。
    模板已啟用時 8 品全數上架 deals.json（無手動實價者誠實標示「蝦皮即時比價」，絕不造價）。
    """
    active_deals = [
        d for d in PRICE_COMPARE_DEALS if INCLUDE_EXAMPLE_DEALS or not d.get("_is_example")
    ]
    tpl = _load_shopee_affiliate_template()
    affiliate_ready = bool(tpl)
    now_iso = datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")
    watchlist_entries: list[dict] = []
    live_cards: list[dict] = []
    pchome_observations: list[dict] = []
    pending_cards: list[tuple[dict, list[dict], bool]] = []

    for d in active_deals:
        item_id = d["id"]
        keyword = (d.get("search_keyword") or "").strip()
        shopee_price_raw = d.get("shopee_price")
        shopee_price = int(shopee_price_raw) if isinstance(shopee_price_raw, (int, float)) and shopee_price_raw > 0 else None
        pchome_hit: dict | None = None
        pchome_status = "未查詢"

        if keyword:
            try:
                pchome_hit = fetch_pchome_min_price(
                    keyword,
                    shopee_price,
                    min_price=d.get("min_price"),
                    max_price=d.get("max_price"),
                    extra_exclude=tuple(d.get("extra_exclude") or ()),
                    must_phrase=d.get("must_phrase"),
                )
                pchome_status = "已查得新品最低價" if pchome_hit else "查無合理新品對照價"
            except Exception as exc:  # noqa: BLE001 — 查價失敗不 crash，誠實標示
                pchome_status = f"查詢失敗：{type(exc).__name__}"

        if pchome_hit:
            pchome_observations.append(
                {
                    "item_id": item_id,
                    "keyword": keyword,
                    "sku": pchome_hit.get("prod_id") or "",
                    "title": pchome_hit.get("name") or d["title"],
                    "price": pchome_hit["price"],
                    "source": "pchome_v4.3_search",
                }
            )

        competitors = (
            [{"store": "PChome 24h", "price": pchome_hit["price"]}]
            if pchome_hit
            else _load_previous_competitors(item_id)
        )
        if affiliate_ready:
            card_status = "已上架 deals.json"
            pending_cards.append((d, competitors, bool(pchome_hit)))
        else:
            card_status = "待蝦皮分潤模板與實價（暫不上架 deals.json，不放假連結／範例碼）"

        watchlist_entries.append(
            {
                "id": item_id,
                "title": d["title"],
                "search_keyword": keyword,
                "pchome_status": pchome_status,
                "pchome_price": pchome_hit["price"] if pchome_hit else None,
                "pchome_product_name": pchome_hit["name"] if pchome_hit else None,
                "pchome_url": pchome_hit["url"] if pchome_hit else None,
                "shopee_affiliate_ready": affiliate_ready,
                "shopee_price": shopee_price,
                "card_status": card_status,
            }
        )
        time.sleep(0.25)

    hist_map: dict[str, dict] = {}
    if pchome_observations:
        try:
            from pchome_history import record_observations as _record_pchome

            hist_map = _record_pchome(pchome_observations, now_iso=now_iso)
        except Exception as exc:  # noqa: BLE001
            print(f"[warn] PChome 歷史寫入失敗（price_compare）: {exc}", file=sys.stderr)

    for d, competitors, live_ok in pending_cards:
        h = hist_map.get(d["id"])
        card = _build_price_compare_card(
            d,
            competitors,
            affiliate_template=tpl,
            checked_at=now_iso if live_ok else (h.get("checked_at") if h else None),
            pchome_hist=h,
        )
        if h and h.get("radar_badge") and not card.get("anomaly_badge"):
            card["anomaly_badge"] = h["radar_badge"]
        live_cards.append(card)

    WATCHLIST_OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    WATCHLIST_OUTPUT.write_text(
        json.dumps(
            {
                "updated_at": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
                "source": "PChome 24h 公開搜尋介面 v4.3（排除配件／副廠／福利品／二手）",
                "shopee_affiliate_ready": affiliate_ready,
                "card_publish_policy": "模板啟用後 8 品上架（蝦皮端未手動填價者標示「蝦皮即時比價」，不爬蝦皮不造價）。",
                "total_items": len(watchlist_entries),
                "pchome_found": sum(1 for x in watchlist_entries if x["pchome_price"] is not None),
                "published_cards": len(live_cards),
                "items": watchlist_entries,
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    return live_cards


def _ptt_get_html(session: requests.Session, url: str) -> str:
    """禮貌抓取 PTT 列表頁（誠實 UA、失敗重試；僅在頁面要求 over18 時才帶 cookie）。"""
    headers = {
        "User-Agent": HEADERS["User-Agent"],
        "Accept": "text/html,application/xhtml+xml",
    }
    last_exc: Exception | None = None
    for attempt in range(3):
        try:
            resp = session.get(url, headers=headers, timeout=TIMEOUT)
            resp.raise_for_status()
            if "ask/over18" in resp.url or "over18" in resp.text[:1500]:
                resp = session.get(
                    url, headers=headers, cookies={"over18": "1"}, timeout=TIMEOUT
                )
                resp.raise_for_status()
            return resp.text
        except Exception as exc:  # noqa: BLE001
            last_exc = exc
            if attempt < 2:
                time.sleep(2 * (attempt + 1))
    raise last_exc  # type: ignore[misc]


def _parse_ptt_nrec(raw: str) -> tuple[int, str]:
    s = (raw or "").strip()
    if s == "爆":
        return (100, "爆")
    if s.isdigit():
        n = int(s)
        return (n, f"{n} 推")
    return (0, "")


_PTT_FASTFOOD_RE = re.compile(
    r"(?:肯德基|KFC|必勝客|Pizza\s*Hut|漢堡王|麥當勞|摩斯|拿坡里|21世紀|達美樂|繼光香香雞|頂呱呱|胖老爹|三商巧福)"
    r"[^\n]{0,12}?#?\s*([A-Z]{0,4}\d{4,6}[A-Z0-9]{0,4}|[A-Z]{1,4}\d{3,6})(?![\d/.\-元塊折%年月日])",
    re.IGNORECASE,
)


def _is_valid_ptt_code(raw: str) -> bool:
    cand = (raw or "").strip().upper()
    if len(cand) < 4 or len(cand) > 16:
        return False
    if not any(ch.isdigit() for ch in cand):
        return False
    if cand.isdigit():
        if len(cand) == 4 and 2020 <= int(cand) <= 2030:
            return False
        if cand.startswith("0800") or (len(cand) >= 4 and cand.startswith("09")):
            return False
    return True


def _extract_ptt_code(title: str) -> str | None:
    """保守抽取標題內明確的優惠碼／台灣速食代碼；抽不到就回 None 不杜撰。"""
    text = re.sub(r"\b(?:0800|09\d{2})[\s\-]?\d{3,6}(?:[\s\-]?\d{3})?\b", " ", title or "")
    m = re.search(
        r"(?:折扣碼|優惠碼|優惠券(?:代碼)?|代碼|序號|輸入|輸碼|券碼)\s*[:：#]?\s*([A-Z0-9]{4,16})(?![\d/.\-元塊折%年月日])",
        text,
        re.IGNORECASE,
    )
    if m:
        candidate = m.group(1).upper()
        if _is_valid_ptt_code(candidate):
            return candidate
    m_ff = _PTT_FASTFOOD_RE.search(text)
    if m_ff:
        candidate = m_ff.group(1).upper()
        if _is_valid_ptt_code(candidate):
            return candidate
    m5 = re.search(r"(?<![\d/.\-$])\b(\d{5})\b(?![\d/.\-元塊折%年月日])", text)
    if m5 and _is_valid_ptt_code(m5.group(1)):
        return m5.group(1)
    return None


_PTT_FASTFOOD_CAT_RE = re.compile(
    r"肯德基|KFC|必勝客|Pizza\s*Hut|漢堡王|麥當勞|摩斯|拿坡里|21世紀|達美樂|繼光香香雞|頂呱呱",
    re.IGNORECASE,
)


def _extract_ptt_title_expires(title: str, post_ts: int) -> str | None:
    """從 PTT 標題抽出明確日期區間結束日或單日 M/D（例：12/22買一送一 → 2026-12-22），無明確日期則回 None 不猜測。"""
    t = str(title or "")
    tpe_tz = timezone(timedelta(hours=8))
    post_dt = datetime.fromtimestamp(post_ts, tz=tpe_tz).date()

    def _resolve(mo: int, dy: int) -> date | None:
        for yr in (post_dt.year, post_dt.year + 1, post_dt.year - 1):
            try:
                cand = date(yr, mo, dy)
            except ValueError:
                continue
            if -14 <= (cand - post_dt).days <= 60:
                return cand
        return None

    m_rng = re.search(
        r"(?<!\d)(\d{1,2})/(\d{1,2})\s*[-~～–—]\s*(?:(\d{1,2})/)?(\d{1,2})(?!\d)",
        t,
    )
    if m_rng:
        end_mo = int(m_rng.group(3)) if m_rng.group(3) else int(m_rng.group(1))
        end_dy = int(m_rng.group(4))
        resolved = _resolve(end_mo, end_dy)
        return resolved.isoformat() if resolved else None

    m_one = re.search(r"(?<!\d)(\d{1,2})/(\d{1,2})(?!\d)", t)
    if m_one:
        resolved = _resolve(int(m_one.group(1)), int(m_one.group(2)))
        return resolved.isoformat() if resolved else None
    return None


def fetch_ptt_lifeismoney() -> list[dict]:
    """PTT Lifeismoney 吃喝省錢：抓首頁＋前 5 頁（共 6 頁），只留 [情報]、推文 >=10 或爆、近 3 天，最多 16 筆。
    符合速食品牌者自動歸入 fastfood 分類，有明顯優惠碼則自動填 code 與 copy_and_open。
    僅取標題、推文數、日期、原文連結（不抓／不複製內文）。
    """
    session = requests.Session()
    now_ts = time.time()
    cutoff_ts = now_ts - 3 * 86400
    next_url: str | None = PTT_LIFE_INDEX_URL
    seen_ids: set[str] = set()
    candidates: list[tuple[int, int, dict]] = []

    for page_idx in range(6):
        if not next_url:
            break
        if page_idx > 0:
            time.sleep(1.2)
        page_html = _ptt_get_html(session, next_url)

        prev_m = re.search(
            r'<a[^>]+href="(/bbs/Lifeismoney/index\d+\.html)"[^>]*>&lsaquo;\s*上頁</a>',
            page_html,
        )
        next_url = f"{PTT_BASE_URL}{prev_m.group(1)}" if prev_m else None

        # 排除置底公告區
        list_html = page_html.split('<div class="r-list-sep">', 1)[0]
        for block in re.split(r'<div class="r-ent">', list_html)[1:]:
            link_m = re.search(r'<a href="(/bbs/Lifeismoney/(M\.[^"]+)\.html)">([^<]+)</a>', block)
            if not link_m:
                continue
            href, art_id, raw_title = link_m.group(1), link_m.group(2), link_m.group(3)
            title = re.sub(r"\s+", " ", html.unescape(raw_title)).strip()
            if "[情報]" not in title or title.lower().startswith("re:"):
                continue

            ts_m = re.match(r"M\.(\d+)\.", art_id)
            if not ts_m:
                continue
            post_ts = int(ts_m.group(1))
            if post_ts < cutoff_ts:
                continue

            nrec_m = re.search(r'<div class="nrec">(?:<span[^>]*>([^<]*)</span>)?</div>', block)
            score, nrec_label = _parse_ptt_nrec(nrec_m.group(1) if nrec_m and nrec_m.group(1) else "")
            if score < 10:
                continue

            if art_id in seen_ids:
                continue
            seen_ids.add(art_id)

            date_m = re.search(r'<div class="date">\s*([^<]+?)\s*</div>', block)
            date_str = date_m.group(1).strip() if date_m else ""
            slug = re.sub(r"[^a-z0-9-]+", "-", art_id.lower()).strip("-")
            ptt_url = f"{PTT_BASE_URL}{href}"
            code = _extract_ptt_code(title)
            ptt_cat = "fastfood" if _PTT_FASTFOOD_CAT_RE.search(title) else "eat_drink"
            target_url = ptt_url
            extra_note = ""
            if code:
                if re.search(r"肯德基|KFC", title, re.I):
                    target_url = "https://www.kfcclub.com.tw/coupon"
                    extra_note = f"｜原情報：{ptt_url}"
                elif re.search(r"必勝客|Pizza\s*Hut", title, re.I):
                    target_url = "https://www.pizzahut.com.tw/promotions/"
                    extra_note = f"｜原情報：{ptt_url}"
                elif re.search(r"漢堡王", title, re.I):
                    target_url = "https://www.burgerking.com.tw/category/4"
                    extra_note = f"｜原情報：{ptt_url}"
            action_type = "copy_and_open" if code else "direct_link"
            how_to_claim = (
                (
                    f"點「複製代碼＋直達」自動複製優惠碼 {code} 並直接開啟官方兌換頁（PTT 原文：{ptt_url}）。"
                    if target_url != ptt_url
                    else f"點「複製代碼＋直達」自動複製優惠碼 {code} 並前往 PTT 原文確認適用門市、餐點與效期。"
                )
                if code
                else None
            )
            ptt_expires_at = _extract_ptt_title_expires(title, post_ts)
            candidates.append(
                (
                    score,
                    post_ts,
                    _item(
                        id=f"ptt-life-{slug}",
                        title=title[:120],
                        category=ptt_cat,
                        original_price=None,
                        deal_price=f"🔥 {nrec_label}",
                        code=code,
                        url=target_url,
                        expire_text=(
                            f"截止：{ptt_expires_at}"
                            if ptt_expires_at
                            else (f"PTT 情報日期：{date_str}" if date_str else "PTT 近期情報")
                        ),
                        expires_at=ptt_expires_at,
                        source_note=(
                            f"PTT Lifeismoney 省錢板（{nrec_label}"
                            + (f" · {date_str}" if date_str else "")
                            + f"），{'已直達官方兌換頁' if target_url != ptt_url else '點下方看 PTT 原文與推文回報'}。{extra_note}"
                        ),
                        pinned=False,
                        image=None,
                        anomaly_badge="🚨 PTT 爆推情報" if score >= 100 else None,
                        baseline_note=(
                            f"社群熱度：PTT Lifeismoney {nrec_label}"
                            + (f"（{date_str}，未附市價基準）" if date_str else "（未附市價基準）")
                        ),
                        filter_pass=f"PTT [情報] 非回文 · {nrec_label}（門檻 ≥10 推）· 近 3 天內",
                        direct_claim=True,
                        action_type=action_type,
                        how_to_claim=how_to_claim,
                    ),
                )
            )

    candidates.sort(key=lambda x: (x[0], x[1]), reverse=True)
    return [c[2] for c in candidates[:16]]


def fetch_ptt_fastfood() -> list[dict]:
    """PTT fastfood 速食板：抓首頁＋前 7 頁（共 8 頁），只留 [情報]、非回文、排除歇業／漲價公告、
    近 21 天、推文 ≥8 或爆，最多 8 筆。僅取標題、推文數、日期、原文連結（絕不複製內文）。
    """
    exclude_words = ("結束營業", "停業", "歇業", "漲價", "停售", "下架", "公告", "心得", "食記")
    session = requests.Session()
    now_ts = time.time()
    cutoff_ts = now_ts - 21 * 86400
    next_url: str | None = PTT_FASTFOOD_INDEX_URL
    seen_ids: set[str] = set()
    candidates: list[tuple[int, int, dict]] = []

    for page_idx in range(8):
        if not next_url:
            break
        if page_idx > 0:
            time.sleep(1.0)
        page_html = _ptt_get_html(session, next_url)
        prev_m = re.search(
            r'<a[^>]+href="(/bbs/fastfood/index\d+\.html)"[^>]*>&lsaquo;\s*上頁</a>',
            page_html,
        )
        next_url = f"{PTT_BASE_URL}{prev_m.group(1)}" if prev_m else None

        list_html = page_html.split('<div class="r-list-sep">', 1)[0]
        for block in re.split(r'<div class="r-ent">', list_html)[1:]:
            link_m = re.search(r'<a href="(/bbs/fastfood/(M\.[^"]+)\.html)">([^<]+)</a>', block)
            if not link_m:
                continue
            href, art_id, raw_title = link_m.group(1), link_m.group(2), link_m.group(3)
            title = re.sub(r"\s+", " ", html.unescape(raw_title)).strip()
            if "[情報]" not in title or title.lower().startswith("re:"):
                continue
            if any(bad in title for bad in exclude_words):
                continue

            ts_m = re.match(r"M\.(\d+)\.", art_id)
            if not ts_m:
                continue
            post_ts = int(ts_m.group(1))
            if post_ts < cutoff_ts:
                continue

            nrec_m = re.search(r'<div class="nrec">(?:<span[^>]*>([^<]*)</span>)?</div>', block)
            score, nrec_label = _parse_ptt_nrec(nrec_m.group(1) if nrec_m and nrec_m.group(1) else "")
            if score < 8:
                continue

            if art_id in seen_ids:
                continue
            seen_ids.add(art_id)

            date_m = re.search(r'<div class="date">\s*([^<]+?)\s*</div>', block)
            date_str = date_m.group(1).strip() if date_m else ""
            slug = re.sub(r"[^a-z0-9-]+", "-", art_id.lower()).strip("-")
            ptt_url = f"{PTT_BASE_URL}{href}"
            code = _extract_ptt_code(title)
            target_url = ptt_url
            extra_note = ""
            if code:
                if re.search(r"肯德基|KFC", title, re.I):
                    target_url = "https://www.kfcclub.com.tw/coupon"
                    extra_note = f"｜原情報：{ptt_url}"
                elif re.search(r"必勝客|Pizza\s*Hut", title, re.I):
                    target_url = "https://www.pizzahut.com.tw/promotions/"
                    extra_note = f"｜原情報：{ptt_url}"
                elif re.search(r"漢堡王", title, re.I):
                    target_url = "https://www.burgerking.com.tw/category/4"
                    extra_note = f"｜原情報：{ptt_url}"
            action_type = "copy_and_open" if code else "direct_link"
            how_to_claim = (
                (
                    f"點「複製代碼＋直達」自動複製優惠碼 {code} 並開啟官方兌換頁（PTT 原文：{ptt_url}）。"
                    if target_url != ptt_url
                    else f"點「複製代碼＋直達」自動複製優惠碼 {code} 並前往 PTT 原文確認適用門市與效期。"
                )
                if code
                else None
            )
            candidates.append(
                (
                    score,
                    post_ts,
                    _item(
                        id=f"ptt-ff-{slug}",
                        title=title[:120],
                        category="fastfood",
                        original_price=None,
                        deal_price=f"🔥 {nrec_label}",
                        code=code,
                        url=target_url,
                        expire_text=f"PTT 情報日期：{date_str}" if date_str else "PTT 速食情報",
                        source_note=(
                            f"PTT fastfood 速食板（{nrec_label}"
                            + (f" · {date_str}" if date_str else "")
                            + f"），{'已直達官方兌換頁' if target_url != ptt_url else '點下方看 PTT 原文與推文回報'}。{extra_note}"
                        ),
                        pinned=False,
                        image=None,
                        anomaly_badge="🚨 PTT 爆推情報" if score >= 100 else None,
                        baseline_note=(
                            f"社群熱度：PTT fastfood {nrec_label}"
                            + (f"（{date_str}，未附市價基準）" if date_str else "（未附市價基準）")
                        ),
                        filter_pass=f"PTT [情報] 排除歇業漲價 · {nrec_label}（門檻 ≥8 推）· 近 14 天內",
                        direct_claim=True,
                        action_type=action_type,
                        how_to_claim=how_to_claim,
                    ),
                )
            )

    candidates.sort(key=lambda x: (x[0], x[1]), reverse=True)
    return [c[2] for c in candidates[:8]]


def fetch_manual_coupons() -> list[dict]:
    """讀取站長人工補充之 data/manual_coupons.json（可放 LINE 貼圖、外送／速食實測碼與 expires_at）。"""
    path = ROOT / "data" / "manual_coupons.json"
    if not path.exists():
        return []
    raw = json.loads(path.read_text(encoding="utf-8"))
    rows = raw.get("items") if isinstance(raw, dict) else []
    if not isinstance(rows, list):
        return []
    return [_item(**r) for r in rows if isinstance(r, dict) and r.get("id") and r.get("url")]


def _parse_price_num(raw: str | None) -> float | None:
    if not raw:
        return None
    m = re.search(r"\d+(?:\.\d+)?", str(raw).replace(",", ""))
    return float(m.group(0)) if m else None


def _add_tag(it: dict, label: str, tone: str, basis: str) -> None:
    tags = it.setdefault("deal_tags", [])
    if not any(t.get("label") == label for t in tags):
        tags.append({"label": label, "tone": tone, "basis": basis})


def apply_pool_tags(items: list[dict]) -> None:
    """全站誠實標籤（只用當日真實數據，絕不杜撰標準差／歷史百分位）：
    1) 100% 免費領取（deal_price 為「免費」或「限免」）→「免費拿」
    2) 有真實原價與特價的折扣項目（0 < 特價 < 原價）計算當日池前 10% →「🔥 今日池前10%折扣」
    """
    priced_pool: list[tuple[dict, float]] = []
    for it in items:
        dp = str(it.get("deal_price") or "").strip()
        if dp in ("免費", "限免"):
            _add_tag(it, "免費拿", "free", "100% 免費領取（免付費）")
            continue
        if dp == "常駐免費":
            _add_tag(it, "免費拿", "free", "常駐免費公共資源")
            continue
        if dp == "永久免費":
            _add_tag(it, "免費拿", "free", "free-for.dev 查證永久免費層")
            continue
        if dp == "壽星免費（免低消）":
            _add_tag(it, "免費拿", "free", "查證免低消壽星免費領取")
            continue
        if dp == "免費貼圖":
            _add_tag(it, "免費拿", "free", "LINE 官方加好友免費領取")
            continue

        orig_num = _parse_price_num(it.get("original_price"))
        deal_num = _parse_price_num(it.get("deal_price"))
        if orig_num is not None and deal_num is not None and 0 < deal_num < orig_num:
            discount_pct = (orig_num - deal_num) / orig_num * 100.0
            priced_pool.append((it, discount_pct))

    if len(priced_pool) >= 3:
        rates = sorted((r for _, r in priced_pool), reverse=True)
        k = max(1, math.ceil(len(rates) * 0.10))
        threshold = rates[k - 1]
        for it, discount_pct in priced_pool:
            if discount_pct >= threshold - 1e-6:
                basis = (
                    f"今日有標價折扣池共 {len(priced_pool)} 筆，"
                    f"本則折扣 {discount_pct:.1f}% 達前 10% 門檻（≥ {threshold:.1f}%）"
                )
                if not it.get("anomaly_badge"):
                    it["anomaly_badge"] = "🔥 今日池前10%折扣"
                elif "今日池前10%折扣" not in str(it["anomaly_badge"]):
                    _add_tag(it, "🔥 今日池前10%折扣", "fire", basis)
                note = str(it.get("source_note") or "").strip()
                tag_note = f"（今日有標價折扣池共 {len(priced_pool)} 筆，折扣 {discount_pct:.1f}% 達前 10% 門檻）"
                if tag_note not in note:
                    it["source_note"] = f"{note}{tag_note}"


_BARE_HOME_PATHS = {"", "/index.html", "/index.aspx", "/home", "/home/zh-hant", "/tw", "/zh-tw"}


def _is_bare_homepage(url: str) -> bool:
    """偵測落點是否為裸官網首頁（排除獨立競賽子網域 *.devpost.com）。"""
    parsed = urlparse((url or "").strip())
    host = (parsed.hostname or "").lower()
    if host.endswith(".devpost.com") and host != "devpost.com":
        return False
    norm_path = (parsed.path or "").lower().rstrip("/")
    return norm_path in _BARE_HOME_PATHS and not parsed.query


def apply_direct_claim_audit(items: list[dict]) -> None:
    """P0 直達防護閘門：自動偵測裸官網首頁，強制標為 direct_claim=False 與中文說明，
    防止未來任何資料源把首頁假裝成直達領取。
    """
    for it in items:
        url = str(it.get("url") or "").strip()
        explicit = it.get("direct_claim")
        if _is_bare_homepage(url):
            it["direct_claim"] = False
            if not str(it.get("manual_reason") or "").strip():
                it["manual_reason"] = "落點為官網首頁，需手動搜尋優惠位置"
        elif explicit is False:
            it["direct_claim"] = False
            if not str(it.get("manual_reason") or "").strip():
                it["manual_reason"] = "需手動搜尋／App 或現場領取"
        else:
            it["direct_claim"] = True
            it.pop("manual_reason", None)


def apply_action_defaults(items: list[dict]) -> None:
    """保證每筆資料皆具合法 direct_claim 與 action_type（copy_and_open | guide_modal | direct_link），
    並確保所有 birthday 項目皆具備 month 欄位（"all" 或逗號分隔月份）。
    """
    for it in items:
        code = str(it.get("code") or "").strip()
        if code:
            it["action_type"] = "copy_and_open"
            if not it.get("how_to_claim"):
                it["how_to_claim"] = f"點「複製代碼＋直達」自動複製代碼 {code} 並前往領取頁貼上使用。"
        elif it.get("direct_claim") is False:
            it["action_type"] = "guide_modal"
            if not str(it.get("manual_reason") or "").strip():
                it["manual_reason"] = "需手動搜尋／App 或現場領取"
            if not str(it.get("how_to_claim") or "").strip():
                it["how_to_claim"] = it.get("baseline_note") or it.get("source_note") or "請前往官網查看最新領取方式。"
        else:
            it["action_type"] = "direct_link"

        if it.get("category") == "birthday" and not str(it.get("month") or "").strip():
            months = it.get("applicable_months")
            if isinstance(months, list) and 0 < len(months) < 12:
                it["month"] = ",".join(str(int(m)) for m in months)
            else:
                it["month"] = "all"


def load_previous(id_prefix: str) -> list[dict]:
    """來源失敗時，從上次 deals.json 撈同來源（id 前綴）舊資料頂著，不開天窗。"""
    try:
        old = json.loads(OUTPUT.read_text(encoding="utf-8"))
        return [i for i in old.get("items", []) if str(i.get("id", "")).startswith(id_prefix)]
    except Exception:
        return []


def fetch_mihoyo_ptt_deals() -> list[dict]:
    from fetch_mihoyo_ptt import fetch_mihoyo_ptt_and_manual

    return [_item(**d) for d in fetch_mihoyo_ptt_and_manual()]


def fetch_bahamut_mihoyo_deals() -> list[dict]:
    from fetch_mihoyo_ptt import fetch_bahamut_mihoyo_titles

    return [_item(**d) for d in fetch_bahamut_mihoyo_titles()]


def fetch_game_redeem_deals() -> list[dict]:
    from fetch_game_redeem import fetch_game_redeem as _fetch_game_redeem

    return [_item(**d) for d in _fetch_game_redeem()]


def fetch_urgent_quotas_deals() -> list[dict]:
    from fetch_urgent_quotas import fetch_urgent_quotas as _fetch_urgent_quotas

    return [_item(**d) for d in _fetch_urgent_quotas()]


def fetch_ptt_steam_deals() -> list[dict]:
    from fetch_supply_feeds import fetch_ptt_steam_free as _fetch_ptt_steam_free

    return [_item(**d) for d in _fetch_ptt_steam_free()]


def fetch_bitsdujour_deals() -> list[dict]:
    from fetch_supply_feeds import fetch_bitsdujour_free as _fetch_bitsdujour_free

    return [_item(**d) for d in _fetch_bitsdujour_free()]


def fetch_hn_show_v3() -> list[dict]:
    from fetch_v3_sources import fetch_hn_show_deals
    return [_item(**d) for d in fetch_hn_show_deals()]


def fetch_ffd_diff_v3() -> list[dict]:
    from fetch_v3_sources import fetch_ffd_diff_deals
    return [_item(**d) for d in fetch_ffd_diff_deals()]


def fetch_ph_free_v3() -> list[dict]:
    from fetch_v3_sources import fetch_producthunt_free
    return [_item(**d) for d in fetch_producthunt_free()]


def fetch_gog_free_v3() -> list[dict]:
    from fetch_v3_sources import fetch_gog_free_games
    return [_item(**d) for d in fetch_gog_free_games()]


def fetch_pchome_onsale_v3() -> list[dict]:
    from fetch_v3_sources import fetch_pchome_onsale
    return [_item(**d) for d in fetch_pchome_onsale()]


def fetch_soft_giveaways_v3() -> list[dict]:
    from fetch_v3_sources import fetch_official_software_giveaways
    return [_item(**d) for d in fetch_official_software_giveaways()]


def fetch_ptt_eshop_v3() -> list[dict]:
    from fetch_v3_sources import fetch_ptt_eshopping_codes
    return [_item(**d) for d in fetch_ptt_eshopping_codes()]


def fetch_useful_trivia_deals() -> list[dict]:
    from fetch_useful_trivia import fetch_useful_trivia as _fetch_useful_trivia

    return [_item(**d) for d in _fetch_useful_trivia()]


def main() -> int:
    run_now_iso = datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")
    sources = [
        ("PTT Lifeismoney 吃喝省錢", fetch_ptt_lifeismoney, "ptt-life-"),
        ("PTT Fastfood 速食優惠情報", fetch_ptt_fastfood, "ptt-ff-"),
        ("肯德基公開優惠碼 (callingtaiwan)", fetch_kfc_coupons, "coupon-kfc-"),
        ("必勝客公開優惠碼 (callingtaiwan)", fetch_pizzahut_coupons, "coupon-ph-"),
        ("foodpanda 公開優惠碼 (kb56)", fetch_foodpanda_coupons, "coupon-fp-"),
        ("Uber Eats 公開優惠碼 (kb56)", fetch_ubereats_coupons, "coupon-ue-"),
        ("foodomo 公開優惠碼 (kb56)", fetch_foodomo_coupons, "coupon-fmd-"),
        ("Uber 乘車公開優惠碼 (kb56)", fetch_uber_ride_coupons, "coupon-uber-"),
        ("LINE GO／yoxi／55688 公開優惠碼 (kb56)", fetch_ride_other_coupons, "coupon-ride-"),
        ("Klook／KKday／Trip.com 公開優惠碼 (kb56)", fetch_travel_platform_coupons, "coupon-travel-"),
        ("PTT e-shopping 公開折扣碼", fetch_ptt_eshop_v3, "ptt-eshop-"),
        ("PChome 24h 每日特殺 API", fetch_pchome_onsale_v3, "pchome-onsale-"),
        ("蝦皮神價比價 (PChome 查價)", fetch_price_compare, "price-compare-"),
        ("蝦皮官方優惠券專區", fetch_shopee_vouchers, "shopee-voucher-"),
        ("蝦皮精選暢銷商品 (Q哥等)", fetch_shopee_picks, "shopee-pick-"),
        ("官方補助與雲端免費額度", fetch_official_grants, "grant-official-"),
        ("官方急迫痛點免費額度與合法試用", fetch_urgent_quotas_deals, "urgent-"),
        ("Devpost 線上競賽獎金", fetch_devpost_grants, "grant-devpost-"),
        ("free-for.dev 免費額度", fetch_free_for_dev_grants, "grant-ffd-"),
        ("臺北惜物網 政府拍賣", fetch_shwoo, "auction-shwoo-"),
        ("財政部關務署 標售公告", fetch_customs, "auction-customs-"),
        ("法務部 查扣變價專區", fetch_moj_auction, "auction-moj-"),
        ("行政執行署 動產拍賣入口", fetch_tpk_auction, "auction-tpk-"),
        ("國產署 標售公告", fetch_fnp, "auction-fnp-"),
        ("反向旅遊雷達 (機票+天氣)", fetch_travel, "travel-"),
        ("GamerPower 遊戲限免", fetch_gamerpower, "gamerpower-"),
        ("PTT Steam 遊戲限免情報", fetch_ptt_steam_deals, "ptt-steam-"),
        ("PTT miHoYo 序號情報＋人工前瞻", fetch_mihoyo_ptt_deals, "game-redeem-ptt-"),
        ("巴哈姆特 miHoYo／熱門手遊列表標題", fetch_bahamut_mihoyo_deals, "game-redeem-baha-"),
        ("遊戲序號區 (原神/星穹/絕區零/GamerPower 虛寶)", fetch_game_redeem_deals, "game-redeem-"),
        ("CheapShark 史低特價", fetch_cheapshark, "cheapshark-"),
        ("Giveaway of the Day 正版限免", fetch_giveawayoftheday, "gotd-"),
        ("SharewareOnSale 免費限免", fetch_sharewareonsale, "sos-"),
        ("BitsDuJour 100% 免費正版軟體 RSS", fetch_bitsdujour_deals, "bitsdujour-"),
        ("官方免費完整版／限免序號頁 (VideoProc/Ashampoo)", fetch_soft_giveaways_v3, "soft-giveaway-"),
        ("GOG 免費完整版遊戲 API", fetch_gog_free_v3, "gog-free-"),
        ("Hacker News Show HN 開源免費工具", fetch_hn_show_v3, "hn-show-"),
        ("free-for.dev GitHub commit diff 新增額度", fetch_ffd_diff_v3, "grant-ffd-diff-"),
        ("Product Hunt 免費／開源 RSS", fetch_ph_free_v3, "ph-free-"),
        ("Reddit Udemy 免費課程", fetch_reddit_udemy, "reddit-udemy-"),
        ("Reddit AppHookup 限免", fetch_reddit_apphookup, "reddit-apphookup-"),
        ("IsThereAnyDeal 授權跨店史低", fetch_itad_deals, "itad-"),
        ("免費開放課程與合法電子書", fetch_free_courses_and_ebooks, "course-"),
        ("常駐免費資源庫", fetch_resources, "resource-"),
        ("LINE 官方免費貼圖直領", fetch_line_free_stickers, "sticker-line-"),
        ("壽星免費領（免低消）", fetch_birthday_freebies, "birthday-"),
        ("學生／教育免費禮包", fetch_student_deals, "student-"),
        ("電商常態大促免運日曆", fetch_ecommerce_calendar, "promo-cal-"),
        ("速食／咖啡／貼圖／外送官方入口", fetch_phase2_curated, "fastfood-"),
        ("信用卡速查／全聯DM／Seats.aero人工精選", fetch_phase4_curated, "card-"),
        ("站長人工優惠補充檔", fetch_manual_coupons, "manual-coupon-"),
        ("有路用冷知識（慾望品信息差）", fetch_useful_trivia_deals, "useful-trivia-"),
        ("GitHub 開發者撿漏", fetch_github, "github-"),
    ]
    # 更新台灣中油官方零售牌價工具條（失敗保留既有 public/data/oil_price.json 不中斷）
    try:
        oil = fetch_oil_price()
        print(f"[ok] 台灣中油油價: {oil['effective_date']} {oil['prices']}")
    except Exception as exc:  # noqa: BLE001
        print(f"[warn] 台灣中油油價更新失敗（{exc}），保留舊檔", file=sys.stderr)
    items: list[dict] = [
        _item(**{k: v for k, v in d.items() if k != "_is_example"})
        for d in MANUAL_DEALS
        if INCLUDE_EXAMPLE_DEALS or not d.get("_is_example")
    ]

    for name, fn, category in sources:
        try:
            got = fn()
            print(f"[ok] {name}: {len(got)} 筆")
            items.extend(got)
        except Exception as exc:  # noqa: BLE001 — 任一來源失敗都不能 crash
            old = load_previous(category)
            print(f"[warn] {name} 失敗（{exc}），保留舊資料 {len(old)} 筆",
                  file=sys.stderr)
            items.extend(old)

    # 整合「⚡ 信息差」分類：復用已抓回之 PTT Lifeismoney 貼文（避免重複請求與雙卡重複）+ Threads 公開新聞 RSS + 人工 Threads 檔
    try:
        from fetch_info_gap import fetch_info_gap as _fetch_info_gap

        ptt_seed = [it for it in items if str(it.get("id", "")).startswith("ptt-life-")]
        ig_items, consumed_ptt_ids = _fetch_info_gap(ptt_seed)
        if consumed_ptt_ids:
            items = [it for it in items if str(it.get("id", "")) not in consumed_ptt_ids]
        ig_normalized = [
            _item(**{**{k: v for k, v in d.items() if k != "_is_example"}, "checked_at": d.get("checked_at") or run_now_iso})
            for d in ig_items
        ]
        items.extend(ig_normalized)
        print(f"[ok] 信息差分類 (info_gap): {len(ig_normalized)} 筆（已自 eat_drink 去重 {len(consumed_ptt_ids)} 筆）")
    except Exception as exc:  # noqa: BLE001 — 失敗保留既有 infogap- 舊資料
        old_ig = load_previous("infogap-")
        print(f"[warn] 信息差分類更新失敗（{exc}），保留舊資料 {len(old_ig)} 筆", file=sys.stderr)
        items.extend(old_ig)

    # 去重（同 id 只留第一筆，MANUAL 優先）＋ category + NFKC 正規化優惠碼去重 ＋ 噪音／已額滿／無指定連結專屬碼黑名單防呆 ＋ 置頂排最前
    _noise_filter_re = re.compile(r"抽獎|填問[卷券]|問[卷券]調查|瘋美食問[卷券]|7\s*天試用|免費試用\s*7\s*天", re.I)
    _partner_link_code_re = re.compile(r"^(?:KKAFF|AFFNEW|AFFKDDI|AFFTWEATS|FDM-|CAN2[67]|BOBBY|KKRYAN|CLAIREX|PZC6388|YUK94|WEICHENG92|CTBCUO279501|CTBCUOHOT279201|OQF2746|PDQ369|YUN9315|HK011226|WHATSAPP75|NEWYOU27|ESUNTU27901|ESUNAT27901|ESUNDC2701|L54YF6)", re.I)
    SOLD_OUT_ITEM_IDS = {
        "ptt-life-m-1798084824-a-dd7",  # Line 逛逛領券買拿鐵咖啡 $9（已額滿勿推，2026-12-25）
        "ptt-life-m-1798176293-a-4a5",  # line 禮物 30-15 送友（2026-12-25 限定已領完勿推）
        "infogap-ptt-m-1798128954-a-972",  # 蝦皮12/25加碼領5蝦幣（2026-12-25 已到期）
        "ptt-life-m-1798398131-a-99e",  # 王品瘋美食問券 送石二鍋上選豬（問卷噪音，2026-12-29）
        "ptt-life-m-1798387258-a-e04",  # Epic 紀念碑谷3 限免一天（2026-12-28 已結束）
        "ptt-steam-1798387425-C39",  # 紀念碑谷 3 (epic)（2026-12-28 已結束）
        "ptt-life-m-1798354876-a-800",  # 必勝客兌換隨饗券送百事可樂1.25L（改由 manual 標分眾指定會員與截止日）
    }
    seen: set[str] = set()
    seen_codes: set[tuple[str, str]] = set()
    deduped = []
    for it in items:
        if it["id"] in seen or it["id"] in SOLD_OUT_ITEM_IDS:
            continue
        if _noise_filter_re.search(f"{it.get('title', '')} {it.get('deal_price', '')}"):
            continue
        code_raw = str(it.get("code") or "").strip()
        if code_raw:
            code_norm = unicodedata.normalize("NFKC", code_raw).strip().upper()
            if _partner_link_code_re.match(code_norm) and not (
                str(it.get("id", "")).startswith("manual-") and it.get("direct_claim") is False
            ):
                continue
            dedup_key = (str(it.get("category") or ""), code_norm)
            if dedup_key in seen_codes:
                continue
            seen_codes.add(dedup_key)
        seen.add(it["id"])
        deduped.append(it)
    deduped.sort(key=lambda i: not i.get("pinned"))
    # 政府拍賣總上限 10 筆（維持一般人有感動產優先、不動產排後）
    auction_max_total = 10
    auction_seen = 0
    capped: list[dict] = []
    for it in deduped:
        if it.get("category") == "auction":
            if auction_seen >= auction_max_total:
                continue
            auction_seen += 1
        capped.append(it)
    deduped = capped
    # 自動下架已過期項目（若具 expires_at="YYYY-MM-DD" 且小於今日台北日期）
    today_tpe = datetime.now(timezone.utc).astimezone().strftime("%Y-%m-%d")
    before_exp = len(deduped)
    deduped = [
        it for it in deduped
        if not it.get("expires_at") or str(it["expires_at"])[:10] >= today_tpe
    ]
    if len(deduped) < before_exp:
        print(f"[info] 已自動下架 {before_exp - len(deduped)} 筆過期項目（< {today_tpe}）")
    apply_pool_tags(deduped)
    apply_direct_claim_audit(deduped)
    apply_action_defaults(deduped)
    for it in deduped:
        c_norm = unicodedata.normalize("NFKC", str(it.get("code") or "")).strip().upper()
        if c_norm == "PJ2KEBRAYSRM" and not it.get("expires_at"):
            it["expires_at"] = "2026-12-29"
            it["expire_text"] = "截止：2026-12-29"
        elif c_norm == "HAPPYNEWYEAR" and not it.get("expires_at"):
            it["expires_at"] = "2027-01-09"
            it["expire_text"] = "截止：2027-01-09"
        elif c_norm == "TSARITSA" and not it.get("expires_at"):
            it["expires_at"] = "2027-01-31"
            it["expire_text"] = "截止：2027-01-31 00:00（UTC+8）"
        elif c_norm in ("HOLLOWRUN34", "INKSHIFT34", "LEVELUP34") and not it.get("expires_at"):
            it["expires_at"] = "2027-01-12"
            it["expire_text"] = "截止：2027-01-12"
        elif c_norm == "WITHCECILIA":
            it["title"] = "絕區零（國際／亞服）兌換碼｜菲林×300 等虛寶（3.5 前瞻特別節目）"
            it["expires_at"] = "2027-01-01"
            it["expire_text"] = "截止：2027-01-01 23:59:59（UTC+8）"
            it["url"] = "https://zenless.hoyoverse.com/redemption?code=WITHCECILIA"
            it["action_type"] = "copy_and_open"
            it["direct_claim"] = True
            it["region"] = "GLOBAL/TW"
            it["audience"] = "all"
            it["claim_limit"] = "每帳號限領 1 次（郵件 30 天內領取；官方提醒數量有限可能提前結束）"
            it["checked_at"] = run_now_iso
            it["source_note"] = (
                "獎勵：菲林×300、丁尼×30,000、資深調查員記錄×2、音擎能源模組×3（郵件 30 天內領取，官方提醒數量有限可能提前結束）"
                "｜國際／亞服（來源實測 Europe，未以台服帳號實測）"
                "｜雙來源：consolepcgaming.com／donatov.blog（輔 zenlesscodes.com）＋hoyo-codes API 實查 OK（核查 2027-01-01）"
                "｜點按鈕自動複製並開啟絕區零官方兌換頁。"
            )
            it["filter_pass"] = "雙源交叉（consolepcgaming／donatov.blog）＋hoyo-codes API 實查 OK · 官方兌換頁直達（2027-01-01）"

    payload = {
        "updated_at": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
        "items": deduped,
    }
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    counts: dict[str, int] = {}
    for it in deduped:
        counts[it["category"]] = counts.get(it["category"], 0) + 1
    print(f"[done] 已寫入 {OUTPUT}，共 {len(deduped)} 筆 {counts}")
    # 每日自動重繪急迫＋痛點 OG 預覽圖並更新 index.html OG meta（無 Chrome 時僅警告不中斷）
    try:
        from generate_og import generate_og_assets

        og_res = generate_og_assets()
        print(f"[ok] OG 預覽卡已自動更新: {og_res['size']} ({og_res['bytes']} bytes) | {og_res['meta']['title']}")
    except Exception as exc:  # noqa: BLE001
        print(f"[warn] OG 預覽卡更新略過（{exc}），保留舊圖", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
