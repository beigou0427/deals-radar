#!/usr/bin/env python3
"""
撿漏吧 (Deals Radar) — 機票價格歷史累積腳本（Travelpayouts / Aviasales Data API）。

安全原則：
  - API token 與 marker 僅從環境變數（TRAVELPAYOUTS_TOKEN / TRAVELPAYOUTS_MARKER）
    或本機 ~/.config/deals-radar/travelpayouts.env 讀取，絕對不寫入 repo 或 log。
  - 原始歷史紀錄 append 至本機 data/flight_history.jsonl（已被 .gitignore 排除，不公開）。
  - 公開彙總輸出至 public/data/flights_summary.json（無金鑰、無原始歷史；
    累積天數未滿 14 天前僅標示「追蹤中」，絕不宣稱 Mean-2SD）。
"""
from __future__ import annotations

import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent.parent
ROUTES_FILE = ROOT / "scripts" / "flight_routes.json"
HISTORY_FILE = ROOT / "data" / "flight_history.jsonl"
SUMMARY_FILE = ROOT / "public" / "data" / "flights_summary.json"
MONTHLY_FILE = ROOT / "public" / "data" / "flights_monthly.json"
ENV_FILE = Path.home() / ".config" / "deals-radar" / "travelpayouts.env"

AVIASALES_PRICES_URL = "https://api.travelpayouts.com/aviasales/v3/prices_for_dates"
AVIASALES_MONTHLY_URL = "https://api.travelpayouts.com/v1/prices/monthly"
UA = "DealsRadar/1.0 (deals.mintung.com; contact via Threads @beigou0427)"
TIMEOUT = 20
MIN_DAYS_FOR_STATS = 14


def load_credentials() -> tuple[str, str]:
    token = os.environ.get("TRAVELPAYOUTS_TOKEN", "").strip()
    marker = os.environ.get("TRAVELPAYOUTS_MARKER", "").strip()
    if (not token or not marker) and ENV_FILE.exists():
        for raw_line in ENV_FILE.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            k, v = k.strip(), v.strip().strip('"').strip("'")
            if k == "TRAVELPAYOUTS_TOKEN" and not token:
                token = v
            elif k == "TRAVELPAYOUTS_MARKER" and not marker:
                marker = v
    return token, marker


def next_months(count: int = 3) -> list[str]:
    now = datetime.now(timezone.utc).astimezone()
    y, m = now.year, now.month
    months: list[str] = []
    for offset in range(1, count + 1):
        nm = m + offset
        ny = y + (nm - 1) // 12
        mm = ((nm - 1) % 12) + 1
        months.append(f"{ny:04d}-{mm:02d}")
    return months


def query_month(token: str, origin: str, dest: str, dep_month: str) -> list[dict]:
    headers = {
        "User-Agent": UA,
        "Accept": "application/json",
        "X-Access-Token": token,
    }
    params = {
        "origin": origin,
        "destination": dest,
        "currency": "twd",
        "departure_at": dep_month,
        "sorting": "price",
        "direct": "false",
        "limit": 10,
        "one_way": "false",
    }
    last_exc: Exception | None = None
    for attempt in range(3):
        try:
            resp = requests.get(
                AVIASALES_PRICES_URL, headers=headers, params=params, timeout=TIMEOUT
            )
            resp.raise_for_status()
            payload = resp.json()
            if not payload.get("success", False):
                raise ValueError(f"API success=False: {str(payload)[:160]}")
            data = payload.get("data")
            return data if isinstance(data, list) else []
        except Exception as exc:  # noqa: BLE001
            last_exc = exc
            if attempt < 2:
                time.sleep(2 * (attempt + 1))
    raise last_exc  # type: ignore[misc]


def write_summary(routes_cfg: list[dict], now_iso: str) -> None:
    by_route: dict[str, list[dict]] = {}
    if HISTORY_FILE.exists():
        for raw in HISTORY_FILE.read_text(encoding="utf-8").splitlines():
            raw = raw.strip()
            if not raw:
                continue
            try:
                rec = json.loads(raw)
            except json.JSONDecodeError:
                continue
            rid = rec.get("route_id")
            if rid:
                by_route.setdefault(rid, []).append(rec)

    summary_routes: list[dict] = []
    for r in routes_cfg:
        rid = r["id"]
        recs = by_route.get(rid, [])
        ok_recs = sorted(
            (x for x in recs if x.get("status") == "ok" and isinstance(x.get("price"), (int, float))),
            key=lambda x: (str(x.get("date") or ""), str(x.get("fetched_at") or "")),
        )
        unique_days = len({x.get("date") for x in ok_recs if x.get("date")})
        latest_ok = ok_recs[-1] if ok_recs else None
        stats_ready = unique_days >= MIN_DAYS_FOR_STATS
        summary_routes.append(
            {
                "route_id": rid,
                "origin": r["origin"],
                "destination": r["destination"],
                "destination_city": r["destination_city"],
                "region": r["region"],
                "days_collected": unique_days,
                "stats_ready": stats_ready,
                "tracking_status": "追蹤中" if not stats_ready else "可評估統計基準",
                "latest_price_twd": int(latest_ok["price"]) if latest_ok else None,
                "latest_departure_at": latest_ok.get("departure_at") if latest_ok else None,
                "latest_airline": latest_ok.get("airline") if latest_ok else None,
                "latest_transfers": latest_ok.get("transfers") if latest_ok else None,
            }
        )

    summary = {
        "updated_at": now_iso,
        "source": "Travelpayouts / Aviasales Data API (cached reference prices)",
        "currency": "TWD",
        "trip_type": "round_trip",
        "min_days_for_stats": MIN_DAYS_FOR_STATS,
        "note": "累積天數未滿 14 天前僅顯示「追蹤中」，不宣稱 Mean-2SD 或歷史低價統計。",
        "routes": summary_routes,
    }
    SUMMARY_FILE.parent.mkdir(parents=True, exist_ok=True)
    SUMMARY_FILE.write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


def fetch_and_write_monthly(token: str, routes_cfg: list[dict], now_iso: str) -> int:
    """抓取 Travelpayouts v1/prices/monthly 未來 12 個月出發參考低價月曆（非過去歷史查價）。"""
    headers = {
        "User-Agent": UA,
        "Accept": "application/json",
        "X-Access-Token": token,
    }
    out_routes: list[dict] = []
    ok_routes = 0
    for idx, r in enumerate(routes_cfg):
        if idx > 0:
            time.sleep(0.15)
        months_list: list[dict] = []
        try:
            resp = requests.get(
                AVIASALES_MONTHLY_URL,
                headers=headers,
                params={"origin": r["origin"], "destination": r["destination"], "currency": "twd"},
                timeout=TIMEOUT,
            )
            if resp.status_code == 200:
                raw_data = (resp.json() or {}).get("data") or {}
                if isinstance(raw_data, dict):
                    for mo in sorted(raw_data.keys()):
                        entry = raw_data[mo] or {}
                        price = entry.get("price")
                        if not isinstance(price, (int, float)) or price <= 0:
                            continue
                        months_list.append(
                            {
                                "month": mo,
                                "price": int(round(price)),
                                "airline": entry.get("airline"),
                                "departure_at": entry.get("departure_at"),
                                "return_at": entry.get("return_at"),
                                "transfers": entry.get("transfers"),
                            }
                        )
            if months_list:
                ok_routes += 1
        except Exception as exc:  # noqa: BLE001 — 單條失敗不中斷
            print(f"[warn] 月曆查詢失敗 {r['id']} ({exc})", file=sys.stderr)
        out_routes.append(
            {
                "route_id": r["id"],
                "origin": r["origin"],
                "destination": r["destination"],
                "destination_city": r["destination_city"],
                "months": months_list,
            }
        )

    payload = {
        "updated_at": now_iso,
        "type": "future_departure_calendar",
        "source": "Travelpayouts / Aviasales v1/prices/monthly（未來出發月份參考低價）",
        "currency": "TWD",
        "trip_type": "round_trip",
        "note": "此為未來 12 個月出發日期之參考低價月曆，非過去 12 個月歷史查價紀錄。",
        "routes": out_routes,
    }
    MONTHLY_FILE.parent.mkdir(parents=True, exist_ok=True)
    MONTHLY_FILE.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"[done] 未來 12 個月月曆已寫入 {MONTHLY_FILE}（命中 {ok_routes}/{len(routes_cfg)} 航線）")
    return ok_routes


def main() -> int:
    monthly_only = "--monthly-only" in sys.argv[1:]
    min_interval_hours = 0.0
    if "--min-interval-hours" in sys.argv[1:]:
        idx = sys.argv.index("--min-interval-hours")
        if idx + 1 < len(sys.argv):
            try:
                min_interval_hours = max(0.0, float(sys.argv[idx + 1]))
            except ValueError:
                min_interval_hours = 0.0

    if not monthly_only and min_interval_hours > 0 and SUMMARY_FILE.exists():
        try:
            summary = json.loads(SUMMARY_FILE.read_text(encoding="utf-8"))
            upd_raw = str(summary.get("updated_at") or "").strip()
            if upd_raw:
                upd_dt = datetime.fromisoformat(upd_raw.replace("Z", "+00:00"))
                if upd_dt.tzinfo is None:
                    upd_dt = upd_dt.replace(tzinfo=timezone.utc)
                elapsed_hrs = (datetime.now(timezone.utc) - upd_dt.astimezone(timezone.utc)).total_seconds() / 3600.0
                if elapsed_hrs < min_interval_hours:
                    print(
                        f"[skip] 機票歷史距上次更新僅 {elapsed_hrs:.1f} 小時（門檻 {min_interval_hours:g} 小時），本次略過避免每小時重複呼叫。"
                    )
                    return 0
        except Exception:
            pass

    token, _marker = load_credentials()
    if not token:
        print(
            "[error] 找不到 TRAVELPAYOUTS_TOKEN（請設定環境變數或 ~/.config/deals-radar/travelpayouts.env）",
            file=sys.stderr,
        )
        return 1

    cfg = json.loads(ROUTES_FILE.read_text(encoding="utf-8"))
    routes = cfg.get("routes") or []
    now_dt = datetime.now(timezone.utc).astimezone()
    now_iso = now_dt.isoformat(timespec="seconds")

    if monthly_only:
        fetch_and_write_monthly(token, routes, now_iso)
        write_summary(routes, now_iso)
        return 0

    months = next_months(3)
    today_str = now_dt.strftime("%Y-%m-%d")

    HISTORY_FILE.parent.mkdir(parents=True, exist_ok=True)
    hits = 0
    misses = 0
    errors = 0
    new_lines: list[str] = []

    for r in routes:
        rid = r["id"]
        origin = r["origin"]
        dest = r["destination"]
        best_offer: dict | None = None
        had_error = False
        last_err = ""

        for m_idx, dep_month in enumerate(months):
            if m_idx > 0:
                time.sleep(0.3)
            try:
                offers = query_month(token, origin, dest, dep_month)
                for off in offers:
                    price = off.get("price")
                    if not isinstance(price, (int, float)) or price <= 0:
                        continue
                    if best_offer is None or price < best_offer["price"]:
                        best_offer = off
            except Exception as exc:  # noqa: BLE001 — 單月失敗不中斷
                had_error = True
                last_err = type(exc).__name__

        if best_offer is not None:
            hits += 1
            rec = {
                "fetched_at": now_iso,
                "date": today_str,
                "route_id": rid,
                "origin": origin,
                "destination": dest,
                "destination_city": r["destination_city"],
                "price": int(best_offer["price"]),
                "currency": "TWD",
                "departure_at": best_offer.get("departure_at"),
                "return_at": best_offer.get("return_at"),
                "airline": best_offer.get("airline"),
                "transfers": best_offer.get("transfers"),
                "window_months": months,
                "status": "ok",
            }
            print(
                f"[ok] {origin}->{dest} ({r['destination_city']}): NT${rec['price']:,} "
                f"| 出發 {str(rec['departure_at'] or '')[:10]} | 航司 {rec['airline']} | 轉機 {rec['transfers']}"
            )
        elif had_error:
            errors += 1
            rec = {
                "fetched_at": now_iso,
                "date": today_str,
                "route_id": rid,
                "origin": origin,
                "destination": dest,
                "destination_city": r["destination_city"],
                "price": None,
                "currency": "TWD",
                "departure_at": None,
                "return_at": None,
                "airline": None,
                "transfers": None,
                "window_months": months,
                "status": f"error:{last_err}",
            }
            print(f"[warn] {origin}->{dest} ({r['destination_city']}): 查詢錯誤 ({last_err})", file=sys.stderr)
        else:
            misses += 1
            rec = {
                "fetched_at": now_iso,
                "date": today_str,
                "route_id": rid,
                "origin": origin,
                "destination": dest,
                "destination_city": r["destination_city"],
                "price": None,
                "currency": "TWD",
                "departure_at": None,
                "return_at": None,
                "airline": None,
                "transfers": None,
                "window_months": months,
                "status": "miss",
            }
            print(f"[miss] {origin}->{dest} ({r['destination_city']}): 未來 1-3 個月暫無快取價")

        new_lines.append(json.dumps(rec, ensure_ascii=False))
        time.sleep(0.3)

    with HISTORY_FILE.open("a", encoding="utf-8") as fh:
        for line in new_lines:
            fh.write(line + "\n")

    write_summary(routes, now_iso)
    try:
        fetch_and_write_monthly(token, routes, now_iso)
    except Exception as exc:  # noqa: BLE001 — 月曆失敗不影響每日歷史
        print(f"[warn] 未來 12 個月月曆更新失敗（{exc}）", file=sys.stderr)
    print(
        f"[done] 機票歷史已追加至 {HISTORY_FILE}，命中 {hits}/{len(routes)} 條 "
        f"（miss={misses}, error={errors}），彙總已寫入 {SUMMARY_FILE}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
