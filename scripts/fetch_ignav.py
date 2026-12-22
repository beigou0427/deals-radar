#!/usr/bin/env python3
"""
撿漏吧 (Deals Radar) — Ignav 現金機票價格追蹤與 Mean-2SD 統計模組。

安全與配額原則：
  - API Key 僅從環境變數 IGNAV_API_KEY 或 ~/.config/deals-radar/ignav.env（chmod 600）讀取，
    絕不寫入 repo、log 或錯誤訊息。
  - Ignav 免費額度為一次性 1,000 次（不每月重置），內建 QuotaGuard 每日硬上限保護
    （預設 MAX_DAILY_REQUESTS = 10 次／日，寫入 ~/.config/deals-radar/ignav_quota.json），
    防止重試或重複執行耗光額度。
  - 尚無 API Key 時不會發送任何請求，也不寫入任何假價格至 data/flight_history.jsonl。
  - 累積天數未滿 14 天前，compute_route_mean_2sd() 僅回傳「追蹤中」，絕不提前宣稱 Mean-2SD。
  - 本模組僅串接 Ignav 官方 OpenAPI（POST /api/fares/cheapest-dates）；明確排除
    Skiplagged（違反航司條款）及 Kiwi／Apify 非官方爬蟲。
"""
from __future__ import annotations

import argparse
import json
import os
import statistics
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import requests

ROOT = Path(__file__).resolve().parent.parent
ROUTES_FILE = ROOT / "scripts" / "flight_routes.json"
HISTORY_FILE = ROOT / "data" / "flight_history.jsonl"
DEFAULT_ENV_FILE = Path.home() / ".config" / "deals-radar" / "ignav.env"
DEFAULT_QUOTA_FILE = Path.home() / ".config" / "deals-radar" / "ignav_quota.json"

IGNAV_BASE_URL = "https://ignav.com"
IGNAV_CHEAPEST_DATES_URL = f"{IGNAV_BASE_URL}/api/fares/cheapest-dates"
UA = "DealsRadar/1.0 (deals.mintung.com; contact via Threads @beigou0427)"
TIMEOUT = 25
MAX_DAILY_REQUESTS = 10
MIN_DAYS_FOR_STATS = 14
MAX_WINDOW_DAYS = 31  # OpenAPI 上限：含首尾 1~31 天
TAIPEI_TZ = timezone(timedelta(hours=8))


def load_ignav_api_key(env_file: Path = DEFAULT_ENV_FILE) -> str:
    """優先讀環境變數 IGNAV_API_KEY，其次讀 ~/.config/deals-radar/ignav.env。"""
    key = os.environ.get("IGNAV_API_KEY", "").strip()
    if key:
        return key
    if env_file.exists():
        for raw_line in env_file.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            if k.strip() == "IGNAV_API_KEY":
                return v.strip().strip('"').strip("'")
    return ""


class QuotaGuard:
    """每日請求次數硬上限守衛（預設 10 次／日，Asia/Taipei 換日重置）。"""

    def __init__(
        self,
        quota_file: Path = DEFAULT_QUOTA_FILE,
        daily_limit: int = MAX_DAILY_REQUESTS,
        today_str: str | None = None,
    ) -> None:
        self.quota_file = quota_file
        self.daily_limit = max(0, int(daily_limit))
        self.today_str = today_str or datetime.now(TAIPEI_TZ).strftime("%Y-%m-%d")

    def _load(self) -> dict[str, Any]:
        if not self.quota_file.exists():
            return {"date": self.today_str, "count": 0, "lifetime_count": 0}
        try:
            data = json.loads(self.quota_file.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            return {"date": self.today_str, "count": 0, "lifetime_count": 0}
        lifetime = int(data.get("lifetime_count") or 0)
        if data.get("date") != self.today_str:
            return {"date": self.today_str, "count": 0, "lifetime_count": lifetime}
        return {
            "date": self.today_str,
            "count": int(data.get("count") or 0),
            "lifetime_count": lifetime,
        }

    def _save(self, state: dict[str, Any]) -> None:
        self.quota_file.parent.mkdir(parents=True, exist_ok=True)
        self.quota_file.write_text(
            json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )

    def state(self) -> dict[str, Any]:
        return self._load()

    def remaining(self) -> int:
        st = self._load()
        return max(0, self.daily_limit - st["count"])

    def consume(self, n: int = 1) -> bool:
        """預先保留配額；若會超過每日上限則回傳 False 且不寫入。"""
        st = self._load()
        if st["count"] + n > self.daily_limit:
            return False
        st["count"] += n
        st["lifetime_count"] += n
        self._save(st)
        return True


def build_cheapest_dates_payload(
    origin: str,
    destination: str,
    start_date: str,
    end_date: str,
    stay_days: int | None = 5,
    adults: int = 1,
    cabin_class: str = "economy",
    market: str = "TW",
) -> dict[str, Any]:
    """組裝嚴格符合 Ignav OpenAPI 3.1.0 CheapestDatesRequest 的 payload。
    注意：additionalProperties=false，絕不夾帶未定義的 currency 欄位；
    幣別由 market（如 'TW'）決定。
    """
    d_start = datetime.strptime(start_date, "%Y-%m-%d").date()
    d_end = datetime.strptime(end_date, "%Y-%m-%d").date()
    span = (d_end - d_start).days + 1
    if span < 1 or span > MAX_WINDOW_DAYS:
        raise ValueError(f"departure_date_range 必須介於 1~{MAX_WINDOW_DAYS} 天（目前 {span} 天）")
    payload: dict[str, Any] = {
        "origin": origin.upper(),
        "destination": destination.upper(),
        "departure_date_range": {"start": start_date, "end": end_date},
        "adults": int(adults),
        "cabin_class": cabin_class,
        "market": market.upper(),
    }
    if stay_days is not None:
        payload["stay_days"] = int(stay_days)
    return payload


def parse_cheapest_dates_response(payload: dict[str, Any]) -> dict[str, Any] | None:
    """從 CheapestDatesResponseModel 挑選最低且 status=='priced' 的票價日期。"""
    dates = payload.get("dates")
    if not isinstance(dates, list):
        return None
    best: dict[str, Any] | None = None
    best_amount: float | None = None
    for row in dates:
        if not isinstance(row, dict) or row.get("status") != "priced":
            continue
        price_obj = row.get("price")
        if not isinstance(price_obj, dict):
            continue
        amount = price_obj.get("amount")
        if not isinstance(amount, (int, float)) or amount <= 0:
            continue
        if best_amount is None or float(amount) < best_amount:
            best_amount = float(amount)
            best = {
                "price": int(round(amount)),
                "currency": str(price_obj.get("currency") or "TWD").upper(),
                "price_status": str(price_obj.get("status") or "unverified"),
                "departure_at": row.get("departure_date"),
                "return_at": row.get("return_date"),
                "observed_at": payload.get("observed_at"),
            }
    return best


def fetch_cheapest_dates(
    api_key: str,
    origin: str,
    destination: str,
    start_date: str,
    end_date: str,
    *,
    stay_days: int | None = 5,
    cabin_class: str = "economy",
    market: str = "TW",
    quota_guard: QuotaGuard | None = None,
    session: Any = None,
) -> dict[str, Any]:
    """呼叫 POST /api/fares/cheapest-dates（含每日上限配額檢查）。"""
    if quota_guard is not None and not quota_guard.consume(1):
        raise RuntimeError(
            f"已達 Ignav 每日上限 {quota_guard.daily_limit} 次保護，本日停止呼叫 API。"
        )
    payload = build_cheapest_dates_payload(
        origin=origin,
        destination=destination,
        start_date=start_date,
        end_date=end_date,
        stay_days=stay_days,
        cabin_class=cabin_class,
        market=market,
    )
    headers = {
        "User-Agent": UA,
        "Accept": "application/json",
        "Content-Type": "application/json",
        "X-Api-Key": api_key,
    }
    http = session or requests
    resp = http.post(IGNAV_CHEAPEST_DATES_URL, headers=headers, json=payload, timeout=TIMEOUT)
    resp.raise_for_status()
    return resp.json()


def load_history_records(history_file: Path = HISTORY_FILE) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    if not history_file.exists():
        return records
    for raw in history_file.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict):
            records.append(obj)
    return records


def compute_route_mean_2sd(
    records: list[dict[str, Any]],
    route_id: str,
    currency: str = "TWD",
    min_days: int = MIN_DAYS_FOR_STATS,
) -> dict[str, Any]:
    """以每日最低價計算航線 Mean-2SD 異常低價基準。
    嚴格規則：唯一有效天數 < min_days（預設 14 天）時，只回傳「追蹤中」，不計算或宣稱 Mean-2SD。
    """
    daily_min: dict[str, float] = {}
    target_ccy = currency.upper()
    for rec in records:
        if rec.get("route_id") != route_id:
            continue
        if rec.get("status") != "ok":
            continue
        if str(rec.get("currency") or "").upper() != target_ccy:
            continue
        price = rec.get("price")
        day = str(rec.get("date") or "").strip()
        if not day or not isinstance(price, (int, float)) or price <= 0:
            continue
        val = float(price)
        if day not in daily_min or val < daily_min[day]:
            daily_min[day] = val

    ordered_days = sorted(daily_min.keys())
    days_collected = len(ordered_days)
    latest_date = ordered_days[-1] if ordered_days else None
    latest_price = daily_min[latest_date] if latest_date else None

    if days_collected < min_days:
        return {
            "route_id": route_id,
            "currency": target_ccy,
            "days_collected": days_collected,
            "min_days_required": min_days,
            "stats_ready": False,
            "status_label": "追蹤中",
            "latest_date": latest_date,
            "latest_price": latest_price,
            "mean": None,
            "sd": None,
            "threshold_mean_2sd": None,
            "z_score": None,
            "is_anomaly_2sd": False,
        }

    prices = [daily_min[d] for d in ordered_days]
    mean = statistics.mean(prices)
    sd = statistics.stdev(prices) if len(prices) >= 2 else 0.0
    threshold = mean - 2.0 * sd
    z_score = ((latest_price - mean) / sd) if (sd > 0 and latest_price is not None) else None
    is_anomaly = bool(sd > 0 and latest_price is not None and latest_price <= threshold)

    return {
        "route_id": route_id,
        "currency": target_ccy,
        "days_collected": days_collected,
        "min_days_required": min_days,
        "stats_ready": True,
        "status_label": "異常低價（≤ Mean-2SD）" if is_anomaly else "正常區間",
        "latest_date": latest_date,
        "latest_price": latest_price,
        "mean": round(mean, 2),
        "sd": round(sd, 2),
        "threshold_mean_2sd": round(threshold, 2),
        "z_score": round(z_score, 3) if z_score is not None else None,
        "is_anomaly_2sd": is_anomaly,
    }


def collect_ignav_prices(
    routes: list[dict[str, Any]],
    *,
    api_key: str,
    quota_guard: QuotaGuard,
    history_file: Path = HISTORY_FILE,
    start_date: str | None = None,
    end_date: str | None = None,
    stay_days: int = 5,
    max_routes: int | None = None,
    dry_run: bool = False,
    session: Any = None,
    now_dt: datetime | None = None,
) -> dict[str, Any]:
    """依序查詢航線並 append 真實最低價至 flight_history.jsonl（受每日上限保護）。"""
    if not api_key:
        raise ValueError("缺少 IGNAV_API_KEY（請設定環境變數或 ~/.config/deals-radar/ignav.env）")

    now = now_dt or datetime.now(TAIPEI_TZ)
    now_iso = now.isoformat(timespec="seconds")
    today_str = now.strftime("%Y-%m-%d")
    if start_date is None:
        start_date = (now.date() + timedelta(days=30)).isoformat()
    if end_date is None:
        end_date = (datetime.strptime(start_date, "%Y-%m-%d").date() + timedelta(days=30)).isoformat()

    targets = routes[:max_routes] if max_routes is not None else routes
    fetched = 0
    hits = 0
    misses = 0
    errors = 0
    stopped_by_quota = False
    new_records: list[dict[str, Any]] = []

    for r in targets:
        if quota_guard.remaining() <= 0:
            stopped_by_quota = True
            break
        rid = r["id"]
        origin = r["origin"]
        dest = r["destination"]
        city = r.get("destination_city", dest)
        try:
            raw = fetch_cheapest_dates(
                api_key=api_key,
                origin=origin,
                destination=dest,
                start_date=start_date,
                end_date=end_date,
                stay_days=stay_days,
                quota_guard=quota_guard,
                session=session,
            )
            fetched += 1
            best = parse_cheapest_dates_response(raw)
            if best is not None:
                hits += 1
                rec = {
                    "fetched_at": now_iso,
                    "date": today_str,
                    "route_id": rid,
                    "origin": origin,
                    "destination": dest,
                    "destination_city": city,
                    "price": best["price"],
                    "currency": best["currency"],
                    "departure_at": best["departure_at"],
                    "return_at": best["return_at"],
                    "airline": None,
                    "transfers": None,
                    "source": "ignav",
                    "price_status": best["price_status"],
                    "observed_at": best["observed_at"],
                    "status": "ok",
                }
            else:
                misses += 1
                rec = {
                    "fetched_at": now_iso,
                    "date": today_str,
                    "route_id": rid,
                    "origin": origin,
                    "destination": dest,
                    "destination_city": city,
                    "price": None,
                    "currency": "TWD",
                    "departure_at": None,
                    "return_at": None,
                    "airline": None,
                    "transfers": None,
                    "source": "ignav",
                    "price_status": None,
                    "observed_at": raw.get("observed_at"),
                    "status": "miss",
                }
        except Exception as exc:  # noqa: BLE001 — 單一航線失敗不中斷整體流程
            fetched += 1
            errors += 1
            rec = {
                "fetched_at": now_iso,
                "date": today_str,
                "route_id": rid,
                "origin": origin,
                "destination": dest,
                "destination_city": city,
                "price": None,
                "currency": "TWD",
                "departure_at": None,
                "return_at": None,
                "airline": None,
                "transfers": None,
                "source": "ignav",
                "price_status": None,
                "observed_at": None,
                "status": f"error:{type(exc).__name__}",
            }
        new_records.append(rec)

    if not dry_run and new_records:
        history_file.parent.mkdir(parents=True, exist_ok=True)
        with history_file.open("a", encoding="utf-8") as fh:
            for rec in new_records:
                fh.write(json.dumps(rec, ensure_ascii=False) + "\n")

    return {
        "fetched": fetched,
        "hits": hits,
        "misses": misses,
        "errors": errors,
        "stopped_by_quota": stopped_by_quota,
        "quota_remaining": quota_guard.remaining(),
        "records": new_records,
    }


def _print_stats(routes: list[dict[str, Any]], history_file: Path) -> None:
    records = load_history_records(history_file)
    print(f"[stats] 歷史檔案：{history_file}（共 {len(records)} 筆）")
    for r in routes:
        st = compute_route_mean_2sd(records, r["id"], currency="TWD", min_days=MIN_DAYS_FOR_STATS)
        if st["stats_ready"]:
            print(
                f"  - {r['origin']}->{r['destination']} ({r['destination_city']}): "
                f"{st['days_collected']} 天 | 均價 NT${st['mean']:,.0f} | SD {st['sd']:,.0f} | "
                f"門檻 NT${st['threshold_mean_2sd']:,.0f} | {st['status_label']}"
            )
        else:
            latest = f"NT${int(st['latest_price']):,}" if st["latest_price"] is not None else "無"
            print(
                f"  - {r['origin']}->{r['destination']} ({r['destination_city']}): "
                f"{st['days_collected']}/{st['min_days_required']} 天 | 最新 {latest} | {st['status_label']}"
            )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Ignav 機票價格追蹤與 Mean-2SD 模組")
    parser.add_argument("--stats", action="store_true", help="僅檢視目前 flight_history.jsonl 統計狀態")
    parser.add_argument("--dry-run", action="store_true", help="查詢但不寫入 flight_history.jsonl")
    parser.add_argument("--limit", type=int, default=MAX_DAILY_REQUESTS, help="本次最多查詢航線數（仍受每日 10 次上限保護）")
    parser.add_argument("--stay-days", type=int, default=5, help="來回停留天數")
    args = parser.parse_args(argv)

    cfg = json.loads(ROUTES_FILE.read_text(encoding="utf-8"))
    routes = cfg.get("routes") or []

    if args.stats:
        _print_stats(routes, HISTORY_FILE)
        return 0

    api_key = load_ignav_api_key()
    if not api_key:
        print(
            "[info] 尚未設定 IGNAV_API_KEY，本次不發送請求且不寫入任何假價格。\n"
            f"       請建立 {DEFAULT_ENV_FILE}（chmod 600）寫入 IGNAV_API_KEY=<你的金鑰> 後再執行。",
            file=sys.stderr,
        )
        return 0

    guard = QuotaGuard(daily_limit=MAX_DAILY_REQUESTS)
    res = collect_ignav_prices(
        routes,
        api_key=api_key,
        quota_guard=guard,
        history_file=HISTORY_FILE,
        stay_days=args.stay_days,
        max_routes=min(args.limit, MAX_DAILY_REQUESTS),
        dry_run=args.dry_run,
    )
    print(
        f"[done] Ignav 查詢完成：fetched={res['fetched']} hits={res['hits']} "
        f"misses={res['misses']} errors={res['errors']} "
        f"stopped_by_quota={res['stopped_by_quota']} quota_remaining={res['quota_remaining']}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
