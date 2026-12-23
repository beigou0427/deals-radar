#!/usr/bin/env python3
"""Generate daily urgency + pain-point OG image (1200x630) and update index.html meta tags.

Zero extra Python dependencies (uses stdlib + headless Chrome/Chromium).
Reads strictly real Tier-1 general-purpose deals from public/data/deals.json.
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
OG_BASE_URL = "https://deals.mintung.com/public/og-image.png"
OG_WIDTH = 1200
OG_HEIGHT = 630

TPE_TZ = timezone(timedelta(hours=8))
EXCLUDED_CATS = {"game_code", "game_redeem", "grant", "auction", "student", "dev_tool"}


def _today_tpe() -> date:
    return datetime.now(TPE_TZ).date()


def _parse_iso_date(raw: str) -> date | None:
    m = re.search(r"(\d{4})-(\d{2})-(\d{2})", str(raw or ""))
    if not m:
        return None
    try:
        return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except ValueError:
        return None


def _parse_mmdd_in_title(title: str, today: date) -> date | None:
    """Only trust explicit MM/DD dates in title when they are today or up to 30 days ahead."""
    m = re.search(r"(?<!\d)(\d{1,2})/(\d{1,2})(?!\d)", str(title or ""))
    if not m:
        return None
    mo, dy = int(m.group(1)), int(m.group(2))
    try:
        cand = date(today.year, mo, dy)
    except ValueError:
        return None
    delta = (cand - today).days
    if delta < -180:
        try:
            cand = date(today.year + 1, mo, dy)
            delta = (cand - today).days
        except ValueError:
            return None
    if 0 <= delta <= 30:
        return cand
    return None


def _is_featured_tier1(it: dict) -> bool:
    cat = str(it.get("category") or "")
    cid = str(it.get("id") or "")
    if cat in EXCLUDED_CATS:
        return False
    if cid.startswith("course-") or cid.startswith("ebook-"):
        return False
    has_code = bool(str(it.get("code") or "").strip())
    is_sticker = cid.startswith("sticker-line-")
    is_direct = it.get("direct_claim") is not False
    if is_sticker or has_code:
        return True
    return cat in {"fastfood", "eat_drink", "coupon", "price_compare"} and is_direct


def _deadline_info(it: dict, today: date) -> tuple[date | None, int, str, str]:
    """Return (deadline_date, sort_days_left, badge_text, tone)."""
    dl = _parse_iso_date(it.get("expires_at") or "")
    if dl is None:
        exp_text = str(it.get("expire_text") or "")
        if "截止" in exp_text or "截標" in exp_text:
            dl = _parse_iso_date(exp_text)
    if dl is None:
        dl = _parse_mmdd_in_title(str(it.get("title") or ""), today)

    if dl is not None:
        days_left = (dl - today).days
        mmdd = dl.strftime("%m/%d")
        if days_left <= 0:
            return dl, 0, "今天截止", "urgent"
        if days_left == 1:
            return dl, 1, "明天截止", "urgent"
        return dl, days_left, f"剩 {days_left} 天 · {mmdd}止", "soon"

    # No explicit deadline: never invent one.
    m_ptt = re.search(r"PTT 情報日期[：:]\s*(\d{1,2}/\d{1,2})", str(it.get("expire_text") or ""))
    if m_ptt:
        return None, 999, f"限時快搶 · {m_ptt.group(1)}報", "neutral"
    return None, 999, "限時優惠", "neutral"


def _clean_title(it: dict, max_chars: int = 19) -> str:
    cid = str(it.get("id") or "")
    raw = str(it.get("title") or "").strip()
    raw = re.sub(r"^\[[^\]]+\]\s*", "", raw)
    if cid.startswith("sticker-line-"):
        raw = re.sub(r"^LINE\s*免費貼圖\s*[｜|]\s*", "", raw)
        raw = f"LINE 貼圖｜{raw}"
    elif "｜" in raw:
        left, right = raw.split("｜", 1)
        if len(left.strip()) >= 8 and cid.startswith("manual-coupon-"):
            raw = left.strip().replace("foodpanda × ", "foodpanda ").replace("Uber Eats × ", "Uber Eats ")
        else:
            raw = f"{left.strip()} {right.strip()}"
    raw = re.sub(r"\s+", " ", raw).strip()
    if len(raw) <= max_chars:
        return raw
    return raw[: max_chars - 1].rstrip() + "…"


def _value_hook(it: dict) -> tuple[str, bool]:
    """Return (concise value text, is_free_tone)."""
    cid = str(it.get("id") or "")
    title = str(it.get("title") or "")
    dp = str(it.get("deal_price") or "").strip()
    if cid.startswith("sticker-line-"):
        return "免費領", True
    if "買一送一" in title:
        return "買一送一", False
    if "1+1" in title:
        return "限時 1+1", False
    if "半價" in title:
        return "直接半價", False
    if dp and dp not in {"官方券專區"} and "推" not in dp:
        return dp.replace("NT$", "$"), ("免費" in dp or "限免" in dp)
    m_coin = re.search(r"送\s*(\d+)\s*蝦幣", title)
    if m_coin:
        return f"送 {m_coin.group(1)} 蝦幣", True
    m_gift = re.search(r"送\s*(\d+)\s*(元[^\s,，）)]*)", title)
    if m_gift:
        return f"送 ${m_gift.group(1)}", True
    m_pct = re.search(r"(\d+(?:\.\d+)?)\s*折", title)
    if m_pct:
        return f"{m_pct.group(1)} 折", False
    if dp:
        return dp.replace("🔥 ", ""), False
    return "限時省", False


def _push_score(it: dict) -> int:
    dp = str(it.get("deal_price") or "")
    if "爆" in dp:
        return 150
    m = re.search(r"(\d+)\s*推", dp)
    return int(m.group(1)) if m else 0


def pick_og_top3(items: list[dict], today: date) -> tuple[list[dict], int]:
    """Pick 3 diverse real Tier-1 deals sorted by deadline urgency."""
    featured = [it for it in items if _is_featured_tier1(it)]
    foods = [
        it for it in featured
        if not str(it.get("id") or "").startswith("sticker-line-")
        and not str(it.get("code") or "").strip()
        and str(it.get("category") or "") in {"eat_drink", "fastfood"}
    ]
    codes = [it for it in featured if str(it.get("code") or "").strip()]
    stickers = [it for it in featured if str(it.get("id") or "").startswith("sticker-line-")]

    # Exclude expired deadlines
    def _not_expired(it: dict) -> bool:
        dl, _, _, _ = _deadline_info(it, today)
        return dl is None or dl >= today

    foods = [it for it in foods if _not_expired(it)]
    codes = [it for it in codes if _not_expired(it)]
    stickers = [it for it in stickers if _not_expired(it)]

    def _enrich(it: dict, kind: str) -> dict:
        dl, days_left, badge_txt, tone = _deadline_info(it, today)
        val_txt, is_free = _value_hook(it)
        code = str(it.get("code") or "").strip()
        sub_label = {"food": "吃喝", "code": "真碼", "sticker": "貼圖"}[kind]
        return {
            "id": str(it.get("id") or ""),
            "kind": kind,
            "kind_label": sub_label,
            "title": _clean_title(it, 17 if kind == "code" else 24),
            "raw_title": str(it.get("title") or ""),
            "value": val_txt,
            "is_free": is_free,
            "code": code,
            "deadline": dl,
            "days_left": days_left,
            "urgency_text": badge_txt,
            "urgency_tone": tone,
            "push_score": _push_score(it),
        }

    picked: list[dict] = []
    seen: set[str] = set()

    # 1) Most urgent real food/saving deal (tie-break by PTT push score)
    if foods:
        foods_sorted = sorted(
            foods,
            key=lambda it: (_deadline_info(it, today)[1], -_push_score(it)),
        )
        pick = _enrich(foods_sorted[0], "food")
        picked.append(pick)
        seen.add(pick["id"])

    # 2) Nearest-expiring verified coupon code
    if codes:
        codes_sorted = sorted(codes, key=lambda it: _deadline_info(it, today)[1])
        pick = _enrich(codes_sorted[0], "code")
        picked.append(pick)
        seen.add(pick["id"])

    # 3) Nearest-expiring official LINE free sticker
    if stickers:
        stickers_sorted = sorted(stickers, key=lambda it: _deadline_info(it, today)[1])
        pick = _enrich(stickers_sorted[0], "sticker")
        picked.append(pick)
        seen.add(pick["id"])

    # Backfill if any bucket was empty
    if len(picked) < 3:
        for it in featured:
            cid = str(it.get("id") or "")
            if cid in seen or not _not_expired(it):
                continue
            kind = "sticker" if cid.startswith("sticker-line-") else ("code" if str(it.get("code") or "").strip() else "food")
            picked.append(_enrich(it, kind))
            seen.add(cid)
            if len(picked) >= 3:
                break

    picked.sort(key=lambda r: (r["days_left"], -r["push_score"]))
    return picked[:3], len(featured)


def _short_circle_deadline(r: dict) -> str:
    dl = r.get("deadline")
    days_left = r.get("days_left", 999)
    if days_left == 0:
        return "今天截止!"
    if days_left == 1:
        return "明天截止!"
    if dl is not None:
        return f"{dl.strftime('%m/%d')} 止"
    return "快點去領"


def _handwritten_line(r: dict) -> tuple[str, str]:
    """Format a real deal into natural Taiwanese spoken (main_line, sub_note)."""
    raw = str(r.get("raw_title") or r.get("title") or "").strip()
    raw_clean = re.sub(r"^\[[^\]]+\]\s*", "", raw).strip()
    kind = r.get("kind")
    val = str(r.get("value") or "").strip()
    code = str(r.get("code") or "").strip()

    if kind == "sticker":
        name = re.sub(r"^LINE\s*免費貼圖\s*[｜|]\s*", "", raw_clean).strip()
        # Keep concise on clean word boundaries so we never leave a dangling character
        if len(name) > 12:
            if " " in name:
                acc = ""
                for part in name.split():
                    cand = f"{acc} {part}".strip() if acc else part
                    if len(cand) <= 12:
                        acc = cand
                    else:
                        break
                name = acc or name[:12]
            else:
                name = name[:12]
        return f"{name} 貼圖 免費領", "LINE 官方加好友"

    if kind == "code":
        left = raw_clean.split("｜", 1)[0].strip()
        m_plat = re.match(r"^(foodpanda|Uber\s*Eats)\s*[×xX]\s*(.+)$", left, re.I)
        if m_plat:
            plat = m_plat.group(1).strip()
            brand = re.sub(r"首訂$", "", m_plat.group(2).strip()).strip()
            main = f"{brand} {val}"
            sub = f"{plat} 輸碼：{code}" if code else plat
            return main, sub
        main = f"{left[:12]} {val}".strip()
        sub = f"輸碼：{code}" if code else "結帳輸入優惠碼"
        return main, sub

    # Food / saving info
    m_date = re.search(r"(\d{1,2}/\d{1,2})", raw_clean)
    no_date = re.sub(r"\s*\d{1,2}/\d{1,2}\s*", " ", raw_clean)
    no_date = re.sub(r"\s+", " ", no_date).strip()
    if val and val in no_date:
        main = no_date
    elif val:
        main = f"{no_date[:10]} {val}"
    else:
        main = no_date[:16]
    if m_date:
        sub = f"{m_date.group(1)} 限定"
    elif r.get("push_score", 0) > 0:
        sub = f"PTT 省錢板 {r['push_score']} 推"
    else:
        sub = "趁有貨先領"
    return main, sub


def build_og_html(rows: list[dict], featured_count: int, today: date) -> str:
    mmdd_today = today.strftime("%m/%d")
    remaining = max(0, featured_count - len(rows))

    # Slightly varied organic hand-drawn SVG checkmarks and red-pen ovals
    oval_paths = [
        "M 18 44 C 14 14, 152 6, 204 34 C 228 48, 210 82, 118 82 C 36 82, 6 66, 24 34 C 34 18, 92 12, 146 18",
        "M 22 40 C 18 10, 168 8, 206 38 C 224 54, 198 84, 108 82 C 28 80, 8 62, 20 32 C 30 14, 110 10, 162 20",
        "M 16 46 C 12 16, 158 6, 202 36 C 226 52, 202 82, 112 84 C 30 84, 6 64, 22 36 C 32 16, 98 12, 154 18",
    ]
    check_paths = [
        "M 9 20 L 17 29 L 35 7",
        "M 8 22 L 18 30 L 34 8",
        "M 9 19 L 16 28 L 35 6",
    ]
    rotations = ["-2.6deg", "2.1deg", "-1.9deg"]
    item_tilts = ["-0.4deg", "0.35deg", "-0.3deg"]

    items_html = []
    for idx, r in enumerate(rows):
        main_line, sub_note = _handwritten_line(r)
        circle_txt = _short_circle_deadline(r)
        rot = rotations[idx % len(rotations)]
        tilt = item_tilts[idx % len(item_tilts)]
        oval = oval_paths[idx % len(oval_paths)]
        chk = check_paths[idx % len(check_paths)]
        is_urgent = r["days_left"] <= 1
        sub_color = "#C92A2A" if r["code"] else "#6B6257"

        items_html.append(f"""
        <div style="display:flex;align-items:center;justify-content:space-between;gap:22px;
                    transform:rotate({tilt});padding:6px 0;">
          <div style="display:flex;align-items:flex-start;gap:20px;min-width:0;flex:1;">
            <!-- Hand-drawn square checkbox + red pen check -->
            <svg width="42" height="42" viewBox="0 0 42 42" style="flex-shrink:0;margin-top:4px;overflow:visible;">
              <path d="M 5 8 C 12 6, 26 7, 33 8 C 35 16, 34 27, 32 34 C 24 36, 13 35, 6 34 C 4 25, 5 16, 5 8 Z"
                    fill="none" stroke="#221F1C" stroke-width="2.8" stroke-linecap="round" stroke-linejoin="round"/>
              <path d="{chk}" fill="none" stroke="#C92A2A" stroke-width="4.4" stroke-linecap="round" stroke-linejoin="round"/>
            </svg>
            <div style="min-width:0;flex:1;">
              <div style="font-size:38px;line-height:1.18;font-weight:800;color:#221F1C;
                          letter-spacing:-0.015em;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">
                {html.escape(main_line)}
              </div>
              <div style="margin-top:5px;font-size:23px;line-height:1.2;font-weight:600;color:{sub_color};
                          letter-spacing:0.01em;">
                {html.escape(sub_note)}
              </div>
            </div>
          </div>

          <!-- Hand-drawn imperfect red marker oval circling the deadline -->
          <div style="position:relative;flex-shrink:0;width:222px;height:90px;display:flex;
                      align-items:center;justify-content:center;transform:rotate({rot});">
            <svg viewBox="0 0 226 92" width="222" height="90" style="position:absolute;inset:0;overflow:visible;">
              <path d="{oval}" fill="none" stroke="#C92A2A" stroke-width="{ '4.2' if is_urgent else '3.4' }"
                    stroke-linecap="round" stroke-linejoin="round" opacity="{ '0.96' if is_urgent else '0.88' }"/>
            </svg>
            <span style="position:relative;font-size:28px;font-weight:900;color:#C92A2A;
                         letter-spacing:0.01em;white-space:nowrap;">{html.escape(circle_txt)}</span>
          </div>
        </div>""")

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
    background: #FAF6EC;
    font-family: "Hiragino Maru Gothic ProN", "Yuanti TC", "PingFang TC", "Noto Sans CJK TC", "Microsoft JhengHei", sans-serif;
  }}
  .paper {{
    position: relative;
    width: {OG_WIDTH}px;
    height: {OG_HEIGHT}px;
    padding: 36px 68px 34px 108px;
    display: flex;
    flex-direction: column;
    justify-content: space-between;
    background-color: #FAF6EC;
    background-image:
      repeating-linear-gradient(
        to bottom,
        transparent 0px,
        transparent 55px,
        #E4DBC6 55px,
        #E4DBC6 56px
      );
  }}
  .margin-line {{
    position: absolute;
    top: 0;
    bottom: 0;
    left: 78px;
    width: 2px;
    background: rgba(201, 42, 42, 0.24);
  }}
  .holes {{
    position: absolute;
    top: 0;
    bottom: 0;
    left: 26px;
    display: flex;
    flex-direction: column;
    justify-content: space-around;
    padding: 46px 0;
  }}
  .hole {{
    width: 24px;
    height: 24px;
    border-radius: 50%;
    background: #EDE6D6;
    border: 1.5px solid #D7CEB8;
  }}
  .hl {{
    position: relative;
    display: inline-block;
    z-index: 1;
    padding: 0 6px;
  }}
  .hl::before {{
    content: "";
    position: absolute;
    left: -2px;
    right: -2px;
    bottom: 4px;
    height: 26px;
    background: rgba(253, 224, 71, 0.62);
    transform: rotate(-0.8deg);
    z-index: -1;
    border-radius: 4px;
  }}
</style>
</head>
<body>
  <div class="paper">
    <div class="holes">
      <div class="hole"></div>
      <div class="hole"></div>
      <div class="hole"></div>
    </div>
    <div class="margin-line"></div>

    <!-- Top handwritten note header (plain ink, zero pills) -->
    <div style="display:flex;align-items:baseline;justify-content:space-between;">
      <div style="font-size:25px;font-weight:800;color:#C92A2A;letter-spacing:0.04em;transform:rotate(-0.6deg);">
        {html.escape(mmdd_today)} 省錢小抄
      </div>
      <div style="font-size:20px;font-weight:600;color:#847A6C;">
        deals.mintung.com
      </div>
    </div>

    <!-- Spoken pain-point headline -->
    <div style="margin-top:-2px;">
      <h1 style="font-size:54px;line-height:1.18;font-weight:900;color:#221F1C;letter-spacing:-0.015em;">
        今天<span class="hl">別傻傻買原價</span>！這 3 個先領
      </h1>
    </div>

    <!-- Handwritten checklist (3 real deals, zero cards/boxes/numbers) -->
    <div style="display:flex;flex-direction:column;gap:20px;margin:4px 0;">
      {"".join(items_html)}
    </div>

    <!-- Quiet handwritten PS footnote + hand-drawn red arrow -->
    <div style="display:flex;align-items:center;justify-content:space-between;padding-top:6px;">
      <div style="font-size:22px;font-weight:600;color:#575047;">
        （還有 {remaining} 筆貼圖・優惠碼・吃喝，點開就能直接領）
      </div>
      <div style="display:flex;align-items:center;gap:8px;transform:rotate(-1deg);">
        <span style="font-size:25px;font-weight:900;color:#C92A2A;letter-spacing:0.02em;">點進去看</span>
        <svg width="46" height="22" viewBox="0 0 46 22" style="overflow:visible;">
          <path d="M 2 13 C 14 10, 28 11, 41 11" fill="none" stroke="#C92A2A" stroke-width="3.2" stroke-linecap="round"/>
          <path d="M 32 4 L 42 11 L 32 18" fill="none" stroke="#C92A2A" stroke-width="3.2" stroke-linecap="round" stroke-linejoin="round"/>
        </svg>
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

        # Try direct --screenshot first (works cleanly on Ubuntu CI & most macOS setups)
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

        out_path.parent.mkdir(parents=True, exist_ok=True)
        atomic_tmp = out_path.with_suffix(".png.tmp")
        atomic_tmp.write_bytes(tmp_png.read_bytes())
        os.replace(atomic_tmp, out_path)
        return w, h


def build_meta_copy(rows: list[dict], featured_count: int, today: date, img_hash: str = "") -> dict[str, str]:
    mmdd = today.strftime("%m/%d")
    ymd = today.strftime("%Y%m%d")

    short_parts = []
    for r in rows:
        main_line, _ = _handwritten_line(r)
        if r["kind"] == "food":
            compact = re.sub(r"\s+", "", main_line)
            dl_tag = "(今天止)" if r["days_left"] == 0 else ("(明天止)" if r["days_left"] == 1 else "")
            short_parts.append(f"{compact}{dl_tag}")
        elif r["kind"] == "code":
            short_parts.append(re.sub(r"\s+|最高\s*", "", main_line))
        else:
            short_parts.append("免費LINE貼圖")

    og_title = f"{mmdd} 別買原價！{'、'.join(short_parts[:3])}先領"
    if len(og_title) > 58:
        og_title = og_title[:57] + "…"

    desc_items = []
    for r in rows:
        main_line, sub_note = _handwritten_line(r)
        dl_txt = _short_circle_deadline(r).replace("!", "")
        if r["code"]:
            desc_items.append(f"{main_line}（{sub_note}，{dl_txt}）")
        else:
            desc_items.append(f"{main_line}（{dl_txt}）")
    og_desc = f"今天先領這 3 個免得買貴：{'、'.join(desc_items)}。共 {featured_count} 筆泛用好康點開直接拿。"
    ver = f"{ymd}-{img_hash}" if img_hash else ymd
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
) -> dict:
    data = json.loads(deals_path.read_text(encoding="utf-8"))
    items = data.get("items") or []
    today = _today_tpe()
    rows, featured_count = pick_og_top3(items, today)
    if not rows:
        raise RuntimeError("No eligible Tier-1 deals found for OG generation")

    og_html = build_og_html(rows, featured_count, today)
    w, h = render_png_via_chrome(og_html, og_image_path)
    img_hash = hashlib.sha256(og_image_path.read_bytes()).hexdigest()[:8]
    meta = build_meta_copy(rows, featured_count, today, img_hash=img_hash)
    update_index_meta(index_path, meta)

    return {
        "date": today.isoformat(),
        "size": f"{w}x{h}",
        "bytes": og_image_path.stat().st_size,
        "featured_count": featured_count,
        "top3": rows,
        "meta": meta,
    }


def main() -> int:
    result = generate_og_assets()
    print(f"[ok] OG 圖已更新：{OG_IMAGE_PATH} ({result['size']}, {result['bytes']} bytes)")
    print(f"[ok] og:title = {result['meta']['title']}")
    print(f"[ok] og:description = {result['meta']['description']}")
    print(f"[ok] og:image = {result['meta']['image']}")
    for i, r in enumerate(result["top3"], 1):
        print(f"     {i}. [{r['kind_label']}] {r['title']} | {r['value']} | {r['urgency_text']}" + (f" | code={r['code']}" if r['code'] else ""))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
