#!/usr/bin/env python3
"""
OG 過期擋截與單一最殺挑選 fixture 測試（DISPATCH-og-fix.md 驗收用）。
"""
from __future__ import annotations

import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from generate_og import _is_expired, build_ad_reply_copy, build_meta_copy, pick_og_killer


def run_tests() -> None:
    today = date(2026, 12, 23)

    # 1) 真正卡住的那筆：[情報] 星巴克 12/22買一送一（expires_at=None）
    sbux_expired = {
        "id": "ptt-life-m-1797852472-a-1c5",
        "title": "[情報] 星巴克 12/22買一送一",
        "category": "eat_drink",
        "deal_price": "🔥 61 推",
        "expires_at": None,
        "expire_text": "PTT 情報日期：12/21",
        "direct_claim": True,
    }
    assert _is_expired(sbux_expired, today) is True, "12/22 Starbucks MUST be expired on 12/23"
    print("[PASS] 1. [情報] 星巴克 12/22買一送一 (expires_at=None) → 已擋下")

    # 2) 明確 expires_at 已過期
    past_iso = {
        "id": "coupon-old",
        "title": "測試優惠碼 5 折",
        "category": "eat_drink",
        "code": "OLD50",
        "expires_at": "2026-12-22",
        "direct_claim": True,
    }
    assert _is_expired(past_iso, today) is True
    print("[PASS] 2. expires_at=2026-12-22 → 已擋下")

    # 3) 日期區間已結束 vs 進行中
    rng_exp = {
        "id": "ptt-rng-exp",
        "title": "[情報] 某咖啡 12/20-12/22 買一送一",
        "category": "eat_drink",
        "expire_text": "PTT 情報日期：12/20",
        "direct_claim": True,
    }
    rng_ok = {
        "id": "ptt-rng-ok",
        "title": "[情報] 某飲料 12/22-12/25 買一送一",
        "category": "eat_drink",
        "expire_text": "PTT 情報日期：12/22",
        "direct_claim": True,
    }
    assert _is_expired(rng_exp, today) is True
    assert _is_expired(rng_ok, today) is False
    print("[PASS] 3. 日期區間 12/20-12/22 已擋下，12/22-12/25 放行")

    # 4) 舊帖標題寫「今天」但發文日為 12/21
    stale_today = {
        "id": "ptt-stale-today",
        "title": "[情報] 蝦皮今天簽到加送5蝦幣",
        "category": "info_gap",
        "deal_price": "🔥 58 推",
        "expire_text": "PTT 情報日期：12/21",
        "direct_claim": True,
    }
    assert _is_expired(stale_today, today) is True
    print("[PASS] 4. 12/21 舊帖『今天簽到』→ 已擋下")

    # 5) 單一最殺挑選：排除過期星巴克與遊戲限免，挑出今日未過期 Uber Eats 5 折
    ue_active = {
        "id": "coupon-ue-9ac44f67",
        "title": "Uber Eats｜滿 $149 享 5 折 最高折抵 $80｜限用 1 次",
        "category": "eat_drink",
        "deal_price": "5 折",
        "code": "週三好省",
        "expires_at": "2026-12-23",
        "expire_text": "截止：2026-12-23",
        "direct_claim": True,
    }
    game_free = {
        "id": "gamerpower-999",
        "title": "Free Game X（限時免費遊戲）",
        "category": "game_code",
        "deal_price": "免費",
        "original_price": "US$59.99",
        "expires_at": "2026-12-23",
        "direct_claim": True,
    }
    killer, feat_cnt = pick_og_killer([sbux_expired, past_iso, rng_exp, stale_today, game_free, rng_ok, ue_active], today)
    assert killer["id"] == "coupon-ue-9ac44f67", killer
    assert feat_cnt == 2, feat_cnt
    meta = build_meta_copy(killer, feat_cnt, today, img_hash="abcd1234")
    ad = build_ad_reply_copy(killer, feat_cnt, today)
    assert "星巴克" not in meta["title"] and "星巴克" not in meta["description"], meta
    assert "遊戲" not in ad and "US$" not in ad, ad
    assert "Uber Eats" in meta["title"] and "5 折" in meta["title"], meta
    assert "週三好省" in ad and "差點" in ad, ad
    print("[PASS] 5. 單一最殺正確挑中 Uber Eats 5 折（無過期星巴克、無遊戲限免、無假數字）")
    print("   og:title =", meta["title"])
    print("   og:image =", meta["image"])
    print("\nALL 5 OG EXPIRY & SINGLE-KILLER TESTS PASSED")


if __name__ == "__main__":
    run_tests()
