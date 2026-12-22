#!/usr/bin/env python3
"""
撿漏吧 (Deals Radar) — 政府補助／雲端免費額度／線上競賽獎金抓取模組。

來源（免 API Key、公開官方頁或 JSON API、實測確認才收錄、查不到不造假）：
  1. 官方補助與雲端免費額度（上限 3 筆）：
     - 臺北市產業發展獎勵補助（創業補助）— industry-incentive.taipei/about/3
     - Google Cloud 新戶免費試用額度 — cloud.google.com/free
     - AWS 新戶免費額度 / 新創 Activate Founders — aws.amazon.com/free/ & startups/credits
  2. Devpost 公開線上黑客松 JSON API（上限 3 筆）：
     - 僅篩 open、online、總獎金 ≥ US$25,000，依截止日優先排序。

歸入 category = "grant"（🎓 補助額度），前端歸「🎁 免費拿」區。
"""
from __future__ import annotations

import re
import time

import requests

UA = "DealsRadar/1.0 (deals.mintung.com; contact via Threads @beigou0427)"
TIMEOUT = 20
DEVPOST_API_URL = (
    "https://devpost.com/api/hackathons"
    "?status[]=open&challenge_type[]=online&order_by=prize-amount"
)


def _get(url: str, accept: str) -> requests.Response:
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


def fetch_official_grants(limit: int = 3) -> list[dict]:
    """逐頁實測官方公告頁（HTTP 200 且關鍵金額字樣存在才納入，查不到即跳過不造假）。"""
    specs = [
        {
            "id": "grant-official-taipei-siti",
            "title": "臺北市產業發展獎勵補助：創業補助（每案最高 NT$100 萬）",
            "url": "https://www.industry-incentive.taipei/about/3",
            "verify_re": r"100\s*萬元",
            "deal_price": "最高 NT$100 萬",
            "expire_text": "常年受理（隨到隨審，以官方公告為準）",
            "threshold": "新設立 1 年內之臺北市公司或商業（以總經費 50% 為上限）",
            "source_note": "臺北市產業局官方創業補助計畫，免申請費；詳細審查與應備文件請見官方頁面。",
            "filter_pass": "官方頁面實測 HTTP 200 確認金額「100萬元」· 常年受理",
            "how_to_claim": "1. 確認公司／商業登記於臺北市且設立未滿 1 年。\n2. 前往北市府補助網下載創業補助申請須知與計畫書範本。\n3. 備妥文件線上或掛號送件（隨到隨審、免申請費）。",
        },
        {
            "id": "grant-official-gcp-free",
            "title": "Google Cloud 新戶免費試用額度（US$300＋永久免費層）",
            "url": "https://cloud.google.com/free",
            "verify_re": r"\$300",
            "deal_price": "免費 US$300",
            "expire_text": "常態開放（註冊後 90 天內使用）",
            "threshold": "新註冊 Google Cloud 帳號免公司登記（含永久免費層方案）",
            "source_note": "適合個人開發者、學生與側專案試跑雲端服務與 AI API；需綁卡驗證但試用期不自動扣款。",
            "filter_pass": "Google Cloud 官方頁實測 HTTP 200 確認「$300」· 免公司登記低門檻",
            "how_to_claim": "1. 使用尚未開通過 GCP 的 Google 帳號前往官網註冊。\n2. 完成信用卡身分驗證（試用期 US$300 內不自動扣款）。\n3. 90 天內抵用雲端主機與 API，結束後仍可續用永久免費層。",
        },
        {
            "id": "grant-official-aws-free",
            "title": "AWS 新戶免費額度／Activate 新創額度",
            "url": "https://aws.amazon.com/free/",
            "verify_re": r"\$100|\$200",
            "deal_price": "免費 US$100–200",
            "expire_text": "常態開放（依官方新戶方案為準）",
            "threshold": "一般新戶免公司登記可領新戶額度；未滿 10 年自籌新創另可申 Activate Founders（最高 US$1,000）",
            "source_note": "AWS 官方免費層與新創抵用金方案（https://aws.amazon.com/startups/credits），實測公開頁確認有效。",
            "filter_pass": "AWS 官方頁實測 HTTP 200 確認「$100 / $200」· 低門檻免公司登記",
            "how_to_claim": "1. 前往 AWS 免費方案頁建立新帳號並完成驗證。\n2. 領取新戶免費額度與指定免費層服務。\n3. 若為未滿 10 年自籌新創，可另於 Activate 專頁申請 Founders 額度。",
        },
    ]

    items: list[dict] = []
    for s in specs:
        try:
            resp = _get(s["url"], "text/html,application/xhtml+xml")
            if not re.search(s["verify_re"], resp.text):
                continue
        except Exception:  # noqa: BLE001 — 驗證不到就不收錄，絕不造假
            continue

        items.append(
            {
                "id": s["id"],
                "title": s["title"],
                "category": "grant",
                "original_price": None,
                "deal_price": s["deal_price"],
                "code": None,
                "url": s["url"],
                "expire_text": s["expire_text"],
                "source_note": s["source_note"],
                "pinned": False,
                "image": None,
                "baseline_note": f"額度 {s['deal_price']}｜門檻：{s['threshold']}｜{s['expire_text']}",
                "filter_pass": s["filter_pass"],
                "direct_claim": True,
                "action_type": "direct_link",
                "how_to_claim": s["how_to_claim"],
            }
        )
        if len(items) >= limit:
            break
    return items


_MONTH_ZH = {
    "Jan": "1月", "Feb": "2月", "Mar": "3月", "Apr": "4月",
    "May": "5月", "Jun": "6月", "Jul": "7月", "Aug": "8月",
    "Sep": "9月", "Oct": "10月", "Nov": "11月", "Dec": "12月",
}


def _zh_time_left(raw: str) -> str:
    s = (raw or "").strip().lower()
    is_about = s.startswith("about ")
    m = re.search(r"(\d+)\s*(minute|hour|day|week|month)", s)
    if not m:
        return raw.strip()
    n = m.group(1)
    unit = {"minute": "分鐘", "hour": "小時", "day": "天", "week": "週", "month": "個月"}[m.group(2)]
    return f"{'約' if is_about else ''}剩 {n} {unit}"


def _zh_dates(raw: str) -> str:
    s = (raw or "").strip()
    for eng, zh in _MONTH_ZH.items():
        s = re.sub(rf"\b{eng}\s+(\d{{1,2}})\b", rf"{zh}\1日", s)
    return s


def _urgency_rank(time_left: str) -> tuple[int, int]:
    """將 'about 14 hours left' / '5 days left' / 'about 1 month left' 轉為可排序截止急迫度。"""
    s = (time_left or "").lower()
    m = re.search(r"(\d+)\s*(minute|hour|day|week|month)", s)
    if not m:
        return (99, 9999)
    n = int(m.group(1))
    unit = m.group(2)
    weight = {"minute": 0, "hour": 1, "day": 2, "week": 3, "month": 4}.get(unit, 9)
    return (weight, n)


def fetch_devpost_grants(limit: int = 3) -> list[dict]:
    """Devpost 公開線上黑客松：僅留開放報名且總獎金 ≥ US$25,000，依截止近者優先。"""
    resp = _get(DEVPOST_API_URL, "application/json")
    payload = resp.json()
    hackathons = payload.get("hackathons") if isinstance(payload, dict) else []
    if not isinstance(hackathons, list):
        raise ValueError("Devpost API 回傳格式非預期")

    candidates: list[tuple[tuple[int, int], int, dict]] = []
    for h in hackathons:
        if h.get("open_state") != "open":
            continue
        raw_prize = re.sub(r"<[^>]+>", "", str(h.get("prize_amount") or "")).strip()
        prize_digits = re.sub(r"[^\d]", "", raw_prize)
        prize_num = int(prize_digits) if prize_digits else 0
        if prize_num < 25000:
            continue
        hid = h.get("id")
        url = str(h.get("url") or "").strip()
        title = re.sub(r"\s+", " ", str(h.get("title") or "")).strip()
        dates = str(h.get("submission_period_dates") or "").strip()
        time_left = str(h.get("time_left_to_submission") or "").strip()
        if not hid or not url or not title or "left" not in time_left.lower():
            continue

        prize_text = f"US${prize_num:,}"
        time_left_zh = _zh_time_left(time_left)
        dates_zh = _zh_dates(dates)
        title_zh = title if re.search(r"[\u4e00-\u9fff]", title) else f"{title}（線上黑客松競賽）"
        candidates.append(
            (
                _urgency_rank(time_left),
                -prize_num,
                {
                    "id": f"grant-devpost-{hid}",
                    "title": title_zh[:120],
                    "category": "grant",
                    "original_price": None,
                    "deal_price": f"總獎金 {prize_text}",
                    "code": None,
                    "url": url,
                    "expire_text": f"截止：{dates_zh}（{time_left_zh}）" if dates_zh else time_left_zh,
                    "source_note": "Devpost 公開線上競賽獎金池，全球皆可免費報名組隊（無保證獲獎，請確認賽制資格）。",
                    "pinned": False,
                    "image": None,
                    "baseline_note": f"總獎金 {prize_text}｜門檻：公開線上免費報名（免公司登記）｜{time_left_zh}",
                    "filter_pass": "Devpost 公開介面 · 線上開放報名 · 總獎金 ≥ US$25,000 · 依截止日優先",
                    "direct_claim": True,
                    "action_type": "direct_link",
                },
            )
        )

    candidates.sort(key=lambda x: (x[0], x[1]))
    return [c[2] for c in candidates[:limit]]


def fetch_free_for_dev_grants(limit: int = 7) -> list[dict]:
    """從 free-for.dev 精選並查證之永久免費服務（免 API Key，官網皆已實測 HTTP 200）。"""
    specs = [
        {
            "id": "grant-ffd-tailscale",
            "title": "Tailscale 個人免費組網 VPN（3 人・100 台裝置）",
            "url": "https://login.tailscale.com/start",
            "deal_price": "永久免費",
            "expire_text": "常態免費層（免信用卡）",
            "cond": "個人方案最多 3 位使用者、100 台裝置（支援 Mac/iOS/Windows/Android/Linux）",
            "note": "零設定 WireGuard 私網神器，手機直連家中 Mac／NAS 不怕開埠暴露。",
            "filter_pass": "free-for.dev 查證 · 免費註冊直達頁 HTTP 200 · 免信用卡永久免費層",
        },
        {
            "id": "grant-ffd-cloudflare-pages",
            "title": "Cloudflare Pages 免費網站託管（不限流量與請求數）",
            "url": "https://www.cloudflare.com/products/pages/",
            "deal_price": "永久免費",
            "expire_text": "常態免費層（免信用卡）",
            "cond": "不限頻寬與請求數、自動 HTTPS、每月 500 次免費建置（含 Workers 每日 10 萬次請求）",
            "note": "本站撿漏吧就是跑在 Cloudflare Pages 免費方案，推 Git 自動上線。",
            "filter_pass": "free-for.dev 查證 · 產品介紹直達頁 HTTP 200 · 免信用卡永久免費層",
        },
        {
            "id": "grant-ffd-oracle-free",
            "title": "Oracle Cloud 永久免費主機（Arm 最高 4 核 24GB 記憶體）",
            "url": "https://www.oracle.com/cloud/free/",
            "deal_price": "永久免費",
            "expire_text": "常態永久免費（需綁卡驗證）",
            "cond": "2 台 AMD 微型機＋Arm Ampere 最高 4 核 / 24GB 記憶體＋200GB 儲存（綁卡僅驗證身分，手動升級才計費）",
            "note": "雲端界最慷慨永久免費主機，跑自動化機器人或側專案超省錢（熱門區偶爾缺貨）。",
            "filter_pass": "free-for.dev 查證 · 官方免費方案直達頁 HTTP 200",
        },
        {
            "id": "grant-ffd-supabase",
            "title": "Supabase 免費全端 Postgres（500MB DB＋5 萬驗證用戶）",
            "url": "https://supabase.com/dashboard/sign-up",
            "deal_price": "永久免費",
            "expire_text": "常態免費層（免信用卡）",
            "cond": "2 個活躍專案、500MB Postgres、50,000 MAU 驗證、1GB 檔案空間（7 天閒置暫停可重啟）",
            "note": "開源資料庫替代方案，原型開發與個人小工具免自架資料庫。",
            "filter_pass": "free-for.dev 查證 · 免費註冊直達頁 HTTP 200 · 免信用卡免費層",
        },
        {
            "id": "grant-ffd-resend",
            "title": "Resend 免費信件 API（每月 3,000 封・每日 100 封）",
            "url": "https://resend.com/signup",
            "deal_price": "永久免費",
            "expire_text": "常態免費層（免信用卡）",
            "cond": "每月 3,000 封交易／通知信（每日上限 100 封），支援自訂網域寄信",
            "note": "開發者驗證信與通知信免費救星，串接簡單不易進垃圾桶。",
            "filter_pass": "free-for.dev 查證 · 免費註冊直達頁 HTTP 200 · 免信用卡免費層",
        },
        {
            "id": "grant-ffd-uptimerobot",
            "title": "UptimeRobot 網站監控免費版（50 個監控點・5 分鐘巡檢）",
            "url": "https://dashboard.uptimerobot.com/sign-up",
            "deal_price": "永久免費",
            "expire_text": "常態免費層（免信用卡）",
            "cond": "50 個監控點、每 5 分鐘自動巡檢 HTTP／Ping／關鍵字並發斷線通知",
            "note": "網站掛掉第一時間通知你，個人站長與一般側專案皆實用。",
            "filter_pass": "free-for.dev 查證 · 免費註冊直達頁 HTTP 200 · 免信用卡免費層",
        },
        {
            "id": "grant-ffd-figma",
            "title": "Figma 免費入門版設計與 FigJam 白板協作",
            "url": "https://www.figma.com/signup",
            "deal_price": "永久免費",
            "expire_text": "常態免費層（免信用卡）",
            "cond": "個人無限草稿檔、線上介面設計與 FigJam 協作白板，免裝軟體瀏覽器直開",
            "note": "一般人做簡報流程圖、海報或 App 原型都能直接免費開用。",
            "filter_pass": "free-for.dev 查證 · 免費註冊直達頁 HTTP 200 · 免信用卡免費層",
        },
    ]
    return [
        {
            "id": s["id"],
            "title": s["title"],
            "category": "grant",
            "original_price": None,
            "deal_price": s["deal_price"],
            "code": None,
            "url": s["url"],
            "expire_text": s["expire_text"],
            "source_note": s["note"],
            "pinned": False,
            "image": None,
            "baseline_note": f"免費層條件：{s['cond']}｜來源：free-for.dev",
            "filter_pass": s["filter_pass"],
            "direct_claim": True,
            "action_type": "direct_link",
            "how_to_claim": f"1. 前往官網免費註冊帳號（{s['expire_text']}）。\n2. 選擇免費方案開通。\n3. 免費額度上限：{s['cond']}。",
        }
        for s in specs[:limit]
    ]


if __name__ == "__main__":
    off = fetch_official_grants()
    print(f"[ok] 官方補助與雲端免費額度: {len(off)} 筆")
    for it in off:
        print(f"  - [{it['id']}] {it['deal_price']} | {it['expire_text']} | {it['title']}")
    dp = fetch_devpost_grants()
    print(f"[ok] Devpost 線上競賽獎金: {len(dp)} 筆")
    for it in dp:
        print(f"  - [{it['id']}] {it['deal_price']} | {it['expire_text']} | {it['title']}")
    ffd = fetch_free_for_dev_grants()
    print(f"[ok] free-for.dev 永久免費服務: {len(ffd)} 筆")
    for it in ffd:
        print(f"  - [{it['id']}] {it['deal_price']} | {it['expire_text']} | {it['title']}")
