"""verify bounded work, batched responses and truthful cached-data behavior."""

import unittest
from threading import Event
from unittest.mock import Mock

from fastapi import HTTPException
from fastapi.testclient import TestClient

from backend.api.auth import Principal, authenticated_user
from backend.api.dashboard_snapshot import SnapshotQueue
from backend.api.routes import create_app
from backend.database.connection import StorageUnavailable


class SnapshotQueueTests(unittest.TestCase):
    def reader(self):
        reader = Mock()
        reader.dashboard_readings.return_value = [
            {"device_id": "temp-sensor-001", "temperature_c": 22.0},
            {"device_id": "temp-sensor-001", "temperature_c": 23.0},
        ]
        reader.dashboard_alerts.return_value = []
        return reader

    def test_many_polls_coalesce_into_one_read_and_share_the_snapshot(self):
        reader = self.reader()
        entered, release = Event(), Event()
        rows = reader.dashboard_readings.return_value

        def slow_read(limit):
            entered.set()
            release.wait(2)
            return rows

        reader.dashboard_readings.side_effect = slow_read
        service = SnapshotQueue(lambda: reader, initial_wait=0)
        self.addCleanup(service.close)

        try:
            with self.assertRaises(HTTPException):
                service.get()
            self.assertTrue(entered.wait(1))

            for _ in range(20):
                with self.assertRaises(HTTPException):
                    service.get()

            reader.dashboard_readings.assert_called_once_with(limit=48)
            self.assertLessEqual(service.jobs.qsize(), 1)
        finally:
            release.set()

        self.assertTrue(service.ready.wait(1))
        service.jobs.join()
        first, second = service.get(), service.get()
        self.assertEqual(first["generated_at"], second["generated_at"])
        self.assertEqual(first["latest"][0]["temperature_c"], 23.0)
        self.assertEqual(len(first["histories"]["temp-sensor-001"]), 2)
        reader.dashboard_readings.assert_called_once()

    def test_read_failure_keeps_last_successful_time_and_marks_cache_stale(self):
        reader = self.reader()
        service = SnapshotQueue(lambda: reader, interval=0)
        self.addCleanup(service.close)
        first = service.get()
        service.jobs.join()

        reader.dashboard_readings.side_effect = StorageUnavailable("unavailable")
        service.get()
        service.jobs.join()

        with service.lock:
            self.assertTrue(service.failed)
            self.assertEqual(service.data["generated_at"], first["generated_at"])
            self.assertEqual(
                service.data["latest"][0]["temperature_c"], first["latest"][0]["temperature_c"]
            )

    def test_alert_failure_does_not_prevent_temperature_snapshot(self):
        reader = self.reader()
        reader.dashboard_alerts.side_effect = StorageUnavailable("unavailable")
        service = SnapshotQueue(lambda: reader)
        self.addCleanup(service.close)
        data = service.get()
        service.jobs.join()
        self.assertEqual(data["latest"][0]["temperature_c"], 23.0)
        self.assertIsNone(data["alerts_updated_at"])
        self.assertFalse(service.failed)

    def test_bad_record_does_not_kill_worker_and_next_refresh_can_recover(self):
        reader = self.reader()
        reader.dashboard_readings.side_effect = ValueError("bad stored record")
        service = SnapshotQueue(lambda: reader, interval=0)
        self.addCleanup(service.close)
        with self.assertRaises(HTTPException):
            service.get()
        service.jobs.join()
        self.assertTrue(service.worker.is_alive())

        reader.dashboard_readings.side_effect = None
        recovered = service.get()
        service.jobs.join()
        self.assertEqual(recovered["latest"][0]["temperature_c"], 23.0)

    def test_local_live_cache_is_available_while_cloud_read_fails(self):
        from datetime import datetime, timezone

        reader = self.reader()
        reader.dashboard_readings.side_effect = StorageUnavailable("cloud offline")
        stamp = datetime.now(timezone.utc).isoformat()
        live = [
            {
                "device_id": "temp-sensor-001",
                "temperature_c": 24.0,
                "timestamp": stamp,
                "received_at": stamp,
            }
        ]
        service = SnapshotQueue(lambda: reader, live_reader=lambda: live)
        self.addCleanup(service.close)
        data = service.get()
        service.jobs.join()
        self.assertTrue(data["live_available"])
        self.assertEqual(data["latest"][0]["storage_status"], "pending_cloud")
        self.assertEqual(data["latest"][0]["temperature_c"], 24.0)
        self.assertIsNone(data["history_updated_at"])

    def test_endpoint_requires_read_permission_and_closes_worker_on_shutdown(self):
        reader = self.reader()
        app = create_app(reader)

        with TestClient(app) as client:
            self.assertEqual(client.get("/dashboard/snapshot").status_code, 401)
            reader.dashboard_readings.assert_not_called()
            app.dependency_overrides[authenticated_user] = lambda: Principal(role="sami")
            response = client.get("/dashboard/snapshot")
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json()["latest"][0]["temperature_c"], 23.0)

        self.assertTrue(app.state.snapshots.stopping.is_set())
