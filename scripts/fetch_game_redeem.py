#!/usr/bin/env python3
"""
撿漏吧 (Deals Radar) — 遊戲序號區資料抓取（category="game_redeem"）。

合法公開來源（實測 HTTP 200，免 Key，NT$0，零造假）：
  1. HoYoverse 官方兌換碼社群整理 API（https://hoyo-codes.seria.moe/codes?game=...）
     - genshin（原神）→ 官方兌換頁 https://genshin.hoyoverse.com/zh-tw/gift?code={CODE}
     - hkrpg（崩壞：星穹鐵道）→ 官方兌換頁 https://hsr.hoyoverse.com/gift?code={CODE}
     - nap（絕區零）→ 官方兌換頁 https://zenless.hoyoverse.com/redemption?code={CODE}
  2. GamerPower 遊戲虛寶／DLC 序號禮包（https://www.gamerpower.com/api/giveaways?type=loot&sort-by=popularity）
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone

import requests

try:
    from fetch_mihoyo_ptt import KNOWN_EXPIRED_CODES
except Exception:  # noqa: BLE001
    KNOWN_EXPIRED_CODES = {}

TPE_TZ = timezone(timedelta(hours=8))

HEADERS = {
    "User-Agent": "DealsRadar/1.0 (deals.mintung.com; contact via Threads @beigou0427)",
    "Accept": "application/json",
}
TIMEOUT = 15

HOYO_GAMES = [
    {
        "game": "genshin",
        "zh_name": "原神",
        "redeem_url": "https://genshin.hoyoverse.com/zh-tw/gift?code={code}",
        "premium_keys": ("primogem", "原石"),
        "cap": 12,
    },
    {
        "game": "hkrpg",
        "zh_name": "崩壞：星穹鐵道",
        "redeem_url": "https://hsr.hoyoverse.com/gift?code={code}",
        "premium_keys": ("stellar jade", "星瓊"),
        "cap": 12,
    },
    {
        "game": "nap",
        "zh_name": "絕區零",
        "redeem_url": "https://zenless.hoyoverse.com/redemption?code={code}",
        "premium_keys": ("polychrome", "菲林"),
        "cap": 12,
    },
]

HOYO_API_URL = "https://hoyo-codes.seria.moe/codes"
GAMERPOWER_LOOT_URL = "https://www.gamerpower.com/api/giveaways?type=loot&sort-by=popularity"

_CJK_RE = re.compile(r"[\u4e00-\u9fff]")

_REWARD_REPLACEMENTS: list[tuple[str, str]] = [
    ("primogems", "原石"),
    ("primogem", "原石"),
    ("hero's wit", "大英雄的經驗"),
    ("hero’s wit", "大英雄的經驗"),
    ("adventurer's experience", "冒險家的經驗"),
    ("adventurer’s experience", "冒險家的經驗"),
    ("fine enhancement ore", "精鍛用魔礦"),
    ("mora", "摩拉"),
    ("stellar jades", "星瓊"),
    ("stellar jade", "星瓊"),
    ("traveler's guides", "漫遊指南"),
    ("traveler’s guides", "漫遊指南"),
    ("traveler's guide", "漫遊指南"),
    ("traveler’s guide", "漫遊指南"),
    ("condensed aether", "凝縮以太"),
    ("refined aether", "提純以太"),
    ("lost gold fragments", "遺失金碎"),
    ("lost gold fragment", "遺失金碎"),
    ("bottled soda", "瓶裝蘇打"),
    ("credits", "信用點"),
    ("polychromes", "菲林"),
    ("polychrome", "菲林"),
    ("dennies", "丁尼"),
    ("denny", "丁尼"),
    ("official investigator logs", "正式調查員紀錄"),
    ("official investigator log", "正式調查員紀錄"),
    ("senior investigator logs", "資深調查員記錄"),
    ("senior investigator log", "資深調查員記錄"),
    ("w-engine energy modules", "音擎能源模組"),
    ("w-engine energy module", "音擎能源模組"),
    ("w-engine power supplies", "音擎能源模組"),
    ("w-engine power supply", "音擎能源模組"),
    ("bangboo algorithm modules", "邦布演算法模組"),
    ("bangboo algorithm module", "邦布演算法模組"),
]


def _translate_rewards(raw: str) -> str:
    txt = str(raw or "").replace("\xa0", " ").strip()
    if not txt:
        return "遊戲內虛寶獎勵"
    for en, zh in _REWARD_REPLACEMENTS:
        txt = re.sub(re.escape(en), zh, txt, flags=re.I)
    txt = txt.replace(";", "、")
    txt = re.sub(r"\s+", " ", txt).strip(" ,、")
    return txt


def _short_reward_summary(raw_en: str, zh_full: str) -> str:
    # 優先抽出關鍵貨幣獎勵（例：原石×40、星瓊×60、菲林×60）
    low = str(raw_en or "").lower()
    for pat, label in (
        (r"primogems?\s*[*×x]\s*(\d+)", "原石"),
        (r"(\d+)\s*primogems?", "原石"),
        (r"stellar\s+jades?\s*[*×x]\s*(\d+)", "星瓊"),
        (r"(\d+)\s*stellar\s+jades?", "星瓊"),
        (r"polychromes?\s*[*×x]\s*(\d+)", "菲林"),
        (r"(\d+)\s*polychromes?", "菲林"),
    ):
        m = re.search(pat, low)
        if m:
            return f"{label}×{m.group(1)} 等虛寶"
    parts = [p.strip() for p in re.split(r"[、,]", zh_full) if p.strip()]
    if parts:
        short = "、".join(parts[:2])
        return short[:34] + ("…" if len(short) > 34 else "")
    return "遊戲內虛寶獎勵"


def _ensure_zh_title(raw_title: str, zh_suffix: str) -> str:
    t = re.sub(r"\s+", " ", str(raw_title or "")).strip()
    t = re.sub(r"\s*\bGiveaway\b\s*$", "", t, flags=re.I).strip()
    if not t:
        return zh_suffix
    if _CJK_RE.search(t):
        return t[:120]
    suffix = f"（{zh_suffix}）"
    return t[: max(1, 120 - len(suffix))] + suffix


def _fetch_hoyo_game(cfg: dict, checked_at: str) -> list[dict]:
    resp = requests.get(
        HOYO_API_URL,
        params={"game": cfg["game"]},
        headers=HEADERS,
        timeout=TIMEOUT,
    )
    resp.raise_for_status()
    payload = resp.json()
    raw_codes = payload.get("codes") if isinstance(payload, dict) else []
    if not isinstance(raw_codes, list):
        return []

    today_ymd = datetime.now(TPE_TZ).strftime("%Y-%m-%d")
    ok_codes: list[dict] = []
    seen: set[str] = set()
    for row in raw_codes:
        if not isinstance(row, dict):
            continue
        if str(row.get("status") or "").strip().upper() != "OK":
            continue
        code = str(row.get("code") or "").strip().upper()
        if not code or code in seen:
            continue
        if code in KNOWN_EXPIRED_CODES and today_ymd >= KNOWN_EXPIRED_CODES[code]:
            continue
        # GS73 組可能互斥且未經官方確認，依規不上
        if code.startswith("GS73"):
            continue
        seen.add(code)
        ok_codes.append(row)

    # 含主要貨幣（原石/星瓊/菲林）的兌換碼排前面
    def _sort_key(row: dict) -> tuple[int, int]:
        rew = str(row.get("rewards") or "").lower()
        has_prem = any(k in rew for k in cfg["premium_keys"])
        return (0 if has_prem else 1, -int(row.get("id") or 0))

    ok_codes.sort(key=_sort_key)

    items: list[dict] = []
    for row in ok_codes[: cfg["cap"]]:
        code = str(row["code"]).strip().upper()
        raw_rewards = str(row.get("rewards") or "").strip()
        zh_rewards = _translate_rewards(raw_rewards)
        summary = _short_reward_summary(raw_rewards, zh_rewards)
        zh_game = cfg["zh_name"]
        expires_at = None
        expire_text = "期限未明（限時領取，建議立刻領）"
        claim_limit = "每帳號限領 1 次"
        extra_note = ""
        if code == "TSARITSASCALLTOARMS":
            expires_at = "2027-01-15"
            expire_text = "截止：2027-01-15"
        elif code == "PJ2KEBRAYSRM":
            expires_at = "2026-12-29"
            expire_text = "截止：2026-12-29"
        elif code == "HAPPYNEWYEAR":
            expires_at = "2027-01-09"
            expire_text = "截止：2027-01-09"
        elif code == "TSARITSA":
            expires_at = "2027-01-31"
            expire_text = "截止：2027-01-31 00:00（UTC+8）"
        elif code == "WITHCECILIA":
            expires_at = "2027-01-01"
            expire_text = "截止：2027-01-01 23:59:59（UTC+8）"
            claim_limit = "每帳號限領 1 次（郵件 30 天內領取；官方提醒數量有限可能提前結束）"
            extra_note = "｜3.5 前瞻特別節目碼｜郵件 30 天內領取、數量有限可能提前結束｜雙源交叉（consolepcgaming／donatov.blog）＋hoyo-codes API 實查 OK（來源實測 Europe，未以台服帳號實測）"
        elif code in ("RETURN2ZZZ", "ZZZ34SUNBRINGER"):
            claim_limit = "每帳號限領 1 次（二選一互斥）"
            extra_note = "｜⚠️ 與 RETURN2ZZZ／ZZZ34SUNBRINGER 二選一互斥"
        elif code == "ZZZHSRCOLLAB":
            claim_limit = "每帳號限領 1 次（可試、來源存疑）"
            extra_note = "｜⚠️ 可試、來源存疑"
        items.append(
            {
                "id": f"game-redeem-{cfg['game']}-{code.lower()}",
                "title": f"{zh_game}（國際／亞服）兌換碼｜{summary}",
                "category": "game_redeem",
                "original_price": None,
                "deal_price": "免費序號",
                "code": code,
                "url": cfg["redeem_url"].format(code=code),
                "expire_text": expire_text,
                "expires_at": expires_at,
                "source_note": f"獎勵：{zh_rewards}｜國際／亞服{extra_note}｜來源：hoyo-codes API（核查 {today_ymd}）｜點按鈕自動複製並開啟 {zh_game} 官方兌換頁。",
                "source_platform": f"{zh_game} 官方",
                "pinned": False,
                "image": None,
                "filter_pass": f"官方兌換頁直達 · hoyo-codes API 驗證有效（OK · {today_ymd}）",
                "direct_claim": True,
                "action_type": "copy_and_open",
                "region": "GLOBAL/TW",
                "audience": "all",
                "claim_limit": claim_limit,
                "checked_at": checked_at,
            }
        )
    return items


def _fetch_gamerpower_loot(checked_at: str, cap: int = 16) -> list[dict]:
    resp = requests.get(GAMERPOWER_LOOT_URL, headers=HEADERS, timeout=TIMEOUT)
    resp.raise_for_status()
    data = resp.json()
    if not isinstance(data, list):
        return []

    today_iso = datetime.now(timezone.utc).astimezone().strftime("%Y-%m-%d")
    items: list[dict] = []
    for g in data:
        if not isinstance(g, dict):
            continue
        status = str(g.get("status") or "Active").strip().lower()
        if status and status != "active":
            continue
        gid = g.get("id")
        url = str(g.get("open_giveaway_url") or g.get("gamerpower_url") or "").strip()
        if not gid or not url:
            continue
        worth = str(g.get("worth") or "").strip()
        end = str(g.get("end_date") or "").strip()
        expires_at = None
        if end not in ("", "N/A"):
            m_end = re.match(r"^(\d{4}-\d{2}-\d{2})", end)
            if m_end:
                expires_at = m_end.group(1)
                if expires_at < today_iso:
                    continue
        expire = "限時領取，領完／到期為止" if end in ("", "N/A") else f"截止：{end}"
        platforms = str(g.get("platforms") or "PC").strip().replace("DRM-Free", "免 DRM 版")
        gtype = str(g.get("type") or "DLC").strip()
        items.append(
            {
                "id": f"game-redeem-gp-{gid}",
                "title": _ensure_zh_title(g.get("title") or "遊戲虛寶禮包", "遊戲虛寶／序號禮包"),
                "category": "game_redeem",
                "original_price": worth if worth and worth != "N/A" else None,
                "deal_price": "免費禮包",
                "code": None,
                "url": url,
                "expire_text": expire,
                "expires_at": expires_at,
                "source_note": f"{platforms} {gtype} 免費虛寶／序號禮包，點進去照步驟領取。",
                "source_platform": "GamerPower 虛寶",
                "pinned": False,
                "image": g.get("image") or g.get("thumbnail") or None,
                "filter_pass": f"{platforms} 虛寶／序號禮包 · GamerPower 熱門排序",
                "direct_claim": True,
                "action_type": "direct_link",
                "checked_at": checked_at,
            }
        )
        if len(items) >= cap:
            break
    return items


def fetch_game_redeem() -> list[dict]:
    """抓取所有已驗證合法之遊戲序號／虛寶來源（各子來源獨立容錯，絕不整批失敗）。"""
    checked_at = datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")
    out: list[dict] = []
    errors: list[str] = []

    for cfg in HOYO_GAMES:
        try:
            got = _fetch_hoyo_game(cfg, checked_at)
            out.extend(got)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{cfg['zh_name']}: {type(exc).__name__}")

    try:
        out.extend(_fetch_gamerpower_loot(checked_at, cap=16))
    except Exception as exc:  # noqa: BLE001
        errors.append(f"GamerPower 虛寶: {type(exc).__name__}")

    if not out and errors:
        raise RuntimeError("所有遊戲序號子來源皆失敗: " + "; ".join(errors))
    return out


if __name__ == "__main__":
    res = fetch_game_redeem()
    print(f"fetched {len(res)} game_redeem items")
    for it in res[:8]:
        print("-", it["id"], "|", it["title"], "| code:", it.get("code"))
