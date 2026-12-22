#!/usr/bin/env python3
"""Unit tests (mocked, offline) for scripts/fetch_ignav.py."""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import fetch_ignav as fi  # noqa: E402


class _FakeResponse:
    def __init__(self, payload: dict, status_code: int = 200) -> None:
        self._payload = payload
        self.status_code = status_code

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")

    def json(self) -> dict:
        return self._payload


class _FakeSession:
    def __init__(self, payload: dict) -> None:
        self.payload = payload
        self.calls: list[dict] = []

    def post(self, url: str, headers: dict, json: dict, timeout: int):  # noqa: A002
        self.calls.append({"url": url, "headers": headers, "json": json, "timeout": timeout})
        return _FakeResponse(self.payload)


class TestIgnavModule(unittest.TestCase):
    def test_missing_key_does_not_call_api_or_write_fake_data(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fake_env = Path(tmp) / "missing.env"
            fake_hist = Path(tmp) / "history.jsonl"
            with mock.patch.dict(os.environ, {}, clear=True):
                self.assertEqual(fi.load_ignav_api_key(fake_env), "")
            with self.assertRaises(ValueError):
                fi.collect_ignav_prices(
                    [{"id": "tpe-nrt", "origin": "TPE", "destination": "NRT"}],
                    api_key="",
                    quota_guard=fi.QuotaGuard(Path(tmp) / "q.json"),
                    history_file=fake_hist,
                )
            self.assertFalse(fake_hist.exists())

    def test_load_key_from_config_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env_file = Path(tmp) / "ignav.env"
            env_file.write_text('# comment\nIGNAV_API_KEY="ig_test_mock_key"\n', encoding="utf-8")
            with mock.patch.dict(os.environ, {}, clear=True):
                self.assertEqual(fi.load_ignav_api_key(env_file), "ig_test_mock_key")

    def test_daily_quota_cap_10_enforced_across_routes_and_reruns(self) -> None:
        routes = [
            {"id": f"r-{i}", "origin": "TPE", "destination": "NRT", "destination_city": "東京"}
            for i in range(15)
        ]
        mock_payload = {
            "origin": "TPE",
            "destination": "NRT",
            "observed_at": "2026-12-22T07:00:00Z",
            "dates": [
                {"departure_date": "2027-01-20", "return_date": "2027-01-25", "status": "no_price", "price": None},
                {"departure_date": "2027-01-22", "return_date": "2027-01-27", "status": "priced", "price": {"amount": 8500, "currency": "TWD", "status": "verified"}},
            ],
        }
        with tempfile.TemporaryDirectory() as tmp:
            quota_file = Path(tmp) / "ignav_quota.json"
            hist_file = Path(tmp) / "flight_history.jsonl"
            session = _FakeSession(mock_payload)
            day1 = datetime(2026, 12, 22, 15, 0, tzinfo=timezone(timedelta(hours=8)))

            res1 = fi.collect_ignav_prices(
                routes,
                api_key="ig_mock_key",
                quota_guard=fi.QuotaGuard(quota_file, daily_limit=10, today_str="2026-12-22"),
                history_file=hist_file,
                session=session,
                now_dt=day1,
            )
            self.assertEqual(res1["fetched"], 10)
            self.assertTrue(res1["stopped_by_quota"])
            self.assertEqual(res1["quota_remaining"], 0)
            self.assertEqual(len(session.calls), 10)

            # 同日重跑：硬上限擋下，0 次請求
            res2 = fi.collect_ignav_prices(
                routes,
                api_key="ig_mock_key",
                quota_guard=fi.QuotaGuard(quota_file, daily_limit=10, today_str="2026-12-22"),
                history_file=hist_file,
                session=session,
                now_dt=day1,
            )
            self.assertEqual(res2["fetched"], 0)
            self.assertTrue(res2["stopped_by_quota"])
            self.assertEqual(len(session.calls), 10)

            # 隔日換日重置：可再查，且 lifetime_count 保留
            res3 = fi.collect_ignav_prices(
                routes[:2],
                api_key="ig_mock_key",
                quota_guard=fi.QuotaGuard(quota_file, daily_limit=10, today_str="2026-12-23"),
                history_file=hist_file,
                session=session,
                now_dt=day1 + timedelta(days=1),
            )
            self.assertEqual(res3["fetched"], 2)
            self.assertEqual(res3["quota_remaining"], 8)
            saved = json.loads(quota_file.read_text(encoding="utf-8"))
            self.assertEqual(saved["lifetime_count"], 12)

    def test_cheapest_dates_openapi_contract_and_jsonl_append(self) -> None:
        mock_payload = {
            "origin": "TPE",
            "destination": "KIX",
            "observed_at": "2026-12-22T07:05:00Z",
            "dates": [
                {"departure_date": "2027-01-20", "return_date": "2027-01-25", "status": "no_price", "price": None},
                {"departure_date": "2027-01-21", "return_date": "2027-01-26", "status": "priced", "price": {"amount": 9200, "currency": "TWD", "status": "verified"}},
                {"departure_date": "2027-01-22", "return_date": "2027-01-27", "status": "priced", "price": {"amount": 7800, "currency": "TWD", "status": "verified"}},
            ],
        }
        with tempfile.TemporaryDirectory() as tmp:
            hist_file = Path(tmp) / "flight_history.jsonl"
            session = _FakeSession(mock_payload)
            res = fi.collect_ignav_prices(
                [{"id": "tpe-kix", "origin": "TPE", "destination": "KIX", "destination_city": "大阪關西"}],
                api_key="ig_mock_key",
                quota_guard=fi.QuotaGuard(Path(tmp) / "q.json", daily_limit=10, today_str="2026-12-22"),
                history_file=hist_file,
                start_date="2027-01-15",
                end_date="2027-02-14",
                stay_days=5,
                session=session,
                now_dt=datetime(2026, 12, 22, 15, 0, tzinfo=timezone(timedelta(hours=8))),
            )
            self.assertEqual(res["hits"], 1)
            call = session.calls[0]
            self.assertEqual(call["url"], "https://ignav.com/api/fares/cheapest-dates")
            self.assertEqual(call["headers"]["X-Api-Key"], "ig_mock_key")
            self.assertNotIn("currency", call["json"])
            self.assertEqual(call["json"]["market"], "TW")
            self.assertEqual(call["json"]["stay_days"], 5)

            rows = [json.loads(line) for line in hist_file.read_text(encoding="utf-8").splitlines()]
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["price"], 7800)
            self.assertEqual(rows[0]["departure_at"], "2027-01-22")
            self.assertEqual(rows[0]["source"], "ignav")
            self.assertEqual(rows[0]["currency"], "TWD")

    def test_mean_2sd_under_14_days_returns_tracking_only(self) -> None:
        recs = [
            {"date": f"2026-12-{d:02d}", "route_id": "tpe-nrt", "price": 8000, "currency": "TWD", "status": "ok"}
            for d in range(1, 10)
        ]
        st = fi.compute_route_mean_2sd(recs, "tpe-nrt", min_days=14)
        self.assertFalse(st["stats_ready"])
        self.assertEqual(st["status_label"], "追蹤中")
        self.assertIsNone(st["mean"])
        self.assertIsNone(st["threshold_mean_2sd"])
        self.assertFalse(st["is_anomaly_2sd"])

    def test_mean_2sd_at_14_days_detects_anomaly_and_normal(self) -> None:
        base = date(2026, 12, 1)
        normal_prices = [8000, 8100, 7900, 8050, 7950, 8000, 8100, 7900, 8000, 8050, 7950, 8000, 8050, 8000]
        normal_recs = [
            {"date": (base + timedelta(days=i)).isoformat(), "route_id": "tpe-nrt", "price": p, "currency": "TWD", "status": "ok"}
            for i, p in enumerate(normal_prices)
        ]
        st_norm = fi.compute_route_mean_2sd(normal_recs, "tpe-nrt", min_days=14)
        self.assertTrue(st_norm["stats_ready"])
        self.assertFalse(st_norm["is_anomaly_2sd"])

        anom_recs = list(normal_recs[:-1]) + [
            {"date": (base + timedelta(days=13)).isoformat(), "route_id": "tpe-nrt", "price": 5000, "currency": "TWD", "status": "ok"}
        ]
        st_anom = fi.compute_route_mean_2sd(anom_recs, "tpe-nrt", min_days=14)
        self.assertTrue(st_anom["stats_ready"])
        self.assertTrue(st_anom["is_anomaly_2sd"])
        self.assertLessEqual(st_anom["latest_price"], st_anom["threshold_mean_2sd"])


if __name__ == "__main__":
    unittest.main()
