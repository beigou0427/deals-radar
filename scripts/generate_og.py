#!/usr/bin/env python3
"""Generate daily urgency + pain-point OG image (1200x630) and update index.html meta tags.

Zero extra Python dependencies (uses stdlib + headless Chrome/Chromium).
Reads strictly real Tier-1 general-purpose deals from public/data/deals.json.
"""
from __future__ import annotations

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
EXCLUDED_CATS = {"game_code", "grant", "auction", "student", "dev_tool"}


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


def build_og_html(rows: list[dict], featured_count: int, today: date) -> str:
    mmdd_today = today.strftime("%m/%d")
    has_today_deadline = any(r["days_left"] == 0 for r in rows)
    top_urg = "最快今天截止" if has_today_deadline else (
        f"最快剩 {rows[0]['days_left']} 天" if rows and rows[0]["days_left"] < 999 else "限時領完為止"
    )

    kind_styles = {
        "food": "background:#7C2D12;color:#FDBA74;border:1px solid #EA580C;",
        "code": "background:#78350F;color:#FDE68A;border:1px solid #F59E0B;",
        "sticker": "background:#064E3B;color:#6EE7B7;border:1px solid #10B981;",
    }

    cards_html = []
    for idx, r in enumerate(rows):
        border_col = "#EF4444" if r["urgency_tone"] == "urgent" else "#26334D"
        bg_col = "#1D1726" if r["urgency_tone"] == "urgent" else "#131C30"
        val_col = "#34D399" if r["is_free"] else "#FBBF24"
        if r["urgency_tone"] == "urgent":
            urg_style = "background:#DC2626;color:#FFFFFF;"
        elif r["urgency_tone"] == "soon":
            urg_style = "background:#EA580C;color:#FFFFFF;"
        else:
            urg_style = "background:#334155;color:#E2E8F0;"

        code_html = (
            f'<span style="display:inline-flex;align-items:center;padding:3px 10px;border-radius:6px;'
            f'background:rgba(251,191,36,0.16);border:1px dashed #FBBF24;color:#FDE68A;'
            f'font-size:18px;font-weight:700;margin-left:10px;white-space:nowrap;">碼：{html.escape(r["code"])}</span>'
            if r["code"] else ""
        )

        cards_html.append(f"""
        <div style="display:flex;align-items:center;justify-content:space-between;gap:20px;
                    padding:17px 24px;border-radius:18px;background:{bg_col};
                    border:2px solid {border_col};box-shadow:0 8px 24px rgba(0,0,0,0.28);">
          <div style="display:flex;align-items:center;gap:14px;min-width:0;flex:1;">
            <span style="flex-shrink:0;display:inline-flex;align-items:center;justify-content:center;
                         width:34px;height:34px;border-radius:10px;background:#0B1120;color:#94A3B8;
                         font-size:19px;font-weight:900;border:1px solid #334155;">{idx + 1}</span>
            <span style="flex-shrink:0;padding:4px 12px;border-radius:8px;font-size:18px;font-weight:800;
                         {kind_styles.get(r['kind'], kind_styles['food'])}">{html.escape(r['kind_label'])}</span>
            <div style="display:flex;align-items:center;min-width:0;flex:1;overflow:hidden;">
              <span style="color:#F8FAFC;font-size:29px;font-weight:800;letter-spacing:-0.02em;
                           white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">{html.escape(r['title'])}</span>
              {code_html}
            </div>
          </div>
          <div style="display:flex;align-items:center;gap:14px;flex-shrink:0;">
            <span style="color:{val_col};font-size:32px;font-weight:900;letter-spacing:-0.02em;white-space:nowrap;">{html.escape(r['value'])}</span>
            <span style="padding:7px 14px;border-radius:10px;font-size:19px;font-weight:900;
                         white-space:nowrap;{urg_style}">{html.escape(r['urgency_text'])}</span>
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
    background: #0B1120;
    font-family: "PingFang TC", "Noto Sans CJK TC", "Noto Sans TC", "Microsoft JhengHei", "Heiti TC", sans-serif;
  }}
  .canvas {{
    position: relative;
    width: {OG_WIDTH}px;
    height: {OG_HEIGHT}px;
    padding: 36px 44px 30px;
    display: flex;
    flex-direction: column;
    justify-content: space-between;
    background:
      radial-gradient(circle at 92% 8%, rgba(239, 68, 68, 0.28), transparent 44%),
      radial-gradient(circle at 6% 96%, rgba(249, 115, 22, 0.16), transparent 42%),
      #0B1120;
  }}
  .topbar {{
    position: absolute;
    top: 0;
    left: 0;
    right: 0;
    height: 10px;
    background: linear-gradient(90deg, #EF4444 0%, #F97316 55%, #FBBF24 100%);
  }}
</style>
</head>
<body>
  <div class="canvas">
    <div class="topbar"></div>

    <!-- Urgency status row -->
    <div style="display:flex;align-items:center;justify-content:space-between;">
      <div style="display:inline-flex;align-items:center;gap:10px;padding:7px 18px;border-radius:999px;
                  background:#DC2626;color:#FFFFFF;font-size:22px;font-weight:900;letter-spacing:0.01em;
                  box-shadow:0 4px 16px rgba(220,38,38,0.45);">
        <span>⏰ {html.escape(mmdd_today)} 今日必領</span>
        <span style="opacity:0.75;">·</span>
        <span>{html.escape(top_urg)}</span>
      </div>
      <div style="padding:6px 16px;border-radius:999px;background:rgba(255,255,255,0.06);
                  border:1px solid rgba(148,163,184,0.28);color:#CBD5E1;font-size:19px;font-weight:700;">
        deals.mintung.com
      </div>
    </div>

    <!-- Pain-point headline -->
    <div style="margin-top:8px;">
      <h1 style="font-size:56px;line-height:1.12;font-weight:900;color:#FFFFFF;letter-spacing:-0.025em;">
        還在原價買貴？<span style="color:#FBBF24;">今天這 3 筆不領就虧</span>
      </h1>
    </div>

    <!-- Top 3 real daily deals -->
    <div style="display:flex;flex-direction:column;gap:13px;margin:6px 0;">
      {"".join(cards_html)}
    </div>

    <!-- Footer CTA bar -->
    <div style="display:flex;align-items:center;justify-content:space-between;padding-top:10px;
                border-top:1px solid rgba(148,163,184,0.2);">
      <div style="font-size:21px;font-weight:700;color:#CBD5E1;">
        今日共 <span style="color:#FFFFFF;font-weight:900;">{featured_count} 筆</span> 泛用易領（貼圖・真碼・吃喝）· 點開直接領
      </div>
      <div style="padding:10px 24px;border-radius:12px;background:#EA580C;color:#FFFFFF;
                  font-size:22px;font-weight:900;letter-spacing:0.01em;
                  box-shadow:0 4px 14px rgba(234,88,12,0.45);">
        錯過就沒 · 立即領取 →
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


def build_meta_copy(rows: list[dict], featured_count: int, today: date) -> dict[str, str]:
    mmdd = today.strftime("%m/%d")
    ymd = today.strftime("%Y%m%d")

    short_parts = []
    for r in rows:
        t = re.sub(r"^LINE 貼圖｜", "免費貼圖 ", r["title"])
        t = re.sub(r"\s*\d{1,2}/\d{1,2}\s*", "", t).strip()
        if r["kind"] == "food":
            short_parts.append(f"{t[:8]}{r['value']}" if r["value"] not in t else t[:10])
        elif r["kind"] == "code":
            brand = re.sub(r"^(?:foodpanda|Uber\s*Eats)\s+", "", t).strip().split()[0]
            val_compact = r["value"].replace("最高 ", "").replace(" ", "")
            short_parts.append(f"{brand}{val_compact}")
        else:
            short_parts.append("免費LINE貼圖")

    has_today = any(r["days_left"] == 0 for r in rows)
    urgency_lead = "錯過就沒" if has_today else "限時倒數"
    og_title = f"⏰ {mmdd} 還在原價買貴？{'・'.join(short_parts[:3])}，{urgency_lead}"
    if len(og_title) > 58:
        og_title = og_title[:57] + "…"

    desc_items = []
    nums = ["①", "②", "③"]
    for i, r in enumerate(rows):
        code_part = f"（碼：{r['code']}，{r['urgency_text']}）" if r["code"] else f"（{r['urgency_text']}）"
        val_part = "" if r["value"] in r["title"] else r["value"]
        desc_items.append(f"{nums[i]}{r['title']}{val_part}{code_part}")
    og_desc = f"還在原價買貴？{mmdd} 今日必拿：{' '.join(desc_items)}。共 {featured_count} 筆泛用易領，點開直接拿！"
    img_url = f"{OG_BASE_URL}?v={ymd}"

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

    meta = build_meta_copy(rows, featured_count, today)
    og_html = build_og_html(rows, featured_count, today)
    w, h = render_png_via_chrome(og_html, og_image_path)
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
