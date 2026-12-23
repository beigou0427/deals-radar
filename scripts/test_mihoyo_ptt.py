#!/usr/bin/env python3
"""
PTT miHoYo 序號抽碼與過期判定 fixture 測試（DISPATCH-mihoyo.md 驗收用）。
注意：所有已過期序號僅用於離線測試驗證，絕不上站。
"""
from __future__ import annotations

import json
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from fetch_mihoyo_ptt import load_manual_mihoyo_codes, parse_ptt_article_dict

TPE_TZ = timezone(timedelta(hours=8))


def run_tests() -> None:
    now_20261223 = datetime(2026, 12, 23, 10, 0, tzinfo=TPE_TZ)

    # Fixture 1: 單字型大小寫混合（TsaritsasCallToArms，僅出現於推文，2026-12-16）
    f1 = parse_ptt_article_dict(
        title="[原神] 40原石 兌換碼",
        url="https://www.ptt.cc/bbs/miHoYo/M.1797400000.A.AAA.html",
        body="聽說有新的 40 原石碼，有人貼一下嗎？",
        pushes=[
            ("userA", "TsaritsasCallToArms 40原石 可用"),
            ("userB", "感謝，剛剛換到了！"),
        ],
        post_dt=datetime(2026, 12, 16, 20, 0, tzinfo=TPE_TZ),
        now_dt=now_20261223,
        use_ollama=False,
    )
    assert len(f1) == 1, f1
    assert f1[0]["code"] == "TsaritsasCallToArms", f1[0]
    assert f1[0]["url"] == "https://genshin.hoyoverse.com/zh-tw/gift?code=TsaritsasCallToArms", f1[0]
    assert f1[0]["expire_text"].startswith("期限未明"), f1[0]
    print("[PASS] Fixture 1 (單字大小寫混合推文碼): code=", f1[0]["code"], "| url=", f1[0]["url"], "| exp=", f1[0]["expire_text"])

    # Fixture 2: 2026-11-22 絕區零 3.4 前瞻真實文（SUNCHASER 有 11/22 23:59 時限，其餘未寫）
    zzz_body = """這次東西也挺多的，有趕在序號過期前弄好orz
SUNCHASER
300菲林序號兌換時限11/22 23:59(UTC+8)，記得趕快換喔~~
https://zenless.hoyoverse.com/redemption?code=SUNCHASER
還有之前3.3版本的20+20+20菲林序號，還沒換的記得換
https://zenless.hoyoverse.com/redemption?code=HOLLOWRUN33
https://zenless.hoyoverse.com/redemption?code=LEVELUP33
https://zenless.hoyoverse.com/redemption?code=INKSHIFT33
這幾天有新的3.4版本的60+50菲林序號，記得換個
https://zenless.hoyoverse.com/redemption?code=ZZZ34SUNBRINGER"""
    zzz_dt = datetime(2026, 11, 22, 22, 35, tzinfo=TPE_TZ)
    f2_before = parse_ptt_article_dict(
        title="[絕區] 3.4前瞻「長日終盡」情報整理",
        url="https://www.ptt.cc/bbs/miHoYo/M.1795358144.A.281.html",
        body=zzz_body,
        pushes=[("fallschirmj", "推")],
        post_dt=zzz_dt,
        now_dt=datetime(2026, 11, 22, 23, 0, tzinfo=TPE_TZ),
        use_ollama=False,
    )
    codes_before = [c["code"] for c in f2_before]
    assert codes_before == ["SUNCHASER", "HOLLOWRUN33", "LEVELUP33", "INKSHIFT33", "ZZZ34SUNBRINGER"], codes_before
    sunchaser_card = next(c for c in f2_before if c["code"] == "SUNCHASER")
    assert "2026-11-22 23:59" in sunchaser_card["expire_text"], sunchaser_card
    f2_after = parse_ptt_article_dict(
        title="[絕區] 3.4前瞻「長日終盡」情報整理",
        url="https://www.ptt.cc/bbs/miHoYo/M.1795358144.A.281.html",
        body=zzz_body,
        pushes=[],
        post_dt=zzz_dt,
        now_dt=now_20261223,
        use_ollama=False,
    )
    codes_after = [c["code"] for c in f2_after]
    assert "SUNCHASER" not in codes_after and "ZZZ34SUNBRINGER" in codes_after, codes_after
    print("[PASS] Fixture 2 (絕區零 3.4 前瞻真實文): before=", codes_before, "| after(12/23)=", codes_after)

    # Fixture 3: 12 碼英數 KOL 擇一碼（LRZB85QBWU19，2026-12-18）
    f3 = parse_ptt_article_dict(
        title="[原神] 60原石 KOL 兌換碼（擇一使用）",
        url="https://www.ptt.cc/bbs/miHoYo/M.1797590000.A.BBB.html",
        body="實況主活動碼，同類型擇一使用互斥：\nLRZB85QBWU19\n原石*60，期限未公布。",
        pushes=[("p1", "感謝，已領")],
        post_dt=datetime(2026, 12, 18, 19, 0, tzinfo=TPE_TZ),
        now_dt=now_20261223,
        use_ollama=False,
    )
    assert len(f3) == 1 and f3[0]["code"] == "LRZB85QBWU19", f3
    assert "擇一使用" in f3[0]["title"] and "擇一使用" in f3[0]["source_note"], f3[0]
    assert f3[0]["url"] == "https://genshin.hoyoverse.com/zh-tw/gift?code=LRZB85QBWU19", f3[0]
    print("[PASS] Fixture 3 (12碼 KOL 擇一碼): code=", f3[0]["code"], "| title=", f3[0]["title"])

    # Fixture 4: 推文多人喊失效 → 自動下架
    f4 = parse_ptt_article_dict(
        title="[鐵道] 50星瓊 兌換碼",
        url="https://www.ptt.cc/bbs/miHoYo/M.1797600000.A.CCC.html",
        body="https://hsr.hoyoverse.com/gift?code=DEADCODE1234",
        pushes=[("u1", "已經失效了"), ("u2", "過期不能換囉")],
        post_dt=datetime(2026, 12, 20, 12, 0, tzinfo=TPE_TZ),
        now_dt=now_20261223,
        use_ollama=False,
    )
    assert f4 == [], f4
    print("[PASS] Fixture 4 (推文多人喊失效): cards=0 (已下架)")

    # Fixture 5: 單篇雙期限真實文（M.1796996738.A.16B 星布谷地）
    planet_body = """請查收這份冬日贈禮：「奇物海哨」*5
兌換碼：PTPLCOZYGIFT
兌換方式：2027年1月5日23:59（UTC+8）前，前往遊戲內兌換。

兌換碼：8BPTGJZNWM8Z
內容：碎錢x50
有效期限：2026年12月17日23:59 （UTC+8）

https://planet.hoyoverse.com/zh-tw/redeem?code=PTPLCOZYGIFT 5限定抽
https://planet.hoyoverse.com/zh-tw/redeem?code=8BPTGJZNWM8Z 50碎錢"""
    f5 = parse_ptt_article_dict(
        title="[星布] 5抽 兌換碼",
        url="https://www.ptt.cc/bbs/miHoYo/M.1796996738.A.16B.html",
        body=planet_body,
        pushes=[],
        post_dt=datetime(2026, 12, 11, 21, 45, tzinfo=TPE_TZ),
        now_dt=now_20261223,
        use_ollama=False,
    )
    f5_codes = [c["code"] for c in f5]
    assert f5_codes == ["PTPLCOZYGIFT"], f5_codes
    print("[PASS] Fixture 5 (單篇雙期限實文): kept=", f5_codes, "| dropped=8BPTGJZNWM8Z")

    # Fixture 6: 相對期限 + 版本段落期限真實文（M.1796129899.A.B53 絕區零 12/01）
    b53_body = """https://zenless.hoyoverse.com/redemption?code=3BRINGER1202
120菲林，亞服限定，到明天23:59

3.3的只到等等就過期了

https://zenless.hoyoverse.com/redemption?code=HOLLOWRUN33
3.3的20菲林

https://zenless.hoyoverse.com/redemption?code=ZZZ34SUNBRINGER
3.4的60菲林

https://zenless.hoyoverse.com/redemption?code=HOLLOWRUN34
3.4的20菲林"""
    f6 = parse_ptt_article_dict(
        title="[絕區] 限時120菲林+一堆菲林序號",
        url="https://www.ptt.cc/bbs/miHoYo/M.1796129899.A.B53.html",
        body=b53_body,
        pushes=[],
        post_dt=datetime(2026, 12, 1, 20, 58, tzinfo=TPE_TZ),
        now_dt=now_20261223,
        use_ollama=False,
    )
    f6_codes = [c["code"] for c in f6]
    assert f6_codes == ["ZZZ34SUNBRINGER", "HOLLOWRUN34"], f6_codes
    print("[PASS] Fixture 6 (相對+版本期限實文): kept=", f6_codes, "| dropped=3BRINGER1202,HOLLOWRUN33")

    # Fixture 7: 無碼無連結降級標題卡
    f7 = parse_ptt_article_dict(
        title="[原神] 7.4前瞻兌換碼集中討論",
        url="https://www.ptt.cc/bbs/miHoYo/M.1797999999.A.DDD.html",
        body="大家等等直播開始一起來更新。",
        pushes=[],
        post_dt=datetime(2026, 12, 23, 9, 0, tzinfo=TPE_TZ),
        now_dt=now_20261223,
        use_ollama=False,
    )
    assert len(f7) == 1 and f7[0]["code"] is None and f7[0]["url"].startswith("https://www.ptt.cc/"), f7
    print("[PASS] Fixture 7 (無碼無連結標題卡): url=", f7[0]["url"])

    # Fixture 8: 人工前瞻 3 組序號（未來有效→3 張；過期→0 張）
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as tf:
        json.dump(
            {
                "game_redeem_codes": [
                    {
                        "game": "genshin",
                        "title": "原神 7.4 前瞻序號",
                        "reward": "原石×100",
                        "codes": ["TESTAAA111", "TESTBBB222", "TESTCCC333"],
                        "expires_at": "2026-12-25T12:00+08:00",
                    },
                    {
                        "game": "hkrpg",
                        "title": "星鐵 4.8 前瞻序號",
                        "reward": "星瓊×100",
                        "codes": ["EXPIRED111"],
                        "expires_at": "2026-12-14T00:00+08:00",
                    },
                ]
            },
            tf,
            ensure_ascii=False,
        )
        tpath = Path(tf.name)
    try:
        f8 = load_manual_mihoyo_codes(manual_path=tpath, now_dt=now_20261223)
    finally:
        tpath.unlink(missing_ok=True)
    assert len(f8) == 3 and all(c["url"].startswith("https://genshin.hoyoverse.com/zh-tw/gift?code=") for c in f8), f8
    print("[PASS] Fixture 8 (人工前瞻 3 碼): active=", [c["code"] for c in f8], "| expired dropped=EXPIRED111")

    # Fixture 9: HSR 4.8 前瞻真實文（M.1797016709.A.F41，碼與共用 12/14 期限隔 1 空行）
    hsr_body = """HT4DV8SBYFTB
7SLDDQTSZESF
4A5DU8BBHXT3

星瓊序號兌換時限到12/14 0:00(UTC+8)，記得趕快換喔~~
https://hsr.hoyoverse.com/gift?code=HT4DV8SBYFTB
https://hsr.hoyoverse.com/gift?code=7SLDDQTSZESF
https://hsr.hoyoverse.com/gift?code=4A5DU8BBHXT3"""
    exp_sink: set[str] = set()
    f9 = parse_ptt_article_dict(
        title="[鐵道] 4.8前瞻「來自膠捲的旅客」情報整理",
        url="https://www.ptt.cc/bbs/miHoYo/M.1797016709.A.F41.html",
        body=hsr_body,
        pushes=[],
        post_dt=datetime(2026, 12, 12, 3, 18, tzinfo=TPE_TZ),
        now_dt=now_20261223,
        use_ollama=False,
        expired_sink=exp_sink,
    )
    assert f9 == [] and {"HT4DV8SBYFTB", "7SLDDQTSZESF", "4A5DU8BBHXT3"} <= exp_sink, (f9, exp_sink)
    print("[PASS] Fixture 9 (HSR 4.8 共用空行期限過期): cards=0 | expired_sink=", sorted(exp_sink))

    print("\nALL 9 MIHOYO PTT FIXTURE TESTS PASSED")


if __name__ == "__main__":
    run_tests()
