#!/usr/bin/env python3
"""
撿漏吧 (Deals Radar) — PTT miHoYo 序號接入 + 巴哈姆特列表標題 + 人工前瞻 3 碼載入。

合規與原則（DISPATCH-mihoyo.md）：
  - 只添加、不砍現有功能，付費增量 NT$0，Reddit 不碰（等 OAuth 核准）。
  - 禮貌抓取：誠實 UA、請求間隔、僅在頁面要求 over18 時才帶 cookie。
  - 抽碼順序：
      1) 先從官方兌換連結（genshin/hsr/zenless/planet.hoyoverse.com）反解 code 參數（最可靠）。
      2) 無官方連結才嘗試本機 Mac Ollama（127.0.0.1:11434，有開才用，且結果必驗原文字串防幻覺）
         ＋ 通用格式抽碼器（支援單字大小寫混合如 TsaritsasCallToArms、全大寫單字如 SUNCHASER、12 碼英數如 LRZB85QBWU19）。
      3) 抽不到碼但確為兌換碼／序號／前瞻文章且未過期，只上標題卡連回原文，不造假。
  - 過期判定：原文寫的兌換時限優先（含同段共用期限、絕對/相對日期、版本段落期限）；沒寫不猜，標「期限未明」。
  - 推文防雷：>= 2 名不重複推文者回報失效／過期／不能換，即自動下架。
  - KOL 擇一碼：偵測到「擇一／KOL／互斥」時明標「擇一使用」。
  - 巴哈姆特：已查證 https://forum.gamer.com.tw/robots.txt 僅 Disallow /Bo.php 與 /embed.php，
    允許 /B.php；僅低頻抓列表標題，不進內文、不碰禁止路徑。
"""
from __future__ import annotations

import html as html_mod
import json
import re
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import parse_qs, quote, urlparse

import requests

ROOT = Path(__file__).resolve().parent.parent
MANUAL_PATH = ROOT / "data" / "info_gap_manual.json"
TPE_TZ = timezone(timedelta(hours=8))

HEADERS = {
    "User-Agent": "DealsRadar/1.0 (deals.mintung.com; contact via Threads @beigou0427)",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
}
PTT_BASE = "https://www.ptt.cc"
PTT_BOARD = "miHoYo"
OLLAMA_URL = "http://127.0.0.1:11434/api/generate"
OLLAMA_MODEL = "qwen2.5:7b"

GAME_INFO: dict[str, dict[str, str]] = {
    "genshin": {
        "zh_name": "原神",
        "redeem_url": "https://genshin.hoyoverse.com/zh-tw/gift?code={code}",
        "currency": "原石",
    },
    "hkrpg": {
        "zh_name": "崩壞：星穹鐵道",
        "redeem_url": "https://hsr.hoyoverse.com/gift?code={code}",
        "currency": "星瓊",
    },
    "nap": {
        "zh_name": "絕區零",
        "redeem_url": "https://zenless.hoyoverse.com/redemption?code={code}",
        "currency": "菲林",
    },
    "planet": {
        "zh_name": "星布谷地",
        "redeem_url": "https://planet.hoyoverse.com/zh-tw/redeem?code={code}",
        "currency": "限定抽／虛寶",
    },
}

GAME_ALIASES: dict[str, str] = {
    "genshin": "genshin",
    "genshin_impact": "genshin",
    "原神": "genshin",
    "hkrpg": "hkrpg",
    "hsr": "hkrpg",
    "starrail": "hkrpg",
    "鐵道": "hkrpg",
    "星鐵": "hkrpg",
    "星穹鐵道": "hkrpg",
    "崩壞：星穹鐵道": "hkrpg",
    "nap": "nap",
    "zzz": "nap",
    "zenless": "nap",
    "絕區": "nap",
    "絕區零": "nap",
    "planet": "planet",
    "星布": "planet",
    "星布谷地": "planet",
}

BAHA_BOARDS = [
    {"bsn": 36730, "game": "genshin", "zh_name": "原神"},
    {"bsn": 72822, "game": "hkrpg", "zh_name": "崩壞：星穹鐵道"},
    {"bsn": 74860, "game": "nap", "zh_name": "絕區零"},
    {"bsn": 74934, "game": "wuwa", "zh_name": "鳴潮"},
    {"bsn": 36390, "game": "nikke", "zh_name": "勝利女神：妮姬"},
    {"bsn": 38898, "game": "ba", "zh_name": "蔚藍檔案"},
    {"bsn": 74604, "game": "endfield", "zh_name": "明日方舟：終末地"},
    {"bsn": 32550, "game": "azurlane", "zh_name": "碧藍航線"},
    {"bsn": 75028, "game": "re1999", "zh_name": "重返未來：1999"},
    {"bsn": 70502, "game": "gfl2", "zh_name": "少女前線 2：追放"},
]

# 已核查確認過期之二游序號黑名單（日期感知：today >= expiry_date 才擋，保留歷史單測重播能力）
KNOWN_EXPIRED_CODES: dict[str, str] = {
    "POYMANSXF877": "2026-12-23",
    "KHTQ9H12ZRJO": "2026-12-23",
    "HT4DV8SBYFTB": "2026-12-13",
    "7SLDDQTSZESF": "2026-12-13",
    "4A5DU8BBHXT3": "2026-12-13",
    "SUNBRINGERCOMBAT34": "2026-12-20",
    "SUNCHASER": "2026-12-23",
    "NEWFEDERATION": "2026-12-14",
    "CHAPTEROFTHEYEAR": "2026-12-14",
    "MECHREADY": "2026-12-14",
    "WUWA4PC": "2026-12-23",
    "GS73XANLRT": "2026-12-24",
    "AGENTVRELEASE34": "2026-12-24",
    "3BRINGER1202": "2026-12-24",
    "XMFDN5BP": "2026-12-24",
    "5YEARSWITHSENSEI": "2026-12-24",
    "ENDFIELDSTEAM": "2026-12-24",
    "NS4DU8AAGXBP": "2026-12-24",
    "ALLFIELD": "2026-12-25",
    "RETURNOFALL": "2026-12-25",
    "ENDFIELDRENEW": "2026-12-25",
    "AKENDFIELDSUB": "2026-12-25",
    "GFL2LAUNCH": "2026-12-25",
    "ZEROPROOF": "2026-12-25",
    "FA9729VGZRZ6": "2026-12-27",
    "GB8P2RCHDKQ2": "2026-12-27",
    "7EBJM6NXLB28": "2026-12-27",
    "EB9P8Z7G6WHY": "2026-12-27",
    "HB968Y7Z7D6L": "2026-12-27",
    "PHOENIX1021": "2026-12-27",
    "8BN5JNFNVWCA": "2026-12-27",
    "ZZZ888": "2026-12-27",
    "ROSCAELIFER0617": "2026-12-27",
    "ENDLESSHORN": "2026-12-27",
    "ECHOSTONE": "2026-12-27",
    "TEMPESTWITCH": "2026-12-28",
    "CODEOFCHIVALRY": "2026-12-28",
    "1217CARNIVALUNVEILED": "2026-12-28",
    "SUNBRINGERBANGBOO34": "2026-12-27",
    "PJ2KEBRAYSRM": "2026-12-30",
    "L3SRL2HW5K": "2026-12-30",
    "BBPU5PC7F7W5": "2026-12-31",
    "ZWS4UNNDPZ2C4XNM": "2026-12-31",
}

TITLE_KEYWORDS = ("兌換碼", "序號", "前瞻", "原石", "星瓊", "菲林", "直播")
TITLE_STRONG_KEYWORDS = ("兌換碼", "序號", "前瞻")
TITLE_NOISE_EXCLUDE = re.compile(
    r"原石攻擊|菲林斯|深淵|線下活動|健檢|劇透|主線|劇情|感想|閒聊|發錢|問4\.|問7\.|賽季幣|抽50萬|BUG補償|Bug補償|贈送",
    re.I,
)

OFFICIAL_LINK_RE = re.compile(
    r"https?://(?:genshin|hsr|zenless|planet)\.hoyoverse\.com/[^\s<>\"'）)\]、,]+",
    re.I,
)
DOMAIN_TO_GAME = {
    "genshin.hoyoverse.com": "genshin",
    "hsr.hoyoverse.com": "hkrpg",
    "zenless.hoyoverse.com": "nap",
    "planet.hoyoverse.com": "planet",
}

INVALID_PUSH_RE = re.compile(
    r"失效|過期|過了|不能用|不能換|無效|已失效|已過期|領完了|不能領|換不了|已到期|兌換期限已過"
)
MUTUAL_EXCL_RE = re.compile(
    r"擇一|KOL|互斥|只能換一個|只能領一個|只能兌換一個|同類型只能領一次|三選一|多選一",
    re.I,
)
CODE_CONTEXT_RE = re.compile(
    r"兌換碼|序號|禮包碼|輸入|兌換|code|redeem|原石|星瓊|菲林|碎錢|抽|KOL|擇一|限時",
    re.I,
)
CODE_STOPWORDS = {
    "HTTP", "HTTPS", "HTML", "PHP", "COM", "NET", "ORG", "UTC", "GMT", "TST",
    "HOYOVERSE", "MIHOYO", "GENSHIN", "IMPACT", "STARRAIL", "HONKAI", "ZENLESS",
    "PLANET", "HSR", "ZZZ", "TWITCH", "YOUTUBE", "FACEBOOK", "TWITTER", "THREADS",
    "REDDIT", "IMGUR", "STEAM", "EPIC", "GOOGLE", "APPLE", "ANDROID", "IOS",
    "WINDOWS", "CHROME", "SAFARI", "DISCORD", "BAHAMUT", "GAMER", "PTT",
    "TAIWAN", "ASIA", "AMERICA", "EUROPE", "GLOBAL", "OFFICIAL", "LIVE",
    "LIVESTREAM", "SPECIAL", "PROGRAM", "REDEEM", "REDEMPTION", "GIFT", "CODE",
    "CODES", "ACTIVE", "EXPIRED", "UPDATE", "VERSION", "PATCH", "COLLAB",
    "NOTICE", "NEWS", "EVENT", "REWARD", "REWARDS", "LIMITED", "BONUS",
    "FREE", "CLAIM", "CLICK", "HERE", "LINK", "INFO", "POST", "EDIT",
    "UNKNOWN", "NONE", "NULL", "TRUE", "FALSE", "ASIAONLY", "TAIPEI",
    "PRIMOGEM", "STELLAR", "POLYCHROME", "CREDITS", "MORA", "DENNY",
}

_OLLAMA_AVAILABLE: bool | None = None


def normalize_game_key(raw: str) -> str:
    s = str(raw or "").strip().lower()
    if s in GAME_INFO:
        return s
    if s in GAME_ALIASES:
        return GAME_ALIASES[s]
    for k, v in GAME_ALIASES.items():
        if k.lower() in s:
            return v
    return "genshin"


def infer_game_from_text(text: str, default: str = "genshin") -> str:
    t = str(text or "")
    low = t.lower()
    if any(k in t for k in ("絕區", "菲林", "ZZZ")) or "zenless.hoyoverse.com" in low:
        return "nap"
    if any(k in t for k in ("鐵道", "星鐵", "星瓊", "星穹")) or "hsr.hoyoverse.com" in low:
        return "hkrpg"
    if any(k in t for k in ("星布", "碎錢", "奇物海哨")) or "planet.hoyoverse.com" in low:
        return "planet"
    if any(k in t for k in ("原神", "原石", "至冬")) or "genshin.hoyoverse.com" in low:
        return "genshin"
    return default


def build_official_redeem_url(game: str, code: str) -> str:
    gk = normalize_game_key(game)
    cfg = GAME_INFO.get(gk, GAME_INFO["genshin"])
    return cfg["redeem_url"].format(code=quote(str(code).strip(), safe=""))


def _is_plausible_code(tok: str) -> bool:
    t = str(tok or "").strip()
    if not (6 <= len(t) <= 24):
        return False
    if not re.fullmatch(r"[A-Za-z0-9]+", t):
        return False
    up = t.upper()
    if up in CODE_STOPWORDS:
        return False
    if t.isdigit():
        return False
    # 排除純日期/時間或 PTT 常見英文詞
    if re.fullmatch(r"20\d{6}", t):
        return False
    if t.islower():
        return False
    has_upper = any(c.isupper() for c in t)
    has_lower = any(c.islower() for c in t)
    has_digit = any(c.isdigit() for c in t)
    # 混合大小寫單字型（例：TsaritsasCallToArms）：至少 8 碼且各 >= 2 大小寫
    if has_upper and has_lower:
        return len(t) >= 8 and sum(c.isupper() for c in t) >= 2 and sum(c.islower() for c in t) >= 2
    # 12 碼英數混雜（例：LRZB85QBWU19）或全大寫英數／單字（例：SUNCHASER、HOLLOWRUN33）
    if has_upper and (has_digit or len(t) >= 8):
        # 避免單純 1 個大寫字首的普通英文詞
        return True
    return False


def extract_codes_from_official_links(text: str) -> list[tuple[str, str]]:
    """優先從官方兌換連結反解 (game, code)，依出現順序去重。"""
    found: list[tuple[str, str]] = []
    seen: set[str] = set()
    clean = html_mod.unescape(str(text or ""))
    for m in OFFICIAL_LINK_RE.finditer(clean):
        url = m.group(0).rstrip(".,;。，、）)]\"'")
        parsed = urlparse(url)
        host = parsed.netloc.lower()
        game = DOMAIN_TO_GAME.get(host)
        if not game:
            continue
        qs = parse_qs(parsed.query)
        codes = qs.get("code") or []
        if not codes:
            continue
        code = re.sub(r"[^A-Za-z0-9]", "", codes[0].strip())
        if not (4 <= len(code) <= 28):
            continue
        key = code.upper()
        if key in seen:
            continue
        seen.add(key)
        found.append((game, code))
    return found


def _ollama_reachable() -> bool:
    global _OLLAMA_AVAILABLE
    if _OLLAMA_AVAILABLE is not None:
        return _OLLAMA_AVAILABLE
    try:
        r = requests.get("http://127.0.0.1:11434/api/tags", timeout=1.2)
        _OLLAMA_AVAILABLE = r.status_code == 200
    except Exception:
        _OLLAMA_AVAILABLE = False
    return _OLLAMA_AVAILABLE


def _extract_codes_via_ollama(text: str) -> list[str]:
    """若 Mac 本機 Ollama 啟動中，協助從無官方連結文本抽出候選序號（回傳必在原文內逐字驗證）。"""
    if not _ollama_reachable():
        return []
    prompt = (
        "請從以下台灣遊戲論壇文字中，找出所有「遊戲兌換碼/序號」候選字串（可能是單字大小寫混合如 AbcDefGhiJ、"
        "全大寫單字如 ALLCAPSWORD、或 12 碼英數字如 AB12CD34EF56）。不要編造不存在的碼。"
        "只輸出 JSON 物件：{\"codes\": [\"CODE1\"]}，沒有就輸出 {\"codes\": []}。\n\n"
        f"{text[:1800]}"
    )
    try:
        resp = requests.post(
            OLLAMA_URL,
            json={
                "model": OLLAMA_MODEL,
                "prompt": prompt,
                "stream": False,
                "format": "json",
                "keep_alive": "10m",
            },
            timeout=25,
        )
        if resp.status_code != 200:
            return []
        raw_out = str(resp.json().get("response") or "").strip()
        parsed = json.loads(raw_out)
        if isinstance(parsed, dict):
            for v in parsed.values():
                if isinstance(v, list):
                    parsed = v
                    break
        if not isinstance(parsed, list):
            return []
        out: list[str] = []
        for c in parsed:
            cs = str(c or "").strip()
            # 嚴格防幻覺：候選碼必須逐字出現在原文中
            if cs and cs in text and _is_plausible_code(cs):
                out.append(cs)
        if out:
            print(f"[ollama:{OLLAMA_MODEL}] extracted verified candidates: {out}")
        return out
    except Exception as exc:
        print(f"[warn] ollama extract fallback ({type(exc).__name__})")
        return []


def _extract_plain_codes(text: str, *, use_ollama: bool = True) -> tuple[list[str], str]:
    """從無官方連結之本文／推文抽取通用格式序號（單字型、全大寫、12 碼英數）。
    回傳 (codes, via)，via 為 "ollama:qwen2.5:7b" 或 "regex_fallback"。
    """
    if not text:
        return [], "regex_fallback"
    # 移除網址避免誤抓 URL path/query token
    cleaned = re.sub(r"https?://\S+", " ", str(text))
    found: list[str] = []
    seen: set[str] = set()
    via = "regex_fallback"

    def _add(tok: str) -> bool:
        t = tok.strip()
        up = t.upper()
        if not _is_plausible_code(t) or up in seen:
            return False
        seen.add(up)
        found.append(t)
        return True

    # 1) 本機 Ollama 優先（僅在 127.0.0.1:11434 啟動且含序號語境時呼叫，結果已驗原文防幻覺）
    if use_ollama and CODE_CONTEXT_RE.search(cleaned):
        for c in _extract_codes_via_ollama(cleaned):
            if _add(c):
                via = f"ollama:{OLLAMA_MODEL}"

    # 2) 明確標記詞後方（補漏）
    for m in re.finditer(r"(?:兌換碼|序號|禮包碼|code)\s*[：:=]?\s*([A-Za-z0-9]{6,24})", cleaned, re.I):
        _add(m.group(1))

    # 3) 逐行規則抽碼（單字大小寫混合 / 全大寫單字 / 12 碼英數混雜）
    for line in cleaned.splitlines():
        ln = line.strip()
        if not ln:
            continue
        is_standalone = bool(re.fullmatch(r"[A-Za-z0-9]{6,24}", ln))
        has_ctx = bool(CODE_CONTEXT_RE.search(ln))
        if is_standalone:
            _add(ln)
            continue
        if not has_ctx:
            continue
        for tok in re.findall(r"(?<![A-Za-z0-9])[A-Za-z0-9]{6,24}(?![A-Za-z0-9])", ln):
            has_u = any(c.isupper() for c in tok)
            has_l = any(c.islower() for c in tok)
            has_d = any(c.isdigit() for c in tok)
            if (has_u and has_l and len(tok) >= 8) or (has_u and has_d and len(tok) >= 8) or (tok.isupper() and len(tok) >= 8):
                _add(tok)
    return found, via


def _parse_deadline_dt(text: str, post_dt: datetime) -> tuple[datetime | None, str | None]:
    """從文字段落抽出明確兌換期限（絕不猜測未寫之期限）。
    回傳 (deadline_dt, display_text) 或 (None, None)。
    """
    s = str(text or "")
    if not s:
        return None, None

    # 1) 完整 YYYY年M月D日 [HH:MM] / YYYY-M-D / YYYY/M/D
    m_full = re.search(
        r"(20\d{2})\s*[年/\-]\s*(\d{1,2})\s*[月/\-]\s*(\d{1,2})\s*日?(?:\s*(\d{1,2}):(\d{2}))?",
        s,
    )
    if m_full:
        y, mo, day = int(m_full.group(1)), int(m_full.group(2)), int(m_full.group(3))
        hh = int(m_full.group(4)) if m_full.group(4) is not None else 23
        mm = int(m_full.group(5)) if m_full.group(5) is not None else 59
        try:
            dt = datetime(y, mo, day, hh, mm, tzinfo=TPE_TZ)
            return dt, f"截止：{dt.strftime('%Y-%m-%d %H:%M')} (UTC+8)"
        except ValueError:
            pass

    # 2) M/D [HH:MM]（搭配 時限/期限/截止/到/至/前）
    m_md = re.search(
        r"(?:兌換時限|有效期限|時限|期限|截止|到期|到|至|前)[^0-9\n]{0,8}(\d{1,2})[/月](\d{1,2})日?(?:\s*(\d{1,2}):(\d{2}))?",
        s,
    )
    if m_md:
        mo, day = int(m_md.group(1)), int(m_md.group(2))
        hh = int(m_md.group(3)) if m_md.group(3) is not None else 23
        mm = int(m_md.group(4)) if m_md.group(4) is not None else 59
        if 1 <= mo <= 12 and 1 <= day <= 31:
            yr = post_dt.year
            try:
                cand = datetime(yr, mo, day, hh, mm, tzinfo=TPE_TZ)
            except ValueError:
                cand = None
            if cand is not None:
                if cand < post_dt - timedelta(days=90):
                    cand = cand.replace(year=yr + 1)
                return cand, f"截止：{cand.strftime('%Y-%m-%d %H:%M')} (UTC+8)"

    # 3) 相對於發文日的明確口語期限：「到明天23:59」、「至明天」
    m_tmr = re.search(r"(?:到|至)\s*明天(?:\s*(\d{1,2}):(\d{2}))?", s)
    if m_tmr:
        hh = int(m_tmr.group(1)) if m_tmr.group(1) is not None else 23
        mm = int(m_tmr.group(2)) if m_tmr.group(2) is not None else 59
        cand = (post_dt + timedelta(days=1)).replace(hour=hh, minute=mm, second=0, microsecond=0)
        return cand, f"截止：{cand.strftime('%Y-%m-%d %H:%M')} (UTC+8)"

    # 4) 相對於發文日的當天到期：「只到等等就過期」「只到今天」「今晚過期」
    if re.search(r"只到等等就過期|只到今天|今晚過期|今天\s*23:59|今天到期", s):
        cand = post_dt.replace(hour=23, minute=59, second=0, microsecond=0)
        return cand, f"截止：{cand.strftime('%Y-%m-%d %H:%M')} (UTC+8)"

    return None, None


def _extract_version_deadlines(body: str, post_dt: datetime) -> dict[str, tuple[datetime, str]]:
    """偵測如「3.3的只到等等就過期了」這種版本段落級的過期聲明。"""
    out: dict[str, tuple[datetime, str]] = {}
    for line in str(body or "").splitlines():
        ln = line.strip()
        m_ver = re.search(r"(?<!\d)(\d+\.\d+)(?!\d)", ln)
        if not m_ver:
            continue
        if re.search(r"過期|失效|到期|只到", ln):
            ver = m_ver.group(1)
            dl_dt, dl_txt = _parse_deadline_dt(ln, post_dt)
            if dl_dt is None and re.search(r"過期|失效|等等", ln):
                dl_dt = post_dt.replace(hour=23, minute=59, second=0, microsecond=0)
                dl_txt = f"截止：{dl_dt.strftime('%Y-%m-%d %H:%M')} (UTC+8)"
            if dl_dt and dl_txt:
                out[ver] = (dl_dt, dl_txt)
    return out


def _code_context_chunks(body: str, code: str) -> list[str]:
    """收集 code 在文章中出現的所有局部段落：
    - 遇另一個官方兌換連結即停止，避免跨碼誤套期限（如 ZZZ 3.4 的 SUNCHASER vs HOLLOWRUN33）。
    - 若代碼塊與下方共用「兌換時限/期限」行只隔 1 個空行（如 HSR 4.8 前瞻），一併納入期限行。
    """
    lines = str(body or "").splitlines()
    code_up = code.upper()

    def _has_other_official_link(line: str) -> bool:
        pairs = extract_codes_from_official_links(line)
        return any(c.upper() != code_up for _, c in pairs)

    chunks: list[str] = []
    for idx, ln in enumerate(lines):
        if code_up not in ln.upper():
            continue
        start = idx
        while start > 0 and idx - start < 3:
            prev_ln = lines[start - 1]
            if not prev_ln.strip() or _has_other_official_link(prev_ln):
                break
            start -= 1
        end = idx
        while end + 1 < len(lines) and end - idx < 3:
            next_ln = lines[end + 1]
            if not next_ln.strip() or _has_other_official_link(next_ln):
                break
            end += 1
        chunk_lines = list(lines[start : end + 1])
        # 往後跳過至多 2 個空行，若下一條非空行是共用期限說明（不含其他連結且含時限關鍵字），納入該行
        if not _has_other_official_link(ln):
            look = end + 1
            blanks = 0
            while look < len(lines) and not lines[look].strip() and blanks < 2:
                look += 1
                blanks += 1
            if blanks > 0 and look < len(lines):
                cand = lines[look].strip()
                if (
                    re.search(r"兌換時限|有效期限|時限|期限|截止", cand)
                    and not OFFICIAL_LINK_RE.search(cand)
                    and not re.search(r"之前|舊的", cand)
                ):
                    chunk_lines.append(cand)
        chunks.append("\n".join(chunk_lines))
    return chunks


def _extract_reward_hint(text: str, default_currency: str) -> str:
    s = str(text or "")
    for pat, label in (
        (r"(?<![A-Za-z0-9])(\d{2,4})[ \t]*原石", "原石"),
        (r"原石[ \t]*[*×x][ \t]*(\d{2,4})(?![A-Za-z0-9])", "原石"),
        (r"(?<![A-Za-z0-9])(\d{2,4})[ \t]*星[瓊穹]", "星瓊"),
        (r"星[瓊穹][ \t]*[*×x][ \t]*(\d{2,4})(?![A-Za-z0-9])", "星瓊"),
        (r"(?<![A-Za-z0-9])(\d{2,4})[ \t]*菲林", "菲林"),
        (r"菲林[ \t]*[*×x][ \t]*(\d{2,4})(?![A-Za-z0-9])", "菲林"),
        (r"(?<![A-Za-z0-9])(\d+)[ \t]*限定抽", "限定抽"),
        (r"(?<![A-Za-z0-9])(\d+)[ \t]*抽", "抽"),
        (r"碎錢[ \t]*[*×x][ \t]*(\d+)(?![A-Za-z0-9])", "碎錢"),
    ):
        m = re.search(pat, s)
        if m:
            return f"{label}×{m.group(1)}"
    return f"{default_currency}／虛寶"


def _is_invalidated_by_pushes(
    pushes: list[tuple[str, str]],
    code: str | None = None,
    all_codes: list[str] | None = None,
) -> bool:
    """推文 >= 2 位不重複使用者回報失效／過期／不能換，則判定已失效下架。"""
    code_up = code.upper() if code else ""
    other_codes = [c.upper() for c in (all_codes or []) if not code or c.upper() != code_up]
    invalid_users: set[str] = set()
    for uid, msg in pushes:
        txt = str(msg or "").strip()
        if not INVALID_PUSH_RE.search(txt):
            continue
        up = txt.upper()
        # 若該推文點名的是「其他」特定碼而非本碼，則不誤殺本碼
        if code_up and code_up not in up and any(oc in up for oc in other_codes):
            continue
        invalid_users.add(str(uid or txt).strip())
    return len(invalid_users) >= 2


def parse_ptt_article_dict(
    *,
    title: str,
    url: str,
    body: str,
    pushes: list[tuple[str, str]],
    post_dt: datetime,
    now_dt: datetime | None = None,
    use_ollama: bool = True,
    expired_sink: set[str] | None = None,
) -> list[dict]:
    """解析單篇 PTT miHoYo 文章（標題＋內文＋推文），回傳有效且未過期之 game_redeem 卡片。"""
    now = now_dt or datetime.now(TPE_TZ)
    title_s = str(title or "").strip()
    body_s = str(body or "")
    push_text = "\n".join(msg for _, msg in pushes)
    default_game = infer_game_from_text(title_s + "\n" + body_s[:300])

    # 1) 優先反解官方兌換連結（標題 + 內文 + 推文）
    link_pairs: list[tuple[str, str]] = []
    seen_upper: set[str] = set()
    for src_text in (title_s, body_s, push_text):
        for g, c in extract_codes_from_official_links(src_text):
            if c.upper() not in seen_upper:
                seen_upper.add(c.upper())
                link_pairs.append((g, c))

    # 2) 補掃「無官方連結」的文字/推文碼（例：TsaritsasCallToArms 僅出現於推文、LRZB85QBWU19 無連結）
    extra_codes: list[tuple[str, str]] = []
    extract_via_map: dict[str, str] = {}
    # 先掃標題與內文（僅針對沒有連結附帶的碼）
    if not link_pairs:
        plain_body, body_via = _extract_plain_codes(title_s + "\n" + body_s, use_ollama=use_ollama)
        for c in plain_body:
            if c.upper() not in seen_upper:
                seen_upper.add(c.upper())
                extra_codes.append((default_game, c))
                extract_via_map[c.upper()] = body_via
    # 無論內文有沒有連結，一律再掃推文中的純文字序號（需有明確獎勵／碼語境避免誤抓英文閒聊）
    for uid, msg in pushes:
        if OFFICIAL_LINK_RE.search(msg):
            continue
        if not CODE_CONTEXT_RE.search(msg):
            continue
        plain_push, push_via = _extract_plain_codes(msg, use_ollama=use_ollama)
        for c in plain_push:
            if c.upper() not in seen_upper:
                seen_upper.add(c.upper())
                extra_codes.append((infer_game_from_text(msg, default=default_game), c))
                extract_via_map[c.upper()] = push_via

    all_pairs = link_pairs + extra_codes
    all_code_list = [c for _, c in all_pairs]
    ver_deadlines = _extract_version_deadlines(body_s, post_dt)
    post_wide_mutual = bool(MUTUAL_EXCL_RE.search(title_s + "\n" + body_s))
    checked_at = now.isoformat(timespec="seconds")

    # 3) 若完全沒抽到碼：僅在明確是「兌換碼／序號」文章（排除純閒聊懶人包／預告）且未過期時，降級上標題卡連回原文
    if not all_pairs:
        if not any(k in title_s for k in ("兌換碼", "序號")) or TITLE_NOISE_EXCLUDE.search(title_s):
            return []
        if _is_invalidated_by_pushes(pushes):
            return []
        dl_dt, dl_txt = _parse_deadline_dt(title_s + "\n" + body_s, post_dt)
        if dl_dt and dl_dt < now:
            return []
        slug = re.sub(r"[^A-Za-z0-9]", "", url.rsplit("/", 1)[-1])[-12:].lower() or "post"
        g_info = GAME_INFO.get(default_game, GAME_INFO["genshin"])
        return [
            {
                "id": f"game-redeem-ptt-post-{slug}",
                "title": f"{g_info['zh_name']}｜{title_s}",
                "category": "game_redeem",
                "original_price": None,
                "deal_price": "看原串",
                "code": None,
                "url": url,
                "expire_text": dl_txt or "期限未明（點擊回 PTT 原文確認）",
                "source_note": "未自動抽出序號或官方連結（不造假），點擊直達 PTT miHoYo 原文查看。",
                "source_platform": "PTT miHoYo",
                "pinned": False,
                "image": None,
                "filter_pass": "PTT miHoYo 標題卡 · 原文直達",
                "direct_claim": True,
                "action_type": "direct_link",
                "published_at": post_dt.strftime("%Y-%m-%d"),
                "checked_at": checked_at,
                **({"expires_at": dl_dt.strftime("%Y-%m-%d")} if dl_dt else {}),
            }
        ]

    cards: list[dict] = []
    today_ymd = now.strftime("%Y-%m-%d")
    for game, code in all_pairs:
        cu = code.upper()
        if cu in KNOWN_EXPIRED_CODES and today_ymd >= KNOWN_EXPIRED_CODES[cu]:
            if expired_sink is not None:
                expired_sink.add(cu)
            continue
        if _is_invalidated_by_pushes(pushes, code=code, all_codes=all_code_list):
            if expired_sink is not None:
                expired_sink.add(cu)
            continue

        # 組合該碼在內文與推文中的所有上下文窗口
        chunks = _code_context_chunks(body_s, code)
        push_chunks = [msg for _, msg in pushes if code.upper() in msg.upper()]
        ctx_text = "\n".join(chunks + push_chunks)

        # 期限判定：局部段落 > 版本段落聲明 >（單碼文章才 fallback 到全文）> 期限未明
        dl_dt: datetime | None = None
        dl_txt: str | None = None
        for ch in chunks + push_chunks:
            cand_dt, cand_txt = _parse_deadline_dt(ch, post_dt)
            if cand_dt:
                dl_dt, dl_txt = cand_dt, cand_txt
                break
        if dl_dt is None:
            for ver, (v_dt, v_txt) in ver_deadlines.items():
                if re.search(rf"(?<!\d){re.escape(ver)}(?!\d)", ctx_text):
                    dl_dt, dl_txt = v_dt, v_txt
                    break
        if dl_dt is None and len(all_pairs) == 1:
            dl_dt, dl_txt = _parse_deadline_dt(title_s + "\n" + body_s, post_dt)

        # 已過期 → 嚴格不上站並寫入全域過期集合（避免舊貼文復活）
        if dl_dt and dl_dt < now:
            if expired_sink is not None:
                expired_sink.add(code.upper())
            continue
        if expired_sink is not None and code.upper() in expired_sink:
            continue

        is_mutual = post_wide_mutual or bool(MUTUAL_EXCL_RE.search(ctx_text))
        g_info = GAME_INFO.get(game, GAME_INFO["genshin"])
        reward_hint = _extract_reward_hint(ctx_text if ctx_text.strip() else title_s, g_info["currency"])
        mutual_suffix = "（擇一使用）" if is_mutual else ""
        redeem_url = build_official_redeem_url(game, code)
        from_link = any(c.upper() == code.upper() for _, c in link_pairs)
        via_tag = "official_link" if from_link else extract_via_map.get(code.upper(), "regex_fallback")
        if from_link:
            extract_method = "官方兌換連結反解"
        elif via_tag.startswith("ollama:"):
            extract_method = f"本機 Ollama ({via_tag.split(':', 1)[1]}) 抽碼"
        else:
            extract_method = "內文／推文規則抽碼"

        card = {
            "id": f"game-redeem-ptt-{game}-{code.lower()}",
            "title": f"{g_info['zh_name']} 兌換碼｜{reward_hint}{mutual_suffix}",
            "category": "game_redeem",
            "original_price": None,
            "deal_price": "免費序號",
            "code": code,
            "url": redeem_url,
            "expire_text": dl_txt or "期限未明（以官方兌換頁為準）",
            "source_note": (
                f"來源：PTT miHoYo（{extract_method}）"
                f"{'｜⚠️ KOL／活動擇一使用（互斥）' if is_mutual else ''}"
                f"｜點按鈕自動複製並開啟官方兌換頁。"
            ),
            "source_platform": "PTT miHoYo",
            "pinned": False,
            "image": None,
            "filter_pass": (
                f"官方兌換頁直達 · {extract_method}"
                f"{' · 擇一使用' if is_mutual else ''}"
            ),
            "direct_claim": True,
            "action_type": "copy_and_open",
            "published_at": post_dt.strftime("%Y-%m-%d"),
            "checked_at": checked_at,
        }
        if dl_dt:
            card["expires_at"] = dl_dt.strftime("%Y-%m-%d")
        cards.append(card)
    return cards


def _ptt_get(session: requests.Session, url: str) -> str:
    r = session.get(url, timeout=15)
    if "/ask/over18" in r.url:
        session.cookies.set("over18", "1", domain=".ptt.cc")
        r = session.get(url, timeout=15)
    r.raise_for_status()
    return r.text


def _parse_ptt_html_article(raw_html: str) -> tuple[str, datetime, str, list[tuple[str, str]]]:
    m_title = re.search(r"<meta property=\"og:title\" content=\"([^\"]*)\"", raw_html)
    title = html_mod.unescape(m_title.group(1)).strip() if m_title else ""

    m_main = re.search(r'<div id="main-content"[^>]*>(.*?)(?:<div class="push">|</div>\s*<div id="article-polling")', raw_html, re.S)
    body_html = m_main.group(1) if m_main else ""

    post_dt = datetime.now(TPE_TZ)
    m_time = re.search(r'<span class="article-meta-tag">時間</span><span class="article-meta-value">([^<]+)</span>', body_html)
    if m_time:
        try:
            post_dt = datetime.strptime(m_time.group(1).strip(), "%a %b %d %H:%M:%S %Y").replace(tzinfo=TPE_TZ)
        except ValueError:
            pass

    # 移除 header meta 與簽名檔
    body_clean = re.sub(r'<div class="article-metaline[^"]*">.*?</div>', "", body_html, flags=re.S)
    body_clean = re.sub(r'<span class="f2">※ 發信站:.*$', "", body_clean, flags=re.S)
    body_text = html_mod.unescape(re.sub(r"<[^>]+>", "", body_clean)).strip()

    pushes: list[tuple[str, str]] = []
    for uid, msg in re.findall(
        r'class="f3 hl push-userid">([^<]+)</span><span class="f3 push-content">:\s*([^<]*)<',
        raw_html,
    ):
        pushes.append((html_mod.unescape(uid).strip(), html_mod.unescape(msg).strip()))
    return title, post_dt, body_text, pushes


def _should_fetch_ptt_title(title: str) -> bool:
    if not any(k in title for k in TITLE_KEYWORDS):
        return False
    if any(k in title for k in TITLE_STRONG_KEYWORDS):
        return True
    if TITLE_NOISE_EXCLUDE.search(title):
        return False
    return True


def fetch_ptt_mihoyo_codes(*, max_age_days: int = 25, max_posts: int = 12) -> list[dict]:
    """禮貌抓取 PTT miHoYo 近期序號／兌換碼／前瞻文章。"""
    now = datetime.now(TPE_TZ)
    cutoff_date = (now - timedelta(days=max_age_days)).date()
    session = requests.Session()
    session.headers.update(HEADERS)

    candidates: list[tuple[str, str, str]] = []
    seen_hrefs: set[str] = set()

    def _collect_list(list_url: str) -> str:
        text = _ptt_get(session, list_url)
        for href, title, dt_str in re.findall(
            r'<a href="(/bbs/miHoYo/M\.[^"]+)">([^<]+)</a>.*?<div class="date">\s*([^<]+)</div>',
            text,
            re.S,
        ):
            h = href.strip()
            t = html_mod.unescape(title).strip()
            if h in seen_hrefs or not _should_fetch_ptt_title(t):
                continue
            seen_hrefs.add(h)
            candidates.append((dt_str.strip(), t, PTT_BASE + h))
        return text

    # 1) index + 前 2 頁
    try:
        idx_html = _collect_list(f"{PTT_BASE}/bbs/{PTT_BOARD}/index.html")
        m_prev = re.search(r'href="/bbs/miHoYo/index(\d+)\.html">&lsaquo; 上頁', idx_html)
        if m_prev:
            prev_n = int(m_prev.group(1))
            for p in range(prev_n, max(prev_n - 2, 0), -1):
                time.sleep(0.5)
                _collect_list(f"{PTT_BASE}/bbs/{PTT_BOARD}/index{p}.html")
    except Exception:
        pass

    # 2) 精準關鍵字搜尋（兌換碼 / 序號 / 前瞻）
    for kw in ("兌換碼", "序號", "前瞻"):
        try:
            time.sleep(0.5)
            _collect_list(f"{PTT_BASE}/bbs/{PTT_BOARD}/search?q={quote(kw)}")
        except Exception:
            continue

    # 依 PTT 文章 timestamp 新到舊排序，只抓近 max_age_days 天
    def _ts_from_url(u: str) -> int:
        m = re.search(r"M\.(\d+)\.", u)
        return int(m.group(1)) if m else 0

    candidates.sort(key=lambda x: _ts_from_url(x[2]), reverse=True)

    out: list[dict] = []
    seen_ids: set[str] = set()
    global_expired: set[str] = set()
    fetched = 0
    for _dt_str, list_title, full_url in candidates:
        ts = _ts_from_url(full_url)
        if ts:
            approx_date = datetime.fromtimestamp(ts, tz=TPE_TZ).date()
            if approx_date < cutoff_date:
                continue
        if fetched >= max_posts:
            break
        try:
            time.sleep(0.5)
            art_html = _ptt_get(session, full_url)
            fetched += 1
        except Exception:
            continue
        title, post_dt, body_text, pushes = _parse_ptt_html_article(art_html)
        use_title = title or list_title
        # 「前瞻直播通道」屬直播當下短命 3 碼串，超過 48 小時即略過（避免舊直播串復活已過期序號）
        if "前瞻直播通道" in use_title and (now - post_dt) > timedelta(hours=48):
            continue
        for card in parse_ptt_article_dict(
            title=use_title,
            url=full_url,
            body=body_text,
            pushes=pushes,
            post_dt=post_dt,
            now_dt=now,
            use_ollama=True,
            expired_sink=global_expired,
        ):
            if card["id"] in seen_ids:
                continue
            seen_ids.add(card["id"])
            out.append(card)
    # 二次濾網：確保前面抓到的較舊貼文不會帶回後面已被標記過期／失效的碼
    if global_expired:
        out = [c for c in out if not c.get("code") or str(c["code"]).upper() not in global_expired]
    return out


def fetch_bahamut_mihoyo_titles(cap: int = 8) -> list[dict]:
    """依 robots.txt（僅 Disallow /Bo.php、/embed.php，允許 /B.php）低頻抓列表標題。"""
    now_iso = datetime.now(TPE_TZ).isoformat(timespec="seconds")
    today_iso = datetime.now(TPE_TZ).strftime("%Y-%m-%d")
    session = requests.Session()
    session.headers.update(HEADERS)

    out: list[dict] = []
    for idx, b in enumerate(BAHA_BOARDS):
        if idx > 0:
            time.sleep(1.0)
        url = f"https://forum.gamer.com.tw/B.php?bsn={b['bsn']}"
        try:
            r = session.get(url, timeout=15)
            if r.status_code != 200:
                continue
            text = r.text
        except Exception:
            continue

        matches = re.findall(
            r'<a\b[^>]*href="(C\.php\?bsn=\d+&(?:amp;)?snA=(\d+)[^"]*)"[^>]*class="[^"]*b-list__main__title[^"]*"[^>]*>(.*?)</a>',
            text,
            re.S,
        )
        for href_raw, sna, title_raw in matches:
            title = html_mod.unescape(re.sub(r"<[^>]+>", "", title_raw)).strip()
            if not title:
                continue
            is_code_post = any(k in title for k in ("兌換碼", "序號", "禮包碼", "虛寶")) or (
                "前瞻" in title and any(k in title for k in ("整理", "懶人包", "直播", "獎勵"))
            )
            if not is_code_post:
                continue
            href = html_mod.unescape(href_raw)
            out.append(
                {
                    "id": f"game-redeem-baha-{b['bsn']}-{sna}",
                    "title": f"{b['zh_name']}｜{title[:95]}",
                    "category": "game_redeem",
                    "original_price": None,
                    "deal_price": "看原串",
                    "code": None,
                    "url": f"https://forum.gamer.com.tw/{href}",
                    "expire_text": "期限未明（點擊看巴哈原串）",
                    "source_note": "巴哈姆特 B.php 列表標題（robots.txt 允許），未抓內文，點擊直達原串。",
                    "source_platform": "巴哈姆特",
                    "pinned": False,
                    "image": None,
                    "filter_pass": "巴哈姆特列表標題 · robots.txt 合規低頻抓取",
                    "direct_claim": True,
                    "action_type": "direct_link",
                    "published_at": today_iso,
                    "checked_at": now_iso,
                }
            )
            if len(out) >= cap:
                return out
    return out


def load_manual_mihoyo_codes(
    manual_path: Path = MANUAL_PATH,
    now_dt: datetime | None = None,
) -> list[dict]:
    """讀取 data/info_gap_manual.json 的 game_redeem_codes（前瞻 3 組序號，自動組官方連結、過期下架）。"""
    if not manual_path.exists():
        return []
    try:
        raw = json.loads(manual_path.read_text(encoding="utf-8"))
    except Exception:
        return []
    entries = raw.get("game_redeem_codes") if isinstance(raw, dict) else None
    if not isinstance(entries, list):
        return []

    now = now_dt or datetime.now(TPE_TZ)
    checked_at = now.isoformat(timespec="seconds")
    out: list[dict] = []

    for entry in entries:
        if not isinstance(entry, dict):
            continue
        game = normalize_game_key(str(entry.get("game") or "genshin"))
        codes = entry.get("codes") if isinstance(entry.get("codes"), list) else []
        if not codes:
            continue
        exp_raw = str(entry.get("expires_at") or "").strip()
        dl_dt: datetime | None = None
        dl_txt = "期限未明（以官方兌換頁為準）"
        if exp_raw:
            try:
                if re.fullmatch(r"\d{4}-\d{2}-\d{2}", exp_raw):
                    dl_dt = datetime.fromisoformat(exp_raw + "T23:59:00+08:00")
                else:
                    cand = datetime.fromisoformat(exp_raw.replace("Z", "+00:00"))
                    dl_dt = cand.astimezone(TPE_TZ) if cand.tzinfo else cand.replace(tzinfo=TPE_TZ)
                dl_txt = f"截止：{dl_dt.strftime('%Y-%m-%d %H:%M')} (UTC+8)"
            except ValueError:
                dl_dt = None
        if dl_dt and dl_dt < now:
            continue

        g_info = GAME_INFO.get(game, GAME_INFO["genshin"])
        reward = str(entry.get("reward") or f"{g_info['currency']}／虛寶").strip()
        note = str(entry.get("note") or "").strip()
        is_mutual = bool(entry.get("mutually_exclusive", False))
        mutual_suffix = "（擇一使用）" if is_mutual else ""
        label_prefix = str(entry.get("title") or f"{g_info['zh_name']} 前瞻序號").strip()

        for c_raw in codes:
            code = str(c_raw or "").strip()
            if not code:
                continue
            card = {
                "id": f"game-redeem-manual-{game}-{code.lower()}",
                "title": f"{label_prefix}｜{reward}{mutual_suffix}",
                "category": "game_redeem",
                "original_price": None,
                "deal_price": "免費序號",
                "code": code,
                "url": build_official_redeem_url(game, code),
                "expire_text": dl_txt,
                "source_note": (
                    f"{note + '｜' if note else ''}站長前瞻速報，自動組官方兌換連結。"
                    f"{'（⚠️ 擇一使用／互斥）' if is_mutual else ''}"
                ),
                "source_platform": "站長前瞻速報",
                "pinned": False,
                "image": None,
                "filter_pass": f"官方兌換頁直達 · 人工前瞻速報{' · 擇一使用' if is_mutual else ''}",
                "direct_claim": True,
                "action_type": "copy_and_open",
                "published_at": now.strftime("%Y-%m-%d"),
                "checked_at": checked_at,
            }
            if dl_dt:
                card["expires_at"] = dl_dt.strftime("%Y-%m-%d")
            out.append(card)
    return out


def fetch_mihoyo_ptt_and_manual() -> list[dict]:
    """整合人工前瞻 3 組序號（優先）＋ PTT miHoYo 序號情報。"""
    manual = load_manual_mihoyo_codes()
    ptt = fetch_ptt_mihoyo_codes()
    return manual + ptt


if __name__ == "__main__":
    items = fetch_mihoyo_ptt_and_manual()
    print(f"PTT+manual items: {len(items)}")
    for it in items:
        print(f"  {it['id']} | code={it.get('code')} | exp={it.get('expire_text')} | {it['title']} | {it['url']}")
    baha = fetch_bahamut_mihoyo_titles()
    print(f"Bahamut title items: {len(baha)}")
    for it in baha:
        print(f"  {it['id']} | {it['title']} | {it['url']}")
