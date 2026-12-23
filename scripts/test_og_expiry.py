#!/usr/bin/env python3
"""
OG 過期硬過濾、今天到期優先挑選、實證可省金額、用戶動態標題骨架與禁「無證據史低」測試。
"""
from __future__ import annotations

import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from generate_og import (
    _is_expired,
    _verified_savings_twd,
    build_meta_copy,
    compute_site_stats,
    format_cjk_spacing,
    pick_og_killer,
)


def run_tests() -> None:
    today = date(2026, 12, 23)

    # 1) 中英數字半形空白清理
    assert format_cjk_spacing("UberEats5折") == "Uber Eats 5 折"
    assert format_cjk_spacing("12/23 全台撿漏資訊：204組優惠碼、38組免費LINE貼圖") == "12/23 全台撿漏資訊：204 組優惠碼、38 組免費 LINE 貼圖"
    print("[PASS] 1. format_cjk_spacing 正確")

    # 2) 過期硬濾
    sbux_title = {"id": "ptt-sbux", "title": "[情報] 星巴克 12/22買一送一", "category": "eat_drink", "expire_text": "PTT 情報日期：12/21"}
    end_date_exp = {"id": "gp-old", "title": "Old Game", "category": "game_code", "deal_price": "免費", "end_date": "2026-12-22"}
    assert _is_expired(sbux_title, today) is True
    assert _is_expired(end_date_exp, today) is True
    print("[PASS] 2. 過期硬濾全過")

    # 3) 今天到期且實證可省金額最高優先，勝過非今日到期之「史低」遊戲
    lego = {
        "id": "cheapshark-252842",
        "title": "LEGO Star Wars: The Skywalker Saga（PC 遊戲史低特價）",
        "category": "game_code",
        "original_price": "US$69.99",
        "deal_price": "US$5.77",
        "anomaly_badge": "🏆 史低價 · 史詩級異常低價",
    }
    ue_today = {
        "id": "coupon-ue-1",
        "title": "Uber Eats｜滿 $149 享 5 折 最高折抵 $80",
        "category": "eat_drink",
        "deal_price": "5 折",
        "code": "週三好省",
        "expires_at": "2026-12-23",
    }
    pchome_today = {
        "id": "pchome-today-1",
        "title": "PChome 24h 特殺｜歐樂B 3D 電動牙刷買一送一",
        "category": "eat_drink",
        "original_price": "NT$10,998",
        "deal_price": "NT$4,912",
        "expires_at": "2026-12-23",
    }
    sticker_1 = {
        "id": "sticker-line-1",
        "title": "LINE 免費貼圖｜測試貼圖",
        "category": "resource",
        "deal_price": "免費貼圖",
        "expires_at": "2027-01-14",
    }
    no_proof = {"id": "no-proof", "title": "某品牌神秘優惠", "category": "eat_drink", "deal_price": "限時特價"}

    assert _verified_savings_twd(ue_today) == (80, "最多省 NT$80")
    assert _verified_savings_twd(pchome_today) == (6086, "省 NT$6,086")
    assert _verified_savings_twd(no_proof) == (0, "")

    pool = [sbux_title, lego, ue_today, pchome_today, sticker_1, no_proof]
    stats = compute_site_stats(pool, today)
    assert stats["active_count"] == 5 and stats["code_count"] == 1 and stats["sticker_count"] == 1 and stats["today_expiring_count"] == 2

    killer, other_n = pick_og_killer(pool, today)
    assert killer["id"] == "pchome-today-1" and killer["expires_today"] is True and killer["savings_twd"] == 6086
    assert other_n == 4

    meta = build_meta_copy(killer, stats, today, img_hash="abcd1234")
    assert meta["title"] == "12/23 全台撿漏資訊：1 組優惠碼、1 組免費 LINE 貼圖，今天到期先領", meta["title"]
    assert "史低" not in meta["title"] and "LEGO" not in meta["title"]
    assert "今日到期 2 筆" in meta["description"] and "省 NT$6,086" in meta["description"]
    assert "1 組優惠碼" in meta["description"] and "1 組免費 LINE 貼圖" in meta["description"]
    assert meta["image"].startswith("https://deals.mintung.com/public/og.png?v=")
    print("[PASS] 3. 今天到期最高實省優先、無證據不標金額、動態骨架標題與禁史低全過")
    print("   og:title =", meta["title"])
    print("   og:description =", meta["description"])
    print("\nALL HANDWRITTEN TODAY-EXPIRING OG TESTS PASSED")


if __name__ == "__main__":
    run_tests()
