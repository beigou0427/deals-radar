#!/usr/bin/env python3
"""
撿漏吧 (Deals Radar) — Travelpayouts 真實快取回填腳本（僅限來回機票）。

誠實說明：
  - Travelpayouts / Aviasales Data API 無過去 30–90 天歷史封存庫，
    但 v2/prices/latest（one_way=false）與 v2/prices/month-matrix（one_way=false）
    回傳近期真實使用者搜尋快取（含 found_at 時間戳），實測可回填近 4–8 天。
  - 嚴格過濾：只收錄具非空 return_date 且 depart_date < return_date 之來回票，
    絕不混入單程票，絕不將未來出發日假冒成過去查價歷史。
  - 保留既有 (route_id, date) 紀錄（不覆蓋今日 v3 即時查詢），完全冪等。
"""
from __future__ import annotations

import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import requests

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from fetch_flights import (  # noqa: E402
    HISTORY_FILE,
    ROUTES_FILE,
    UA,
    TIMEOUT,
    load_credentials,
    write_summary,
)

V2_LATEST_URL = "https://api.travelpayouts.com/v2/prices/latest"
V2_MATRIX_URL = "https://api.travelpayouts.com/v2/prices/month-matrix"
MATRIX_MONTHS = ("2026-12-01", "2027-01-01", "2027-02-01", "2027-03-01")


def _get_json(url: str, headers: dict, params: dict) -> list[dict]:
    resp = requests.get(url, headers=headers, params=params, timeout=TIMEOUT)
    if resp.status_code != 200:
        return []
    payload = resp.json()
    data = payload.get("data") if isinstance(payload, dict) else []
    return data if isinstance(data, list) else []


def _is_valid_round_trip(row: dict, today_ymd: str) -> tuple[str, int] | None:
    if not isinstance(row, dict):
        return None
    dep = str(row.get("depart_date") or "").strip()[:10]
    ret = str(row.get("return_date") or "").strip()[:10]
    found_at = str(row.get("found_at") or "").strip()
    found_date = found_at[:10]
    val = row.get("value")
    if not dep or not ret or dep >= ret:
        return None
    if not found_date or len(found_date) != 10 or found_date >= today_ymd:
        return None
    if not isinstance(val, (int, float)) or val <= 0:
        return None
    return found_date, int(round(val))


def main() -> int:
    token, _marker = load_credentials()
    if not token:
        print("[error] 找不到 TRAVELPAYOUTS_TOKEN（請設定環境變數或 ~/.config/deals-radar/travelpayouts.env）", file=sys.stderr)
        return 1

    routes = json.loads(ROUTES_FILE.read_text(encoding="utf-8")).get("routes") or []
    now_dt = datetime.now(timezone.utc).astimezone()
    now_iso = now_dt.isoformat(timespec="seconds")
    today_ymd = now_dt.strftime("%Y-%m-%d")

    existing_records: list[dict] = []
    existing_keys: set[tuple[str, str]] = set()
    if HISTORY_FILE.exists():
        for raw in HISTORY_FILE.read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                continue
            existing_records.append(rec)
            if rec.get("status") == "ok" and rec.get("route_id") and rec.get("date"):
                existing_keys.add((str(rec["route_id"]), str(rec["date"])))

    headers = {
        "User-Agent": UA,
        "Accept": "application/json",
        "X-Access-Token": token,
    }

    added_records: list[dict] = []
    for r in routes:
        rid = r["id"]
        origin = r["origin"]
        dest = r["destination"]
        best_by_found: dict[str, tuple[int, dict]] = {}

        # 1) v2/prices/latest (round-trip)
        latest_rows = _get_json(
            V2_LATEST_URL,
            headers,
            {
                "origin": origin,
                "destination": dest,
                "currency": "twd",
                "period_type": "year",
                "sorting": "price",
                "limit": 100,
                "one_way": "false",
            },
        )
        for row in latest_rows:
            parsed = _is_valid_round_trip(row, today_ymd)
            if not parsed:
                continue
            fdate, price = parsed
            if (rid, fdate) in existing_keys:
                continue
            if fdate not in best_by_found or price < best_by_found[fdate][0]:
                best_by_found[fdate] = (price, row)

        # 2) v2/prices/month-matrix (round-trip, 補充不同 found_at 日期)
        for mo in MATRIX_MONTHS:
            time.sleep(0.12)
            mat_rows = _get_json(
                V2_MATRIX_URL,
                headers,
                {
                    "origin": origin,
                    "destination": dest,
                    "currency": "twd",
                    "month": mo,
                    "one_way": "false",
                    "show_to_affiliates": "true",
                },
            )
            for row in mat_rows:
                parsed = _is_valid_round_trip(row, today_ymd)
                if not parsed:
                    continue
                fdate, price = parsed
                if (rid, fdate) in existing_keys:
                    continue
                if fdate not in best_by_found or price < best_by_found[fdate][0]:
                    best_by_found[fdate] = (price, row)

        route_added = 0
        for fdate in sorted(best_by_found.keys()):
            price, row = best_by_found[fdate]
            rec = {
                "fetched_at": str(row.get("found_at") or f"{fdate}T00:00:00Z"),
                "date": fdate,
                "route_id": rid,
                "origin": origin,
                "destination": dest,
                "destination_city": r["destination_city"],
                "price": price,
                "currency": "TWD",
                "departure_at": str(row.get("depart_date") or "")[:10] or None,
                "return_at": str(row.get("return_date") or "")[:10] or None,
                "airline": None,
                "transfers": row.get("number_of_changes"),
                "window_months": [],
                "status": "ok",
                "source": "travelpayouts_v2_latest_cache",
            }
            added_records.append(rec)
            existing_keys.add((rid, fdate))
            route_added += 1

        days_for_route = sorted(
            {
                str(x.get("date"))
                for x in (existing_records + added_records)
                if x.get("route_id") == rid and x.get("status") == "ok" and x.get("date")
            }
        )
        span = f"{days_for_route[0]}..{days_for_route[-1]}" if days_for_route else "NONE"
        print(f"[backfill] {rid:8s} | +{route_added:2d} 天 | 總計 {len(days_for_route):2d} 天 | {span}")
        time.sleep(0.15)

    merged = existing_records + added_records
    merged.sort(key=lambda x: (str(x.get("date") or ""), str(x.get("fetched_at") or ""), str(x.get("route_id") or "")))
    HISTORY_FILE.parent.mkdir(parents=True, exist_ok=True)
    HISTORY_FILE.write_text(
        "\n".join(json.dumps(x, ensure_ascii=False) for x in merged) + "\n",
        encoding="utf-8",
    )
    write_summary(routes, now_iso)
    print(f"[done] 已追加 {len(added_records)} 筆真實來回快取紀錄，總行數 {len(merged)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
