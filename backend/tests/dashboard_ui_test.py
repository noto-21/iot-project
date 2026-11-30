"""verify real-data dashboard presentation and the single-sensor demo contract."""

import os
import unittest
from unittest.mock import patch

import httpx
from dash import no_update

from backend.api.routes import create_app
from backend.ingestion.demo_source import demo_values
from Webpage.dashboard import INITIAL_ROOMS, app, refresh_data, render_data
from Webpage.data_client import snapshot


class DashboardTests(unittest.TestCase):
    @patch.dict(os.environ, {"IOT_SAMI_TOKEN": "test-read-token"})
    def test_adapter_fetches_stored_readings_using_server_side_auth(self):
        now = "2026-11-29T10:00:00+00:00"
        rows = [
            dict(
                device_id=f"temp-sensor-{n:03}",
                room_name=f"room {n}",
                timestamp=now,
                temperature_c=22.0,
                temperature_status="normal",
                reported_status="active",
                prediction_status="scored",
                is_anomaly=False,
                anomaly_score=0.1,
            )
            for n in range(1, 5)
        ]
        requests = []

        def handler(request):
            requests.append(request)
            if request.url.path == "/quality":
                body = dict(accepted=4, rejected=0, duplicates=0, converted_readings=0)
            elif request.url.path == "/alerts":
                body = {"items": []}
            elif request.url.path == "/readings/latest":
                body = {"items": rows}
            else:
                body = {"items": [rows[0]]}
            return httpx.Response(200, json=body)

        client = httpx.Client(
            transport=httpx.MockTransport(handler),
            base_url="http://test",
            headers={"Authorization": "Bearer test-read-token"},
        )
        with patch("Webpage.data_client.httpx.Client", return_value=client):
            result = snapshot()
        self.assertEqual(len(result["rooms"]), 4)
        self.assertEqual(result["prediction_status"], "scored")
        self.assertEqual(len(requests), 7)
        self.assertTrue(
            all(r.headers["Authorization"] == "Bearer test-read-token" for r in requests)
        )
        self.assertNotIn("test-read-token", str(result))

    def test_only_four_registered_rooms_and_no_browser_simulation(self):
        self.assertEqual(set(INITIAL_ROOMS), {f"temp-sensor-{n:03}" for n in range(1, 5)})
        client = app.server.test_client()
        response = client.get("/_dash-layout")
        self.assertEqual(response.status_code, 200)
        text = response.get_data(as_text=True)
        self.assertNotIn("btn-heat", text)
        self.assertNotIn("temp-sensor-005", text)
        self.assertIn('"interval":2000', text)

    def test_no_readings_shows_waiting_instead_of_example_temperatures(self):
        floor, inspector, summary, figure, alerts = render_data(None, "temp-sensor-004")
        self.assertEqual(len(floor), 5)
        self.assertEqual(len(summary), 4)
        self.assertEqual(len(figure.data), 4)
        self.assertTrue(all(len(trace.x) == 0 for trace in figure.data))
        self.assertIn("waiting", str(inspector))

    def test_saved_anomaly_and_measurement_history_are_rendered(self):
        point = dict(timestamp="2026-11-29T10:00:00+00:00", temperature_c=28.0, is_anomaly=True)
        data = {
            "rooms": [
                dict(
                    device_id="temp-sensor-004",
                    temperature_c=28.0,
                    fresh=True,
                    prediction_status="scored",
                    is_anomaly=True,
                    anomaly_score=0.99,
                    age_seconds=2,
                    status="hot",
                    history=[point],
                )
            ],
            "alerts": [],
        }
        floor, inspector, summary, figure, alerts = render_data(data, "temp-sensor-004")
        self.assertIn("0.990", str(inspector))
        self.assertIn("28.00", str(inspector))
        self.assertEqual(list(figure.data[-1].y), [28.0])
        self.assertEqual(figure.data[-1].mode, "markers")

    @patch("Webpage.dashboard.snapshot", side_effect=httpx.ConnectError("unavailable"))
    def test_failed_api_refresh_keeps_previous_data_with_visible_error(self, _):
        data, status = refresh_data(1)
        self.assertIs(data, no_update)
        self.assertIn("unavailable", status)

    def test_production_api_has_no_fake_write_routes(self):
        paths = create_app().openapi()["paths"]
        self.assertFalse(any(path.startswith("/fake") for path in paths))
        for path in ("/anomalies", "/comparisons", "/sensors/status", "/readings/latest"):
            self.assertIn(path, paths)

    def test_fault_changes_only_basement_and_reaches_high_bias_within_30_seconds(self):
        baseline = demo_values(0)
        fault = demo_values(26)
        self.assertGreater(fault["temp-sensor-004"] - baseline["temp-sensor-004"], 6.8)
        for sensor in range(1, 4):
            device = f"temp-sensor-{sensor:03}"
            for second in range(31):
                self.assertLessEqual(abs(demo_values(second)[device] - (22 + sensor * 0.1)), 0.09)
