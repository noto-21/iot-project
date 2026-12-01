"""opt-in real postgres checks; never target the user's cloud project."""

# file flow:
# use an explicitly isolated postgres database to test transactional ingestion and dashboard
# queries.

import os
import unittest
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

import psycopg
from fastapi.testclient import TestClient

from backend.api.auth import Principal, authenticated_user
from backend.api.routes import create_app
from backend.database.connection import StorageUnavailable
from backend.ingestion.subscriber import envelope, process_batch
from backend.processing.batch import run_daily_batch
from backend.tests.support import Database

DSN = os.getenv("TEST_POSTGRES_DSN")


@unittest.skipUnless(DSN, "set TEST_POSTGRES_DSN to an isolated iot_pipeline_test database")
class PostgresBatchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        root = Path(__file__).resolve().parents[2]
        with psycopg.connect(DSN) as connection:
            name = connection.execute("select current_database()").fetchone()[0]
            if not name.startswith("iot_pipeline_test"):
                raise RuntimeError("refusing destructive test setup outside iot_pipeline_test")
            connection.execute((root / "backend/tests/postgres_fixture.sql").read_text())
            connection.execute(
                (root / "supabase/migrations/202611280001_batch_processing.sql").read_text()
            )
            connection.execute((root / "supabase/access_roles.sql").read_text())
            connection.execute(
                (root / "supabase/migrations/202611280002_daily_summaries.sql").read_text()
            )

    def setUp(self):
        with psycopg.connect(DSN) as connection:
            connection.execute(
                "truncate public.alert_readings,public.alerts,public.readings,public.devices,backend_internal.ingestion_events,backend_internal.daily_summaries"
            )

        @contextmanager
        def local_connection(access="read"):
            # no production tls settings are changed; this fixture uses loopback only.
            with psycopg.connect(DSN, prepare_threshold=None) as connection:
                if access != "write":
                    connection.execute("set transaction read only")
                yield connection

        self.connection_patch = patch("backend.database.connection.connect", local_connection)
        self.connection_patch.start()
        self.addCleanup(self.connection_patch.stop)
        self.database = Database()
        app = create_app(self.database)
        app.dependency_overrides[authenticated_user] = lambda: Principal(role="admin")
        self.client = TestClient(app)
        self.addCleanup(self.client.close)
        self.now = datetime.now(timezone.utc) - timedelta(seconds=1)

    def message(self, temperature=22, device="temp-sensor-001", seconds=0, units="C"):
        payload = {
            "device_id": device,
            "timestamp": (self.now + timedelta(seconds=seconds)).isoformat(),
            "metrics": {"temperature": temperature, "units": units},
            "status": "active",
        }
        return envelope(payload, f"iot/sensors/{device}/temperature", self.now.isoformat())

    def test_batch_to_database_and_dashboard(self):
        messages = [
            self.message(20, seconds=-60),
            self.message(24),
            self.message(22, device="temp-sensor-002"),
        ]
        result = process_batch(self.database, messages)
        self.assertEqual(result["accepted"], 3)
        latest = self.client.get("/readings/latest").json()["items"]
        row = next(r for r in latest if r["device_id"] == "temp-sensor-001")
        self.assertEqual(row["features"]["rolling_average_c"], 22)
        self.assertEqual(row["features"]["rate_c_per_minute"], 4)
        self.assertEqual(row["features"]["other_rooms_average_c"], 22)
        self.assertEqual(row["prediction_status"], "not_ready")
        self.assertIsNone(row["is_anomaly"])
        self.assertEqual(self.client.get("/statistics").json()["count"], 3)
        self.assertTrue(self.client.get("/health").json()["supabase"]["connected"])

    def test_mixed_invalid_duplicate_and_converted_messages(self):
        converted = self.message("77", units="F")
        result = process_batch(self.database, [converted, converted, self.message(None)])
        self.assertEqual((result["accepted"], result["duplicates"], result["rejected"]), (1, 1, 1))
        rows = self.database.readings()
        self.assertEqual(rows[0]["temperature_c"], 25)
        self.assertEqual(rows[0]["raw"]["metrics"]["temperature"], "77")
        self.assertEqual(self.database.quality()["rejected"], 1)
        alerts = self.client.get("/alerts").json()
        self.assertEqual(alerts["total"], 1)
        self.assertEqual(alerts["items"][0]["type"], "hot")
        self.assertEqual(len(alerts["items"][0]["evidence"]), 1)

    def test_failed_transaction_rolls_back_readings_and_alerts(self):
        def fail(connection, event):
            connection.execute("select 1/0")

        with patch.object(Database, "_event", side_effect=fail):
            with self.assertRaises(StorageUnavailable):
                process_batch(self.database, [self.message(28)])
        self.assertEqual(self.database.readings(), [])
        self.assertEqual(self.client.get("/alerts").json()["total"], 0)

    def test_retry_is_idempotent_after_commit(self):
        messages = [self.message(28)]
        process_batch(self.database, messages)
        process_batch(self.database, messages)
        self.assertEqual(len(self.database.readings()), 1)
        self.assertEqual(self.client.get("/alerts").json()["total"], 1)
        self.assertEqual(self.database.quality()["accepted"], 1)

    def test_future_batch_row_does_not_leak_into_earlier_features(self):
        process_batch(self.database, [self.message(40), self.message(20, seconds=-60)])
        earlier = self.database.readings()[0]
        self.assertEqual(earlier["features"]["rolling_average_c"], 20)
        self.assertIsNone(earlier["features"]["change_since_previous_c"])

    def test_seed_history_remains_visible_without_model_features(self):
        with psycopg.connect(DSN) as connection:
            connection.execute(
                "insert into devices(device_id,room_name) values ('temp-sensor-003','fake room')"
            )
            connection.execute(
                "insert into readings(device_id,measured_at,temperature_c,reported_status,raw_payload) values ('temp-sensor-003',%s,22,'active','{}')",
                (self.now,),
            )
        row = self.client.get("/readings/latest").json()["items"][0]
        self.assertEqual(row["room_name"], "fake room")
        self.assertIsNone(row["features"])
        self.assertEqual(row["prediction_status"], "not_ready")

    def test_api_storage_failure_returns_503(self):
        with patch.object(
            Database, "latest", side_effect=StorageUnavailable("storage unavailable")
        ):
            response = self.client.get("/readings/latest")
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json(), {"detail": "storage unavailable"})

    def test_extra_non_finite_json_is_rejected_before_storage(self):
        message = self.message()
        message["payload"]["extra"] = float("nan")
        result = process_batch(self.database, [message])
        self.assertEqual(result["rejected"], 1)
        self.assertEqual(self.database.readings(), [])

    def test_daily_batch_upserts_summary_without_changing_sensor_readings(self):
        process_batch(self.database, [self.message(22)])
        day_utc = self.now.date()
        run_daily_batch(self.database, self.database, day_utc)
        run_daily_batch(self.database, self.database, day_utc)
        result = self.database.daily_summary(day_utc)
        self.assertEqual(result["report"]["statistics"]["count"], 1)
        self.assertEqual(len(self.database.readings()), 1)
        with psycopg.connect(DSN) as connection:
            self.assertEqual(
                connection.execute(
                    "select count(*) from backend_internal.daily_summaries"
                ).fetchone()[0],
                1,
            )

    def test_writer_preserves_merged_prediction_without_training_a_model(self):
        # synthetic output for contract testing, not a trained model or real inference.
        prediction = {
            "status": "scored",
            "is_anomaly": False,
            "anomaly_score": 0.12,
            "model_version": "contract-test-only",
        }
        with patch("backend.ingestion.subscriber.predict", return_value=prediction):
            process_batch(self.database, [self.message(22)])
        row = self.database.readings()[0]
        self.assertEqual(row["prediction_status"], "scored")
        self.assertFalse(row["is_anomaly"])
        self.assertEqual(row["anomaly_score"], 0.12)
        self.assertEqual(row["model_version"], "contract-test-only")

    def test_database_roles_separate_reads_and_writes(self):
        with psycopg.connect(DSN) as connection:
            connection.execute("set local role iot_writer")
            connection.execute("insert into public.devices(device_id) values ('role-test')")
        with psycopg.connect(DSN) as connection:
            connection.execute("set local role iot_reader")
            self.assertEqual(
                connection.execute("select count(*) from public.devices").fetchone()[0], 1
            )
            with self.assertRaises(psycopg.errors.InsufficientPrivilege):
                connection.execute("insert into public.devices(device_id) values ('forbidden')")
        with psycopg.connect(DSN) as connection:
            connection.execute("set local role iot_writer")
            with self.assertRaises(psycopg.errors.InsufficientPrivilege):
                connection.execute("delete from public.devices")
