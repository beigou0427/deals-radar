#!/usr/bin/env python3
"""Generate daily single-killer, first-person discovery OG image (1200x630)
and update index.html meta tags.

Zero extra Python dependencies (uses stdlib + headless Chrome/Chromium).
Strict rules:
  - Strictly excludes expired items (expires_at, expire_text, M/D or M/D-M/D in title, stale 今天/今日).
  - Strictly excludes game/grant/auction/student/dev_tool/course/ebook/non-direct items.
  - Zero fabricated discounts, deadlines, or social proof counts.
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


def _resolve_mmdd_near(mo: int, dy: int, today: date, *, min_delta: int = -60, max_delta: int = 60) -> date | None:
    """Resolve M/D to the nearest plausible year around `today` (supports past & upcoming rollover)."""
    for yr in (today.year, today.year - 1, today.year + 1):
        try:
            cand = date(yr, mo, dy)
        except ValueError:
            continue
        delta = (cand - today).days
        if min_delta <= delta <= max_delta:
            return cand
    return None


def _parse_mmdd_in_title(title: str, today: date) -> date | None:
    """Parse explicit M/D-M/D range (end date) or single M/D date in title (including recently expired dates!)."""
    s = str(title or "")
    # 1) Range: e.g. 12/20-12/22, 12/20~12/25, 12/20～12/22
    m_rng = re.search(
        r"(?<!\d)(\d{1,2})/(\d{1,2})\s*[-~～–—]\s*(?:(\d{1,2})/)?(\d{1,2})(?!\d)",
        s,
    )
    if m_rng:
        end_mo = int(m_rng.group(3)) if m_rng.group(3) else int(m_rng.group(1))
        end_dy = int(m_rng.group(4))
        return _resolve_mmdd_near(end_mo, end_dy, today, min_delta=-60, max_delta=90)

    # 2) Single explicit date: e.g. [情報] 星巴克 12/22買一送一
    m = re.search(r"(?<!\d)(\d{1,2})/(\d{1,2})(?!\d)", s)
    if not m:
        return None
    mo, dy = int(m.group(1)), int(m.group(2))
    return _resolve_mmdd_near(mo, dy, today, min_delta=-60, max_delta=45)


def _extract_post_date(it: dict, today: date) -> date | None:
    pub = _parse_iso_date(it.get("published_at") or "")
    if pub is not None:
        return pub
    m_ptt = re.search(r"PTT 情報日期[：:]\s*(\d{1,2})/(\d{1,2})", str(it.get("expire_text") or ""))
    if m_ptt:
        return _resolve_mmdd_near(int(m_ptt.group(1)), int(m_ptt.group(2)), today, min_delta=-90, max_delta=2)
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
    # Copyable coupon codes (Uber Eats / foodpanda / foodomo) are valid Tier-1 OG deals
    # even when direct_claim=False (since redemption happens inside the app checkout).
    if is_sticker or has_code:
        return True
    if it.get("direct_claim") is False:
        return False
    if cat == "price_compare":
        # Only verified Shopee short-link real-price cards may enter OG
        url = str(it.get("url") or "")
        return (
            "s.shopee.tw/" in url
            and "an_redir" not in url
            and isinstance(it.get("shopee_price_min"), (int, float))
            and float(it.get("shopee_price_min")) > 0
        )
    return cat in {"fastfood", "eat_drink", "coupon", "info_gap"}


def _deadline_info(it: dict, today: date) -> tuple[date | None, int, str, str]:
    """Return (deadline_date, sort_days_left, stamp_text, tone)."""
    dl = _parse_iso_date(it.get("expires_at") or "")
    if dl is None:
        exp_text = str(it.get("expire_text") or "")
        if any(k in exp_text for k in ("截止", "截標", "有效至", "期限")):
            dl = _parse_iso_date(exp_text)
    if dl is None:
        dl = _parse_mmdd_in_title(str(it.get("title") or ""), today)

    if dl is not None:
        days_left = (dl - today).days
        mmdd = dl.strftime("%m/%d")
        if days_left < 0:
            return dl, days_left, f"已過期 {mmdd}", "expired"
        if days_left == 0:
            return dl, 0, "今天截止!", "urgent"
        if days_left == 1:
            return dl, 1, "明天截止!", "urgent"
        return dl, days_left, f"{mmdd} 截止", "soon"

    # Relative "今天 / 今日" in title from a strictly older post date → treat as expired yesterday
    title = str(it.get("title") or "")
    if re.search(r"今天|今日|今晚|限今日", title):
        post_d = _extract_post_date(it, today)
        if post_d is not None and post_d < today:
            return post_d, (post_d - today).days, f"已過期 {post_d.strftime('%m/%d')}", "expired"

    return None, 999, "隨時結束", "neutral"


def _is_expired(it: dict, today: date) -> bool:
    dl, days_left, _, tone = _deadline_info(it, today)
    if tone == "expired":
        return True
    if dl is not None and days_left < 0:
        return True
    return False


def _push_score(it: dict) -> int:
    dp = str(it.get("deal_price") or "")
    if "爆" in dp:
        return 100
    m = re.search(r"(\d+)\s*推", dp)
    return int(m.group(1)) if m else 0


def _extract_killer_parts(it: dict) -> dict[str, str]:
    """Build honest, human-spoken (brand_line, big_hook, detail_line, hook_kind) from a real deal."""
    cid = str(it.get("id") or "")
    cat = str(it.get("category") or "")
    raw = re.sub(r"^\[[^\]]+\]\s*", "", str(it.get("title") or "")).strip()
    dp = str(it.get("deal_price") or "").strip()
    code = str(it.get("code") or "").strip()

    # 1) Verified Shopee real-discount compare card
    if cat == "price_compare" and isinstance(it.get("shopee_price_min"), (int, float)):
        pmin = int(round(float(it["shopee_price_min"])))
        pmax = int(round(float(it.get("shopee_price_max") or pmin)))
        comps = it.get("competitors") or []
        comp_min = int(round(float(comps[0]["price"]))) if comps and comps[0].get("price") else 0
        brand = re.sub(r"^【[^】]+】\s*", "", raw).strip()
        if len(brand) > 16:
            brand = brand[:15].rstrip() + "…"
        if comp_min > pmin:
            fold = f"{(pmin / comp_min) * 10:.1f}".rstrip("0").rstrip(".")
            saved = comp_min - pmin
            hook = f"{fold} 折" if pmin == pmax else f"${pmin} 起"
            detail = f"對照 PChome ${comp_min:,}，現省 ${saved:,}（蝦皮直達）"
            return {"brand": brand, "prefix": "直接", "hook": hook, "detail": detail, "short_name": f"{brand} {hook}", "has_strong_hook": True}
        return {"brand": brand, "prefix": "特價", "hook": f"${pmin}", "detail": "點進蝦皮確認規格與即時庫存", "short_name": f"{brand} ${pmin}", "has_strong_hook": False}

    # 2) Official LINE free sticker
    if cid.startswith("sticker-line-"):
        name = re.sub(r"^LINE\s*免費貼圖\s*[｜|]\s*", "", raw).strip()
        return {
            "brand": f"LINE 貼圖｜{name[:12]}",
            "prefix": "",
            "hook": "免費領",
            "detail": "官方加好友直接下載，不用花錢",
            "short_name": f"{name[:8]}免費貼圖",
            "has_strong_hook": False,
        }

    # 3) Platform coupon with real code (e.g. Uber Eats 5 折 / foodpanda 吉野家免費自取)
    if "｜" in raw:
        left, right = [p.strip() for p in raw.split("｜", 1)]
        left_clean = left.replace("×", " ").replace("  ", " ").strip()
        # Condense right side condition nicely
        cond = re.sub(r"｜.*$", "", right).strip()
        cond = re.sub(r"最高折抵", "最高折", cond)
        cond = re.sub(r"享\s*\d+(?:\.\d+)?\s*折\s*", "", cond)
        cond = re.sub(r"限用\s*\d+\s*次", "", cond).strip(" ｜·,，")
        if len(cond) > 20:
            cond = cond[:19].rstrip() + "…"
        if code:
            if dp == "免費自取":
                hook, prefix, strong = "免費自取", "", True
            elif re.search(r"^\d+(?:\.\d+)?\s*折$", dp):
                hook, prefix, strong = dp, "直接", (float(re.search(r"\d+(?:\.\d+)?", dp).group(0)) <= 6.8)
            else:
                hook, prefix, strong = (dp.replace("NT$", "$") or "現折"), "", ("折" in dp or "免費" in dp)
            detail_parts = []
            if cond and cond != hook:
                detail_parts.append(cond)
            detail_parts.append(f"結帳輸碼「{code}」")
            return {
                "brand": left_clean[:18],
                "prefix": prefix,
                "hook": hook,
                "detail": " · ".join(detail_parts),
                "short_name": f"{left_clean} {hook}",
                "has_strong_hook": strong,
            }

    # 4) Generic PTT / info_gap deal
    clean_name = re.sub(r"\s+", " ", raw).strip()
    m_pct = re.search(r"(\d+(?:\.\d+)?\s*折)", clean_name)
    if "買一送一" in clean_name:
        hook, prefix, strong = "買一送一", "", True
        brand = clean_name.replace("買一送一", "").strip()
    elif "半價" in clean_name:
        hook, prefix, strong = "半價", "直接", True
        brand = clean_name.replace("半價", "").strip()
    elif m_pct:
        hook, prefix, strong = m_pct.group(1), "直接", True
        brand = clean_name.replace(m_pct.group(1), "").strip()
    else:
        hook, prefix, strong = (dp.replace("NT$", "$") if dp and "推" not in dp else "限時省"), "", False
        brand = clean_name
    brand = re.sub(r"[\(（][^\)）]*$", "", brand).strip()
    brand = brand[:18].rstrip() or "今日撿漏"
    detail = f"結帳輸碼「{code}」" if code else "點進去直接看條件與原文"
    return {"brand": brand, "prefix": prefix, "hook": hook, "detail": detail, "short_name": f"{brand} {hook}", "has_strong_hook": strong}


def pick_og_killer(items: list[dict], today: date) -> tuple[dict, int]:
    """Select the single strongest, non-expired, real general-audience deal for today's OG."""
    active_featured = [
        it for it in items
        if _is_featured_tier1(it) and not _is_expired(it, today)
    ]
    if not active_featured:
        raise RuntimeError("No active non-expired Tier-1 deals available for OG generation")

    scored: list[tuple[int, int, int, dict, dict]] = []
    for it in active_featured:
        dl, days_left, stamp_txt, tone = _deadline_info(it, today)
        parts = _extract_killer_parts(it)
        push = _push_score(it)
        has_code = bool(str(it.get("code") or "").strip())
        dp = str(it.get("deal_price") or "")
        score = 0

        # Deadline urgency (strictly real deadlines only)
        if days_left == 0:
            score += 60
        elif days_left == 1:
            score += 35
        elif 2 <= days_left <= 7:
            score += 15

        # Strong verifiable discount/value hook
        if parts["has_strong_hook"]:
            score += 45
        if has_code:
            score += 25
        if push >= 30:
            score += 20
        elif push >= 15:
            score += 10
        if dp in {"官方活動頁", "蝦皮即時比價", "官方券專區"}:
            score -= 30

        scored.append((score, -days_left, push, it, {
            "id": str(it.get("id") or ""),
            "category": str(it.get("category") or ""),
            "raw_title": str(it.get("title") or ""),
            "code": str(it.get("code") or "").strip(),
            "url": str(it.get("url") or ""),
            "deadline": dl,
            "days_left": days_left,
            "stamp_text": stamp_txt,
            "urgency_tone": tone,
            "push_score": push,
            **parts,
        }))

    scored.sort(key=lambda x: (x[0], x[1], x[2]), reverse=True)
    return scored[0][4], len(active_featured)


def build_og_html(killer: dict, featured_count: int, today: date) -> str:
    mmdd_today = today.strftime("%m/%d")
    is_urgent = killer["days_left"] <= 1
    push_html = (
        f'<div style="margin-top:16px;font-size:24px;font-weight:800;color:#57534E;text-align:center;">'
        f'PTT 省錢板 {killer["push_score"]} 推</div>'
        if killer["push_score"] >= 15
        else ""
    )
    prefix_html = (
        f'<span style="margin-right:12px;">{html.escape(killer["prefix"])}</span>'
        if killer.get("prefix")
        else ""
    )
    hook_len = len(killer["hook"])
    hook_size = "108px" if hook_len <= 4 else ("84px" if hook_len <= 6 else "68px")
    brand_len = len(killer["brand"])
    brand_size = "64px" if brand_len <= 10 else ("52px" if brand_len <= 14 else "44px")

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
    font-family: "PingFang TC", "Hiragino Sans", "Noto Sans CJK TC", "Microsoft JhengHei", sans-serif;
  }}
  .canvas {{
    position: relative;
    width: {OG_WIDTH}px;
    height: {OG_HEIGHT}px;
    padding: 46px 72px 44px 86px;
    display: flex;
    flex-direction: column;
    justify-content: space-between;
    background-color: #FAF6EC;
    background-image:
      repeating-linear-gradient(
        to bottom,
        transparent 0px,
        transparent 62px,
        rgba(214, 204, 180, 0.55) 62px,
        rgba(214, 204, 180, 0.55) 63px
      );
  }}
  .edge {{
    position: absolute;
    top: 0;
    bottom: 0;
    left: 44px;
    width: 3px;
    background: rgba(185, 28, 28, 0.25);
  }}
  .hl {{
    position: relative;
    display: inline-block;
    z-index: 1;
    padding: 0 10px;
  }}
  .hl::before {{
    content: "";
    position: absolute;
    left: -6px;
    right: -6px;
    bottom: 6px;
    height: 44px;
    background: rgba(253, 224, 71, 0.78);
    transform: rotate(-1.2deg);
    z-index: -1;
    border-radius: 6px;
  }}
</style>
</head>
<body>
  <div class="canvas">
    <div class="edge"></div>

    <!-- Eyebrow: first-person discovery -->
    <div style="display:flex;align-items:baseline;justify-content:space-between;">
      <div style="font-size:28px;font-weight:900;color:#B91C1C;letter-spacing:0.03em;transform:rotate(-0.6deg);">
        {html.escape(mmdd_today)} 剛挖到這個
      </div>
      <div style="font-size:22px;font-weight:700;color:#78716C;">
        deals.mintung.com
      </div>
    </div>

    <!-- Single-killer center focus -->
    <div style="display:flex;align-items:center;justify-content:space-between;gap:40px;margin:8px 0;">
      <div style="min-width:0;flex:1;">
        <div style="font-size:{brand_size};line-height:1.15;font-weight:900;color:#1C1917;letter-spacing:-0.02em;word-break:break-word;">
          {html.escape(killer["brand"])}
        </div>
        <div style="margin-top:6px;font-size:{hook_size};line-height:1.08;font-weight:900;color:#1C1917;letter-spacing:-0.025em;white-space:nowrap;">
          {prefix_html}<span class="hl">{html.escape(killer["hook"])}</span>
        </div>
        <div style="margin-top:26px;font-size:32px;line-height:1.3;font-weight:800;color:#44403C;">
          {html.escape(killer["detail"])}
        </div>
      </div>

      <!-- Hand-drawn red marker stamp (strictly real deadline; real PTT push only if present) -->
      <div style="flex-shrink:0;width:270px;display:flex;flex-direction:column;align-items:center;transform:rotate(-3.2deg);">
        <div style="position:relative;width:262px;height:132px;display:flex;align-items:center;justify-content:center;">
          <svg viewBox="0 0 266 136" width="262" height="132" style="position:absolute;inset:0;overflow:visible;">
            <path d="M 22 66 C 16 18, 178 6, 240 48 C 266 68, 248 122, 136 126 C 42 128, 6 98, 28 48 C 42 22, 118 14, 184 24"
                  fill="none" stroke="#B91C1C" stroke-width="{'5.4' if is_urgent else '4.2'}"
                  stroke-linecap="round" stroke-linejoin="round" opacity="0.95"/>
          </svg>
          <span style="position:relative;font-size:40px;font-weight:900;color:#B91C1C;letter-spacing:0.01em;white-space:nowrap;">
            {html.escape(killer["stamp_text"])}
          </span>
        </div>
        {push_html}
      </div>
    </div>

    <!-- Bottom quiet first-person nudge -->
    <div style="display:flex;align-items:center;justify-content:space-between;border-top:2px dashed rgba(120,113,108,0.28);padding-top:18px;">
      <div style="font-size:25px;font-weight:700;color:#57534E;">
        差點原價下單，其他 {max(0, featured_count - 1)} 筆還活著的優惠也一起放進站了
      </div>
      <div style="display:flex;align-items:center;gap:8px;flex-shrink:0;">
        <span style="font-size:27px;font-weight:900;color:#B91C1C;">直接去領</span>
        <svg width="40" height="22" viewBox="0 0 40 22" style="overflow:visible;">
          <path d="M 2 11 L 34 11" fill="none" stroke="#B91C1C" stroke-width="3.6" stroke-linecap="round"/>
          <path d="M 26 4 L 36 11 L 26 18" fill="none" stroke="#B91C1C" stroke-width="3.6" stroke-linecap="round" stroke-linejoin="round"/>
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


def build_meta_copy(killer: dict, featured_count: int, today: date, img_hash: str = "") -> dict[str, str]:
    ymd = today.strftime("%Y%m%d")
    stamp = killer["stamp_text"].replace("!", "")
    short_deal = f"{killer['brand']} {killer['hook']}".strip()
    og_title = f"差點原價下單！剛挖到 {short_deal}（{stamp}）"
    if len(og_title) > 58:
        og_title = f"差點買貴！{short_deal}（{stamp}）"
    if len(og_title) > 58:
        og_title = og_title[:57] + "…"

    push_part = f"（PTT {killer['push_score']} 推）" if killer["push_score"] >= 15 else ""
    og_desc = (
        f"剛差點直接原價買下去，結果挖到 {short_deal}{push_part}：{killer['detail']}（{stamp}）。"
        f"順手把今天還活著的 {featured_count} 筆一起收在撿漏吧，點開直接領。"
    )
    ver = f"{ymd}-{img_hash}" if img_hash else ymd
    img_url = f"{OG_BASE_URL}?v={ver}"

    return {
        "title": og_title,
        "description": og_desc,
        "image": img_url,
        "alt": og_title,
    }


def build_ad_reply_copy(killer: dict, featured_count: int, today: date) -> str:
    """First-person discovery self-reply copy synced with today's single killer deal (no game giveaway pitch)."""
    stamp = killer["stamp_text"].replace("!", "")
    push_line = f"（省錢板已經 {killer['push_score']} 推）" if killer["push_score"] >= 15 else ""
    return (
        f"差點直接原價下單\n\n"
        f"剛剛結帳前多看一眼，挖到 {killer['brand']} {killer['hook']}{push_line}\n"
        f"{killer['detail']}，{stamp}\n\n"
        f"我把今天還活著的 {featured_count} 筆順手收在這，過期的都拿掉了：\n"
        f"deals.mintung.com\n\n"
        f"有用的幫我按一下「有效」，失效了我直接沉底。"
    )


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
    killer, featured_count = pick_og_killer(items, today)

    og_html = build_og_html(killer, featured_count, today)
    w, h = render_png_via_chrome(og_html, og_image_path)
    img_hash = hashlib.sha256(og_image_path.read_bytes()).hexdigest()[:8]
    meta = build_meta_copy(killer, featured_count, today, img_hash=img_hash)
    ad_copy = build_ad_reply_copy(killer, featured_count, today)
    update_index_meta(index_path, meta)

    return {
        "date": today.isoformat(),
        "size": f"{w}x{h}",
        "bytes": og_image_path.stat().st_size,
        "featured_count": featured_count,
        "killer": killer,
        "meta": meta,
        "ad_copy": ad_copy,
    }


def main() -> int:
    result = generate_og_assets()
    k = result["killer"]
    print(f"[ok] OG 圖已更新：{OG_IMAGE_PATH} ({result['size']}, {result['bytes']} bytes)")
    print(f"[ok] 單一最殺：{k['id']} | {k['brand']} {k['hook']} | {k['detail']} | {k['stamp_text']}")
    print(f"[ok] og:title = {result['meta']['title']}")
    print(f"[ok] og:description = {result['meta']['description']}")
    print(f"[ok] og:image = {result['meta']['image']}")
    print("[ok] 建議自回覆文案：")
    print(result["ad_copy"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
