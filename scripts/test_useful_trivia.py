#!/usr/bin/env python3
"""Unit tests for useful_trivia data integrity, hard expiry, red-line filtering, and category wiring."""
from __future__ import annotations

import json
import re
import sys
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))
from fetch_useful_trivia import filter_useful_trivia_entries
from generate_og import _is_expired, _is_hero_eligible

DEALS_PATH = ROOT / "public" / "data" / "deals.json"
CATS_PATH = ROOT / "public" / "data" / "categories.json"
REQUIRED_BASE = (
    "id", "title", "category", "original_price", "deal_price",
    "code", "url", "expire_text", "source_note", "pinned", "image",
)
FORBIDDEN_RE = re.compile(r"史低|最便宜|全網最低|政府補助|租屋補助|生育補助|政令")


def run_tests() -> None:
    today = datetime.now(ZoneInfo("Asia/Taipei")).date()

    # 1) categories.json wiring and 5-radar order (dev last)
    cats_cfg = json.loads(CATS_PATH.read_text(encoding="utf-8"))
    radars = [r["id"] for r in sorted(cats_cfg["radars"], key=lambda r: r["order"])]
    assert radars == ["sticker", "freebie", "game", "bargain", "dev"], f"Unexpected radars: {radars}"
    cat_map = {c["id"]: c for c in cats_cfg["categories"]}
    assert "useful_trivia" in cat_map, "useful_trivia missing in categories.json"
    assert cat_map["useful_trivia"]["radar"] == "bargain"
    print("[PASS] 1. categories.json 含 useful_trivia 且五雷達順序不變（dev 墊底）")

    # 2) Hard expiry + forbidden word filter unit test
    base = {
        "id": "useful-trivia-test-ok",
        "trivia_rank": 1,
        "judge_score": 80,
        "title": "測試冷知識：雙源查價省 NT$1,000",
        "original_price": "NT$5,000",
        "deal_price": "NT$4,000",
        "savings_twd": 1000,
        "savings_pct": 20.0,
        "url": "https://example.com/ok",
        "expire_text": "測試至 2027-01-31",
        "expires_at": "2027-01-31",
        "source_note": "合法雙源測試",
        "source_urls": [{"label": "A", "url": "https://example.com/a"}],
    }
    expired = {**base, "id": "useful-trivia-test-exp", "expires_at": "2026-12-25"}
    bad_hist = {**base, "id": "useful-trivia-test-hist", "title": "史上史低最便宜"}
    bad_gov = {**base, "id": "useful-trivia-test-gov", "source_note": "政府補助申請"}
    manual_ok = {**base, "id": "useful-trivia-test-manual", "direct_claim": False, "manual_reason": "缺貨"}
    filtered = filter_useful_trivia_entries([manual_ok, expired, bad_hist, bad_gov, base], today=date(2026, 12, 26))
    assert [x["id"] for x in filtered] == ["useful-trivia-test-ok", "useful-trivia-test-manual"], filtered
    assert _is_expired(expired, date(2026, 12, 26)) is True
    assert _is_hero_eligible(filtered[1]) is False
    print("[PASS] 2. 過期硬濾、紅線禁用詞與非直達沉底／排除 Hero 單元測試全過")

    # 3) Live deals.json useful_trivia audit
    deals = json.loads(DEALS_PATH.read_text(encoding="utf-8"))
    items = deals.get("items") or []
    ut = [it for it in items if it.get("category") == "useful_trivia"]
    assert len(ut) == 15, f"Expected 15 useful_trivia items, got {len(ut)}"

    direct_n = 0
    manual_n = 0
    for it in ut:
        for k in REQUIRED_BASE:
            assert k in it, f"Missing base field {k} in {it['id']}"
        assert it["url"].startswith("https://"), f"Non-https url: {it['url']}"
        assert not _is_expired(it, today), f"Expired item in deals.json: {it['id']}"
        scan = f"{it['title']} {it['source_note']} {it.get('manual_reason', '')}"
        assert not FORBIDDEN_RE.search(scan), f"Forbidden phrase in {it['id']}: {scan}"
        assert isinstance(it.get("source_urls"), list) and len(it["source_urls"]) == 2
        assert it.get("savings_twd", 0) > 0 and it.get("savings_pct", 0) > 0
        assert it.get("checked_at"), f"Missing checked_at in {it['id']}"
        if it.get("direct_claim") is False:
            manual_n += 1
            assert it.get("manual_reason"), f"Missing manual_reason in {it['id']}"
            assert it.get("how_to_claim"), f"Missing how_to_claim in {it['id']}"
            assert it.get("action_type") == "guide_modal"
        else:
            direct_n += 1
            assert it.get("action_type") == "direct_link"

    assert direct_n == 12 and manual_n == 3, f"Expected 12 direct / 3 manual, got {direct_n} / {manual_n}"
    print(f"[PASS] 3. deals.json 有路用冷知識全量驗證通過（15 筆：直達 {direct_n} / 需手動領取 {manual_n}）")

    # 4) Verify Top 3 ids present
    ids = {it["id"] for it in ut}
    for req_id in ("useful-trivia-ps5-digital-jp", "useful-trivia-switch2-dom-jp", "useful-trivia-garmin-tacx-flux2"):
        assert req_id in ids, f"Missing Top3 item {req_id}"
    print("[PASS] 4. Top 3（PS5／Switch 2／Garmin Tacx）全數就緒且零過期／零禁語")
    print("\nALL USEFUL TRIVIA TESTS PASSED")


if __name__ == "__main__":
    run_tests()
