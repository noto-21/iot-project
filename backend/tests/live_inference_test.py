"""check training/live feature parity and frozen-model decisions without cloud writes."""

# file flow:
# verify saved-model scoring and distinguish raw model decisions from operational alert
# rules.

import os
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import pandas as pd

from backend.ml.feature_engineering import temporal_features
from backend.ml.inference import alert_decision, live_features, load_model, predict


class LiveInferenceTests(unittest.TestCase):
    def rows(self):
        start = datetime(2026, 11, 20, tzinfo=timezone.utc)
        return [
            dict(
                device_id=device,
                timestamp=(start + timedelta(seconds=i * 32)).isoformat(),
                temperature_c=22.0 if device.endswith("001") else 21.0,
                reported_status="active",
            )
            for i in range(25)
            for device in ("temp-sensor-001", "temp-sensor-002")
        ]

    def test_live_features_match_training_after_long_flatline(self):
        rows = self.rows()
        current = rows[-2]
        frames = {}
        for device in ("temp-sensor-001", "temp-sensor-002"):
            own = [r for r in rows if r["device_id"] == device]
            frames[device] = pd.DataFrame(
                {
                    "timestamp": pd.to_datetime([r["timestamp"] for r in own]),
                    "temperature_c": [r["temperature_c"] for r in own],
                }
            ).set_index("timestamp")
        expected = temporal_features(
            current["device_id"], frames[current["device_id"]], frames
        ).iloc[-1]
        actual = live_features(current, rows)
        for name, value in expected.items():
            if pd.isna(value):
                self.assertIsNone(actual[name], name)
            else:
                self.assertAlmostEqual(actual[name], value, places=9, msg=name)
        self.assertEqual(actual["unchanged_seconds"], 300)

    @patch.dict(os.environ, {"IOT_MODEL_ENABLED": "true"})
    def test_first_sensor_alone_warms_up_without_crashing(self):
        row = self.rows()[0]
        result = predict(live_features(row, [row]))
        self.assertEqual(result["status"], "insufficient_context")
        self.assertIsNone(result["is_anomaly"])

    @patch.dict(os.environ, {"IOT_MODEL_ENABLED": "true"})
    def test_prediction_uses_frozen_threshold_and_excludes_labels(self):
        rows = self.rows()
        current = rows[-2] | {"temperature_c": 31.0, "label": 0}
        features = live_features(current, rows)
        features.update(
            other_rooms_count=3,
            other_rooms_average_c=22.0,
            relative_deviation=4.5,
            peer_residual_c=9.0,
            baseline_c=22.0,
            deviation_from_baseline_c=9.0,
            baseline_ready=True,
        )
        self.assertNotIn("label", features)
        result = predict(features)
        bundle, metadata = load_model()
        frame = pd.DataFrame([features]).reindex(columns=bundle["metadata"]["feature_columns"])
        expected = (
            float(-bundle["pipeline"].score_samples(frame.to_numpy(dtype="float32"))[0])
            if bundle.get("kind") == "isolation_forest"
            else float(bundle["pipeline"].predict_proba(frame)[0, 1])
        )
        self.assertAlmostEqual(result["anomaly_score"], expected)
        self.assertEqual(result["score_threshold"], bundle["threshold"])
        self.assertEqual(result["is_anomaly"], expected >= bundle["threshold"])
        self.assertEqual(result["model_version"], metadata["model_version"])
        self.assertTrue(result["is_anomaly"])

    @patch.dict(os.environ, {"IOT_ANOMALY_MIN_DEVIATION_C": "2"})
    def test_high_score_near_house_average_is_not_an_alert(self):
        result = alert_decision(
            0.99, 0.83, dict(temperature_c=22.4, other_rooms_average_c=22.2, other_rooms_count=3)
        )
        self.assertTrue(result["model_is_anomaly"])
        self.assertFalse(result["is_anomaly"])
        self.assertAlmostEqual(result["deviation_from_house_average_c"], 0.15)
        self.assertEqual(result["alert_reason"], "within_temperature_tolerance")

    @patch.dict(os.environ, {"IOT_ANOMALY_MIN_DEVIATION_C": "2"})
    def test_only_faulty_room_alerts_when_one_sensor_warms(self):
        warm = alert_decision(
            0.99, 0.83, dict(temperature_c=29.2, other_rooms_average_c=22.2, other_rooms_count=3)
        )
        normal = alert_decision(
            0.99,
            0.83,
            dict(
                temperature_c=22.2,
                other_rooms_average_c=(22.2 + 22.2 + 29.2) / 3,
                other_rooms_count=3,
            ),
        )
        self.assertTrue(warm["is_anomaly"])
        self.assertFalse(normal["is_anomaly"])
        low = alert_decision(
            0.1, 0.83, dict(temperature_c=29.2, other_rooms_average_c=22.2, other_rooms_count=3)
        )
        self.assertFalse(low["is_anomaly"])

    def test_no_house_baseline_does_not_invent_an_alert(self):
        result = alert_decision(
            0.99, 0.83, dict(temperature_c=29.2, other_rooms_average_c=None, other_rooms_count=0)
        )
        self.assertFalse(result["is_anomaly"])
        self.assertEqual(result["alert_reason"], "insufficient_fresh_peers")

    def test_future_rows_cannot_change_prediction_features(self):
        rows = self.rows()
        current = rows[-2]
        future = current | {"timestamp": "2026-11-21T00:00:00+00:00", "temperature_c": 99}
        self.assertEqual(live_features(current, rows), live_features(current, rows + [future]))
