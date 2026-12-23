#!/usr/bin/env python3
"""
OG 過期硬過濾、Python/JS 跨端規則一致迴歸測試、今天到期優先挑選、
實證可省金額、用戶動態標題骨架與禁「無證據史低」測試。
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))
from generate_og import (
    _is_expired,
    _verified_savings_twd,
    build_meta_copy,
    compute_site_stats,
    format_cjk_spacing,
    pick_og_killer,
)

INDEX_PATH = ROOT / "index.html"
DEALS_PATH = ROOT / "public" / "data" / "deals.json"


def _eval_js_is_expired(items: list[dict], today: date) -> list[bool]:
    """Extract the real expiry helpers & isExpiredDeal from index.html and run via node."""
    html = INDEX_PATH.read_text(encoding="utf-8")
    m = re.search(
        r"(function parseIsoDateTs\(raw\)[\s\S]*?function isExpiredDeal\(it, todayOverride\)[\s\S]*?\n\})",
        html,
    )
    assert m, "Could not extract parseIsoDateTs..isExpiredDeal block from index.html"
    js_block = m.group(1)
    runner = (
        js_block
        + """
const fs = require("fs");
const payload = JSON.parse(fs.readFileSync(0, "utf8"));
const [y, mo, d] = payload.today.split("-").map(Number);
const todayObj = { iso: payload.today, year: y, month: mo, day: d, ts: Date.UTC(y, mo - 1, d) };
const out = payload.items.map((it) => Boolean(isExpiredDeal(it, todayObj)));
process.stdout.write(JSON.stringify(out));
"""
    )
    proc = subprocess.run(
        ["node", "-e", runner],
        input=json.dumps({"today": today.isoformat(), "items": items}, ensure_ascii=False),
        text=True,
        capture_output=True,
        check=True,
    )
    return json.loads(proc.stdout)


def run_tests() -> None:
    today = date(2026, 12, 23)

    # 1) 中英數字半形空白清理
    assert format_cjk_spacing("UberEats5折") == "Uber Eats 5 折"
    assert format_cjk_spacing("12/23 全台撿漏資訊：204組優惠碼、38組免費LINE貼圖") == "12/23 全台撿漏資訊：204 組優惠碼、38 組免費 LINE 貼圖"
    print("[PASS] 1. format_cjk_spacing 正確")

    # 2) Python + JS 過期判定逐案對齊迴歸測試
    sbux_title = {"id": "ptt-sbux", "title": "[情報] 星巴克 12/22買一送一", "category": "eat_drink", "expire_text": "PTT 情報日期：12/21"}
    end_date_exp = {"id": "gp-old", "title": "Old Game", "category": "game_code", "deal_price": "免費", "end_date": "2026-12-22"}
    shopee_today_old_post = {
        "id": "infogap-ptt-m-1797784995-a-7f6",
        "title": "[情報] 蝦皮今天簽到加送5蝦幣",
        "category": "info_gap",
        "deal_price": "🔥 58 推",
        "expire_text": "PTT 情報日期：12/21（隨時可能修復／額滿）",
        "published_at": "2026-12-21",
    }
    shopee_today_pub_only = {
        "id": "infogap-pub-only",
        "title": "[情報] 蝦皮今天簽到加送5蝦幣",
        "category": "info_gap",
        "expire_text": "隨時可能修復",
        "published_at": "2026-12-21",
    }
    baha_updated_1222 = {
        "id": "game-redeem-baha-74934-8166",
        "title": "鳴潮｜【非一次性兌換碼！】鳴潮「非一次性」兌換碼分享串！非一次性！很重要說三次 (12/22更新)",
        "category": "eat_drink",
        "deal_price": "看原串",
        "expire_text": "期限未明（點擊看巴哈原串）",
        "published_at": "2026-12-23",
    }
    yoxi_valid_exp = {
        "id": "coupon-yoxi",
        "title": "yoxi 12/1 起搭車優惠",
        "category": "eat_drink",
        "expires_at": "2026-12-31",
    }
    weather_ratio = {
        "id": "travel-ratio",
        "title": "TPE→HKG 未來 12/14 天降雨率 10%",
        "category": "travel",
        "expire_text": "查價日：2026-12-22",
    }
    annual_recurring = {
        "id": "resource-npm-free-days",
        "title": "國立故宮博物院官方免費參觀日",
        "category": "resource",
        "source_note": "每年 5/18、10/17 等官方免費日",
        "expire_text": "每年 5/18、10/17 等官方免費日",
    }
    range_past = {"id": "rng-past", "title": "年末快閃 12/20-12/22", "category": "eat_drink"}
    range_active = {"id": "rng-active", "title": "年末快閃 12/20-12/25", "category": "eat_drink"}

    regression_cases = [
        (sbux_title, True),
        (end_date_exp, True),
        (shopee_today_old_post, True),
        (shopee_today_pub_only, True),
        (baha_updated_1222, False),
        (yoxi_valid_exp, False),
        (weather_ratio, False),
        (annual_recurring, False),
        (range_past, True),
        (range_active, False),
    ]
    js_reg_results = _eval_js_is_expired([c[0] for c in regression_cases], today)
    for (item, expected), js_res in zip(regression_cases, js_reg_results):
        py_res = _is_expired(item, today)
        assert py_res is expected, f"Python mismatch for {item['id']}: got {py_res}, expected {expected}"
        assert js_res is expected, f"JS mismatch for {item['id']}: got {js_res}, expected {expected}"
    print(f"[PASS] 2. 過期硬濾與 Python/JS 迴歸測試全過 ({len(regression_cases)} cases)")

    # 3) 全量 public/data/deals.json Python vs JS 100% 一致檢查
    live_data = json.loads(DEALS_PATH.read_text(encoding="utf-8"))
    live_items = live_data.get("items") or []
    tpe_today = datetime.now(ZoneInfo("Asia/Taipei")).date()
    py_exp_ids = {it["id"] for it in live_items if _is_expired(it, tpe_today)}
    js_flags = _eval_js_is_expired(live_items, tpe_today)
    js_exp_ids = {it["id"] for it, flag in zip(live_items, js_flags) if flag}
    diff_py_only = sorted(py_exp_ids - js_exp_ids)
    diff_js_only = sorted(js_exp_ids - py_exp_ids)
    assert not diff_py_only and not diff_js_only, (
        f"Parity mismatch on deals.json! py_only={diff_py_only}, js_only={diff_js_only}"
    )
    print(
        f"[PASS] 3. deals.json 全量 Python/JS 一致 "
        f"(total={len(live_items)}, expired={len(py_exp_ids)}, active={len(live_items) - len(py_exp_ids)}, expired_ids={sorted(py_exp_ids)})"
    )

    # 4) 今天到期且實證可省金額最高優先，勝過非今日到期之「史低」遊戲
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
    print("[PASS] 4. 今天到期最高實省優先、無證據不標金額、動態骨架標題與禁史低全過")
    print("   og:title =", meta["title"])
    print("   og:description =", meta["description"])
    print("\nALL HANDWRITTEN TODAY-EXPIRING OG + PARITY TESTS PASSED")


if __name__ == "__main__":
    run_tests()
