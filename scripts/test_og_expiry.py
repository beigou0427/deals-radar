#!/usr/bin/env python3
"""
OG 過期硬過濾、單一最殺（Priority A > B > C）、中英數字補空與標題排版測試。
"""
from __future__ import annotations

import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from generate_og import _is_expired, build_meta_copy, format_cjk_spacing, pick_og_killer


def run_tests() -> None:
    today = date(2026, 12, 23)

    # 1) 中英數字半形空白清理
    assert format_cjk_spacing("UberEats5折") == "Uber Eats 5 折", format_cjk_spacing("UberEats5折")
    assert format_cjk_spacing("便宜92%！另有211筆") == "便宜 92%！另有 211 筆"
    assert format_cjk_spacing("原價$69.99直接免費領") == "原價 $69.99 直接免費領"
    assert format_cjk_spacing("[雷達警報] 剛掃到US$5.95") == "[雷達警報] 剛掃到 US$5.95"
    print("[PASS] 1. format_cjk_spacing 中英數字補空正確")

    # 2) 標題 / 內文 / expires_at / end_date / 區間 / 舊「今天」硬過濾
    sbux_title = {
        "id": "ptt-sbux",
        "title": "[情報] 星巴克 12/22買一送一",
        "category": "eat_drink",
        "deal_price": "🔥 61 推",
        "expires_at": None,
        "expire_text": "PTT 情報日期：12/21",
    }
    sbux_body = {
        "id": "ptt-sbux-body",
        "title": "[情報] 星巴克好友分享日",
        "category": "eat_drink",
        "source_note": "限時活動 12/22 限定買一送一",
        "expire_text": "PTT 情報日期：12/21",
    }
    end_date_exp = {
        "id": "gp-old",
        "title": "Old Game",
        "category": "game_code",
        "deal_price": "免費",
        "end_date": "2026-12-22",
    }
    rng_exp = {
        "id": "rng-exp",
        "title": "[情報] 某咖啡 12/20-12/22 買一送一",
        "category": "eat_drink",
    }
    rng_ok = {
        "id": "rng-ok",
        "title": "[情報] 某飲料 12/22-12/25 買一送一",
        "category": "eat_drink",
    }
    stale_today = {
        "id": "stale-today",
        "title": "[情報] 蝦皮今天簽到加送5蝦幣",
        "category": "info_gap",
        "expire_text": "PTT 情報日期：12/21",
    }
    meta_date_ok = {
        "id": "meta-ok",
        "title": "Active Deal",
        "category": "eat_drink",
        "deal_price": "5 折",
        "source_note": "事實整理自公開表（更新 2026-12-22）；（12/21，未附市價基準）",
        "expires_at": "2026-12-28",
    }
    assert _is_expired(sbux_title, today) is True
    assert _is_expired(sbux_body, today) is True
    assert _is_expired(end_date_exp, today) is True
    assert _is_expired(rng_exp, today) is True
    assert _is_expired(rng_ok, today) is False
    assert _is_expired(stale_today, today) is True
    assert _is_expired(meta_date_ok, today) is False
    print("[PASS] 2. 過期硬濾（標題/內文/end_date/區間/舊今天）與 metadata 免誤殺全過")

    # 3) Priority A（折扣幅度最大 >= 40%）> B（限時 $0）> C（爆文）
    cs_92 = {
        "id": "cheapshark-a",
        "title": "LEGO Star Wars: The Skywalker Saga（PC 遊戲史低特價）",
        "category": "game_code",
        "original_price": "US$69.99",
        "deal_price": "US$5.77",
        "anomaly_badge": "🏆 史低價 · 史詩級異常低價",
        "source_note": "折扣 -92%，Steam 好評 90%",
    }
    gp_free = {
        "id": "gamerpower-b",
        "title": "Free Game（限時免費遊戲）",
        "category": "game_code",
        "original_price": "$29.99",
        "deal_price": "免費",
    }
    viral_c = {
        "id": "ptt-c",
        "title": "[情報] 某爆文情報",
        "category": "info_gap",
        "deal_price": "🔥 95 推",
    }
    kA, otherA = pick_og_killer([sbux_title, gp_free, viral_c, cs_92], today)
    assert kA["id"] == "cheapshark-a" and kA["tier"] == "A" and kA["discount_pct"] == 92 and otherA == 2
    assert kA["twd_approx_str"] == "約 NT$185", kA["twd_approx_str"]
    assert len(kA["short_title"]) <= 16
    mA = build_meta_copy(kA, otherA, today, img_hash="1111aaaa")
    assert mA["title"] == "[史低異常低價] LEGO Star Wars 便宜 92%！現價 US$5.77（約 NT$185，原價 US$69.99）", mA["title"]
    assert mA["image"].startswith("https://deals.mintung.com/public/og.png?v="), mA["image"]

    kB, otherB = pick_og_killer([gp_free, viral_c], today)
    assert kB["id"] == "gamerpower-b" and kB["tier"] == "B" and otherB == 1
    mB = build_meta_copy(kB, otherB, today, img_hash="2222bbbb")
    assert mB["title"] == "[限時 $0] Free Game 突發免費領！原價 $29.99，附一鍵領取連結", mB["title"]

    kC, otherC = pick_og_killer([viral_c], today)
    assert kC["id"] == "ptt-c" and kC["tier"] == "C" and otherC == 0
    print("[PASS] 3. Priority A > B > C、<=16 字標題、USD→TWD 與 og:title 同步全過")
    print("   A og:title =", mA["title"])
    print("   A og:image =", mA["image"])
    print("   B og:title =", mB["title"])
    print("\nALL DARK RADAR OG TESTS PASSED")


if __name__ == "__main__":
    run_tests()
