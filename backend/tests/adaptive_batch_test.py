"""fault-injection tests for live acceptance, durable queues, expiry and cloud retries."""

import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock, patch

from backend.database.connection import StorageUnavailable
from backend.ingestion.adaptive_batch import AdaptiveBatch
from backend.ingestion.local_spool import LocalSpool, read_live


class AdaptiveBatchTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / "spool.sqlite3"
        self.spool = LocalSpool(self.path)
        self.writer = Mock()
        self.writer.write_batch.return_value = dict(accepted=1, duplicates=0, rejected=0)
        self.runtime = AdaptiveBatch(spool=self.spool, writer=self.writer)

    def receive(self, value=22.0, seconds=0):
        stamp = (datetime.now(timezone.utc) - timedelta(seconds=seconds)).isoformat()
        payload = json.dumps(
            dict(
                device_id="temp-sensor-001",
                timestamp=stamp,
                metrics=dict(temperature=value, units="C"),
                status="active",
            )
        )
        self.assertTrue(self.runtime.receive(payload, "iot/sensors/temp-sensor-001/temperature"))
        return payload

    def stage(self, normal=True, value=22.0):
        self.receive(value)
        messages = self.spool.arrivals()
        key = messages[-1]["id"]
        stamp = messages[-1]["normalized"]["timestamp"]
        record = dict(
            id=key,
            _event_id=key,
            _room_name="living room",
            device_id="temp-sensor-001",
            measured_at=stamp,
            received_at=stamp,
            temperature_c=value,
            reported_status="active",
            raw_payload={},
            quality_flags=[],
            processing={
                "temperature_status": "normal",
                "prediction": {
                    "status": "scored" if normal is not None else "not_ready",
                    "is_anomaly": not normal if normal is not None else None,
                },
            },
        )
        self.spool.stage([record], [], messages)
        return key

    def age(self, seconds):
        with self.spool.connect() as db:
            db.execute(
                "update pending set queued_at=queued_at-?,queued_utc=queued_utc-?",
                (seconds, seconds),
            )

    def test_receiver_updates_live_cache_without_any_cloud_call(self):
        self.receive(25.0)
        self.assertEqual(read_live(self.path)[0]["temperature_c"], 25.0)
        self.assertEqual(read_live(self.path)[0]["prediction_status"], "not_ready")
        self.writer.write_batch.assert_not_called()
        self.assertEqual(self.spool.status()["unscored_durable"], 1)

    def test_duplicate_broker_delivery_retains_original_queue_age(self):
        payload = self.receive()
        original = self.spool.arrivals()[0]
        self.runtime.receive(payload, "iot/sensors/temp-sensor-001/temperature")
        recovered = self.spool.arrivals()
        self.assertEqual(len(recovered), 1)
        self.assertEqual(original["_queued_at"], recovered[0]["_queued_at"])

    def test_overflow_keeps_unknown_readings_durable_and_memory_bounded(self):
        self.runtime = AdaptiveBatch(spool=self.spool, writer=self.writer, capacity=2)
        for _ in range(4):
            self.receive()
        self.assertEqual(self.runtime.wakeups.qsize(), 2)
        self.assertEqual(self.spool.status()["unscored_durable"], 4)
        self.assertEqual(self.spool.status()["durable_overflow"], 2)

    def test_expiry_drops_only_confirmed_normal_readings(self):
        self.stage(normal=True)
        self.stage(normal=False, value=28.0)
        self.stage(normal=None)
        self.age(61)
        self.spool.expire(60)
        self.assertEqual(self.spool.status()["pending_cloud"], 2)
        self.assertEqual(self.spool.status()["expired_normal"], 1)
        self.assertEqual(self.spool.status()["protected_durable"], 2)

    def test_failed_retry_keeps_age_and_can_expire_normal_later(self):
        self.stage(normal=True)
        self.age(6)
        original = self.spool.batch()[0]
        self.writer.write_batch.side_effect = StorageUnavailable("offline")
        self.assertEqual(self.runtime.persist_once(), "failed")
        self.assertEqual(self.spool.batch()[0]["queued_utc"], original["queued_utc"])
        self.age(60)
        self.assertEqual(self.runtime.persist_once(retrying=True), "empty")
        self.assertEqual(self.writer.write_batch.call_count, 1)

    def test_restart_recovers_protected_readings(self):
        self.stage(normal=False, value=28.0)
        self.age(600)
        recovered = AdaptiveBatch(spool=LocalSpool(self.path), writer=self.writer)
        self.assertEqual(recovered.persist_once(), "saved")
        self.assertEqual(self.spool.status()["pending_cloud"], 0)

    def test_batch_waits_for_flush_age(self):
        self.stage()
        self.assertEqual(self.runtime.persist_once(), "waiting")
        self.writer.write_batch.assert_not_called()
        self.age(6)
        self.assertEqual(self.runtime.persist_once(), "saved")

    def test_local_failure_is_not_reported_as_successful_acceptance(self):
        with patch.object(self.spool, "receive", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                self.receive()

    def test_old_delivery_does_not_replace_newer_live_temperature(self):
        self.receive(24.0)
        self.receive(20.0, seconds=30)
        self.assertEqual(read_live(self.path)[0]["temperature_c"], 24.0)

    def test_inference_uses_local_history_while_cloud_is_offline(self):
        self.writer.write_batch.side_effect = StorageUnavailable("offline")
        self.receive()
        with patch.dict("os.environ", {"IOT_MODEL_ENABLED": "false"}):
            self.assertTrue(self.runtime.process_once())
        self.assertEqual(self.spool.status()["unscored_durable"], 0)
        self.assertEqual(self.spool.status()["pending_cloud"], 1)
        self.writer.write_batch.assert_not_called()

    def test_retry_delay_doubles_and_is_capped_at_thirty_seconds(self):
        delays = []
        stopping = Mock()
        stopping.is_set.side_effect = lambda: len(delays) >= 7
        stopping.wait.side_effect = lambda delay: delays.append(delay)
        self.runtime.stopping = stopping
        with patch.object(self.runtime, "persist_once", return_value="failed"):
            with self.assertLogs(level="WARNING"):
                self.runtime._database_loop()
        self.assertEqual(delays, [1, 2, 4, 8, 16, 30, 30])

    def test_threshold_warning_is_protected_even_without_model_anomaly(self):
        self.stage(normal=True, value=28.0)
        with self.spool.connect() as db:
            key, record = db.execute("select id,record from pending").fetchone()
            row = json.loads(record)
            row["processing"]["temperature_status"] = "hot"
            # stage again with a new reading to exercise the production normal classification.
        self.receive(28.0)
        messages = self.spool.arrivals()
        row["_event_id"] = messages[0]["id"]
        row["measured_at"] = messages[0]["normalized"]["timestamp"]
        self.spool.stage([row], [], messages)
        self.age(61)
        self.spool.expire()
        self.assertEqual(self.spool.status()["protected_durable"], 1)
