#!/usr/bin/env python3
"""Batch importer for curated Shopee affiliate product short links (e.g., Q哥 bestsellers).

Legal & honesty boundaries:
- Never bypasses login/CAPTCHA or scrapes Shopee private APIs.
- Resolves each short link once (no-redirect HTTP 301) to extract shop_id/item_id and confirm
  affiliate tracking params exist WITHOUT persisting or printing the raw affiliate ID.
- Performs one polite GET to read public <title> / og:title / og:image / price meta if exposed;
  if Shopee returns an empty SPA shell, honestly marks title/price as unavailable (never fabricates).

Usage:
  python3 scripts/add_shopee_picks.py --shop "Q哥" https://s.shopee.tw/xxx "https://s.shopee.tw/yyy|商品名稱|NT$299"
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PICKS_PATH = ROOT / "data" / "shopee_picks.json"
TPE_TZ = timezone(timedelta(hours=8))
UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _resolve_short_link(short_url: str) -> dict:
    opener = urllib.request.build_opener(_NoRedirect)
    req = urllib.request.Request(
        short_url,
        headers={"User-Agent": UA, "Accept-Language": "zh-TW,zh;q=0.9"},
    )
    shop_id = None
    item_id = None
    final_url = short_url
    http_code = 0
    aff_tracked = False
    try:
        resp = opener.open(req, timeout=12)
        http_code = resp.status
        final_url = resp.geturl()
    except urllib.error.HTTPError as exc:
        http_code = exc.code
        loc = exc.headers.get("Location") or ""
        if loc:
            final_url = urllib.parse.urljoin(short_url, loc)
            parsed = urllib.parse.urlparse(final_url)
            aff_tracked = "mmp_pid=" in parsed.query and "utm_medium=affiliates" in parsed.query
            m = re.search(r"/(?:opaanlp|product)/(\d+)/(\d+)", parsed.path)
            if m:
                shop_id, item_id = m.group(1), m.group(2)

    # Single polite GET to inspect any publicly exposed OG/title/price metadata
    pub_title = None
    pub_image = None
    pub_price = None
    if http_code in (200, 301, 302) and final_url:
        try:
            r2 = urllib.request.urlopen(
                urllib.request.Request(
                    final_url,
                    headers={"User-Agent": UA, "Accept-Language": "zh-TW,zh;q=0.9"},
                ),
                timeout=12,
            )
            body = r2.read(120000).decode("utf-8", errors="ignore")
            mt = re.search(r'<meta[^>]+property=["\']og:title["\'][^>]+content=["\']([^"\']+)["\']', body, re.I)
            if not mt:
                mt = re.search(r"<title[^>]*>([^<]+)</title>", body, re.I)
            if mt:
                cand = mt.group(1).strip()
                if cand and cand.lower() not in {"shopee", "蝦皮購物"}:
                    pub_title = cand
            mi = re.search(r'<meta[^>]+property=["\']og:image["\'][^>]+content=["\']([^"\']+)["\']', body, re.I)
            if mi and mi.group(1).strip().startswith("http"):
                pub_image = mi.group(1).strip()
            mp = re.search(r'product:price:amount["\'][^>]+content=["\']([^"\']+)["\']', body, re.I)
            if mp and mp.group(1).strip():
                pub_price = mp.group(1).strip()
        except Exception:
            pass

    return {
        "http_code": http_code,
        "shop_id": shop_id,
        "item_id": item_id,
        "aff_tracked": aff_tracked,
        "pub_title": pub_title,
        "pub_image": pub_image,
        "pub_price": pub_price,
    }


def _parse_entry(raw: str) -> tuple[str, str | None, str | None]:
    parts = [p.strip() for p in raw.split("|")]
    url = parts[0]
    title = parts[1] if len(parts) >= 2 and parts[1] else None
    price = parts[2] if len(parts) >= 3 and parts[2] else None
    return url, title, price


def _load_store() -> dict:
    if PICKS_PATH.exists():
        try:
            data = json.loads(PICKS_PATH.read_text(encoding="utf-8"))
            if isinstance(data, dict) and isinstance(data.get("items"), list):
                return data
        except Exception:
            pass
    return {
        "note": "站長精選蝦皮分潤暢銷商品清單（不含原始 affiliate_id，短鏈已含官方分潤跳轉；查無免登入公開品名／價格者誠實留空，可隨時補填 title 與 deal_price）。",
        "items": [],
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="Batch add Shopee affiliate short links to data/shopee_picks.json")
    ap.add_argument("--shop", default="Q哥", help="賣場顯示名稱（預設：Q哥）")
    ap.add_argument("entries", nargs="+", help="短鏈 URL 或 'URL|品名|價格'")
    args = ap.parse_args()

    store = _load_store()
    existing = store["items"]
    now_iso = datetime.now(TPE_TZ).isoformat(timespec="seconds")

    by_key: dict[str, dict] = {}
    for row in existing:
        key = f"{row.get('shop_id')}:{row.get('item_id')}" if row.get("shop_id") and row.get("item_id") else str(row.get("short_url"))
        by_key[key] = row

    added = 0
    updated = 0
    for idx, raw in enumerate(args.entries):
        if idx > 0:
            time.sleep(0.5)
        url, manual_title, manual_price = _parse_entry(raw)
        if not url.startswith("http"):
            print(f"[skip] 無效網址：{url}", file=sys.stderr)
            continue
        info = _resolve_short_link(url)
        if info["http_code"] not in (200, 301, 302):
            print(f"[warn] {url} HTTP {info['http_code']}", file=sys.stderr)

        item_id = info["item_id"]
        shop_id = info["shop_id"]
        key = f"{shop_id}:{item_id}" if shop_id and item_id else url
        rec_id = f"shopee-pick-{item_id}" if item_id else f"shopee-pick-{hashlib.sha1(url.encode()).hexdigest()[:10]}"

        prev = by_key.get(key) or {}
        title = manual_title or prev.get("title") or info["pub_title"]
        deal_price = manual_price or prev.get("deal_price") or info["pub_price"]
        image = prev.get("image") or info["pub_image"]
        meta_status = (
            "已取得品名與價格" if (title and deal_price)
            else ("部分欄位已填入" if (title or deal_price) else "蝦皮未公開免登入品名與即時價")
        )

        record = {
            "id": rec_id,
            "shop": args.shop,
            "shop_id": shop_id,
            "item_id": item_id,
            "short_url": url,
            "title": title,
            "deal_price": deal_price,
            "original_price": prev.get("original_price"),
            "image": image,
            "aff_tracked": info["aff_tracked"],
            "http_code": info["http_code"],
            "meta_status": meta_status,
            "updated_at": now_iso,
        }
        if key in by_key:
            by_key[key] = record
            updated += 1
        else:
            by_key[key] = record
            added += 1
        print(
            f"[ok] {rec_id} | HTTP {info['http_code']} | shop={shop_id} item={item_id} "
            f"| tracked={info['aff_tracked']} | title={title!r} | price={deal_price!r} | {meta_status}"
        )

    store["updated_at"] = now_iso
    store["items"] = list(by_key.values())
    PICKS_PATH.parent.mkdir(parents=True, exist_ok=True)
    PICKS_PATH.write_text(json.dumps(store, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"[done] 已寫入 {PICKS_PATH}（新增 {added}、更新 {updated}、總計 {len(store['items'])} 筆）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
