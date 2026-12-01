"""ten dashboard feature tests using noah's message schema and a temporary database."""

# file flow:
# exercise dashboard response shapes and calculations against disposable test data.

import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from backend.api.auth import Principal, authenticated_user
from backend.api.routes import create_app
from backend.ingestion.subscriber import ingest
from backend.tests.sqlite_repository import Database


class DashboardFeatureTests(unittest.TestCase):
    def setUp(self):
        # these route contracts explicitly exercise the model-disabled configuration.
        self.enterContext(patch.dict("os.environ", {"IOT_MODEL_ENABLED": "false"}))
        self.temp = tempfile.TemporaryDirectory()
        self.db = Database(Path(self.temp.name) / "test.sqlite3")
        app = create_app(self.db)
        app.dependency_overrides[authenticated_user] = lambda: Principal(role="admin")
        self.client = TestClient(app)
        self.now = datetime(2026, 11, 22, 12, 0, tzinfo=timezone.utc)

        # freeze the api clock so freshness and window tests do not depend on execution time.
        self.clock = patch("backend.api.dashboard_stream.datetime", wraps=datetime)
        self.mock_datetime = self.clock.start()
        self.mock_datetime.now.return_value = self.now
        validator_clock = patch("backend.ingestion.validation.datetime", wraps=datetime)
        validator_datetime = validator_clock.start()
        validator_datetime.now.return_value = self.now
        self.addCleanup(validator_clock.stop)
        self.addCleanup(self.clock.stop)
        self.addCleanup(self.temp.cleanup)
        self.addCleanup(self.client.close)

    def send(self, value=22, device="temp-sensor-001", seconds=0, units="C", status="active"):
        payload = {
            "device_id": device,
            "timestamp": (self.now + timedelta(seconds=seconds)).isoformat(),
            "metrics": {"temperature": value, "units": units},
            "status": status,
        }
        return ingest(self.db, json.dumps(payload), f"iot/sensors/{device}/temperature")

    def get(self, route, **params):
        response = self.client.get(route, params=params)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def test_01_current_temperatures_use_latest_measurement(self):
        self.assertEqual(self.get("/readings/latest")["items"], [])
        self.send(24)
        self.send(20, seconds=-30)
        self.send(21, device="temp-sensor-002")
        rows = self.get("/readings/latest")["items"]
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["temperature_c"], 24)
        self.assertEqual(rows[0]["raw"]["metrics"]["temperature"], 24)
        self.assertEqual(len(Database(self.db.path).readings()), 3)

    def test_02_threshold_status_includes_boundaries(self):
        for value, expected in [(19, "cold"), (19.1, "normal"), (24.4, "normal"), (24.5, "hot")]:
            with self.subTest(temperature=value):
                self.send(value, device=f"sensor-{str(value).replace('.', '-')}")
                rows = self.get("/readings/latest")["items"]
                self.assertEqual(rows[-1]["temperature_status"], expected)
        thresholds = self.get("/readings/latest")["thresholds_c"]
        self.assertEqual(thresholds, {"cold_at_or_below": 19, "hot_at_or_above": 24.5})

    def test_03_history_filters_time_device_and_paginates(self):
        for seconds in [-30, -20, -10]:
            self.send(22, seconds=seconds)
        self.send(30, device="other")
        result = self.get(
            "/readings",
            device_id="temp-sensor-001",
            start=(self.now - timedelta(seconds=20)).isoformat(),
            limit=1,
            offset=1,
        )
        self.assertEqual(result["total"], 2)
        self.assertEqual(len(result["items"]), 1)
        self.assertEqual(
            result["items"][0]["timestamp"], (self.now - timedelta(seconds=10)).isoformat()
        )
        self.assertEqual(self.client.get("/readings?limit=0").status_code, 422)
        self.assertEqual(self.client.get("/readings?start=2026-01-01T00:00:00").status_code, 422)
        self.assertEqual(
            self.client.get(
                "/readings?start=2026-02-01T00:00:00Z&end=2026-01-01T00:00:00Z"
            ).status_code,
            422,
        )

    def test_04_statistics_calculates_filtered_values_and_empty_results(self):
        self.assertIsNone(self.get("/statistics")["average_c"])
        self.send(20, seconds=-20)
        self.send(24, seconds=-10)
        self.send(50, device="other")
        result = self.get("/statistics", device_id="temp-sensor-001")
        self.assertEqual(
            (result["count"], result["average_c"], result["minimum_c"], result["maximum_c"]),
            (2, 22, 20, 24),
        )
        result = self.get(
            "/statistics",
            device_id="temp-sensor-001",
            end=(self.now - timedelta(seconds=15)).isoformat(),
        )
        self.assertEqual(result["count"], 1)
        self.assertEqual(result["average_c"], 20)

    def test_05_trends_calculates_rates_and_handles_one_reading(self):
        self.send(99, seconds=-600)
        self.send(20, seconds=-60)
        self.send(21)
        self.send(23, device="cooling", seconds=-60)
        self.send(22, device="cooling")
        self.send(22, device="stable", seconds=-60)
        self.send(22, device="stable")
        self.send(22, device="new")
        rows = {r["device_id"]: r for r in self.get("/trends")["items"]}
        warming = rows["temp-sensor-001"]
        self.assertEqual(warming["reading_count"], 2)
        self.assertEqual(warming["rolling_average_c"], 20.5)
        self.assertEqual(warming["rate_c_per_minute"], 1)
        self.assertEqual(warming["trend"], "warming")
        self.assertEqual(rows["cooling"]["trend"], "cooling")
        self.assertEqual(rows["stable"]["trend"], "stable")
        self.assertEqual(rows["new"]["trend"], "insufficient_data")

    def test_06_comparisons_requires_fresh_active_multiple_sensors(self):
        self.send(22)
        result = self.get("/comparisons")
        self.assertEqual(result["status"], "insufficient_sensors")
        self.assertIsNone(result["items"][0]["difference_from_other_rooms_c"])
        self.send(26, device="kitchen")
        self.send(99, device="stale", seconds=-31)
        self.send(99, device="inactive", status="inactive")
        result = self.get("/comparisons")
        self.assertEqual(result["status"], "available")
        self.assertEqual(result["house_average_c"], 24)
        self.assertEqual(len(result["items"]), 2)
        kitchen = next(r for r in result["items"] if r["device_id"] == "kitchen")
        self.assertEqual(kitchen["other_rooms_average_c"], 22)
        self.assertEqual(kitchen["difference_from_other_rooms_c"], 4)

    def test_07_anomaly_panel_reports_model_unavailable(self):
        self.assertEqual(self.get("/anomalies")["items"], [])
        self.send(40)
        result = self.get("/anomalies")
        self.assertEqual(result["prediction_status"], "not_ready")
        self.assertIsNone(result["items"][0]["is_anomaly"])
        self.assertIsNone(result["items"][0]["anomaly_score"])
        self.assertEqual(self.get("/health")["model"], "not_ready")

    def test_08_alerts_tracks_transitions_in_measurement_order(self):
        self.send(22)
        self.send(27, seconds=-30)
        self.send(28, seconds=-20)
        self.send(18, seconds=-10)
        result = self.get("/alerts")
        self.assertEqual(result["active_alert_count"], 0)
        self.assertEqual(result["total"], 4)
        self.assertEqual(
            [(r["type"], r["event"]) for r in result["items"]],
            [("cold", "resolved"), ("cold", "opened"), ("hot", "resolved"), ("hot", "opened")],
        )
        result = self.get("/alerts", limit=1, offset=1, device_id="temp-sensor-001")
        self.assertEqual(len(result["items"]), 1)
        self.assertEqual(self.get("/alerts", device_id="unknown")["items"], [])

    def test_09_sensor_status_distinguishes_fresh_stale_and_inactive(self):
        self.send(22)
        self.send(22, device="stale", seconds=-31)
        self.send(22, device="inactive", status="inactive")
        rows = {r["device_id"]: r for r in self.get("/sensors/status")["items"]}
        self.assertEqual(rows["temp-sensor-001"]["status"], "fresh")
        self.assertEqual(rows["stale"]["status"], "stale")
        self.assertEqual(rows["inactive"]["status"], "stale")
        self.assertIn("last_received_at", rows["temp-sensor-001"])
        self.assertGreaterEqual(rows["temp-sensor-001"]["seconds_since_receipt"], 0)

    def test_10_quality_counts_rejections_duplicates_and_conversions(self):
        self.send("77", units="F")
        self.send("77", units="F")
        for bad in [None, True, "nan", "oops"]:
            with self.assertRaises(ValueError):
                self.send(bad)
        with self.assertRaises(ValueError):
            ingest(self.db, b"not json", "iot/sensors/x/temperature")
        payload = {
            "device_id": "x",
            "timestamp": self.now.isoformat(),
            "metrics": {"temperature": 22, "units": "C"},
            "status": "active",
        }
        with self.assertRaises(ValueError):
            ingest(self.db, payload, "iot/sensors/other/temperature")
        payload["timestamp"] = "2026-11-22T12:00:00"
        with self.assertRaises(ValueError):
            ingest(self.db, payload, "iot/sensors/x/temperature")
        result = self.get("/quality")
        self.assertEqual((result["accepted"], result["duplicates"], result["rejected"]), (1, 1, 7))
        self.assertEqual(result["converted_readings"], 1)
        self.assertEqual(result["filled_readings"], 0)
        self.assertIsNone(result["missing_readings"])
        self.assertEqual(self.get("/readings/latest")["items"][0]["temperature_c"], 25)
        self.assertEqual(self.get("/health")["storage"]["provider"], "sqlite_development")
        self.assertFalse(self.get("/health")["supabase"]["connected"])


if __name__ == "__main__":
    unittest.main()
