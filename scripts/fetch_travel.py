#!/usr/bin/env python3
"""
撿漏吧 (Deals Radar) — 反向旅遊雷達（機票參考價 × 未來 14 天好天氣排行）。

資料來源（皆免額外 API Key）：
  1. 本專案既有 public/data/flights_summary.json（Travelpayouts / Aviasales Data API 每日彙總）
  2. Open-Meteo 免費天氣預報 API（https://api.open-meteo.com/v1/forecast，未來 14 天）

誠實原則：
  - 明確標示機票查價日、參考出發日與天氣預報來源。
  - 機票歷史累積未滿 14 天前僅標示「追蹤中」，絕不宣稱極端統計低價或歷史百分位。
  - 綜合分數僅以當期 10 航線相對價格與未來 14 天降雨率／氣溫透明計算。
"""
from __future__ import annotations

import json
import re
import time
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent.parent
FLIGHTS_SUMMARY = ROOT / "public" / "data" / "flights_summary.json"
OPEN_METEO_URL = "https://api.open-meteo.com/v1/forecast"
UA = "DealsRadar/1.0 (deals.mintung.com; contact via Threads @beigou0427)"
TIMEOUT = 20

DEST_COORDS: dict[str, tuple[float, float]] = {
    "NRT": (35.6762, 139.6503),  # 東京成田
    "KIX": (34.6937, 135.5023),  # 大阪關西
    "OKA": (26.2124, 127.6809),  # 沖繩那霸
    "ICN": (37.5665, 126.9780),  # 首爾仁川
    "PUS": (35.1796, 129.0756),  # 釜山
    "BKK": (13.7563, 100.5018),  # 曼谷
    "SGN": (10.8231, 106.6297),  # 胡志明市
    "HKG": (22.3193, 114.1694),  # 香港
    "MFM": (22.1987, 113.5439),  # 澳門
}


def _fetch_weather(lat: float, lon: float) -> dict:
    params = {
        "latitude": lat,
        "longitude": lon,
        "daily": "temperature_2m_max,temperature_2m_min,precipitation_probability_max",
        "forecast_days": 14,
        "timezone": "auto",
    }
    last_exc: Exception | None = None
    for attempt in range(3):
        try:
            resp = requests.get(
                OPEN_METEO_URL,
                params=params,
                headers={"User-Agent": UA, "Accept": "application/json"},
                timeout=TIMEOUT,
            )
            resp.raise_for_status()
            data = resp.json()
            daily = data.get("daily") or {}
            times = daily.get("time") or []
            tmax = [float(x) for x in (daily.get("temperature_2m_max") or []) if x is not None]
            tmin = [float(x) for x in (daily.get("temperature_2m_min") or []) if x is not None]
            rain = [float(x) for x in (daily.get("precipitation_probability_max") or []) if x is not None]
            if not times or not tmax or not tmin or not rain:
                raise ValueError("Open-Meteo 回傳欄位不完整")
            avg_rain = sum(rain) / len(rain)
            sunny_days = sum(1 for r in rain if r <= 30.0)
            avg_tmax = sum(tmax) / len(tmax)
            avg_tmin = sum(tmin) / len(tmin)
            avg_temp = (avg_tmax + avg_tmin) / 2.0
            return {
                "avg_rain": avg_rain,
                "sunny_days": sunny_days,
                "days_n": len(rain),
                "avg_tmax": avg_tmax,
                "avg_tmin": avg_tmin,
                "avg_temp": avg_temp,
                "forecast_start": times[0],
                "forecast_end": times[-1],
            }
        except Exception as exc:  # noqa: BLE001
            last_exc = exc
            if attempt < 2:
                time.sleep(1.5 * (attempt + 1))
    raise last_exc  # type: ignore[misc]


def fetch_travel() -> list[dict]:
    """整合 flights_summary.json 10 航線與 Open-Meteo 14 天天氣，產出反向旅遊排行。"""
    summary = json.loads(FLIGHTS_SUMMARY.read_text(encoding="utf-8"))
    price_date = str(summary.get("updated_at") or "")[:10] or "未知"
    routes = [
        r for r in (summary.get("routes") or [])
        if r.get("latest_price_twd") and r.get("destination") in DEST_COORDS
    ]
    if not routes:
        raise ValueError("flights_summary.json 無可用航線資料")

    # 依目的地快取，避免 KIX（TPE/KHH 雙線）重複打兩次 API
    weather_by_dest: dict[str, dict] = {}
    unique_dests = []
    for r in routes:
        dest = r["destination"]
        if dest not in unique_dests:
            unique_dests.append(dest)
    for idx, dest in enumerate(unique_dests):
        if idx > 0:
            time.sleep(0.25)
        lat, lon = DEST_COORDS[dest]
        weather_by_dest[dest] = _fetch_weather(lat, lon)

    prices = [int(r["latest_price_twd"]) for r in routes]
    min_p, max_p = min(prices), max(prices)

    scored: list[tuple[float, int, dict, dict]] = []
    for r in routes:
        price = int(r["latest_price_twd"])
        w = weather_by_dest[r["destination"]]
        price_score = 50.0 if max_p == min_p else (max_p - price) / (max_p - min_p) * 100.0
        rain_component = max(0.0, 100.0 - w["avg_rain"])
        temp_component = max(0.0, 100.0 - abs(w["avg_temp"] - 22.0) * 4.5)
        weather_score = 0.70 * rain_component + 0.30 * temp_component
        total_score = round(0.55 * price_score + 0.45 * weather_score, 1)
        scored.append((total_score, price, r, w))

    scored.sort(key=lambda x: (-x[0], x[1]))

    items: list[dict] = []
    for rank, (total_score, price, r, w) in enumerate(scored, start=1):
        origin = r["origin"]
        dest = r["destination"]
        city = r["destination_city"]
        region = r["region"]
        dep_ymd = str(r.get("latest_departure_at") or "")[:10] or "待查"
        airline = r.get("latest_airline") or "—"
        transfers = int(r.get("latest_transfers") or 0)
        transfer_txt = "直飛" if transfers == 0 else f"轉機 {transfers} 次"
        status = r.get("tracking_status") or "追蹤中"
        days_collected = int(r.get("days_collected") or 0)
        stats_note = (
            f"累積第 {days_collected} 天"
            if not r.get("stats_ready")
            else f"已累積 {days_collected} 天"
        )

        dep_url_part = f"+on+{dep_ymd}" if re.match(r"^\d{4}-\d{2}-\d{2}$", dep_ymd) else ""
        items.append(
            {
                "id": f"travel-{r['route_id']}",
                "title": (
                    f"#{rank} {origin}→{dest} {city}（{region}）｜"
                    f"未來14天均雨率 {w['avg_rain']:.0f}% · {w['avg_tmin']:.0f}–{w['avg_tmax']:.0f}°C"
                ),
                "category": "travel",
                "original_price": None,
                "deal_price": f"來回 NT${price:,}",
                "code": None,
                "url": f"https://www.google.com/travel/flights?q=Flights+from+{origin}+to+{dest}{dep_url_part}",
                "expire_text": f"參考出發：{dep_ymd}｜查價日：{price_date}",
                "source_note": (
                    f"反向旅遊第 {rank} 名（便宜＋好天氣 {total_score} 分）："
                    f"未來 14 天（{w['forecast_start']}～{w['forecast_end']}）有 "
                    f"{w['sunny_days']}/{w['days_n']} 天降雨率 ≤30%，"
                    f"均溫 {w['avg_tmin']:.1f}–{w['avg_tmax']:.1f}°C；"
                    f"{transfer_txt}（{airline}）。"
                    f"追蹤狀態：{status}（{stats_note}，未滿 14 天僅供當期比價與天氣參考）。"
                ),
                "pinned": False,
                "image": None,
                "baseline_note": (
                    f"機票參考價：Aviasales Data API（查價日 {price_date}，出發 {dep_ymd}）"
                    f"｜天氣來源：Open-Meteo 未來 14 天預報（均雨率 {w['avg_rain']:.0f}%）"
                ),
                "filter_pass": (
                    f"10 航線當期比價（55%）＋Open-Meteo 14 天天氣（45%）綜合 {total_score} 分"
                    f" · {status}（無歷史統計極端值宣稱）"
                ),
                "direct_claim": True,
                "action_type": "direct_link",
            }
        )
    return items


if __name__ == "__main__":
    ranked = fetch_travel()
    print(f"[ok] 反向旅遊雷達: {len(ranked)} 條")
    for it in ranked:
        print(f"  - [{it['id']}] {it['deal_price']} | {it['title']}")
        print(f"      {it['baseline_note']}")
