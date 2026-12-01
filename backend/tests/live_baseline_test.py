"""verify live/training feature parity, replay safety and restart continuity."""

# file flow:
# compare live and training features; check retries, duplicates, out-of-order data and
# restart checkpoints.

import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock, patch

import numpy as np

from backend.database.connection import StorageUnavailable
from backend.ingestion.subscriber import Subscriber, envelope
from backend.ml.live_baseline import LiveBaselineState
from backend.ml.room_cycles import FEATURES, feature_day
from backend.tests.fake_repository import FakeDatabase


class LiveBaselineTests(unittest.TestCase):
    def example(self, count=450):
        rng = np.random.default_rng(45)
        values = (22 + np.arange(4) * 0.1 + rng.normal(0, 0.025, (count, 4))).astype("float32")
        if count > 350:
            values[300:350, 3] += 6
        at = datetime(2026, 11, 20, tzinfo=timezone.utc)
        readings = [
            dict(
                device_id=f"temp-sensor-{n + 1:03}",
                timestamp=(at + timedelta(seconds=i * 2)).isoformat(),
                temperature_c=float(values[i, n]),
                reported_status="active",
            )
            for i in range(count)
            for n in range(4)
        ]
        return values, readings

    def test_live_features_match_training_even_through_fault_and_recovery(self):
        values, rows = self.example()
        arrays = dict(
            temperature_c=values,
            normal_c=values,
            expected_anomaly=np.zeros_like(values, dtype="uint8"),
            event_id=np.zeros_like(values, dtype="int32"),
        )
        expected, _ = feature_day(arrays, 0, warmup_seconds=0)
        state = LiveBaselineState("test")
        proposed, features = state.prepare(rows)
        actual = np.array(
            [[features[(r["device_id"], r["timestamp"])][name] for name in FEATURES] for r in rows],
            dtype="float32",
        )
        np.testing.assert_array_equal(actual, expected)
        self.assertEqual(state.devices, {})
        self.assertFalse(proposed["temp-sensor-004"]["tracker"].frozen)

    def test_checkpoint_restart_and_duplicate_do_not_change_future_inputs(self):
        _, rows = self.example(30)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "baseline.json"
            first = LiveBaselineState("test", path)
            proposed, features = first.prepare(rows[:60])
            first.commit(proposed)
            restored = LiveBaselineState("test", path)
            expected, expected_features = first.prepare(rows[60:])
            actual, actual_features = restored.prepare(rows[56:])
            for row in rows[60:]:
                key = (row["device_id"], row["timestamp"])
                self.assertEqual(actual_features[key], expected_features[key])
            self.assertEqual(
                actual["temp-sensor-004"]["count"], expected["temp-sensor-004"]["count"]
            )

    def test_old_arrival_cannot_use_a_future_baseline(self):
        _, rows = self.example(10)
        state = LiveBaselineState("test")
        proposed, _ = state.prepare(rows)
        state.commit(proposed)
        _, features = state.prepare(rows[:4])
        self.assertTrue(all(not f["baseline_ready"] for f in features.values()))

    def test_long_reporting_gap_requires_a_new_baseline_warmup(self):
        _, rows = self.example(10)
        state = LiveBaselineState("test")
        proposed, _ = state.prepare(rows)
        state.commit(proposed)
        row = rows[-1] | {"timestamp": "2026-11-21T00:00:00+00:00", "temperature_c": 25.0}
        proposed, features = state.prepare([row])
        result = features[(row["device_id"], row["timestamp"])]
        self.assertFalse(result["baseline_ready"])
        self.assertIsNone(result["seconds_since_previous"])
        self.assertEqual(proposed[row["device_id"]]["count"], 1)

    @patch.dict(os.environ, {"IOT_MODEL_ENABLED": "true"})
    def test_failed_database_write_does_not_advance_model_state(self):
        _, rows = self.example(6)
        database = FakeDatabase()
        writer = Mock()
        writer.write_batch.side_effect = StorageUnavailable("unavailable")
        processor = Subscriber(database, writer)
        messages = [
            envelope(
                dict(
                    device_id=r["device_id"],
                    timestamp=r["timestamp"],
                    metrics=dict(temperature=r["temperature_c"], units="C"),
                    status="active",
                ),
                f"iot/sensors/{r['device_id']}/temperature",
            )
            for r in rows
        ]
        with self.assertRaises(StorageUnavailable):
            processor.process_batch(messages)
        self.assertEqual(processor.model_state.devices, {})
        writer.write_batch.side_effect = None
        writer.write_batch.return_value = {"accepted": len(rows)}
        processor.process_batch(messages)
        self.assertEqual(processor.model_state.devices["temp-sensor-004"]["count"], 6)
