#!/usr/bin/env python3
"""
撿漏吧 (Deals Radar) — 台灣中油每週官方零售牌價抓取模組（免 API Key）。

來源：
  https://vipmbr.cpc.com.tw/CPCSTN/ListPriceWebService.asmx/getCPCMainProdListPrice_XML
  官方公開 XML WebService（已實測 HTTP 200），失敗時保留既有 public/data/oil_price.json 不中斷。
"""
from __future__ import annotations

import json
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import requests

ROOT = Path(__file__).resolve().parent.parent
OIL_OUTPUT = ROOT / "public" / "data" / "oil_price.json"
CPC_XML_URL = (
    "https://vipmbr.cpc.com.tw/CPCSTN/ListPriceWebService.asmx/getCPCMainProdListPrice_XML"
)
UA = "DealsRadar/1.0 (deals.mintung.com; contact via Threads @beigou0427)"
TIMEOUT = 15
TAIPEI_TZ = timezone(timedelta(hours=8))


def _roc_to_iso(roc_str: str) -> str:
    """將民國年日期 '1151221' 轉為 '2026-12-21'。"""
    s = re.sub(r"\D", "", roc_str or "")
    if len(s) == 7:
        year = int(s[:3]) + 1911
        return f"{year:04d}-{int(s[3:5]):02d}-{int(s[5:7]):02d}"
    if len(s) == 6:
        year = int(s[:2]) + 1911
        return f"{year:04d}-{int(s[2:4]):02d}-{int(s[4:6]):02d}"
    return roc_str.strip()


def fetch_oil_price(output_path: Path = OIL_OUTPUT) -> dict[str, Any]:
    """抓取台灣中油官方零售牌價並寫入 public/data/oil_price.json。"""
    resp = requests.get(CPC_XML_URL, headers={"User-Agent": UA}, timeout=TIMEOUT)
    resp.raise_for_status()
    root = ET.fromstring(resp.text)

    prices: dict[str, float] = {}
    effective_date = ""
    for tb in root.findall(".//Table"):
        kind = (tb.findtext("型別名稱") or "").strip()
        if "汽柴油零售" not in kind:
            continue
        name = (tb.findtext("產品名稱") or "").strip()
        raw_price = (tb.findtext("參考牌價_金額") or "").strip()
        raw_eff = (tb.findtext("牌價生效日期") or "").strip()
        try:
            val = round(float(raw_price), 1)
        except ValueError:
            continue
        if name == "92無鉛汽油":
            prices["g92"] = val
        elif name == "95無鉛汽油":
            prices["g95"] = val
        elif name == "98無鉛汽油":
            prices["g98"] = val
        elif name == "超級柴油":
            prices["diesel"] = val
        if raw_eff and not effective_date:
            effective_date = _roc_to_iso(raw_eff)

    if len(prices) < 4:
        raise ValueError(f"中油牌價欄位不完整：{prices}")

    payload = {
        "updated_at": datetime.now(TAIPEI_TZ).isoformat(timespec="seconds"),
        "effective_date": effective_date,
        "source": "台灣中油官方零售牌價",
        "source_url": "https://www.cpc.com.tw/",
        "prices": prices,
        "unit": "元／公升",
        "note": "每週日中午 12:00 中油公告下週調幅，週一 00:00 生效（實際以加油站現場牌價為準）。",
    }
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return payload


if __name__ == "__main__":
    data = fetch_oil_price()
    print(f"[ok] 中油油價已寫入 {OIL_OUTPUT}: {data['effective_date']} {data['prices']}")
