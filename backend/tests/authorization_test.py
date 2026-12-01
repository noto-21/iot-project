"""exercise real authentication dependencies with fake data, never cloud credentials."""

# file flow:
# exercise token authentication and role boundaries against an isolated fake repository.

import unittest
from datetime import datetime, timezone
from unittest.mock import patch

from fastapi.testclient import TestClient

from backend.api.auth import TokenAuthenticator
from backend.tests.demo_routes import create_demo_app as create_app
from backend.tests.fake_repository import FakeDatabase

TOKENS = {role: f"test-only-{role}-" + role[0] * 40 for role in ("noah", "sami", "admin")}


class AuthorizationTests(unittest.TestCase):
    def setUp(self):
        # permission tests use placeholder inference regardless of the private .env.
        self.enterContext(patch.dict("os.environ", {"IOT_MODEL_ENABLED": "false"}))
        self.database = FakeDatabase()
        self.client = TestClient(create_app(self.database, TokenAuthenticator(TOKENS)))
        self.addCleanup(self.client.close)
        self.payload = {
            "device_id": "fake-living-room",
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "metrics": {"temperature": 22.5, "units": "C"},
            "status": "active",
        }

    def headers(self, role):
        return {"Authorization": "Bearer " + TOKENS[role]}

    def write(self, role):
        return self.client.post("/fake/readings", headers=self.headers(role), json=self.payload)

    def test_noah_can_write_but_cannot_read(self):
        self.assertEqual(self.write("noah").status_code, 201)
        self.assertEqual(
            self.client.get("/fake/readings", headers=self.headers("noah")).status_code, 403
        )
        self.assertEqual(
            self.client.get("/readings/latest", headers=self.headers("noah")).status_code, 403
        )

    def test_sami_can_read_but_cannot_write(self):
        self.write("noah")
        response = self.client.get("/fake/readings", headers=self.headers("sami"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["items"][0]["temperature_c"], 22.5)
        self.assertEqual(self.write("sami").status_code, 403)
        self.assertEqual(len(self.database.readings()), 1)

    def test_admin_can_read_and_write(self):
        self.assertEqual(self.write("admin").status_code, 201)
        self.assertEqual(
            self.client.get("/fake/readings", headers=self.headers("admin")).status_code, 200
        )

    def test_missing_invalid_and_wrong_scheme_are_401(self):
        for headers in (
            {},
            {"Authorization": "Bearer invalid"},
            {"Authorization": "Basic not-a-token"},
        ):
            with self.subTest(headers=headers):
                self.assertEqual(
                    self.client.get("/fake/readings", headers=headers).status_code, 401
                )
                self.assertEqual(
                    self.client.post(
                        "/fake/readings", headers=headers, json=self.payload
                    ).status_code,
                    401,
                )
        self.assertEqual(self.database.readings(), [])

    def test_role_headers_and_body_cannot_escalate_access(self):
        headers = self.headers("noah") | {"X-Role": "admin", "X-User": "admin"}
        self.assertEqual(self.client.get("/fake/readings", headers=headers).status_code, 403)
        self.payload["role"] = "admin"
        self.assertEqual(self.write("noah").status_code, 422)

    def test_fake_write_cannot_modify_real_devices(self):
        self.payload["device_id"] = "temp-sensor-001"
        self.assertEqual(self.write("noah").status_code, 422)
        self.assertEqual(self.database.readings(), [])

    def test_fake_read_does_not_expose_other_data(self):
        self.write("noah")
        real = dict(self.database.readings()[0])
        real.update(device_id="real-device", raw={"source": "real"})
        with self.database._lock:
            self.database._rows[("real-device", real["timestamp"])] = real
        result = self.client.get("/fake/readings", headers=self.headers("sami")).json()
        self.assertEqual(result["total"], 1)
        self.assertEqual(result["items"][0]["device_id"], "fake-living-room")
        self.assertEqual(
            self.client.get(
                "/fake/readings?device_id=real-device", headers=self.headers("sami")
            ).status_code,
            422,
        )

    def test_all_dashboard_read_routes_require_read_permission(self):
        routes = [
            "/health",
            "/readings/latest",
            "/readings",
            "/statistics",
            "/trends",
            "/comparisons",
            "/anomalies",
            "/alerts",
            "/sensors/status",
            "/quality",
            "/daily-summary?day=2026-10-01",
        ]
        for route in routes:
            with self.subTest(route=route):
                self.assertEqual(self.client.get(route).status_code, 401)
                self.assertEqual(
                    self.client.get(route, headers=self.headers("noah")).status_code, 403
                )
                self.assertEqual(
                    self.client.get(route, headers=self.headers("sami")).status_code, 200
                )

    def test_missing_configuration_fails_closed(self):
        with TestClient(create_app(self.database)) as client:
            with patch.object(
                TokenAuthenticator, "from_environment", side_effect=ValueError("missing")
            ):
                response = client.get(
                    "/fake/readings", headers={"Authorization": "Bearer any-token"}
                )
        self.assertEqual(response.status_code, 503)

    def test_duplicate_tokens_are_rejected(self):
        with self.assertRaises(ValueError):
            TokenAuthenticator({role: "x" * 40 for role in TOKENS})

    def test_fake_writes_preserve_placeholder_and_handle_duplicates(self):
        self.assertEqual(self.write("noah").json()["accepted"], 1)
        self.assertEqual(self.write("noah").json()["duplicates"], 1)
        row = self.database.readings()[0]
        self.assertEqual(row["raw"]["source"], "fake")
        self.assertEqual(row["prediction_status"], "not_ready")
        self.assertIsNone(row["is_anomaly"])
