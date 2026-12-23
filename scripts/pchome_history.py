#!/usr/bin/env python3
"""
撿漏吧 (Deals Radar) — PChome 24h 合法歷史價格雷達（案例 01：蕭貪日記三段式硬規則）。

原則：
  - 只記錄合法公開之 PChome 24h API v4.3 價格（絕不爬蝦皮、絕不爬酷澎）。
  - 嚴格「滿天數才亮燈，零造假」：
      1. 🏆 30日史低：累積 >= 30 個日曆日且現價 <= 近 30 日最低價
      2. 📉 7日明顯低價：累積 >= 7 個日曆日且現價 <= 近 7 日均價 * 0.75（跌 >= 25%）
      3. ⚡ 近期急跌：累積 >= 2 筆觀測且現價 <= 前次觀測價 * 0.70（跌 >= 30%）
  - 每小時排程防膨脹：同品僅在「首次 / 跨日 / 價格變動 / 距上次紀錄 >= 4 小時」時追加新列。
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HISTORY_PATH = ROOT / "data" / "pchome_price_history.jsonl"
SUMMARY_PATH = ROOT / "public" / "data" / "pchome_history_summary.json"
MIN_APPEND_INTERVAL_HOURS = 4.0


def _parse_iso(ts: str | None) -> datetime | None:
    if not ts:
        return None
    try:
        dt = datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except Exception:
        return None


def load_history(path: Path = HISTORY_PATH) -> dict[str, list[dict]]:
    """讀取 jsonl 歷史價並依 item_id 分組（單行損壞自動略過）。"""
    by_item: dict[str, list[dict]] = {}
    if not path.exists():
        return by_item
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(obj, dict):
            continue
        item_id = str(obj.get("item_id") or "").strip()
        price = obj.get("price")
        if not item_id or not isinstance(price, (int, float)) or price <= 0:
            continue
        by_item.setdefault(item_id, []).append(obj)
    for recs in by_item.values():
        recs.sort(key=lambda r: (str(r.get("ts") or ""), str(r.get("date") or "")))
    return by_item


def _should_append(last_rec: dict | None, new_date: str, new_price: int, now_dt: datetime) -> bool:
    if not last_rec:
        return True
    if str(last_rec.get("date") or "") != new_date:
        return True
    if int(round(float(last_rec.get("price") or 0))) != new_price:
        return True
    last_dt = _parse_iso(last_rec.get("ts"))
    if last_dt is None:
        return True
    elapsed_hrs = (now_dt.astimezone(timezone.utc) - last_dt.astimezone(timezone.utc)).total_seconds() / 3600.0
    return elapsed_hrs >= MIN_APPEND_INTERVAL_HOURS


def evaluate_item_history(recs: list[dict], checked_at: str) -> dict | None:
    """對單一商品之真實歷史紀錄進行三段式誠實規則判定。"""
    valid = [
        r for r in recs
        if isinstance(r.get("price"), (int, float)) and r["price"] > 0
    ]
    if not valid:
        return None
    valid.sort(key=lambda r: (str(r.get("ts") or ""), str(r.get("date") or "")))

    # 依日曆日彙整當日最低價
    daily_min_map: dict[str, int] = {}
    for r in valid:
        d = str(r.get("date") or str(r.get("ts") or "")[:10]).strip()
        p = int(round(float(r["price"])))
        if not d:
            continue
        if d not in daily_min_map or p < daily_min_map[d]:
            daily_min_map[d] = p

    sorted_days = sorted(daily_min_map.keys())
    daily_prices = [daily_min_map[d] for d in sorted_days]
    days_count = len(sorted_days)
    samples_count = len(valid)

    current_price = int(round(float(valid[-1]["price"])))
    # 找出前一個不同的觀測點（用於近期急跌比對）
    prev_price = None
    for r in reversed(valid[:-1]):
        p = int(round(float(r["price"])))
        if p > 0:
            prev_price = p
            break
    # 若最新兩筆同價（例：滿 4 小時重複紀錄），另找前一次異價不誤判
    distinct_prev = None
    for r in reversed(valid[:-1]):
        p = int(round(float(r["price"])))
        if p > 0 and p != current_price:
            distinct_prev = p
            break

    min_price = min(int(round(float(r["price"]))) for r in valid)
    avg_7d = (sum(daily_prices[-7:]) / len(daily_prices[-7:])) if days_count >= 7 else None
    min_30d = min(daily_prices[-30:]) if days_count >= 30 else None

    radar_badge = None
    # 優先序：30日史低 > 7日明顯低價 > 近期急跌
    if days_count >= 30 and min_30d is not None and current_price <= min_30d:
        radar_badge = "🏆 30日史低"
    elif days_count >= 7 and avg_7d is not None and current_price <= avg_7d * 0.75:
        radar_badge = "📉 7日明顯低價"
    elif samples_count >= 2 and prev_price and current_price <= prev_price * 0.70:
        radar_badge = "⚡ 近期急跌"
    elif samples_count >= 2 and distinct_prev and current_price <= distinct_prev * 0.70 and valid[-1]["price"] == valid[-2]["price"]:
        # 避免同日剛跌完再抓一次就熄燈，僅限當日內連續維持跌價
        if str(valid[-1].get("date") or "") == str(valid[-2].get("date") or ""):
            radar_badge = "⚡ 近期急跌"

    if radar_badge:
        radar_status = f"{radar_badge}（累計 {days_count} 天／{samples_count} 筆 PChome 歷史）"
    elif days_count < 7:
        radar_status = f"PChome 歷史追蹤中（第 {days_count}/7 天・已收 {samples_count} 筆）"
    elif days_count < 30:
        radar_status = f"PChome 7日均價 NT${round(avg_7d):,}（追蹤第 {days_count}/30 天）"
    else:
        radar_status = f"PChome 30日最低 NT${min_30d:,}（累計 {days_count} 天）"

    return {
        "days": days_count,
        "samples": samples_count,
        "current_price": current_price,
        "prev_price": prev_price,
        "min_price": min_price,
        "avg_7d": round(avg_7d) if avg_7d is not None else None,
        "min_30d": min_30d,
        "radar_badge": radar_badge,
        "radar_status": radar_status,
        "checked_at": checked_at,
    }


def record_observations(
    observations: list[dict],
    now_iso: str | None = None,
    *,
    history_path: Path = HISTORY_PATH,
    summary_path: Path = SUMMARY_PATH,
    write_summary: bool = True,
) -> dict[str, dict]:
    """將本次合法查得之 PChome 價格依防膨脹規則追加寫入 jsonl，並回傳各 item_id 統計摘要。"""
    now_dt = _parse_iso(now_iso) or datetime.now(timezone.utc).astimezone()
    ts_iso = now_iso or now_dt.isoformat(timespec="seconds")
    today_str = now_dt.strftime("%Y-%m-%d")

    history = load_history(history_path)
    new_lines: list[str] = []

    for obs in observations:
        if not isinstance(obs, dict):
            continue
        item_id = str(obs.get("item_id") or "").strip()
        raw_price = obs.get("price")
        if not item_id or not isinstance(raw_price, (int, float)) or raw_price <= 0:
            continue
        price = int(round(float(raw_price)))
        prev_recs = history.get(item_id, [])
        last_rec = prev_recs[-1] if prev_recs else None

        if _should_append(last_rec, today_str, price, now_dt):
            rec = {
                "date": today_str,
                "ts": ts_iso,
                "item_id": item_id,
                "keyword": str(obs.get("keyword") or "").strip(),
                "sku": str(obs.get("sku") or "").strip(),
                "title": str(obs.get("title") or "").strip()[:120],
                "price": price,
                "source": str(obs.get("source") or "pchome_v4.3").strip(),
            }
            history.setdefault(item_id, []).append(rec)
            new_lines.append(json.dumps(rec, ensure_ascii=False))

    if new_lines:
        history_path.parent.mkdir(parents=True, exist_ok=True)
        with history_path.open("a", encoding="utf-8") as fh:
            for line in new_lines:
                fh.write(line + "\n")

    summaries: dict[str, dict] = {}
    for item_id, recs in history.items():
        ev = evaluate_item_history(recs, checked_at=ts_iso)
        if ev:
            summaries[item_id] = ev

    if write_summary:
        summary_path.parent.mkdir(parents=True, exist_ok=True)
        summary_path.write_text(
            json.dumps(
                {
                    "updated_at": ts_iso,
                    "source": "PChome 24h 公開搜尋 API v4.3",
                    "rules": {
                        "recent_drop": "累計 >= 2 筆且較前次觀測跌 >= 30%",
                        "low_7d": "累計 >= 7 天且較 7 日均價跌 >= 25%",
                        "low_30d": "累計 >= 30 天且 <= 30 日最低價",
                    },
                    "appended_this_run": len(new_lines),
                    "tracked_items": len(summaries),
                    "items": summaries,
                },
                ensure_ascii=False,
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )
    return summaries
