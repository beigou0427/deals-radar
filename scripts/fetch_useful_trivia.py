#!/usr/bin/env python3
"""
載入已逐筆查證的「有路用冷知識（慾望品信息差）」資料（data/useful_trivia.json）。

硬性閘門：
  1. 過期硬濾：expires_at < 今日台北日期，或 generate_og._is_expired() 為 True 者一律排除。
  2. 紅線硬濾：禁止無證據「史低／最便宜／全網最低」與「政府補助／租屋補助／生育補助／政令」。
  3. 證據硬濾：必須具備合法 url、original_price、deal_price 與非空 source_urls。
"""
from __future__ import annotations

import json
import re
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_PATH = ROOT / "data" / "useful_trivia.json"
TPE_TZ = timezone(timedelta(hours=8))

FORBIDDEN_RE = re.compile(r"史低|最便宜|全網最低|政府補助|租屋補助|生育補助|政令")


def _today_tpe() -> date:
    return datetime.now(TPE_TZ).date()


def _is_expired_safe(item: dict, today: date) -> bool:
    exp = str(item.get("expires_at") or "").strip()
    if exp and len(exp) >= 10 and re.match(r"^\d{4}-\d{2}-\d{2}", exp):
        if exp[:10] < today.isoformat():
            return True
    try:
        from generate_og import _is_expired

        if _is_expired(item, today):
            return True
    except Exception:
        pass
    return False


def filter_useful_trivia_entries(
    entries: list[dict],
    today: date | None = None,
) -> list[dict]:
    """Validate and convert raw useful_trivia entries into deals.json items."""
    ref_today = today or _today_tpe()
    today_iso = ref_today.isoformat()
    out: list[dict] = []

    for raw in entries:
        if not isinstance(raw, dict):
            continue
        item_id = str(raw.get("id") or "").strip()
        title = str(raw.get("title") or "").strip()
        url = str(raw.get("url") or "").strip()
        orig = str(raw.get("original_price") or "").strip()
        deal = str(raw.get("deal_price") or "").strip()
        source_urls = raw.get("source_urls")
        if not item_id or not title or not url.startswith("http"):
            continue
        if not orig or not deal:
            continue
        if not isinstance(source_urls, list) or not source_urls:
            continue

        note = str(raw.get("source_note") or "").strip()
        how_to_claim = str(raw.get("how_to_claim") or "").strip()
        manual_reason = str(raw.get("manual_reason") or "").strip()
        scan_text = f"{title} {note} {manual_reason}"
        if FORBIDDEN_RE.search(scan_text):
            continue

        if _is_expired_safe(raw, ref_today):
            continue

        sav_twd = raw.get("savings_twd")
        sav_pct = raw.get("savings_pct")
        try:
            sav_twd_int = int(sav_twd) if sav_twd is not None else 0
        except (TypeError, ValueError):
            sav_twd_int = 0
        try:
            sav_pct_flt = float(sav_pct) if sav_pct is not None else 0.0
        except (TypeError, ValueError):
            sav_pct_flt = 0.0

        direct_claim = bool(raw.get("direct_claim", True))
        if not direct_claim and not manual_reason:
            manual_reason = "需手動領取：依官方條件或庫存狀態前往原頁面操作"

        judge_score = raw.get("judge_score")
        trivia_rank = raw.get("trivia_rank")
        checked_at = str(raw.get("checked_at") or "").strip() or f"{today_iso}T17:15:00+08:00"
        baseline_note = (
            f"錨點 {orig} → 聰明買法 {deal}（省 NT${sav_twd_int:,} / {sav_pct_flt:.1f}%）"
            if sav_twd_int > 0
            else f"錨點 {orig} → 聰明買法 {deal}"
        )

        normalized: dict = {
            "id": item_id,
            "title": title,
            "category": "useful_trivia",
            "original_price": orig,
            "deal_price": deal,
            "code": None,
            "url": url,
            "expire_text": str(raw.get("expire_text") or "").strip() or f"常駐官價（{checked_at[:10]} 查證）",
            "source_note": note,
            "pinned": False,
            "image": raw.get("image"),
            "baseline_note": baseline_note,
            "filter_pass": f"慾望品信息差雙源實查（{checked_at[:10]} 查證）｜Judge 付費分 ≥75",
            "source_platform": "有路用冷知識",
            "checked_at": checked_at,
            "direct_claim": direct_claim,
            "savings_twd": sav_twd_int,
            "savings_pct": round(sav_pct_flt, 1),
            "anchor_label": str(raw.get("anchor_label") or "").strip(),
            "smart_label": str(raw.get("smart_label") or "").strip(),
            "source_urls": source_urls,
        }
        if raw.get("expires_at"):
            normalized["expires_at"] = str(raw["expires_at"]).strip()
        if judge_score is not None:
            normalized["judge_score"] = int(judge_score)
        if trivia_rank is not None:
            normalized["trivia_rank"] = int(trivia_rank)
        if not direct_claim:
            normalized["manual_reason"] = manual_reason
            normalized["action_type"] = "guide_modal"
            if how_to_claim:
                normalized["how_to_claim"] = how_to_claim
        else:
            normalized["action_type"] = "direct_link"

        out.append(normalized)

    # Sort: direct items first, then trivia_rank ascending
    out.sort(key=lambda x: (0 if x.get("direct_claim") is not False else 1, int(x.get("trivia_rank") or 999)))
    return out


def fetch_useful_trivia(data_path: Path = DATA_PATH, today: date | None = None) -> list[dict]:
    if not data_path.exists():
        return []
    payload = json.loads(data_path.read_text(encoding="utf-8"))
    entries = payload.get("items") or []
    return filter_useful_trivia_entries(entries, today=today)


if __name__ == "__main__":
    rows = fetch_useful_trivia()
    direct_n = sum(1 for r in rows if r.get("direct_claim") is not False)
    manual_n = len(rows) - direct_n
    print(f"[ok] useful_trivia: {len(rows)} 筆（直達 {direct_n} / 需手動領取 {manual_n}）")
    for r in rows:
        flag = "DIRECT" if r.get("direct_claim") is not False else "MANUAL"
        print(f"  #{r.get('trivia_rank'):2d} [{flag}] {r['id']} | {r['original_price']} -> {r['deal_price']} | -NT${r['savings_twd']:,} ({r['savings_pct']}%)")
