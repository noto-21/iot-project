"""validate the common reading and its two destination-specific representations."""

# file flow:
# test normalization, invalid inputs and the separation of model/database formats.

import unittest
from datetime import date
from unittest.mock import Mock, patch

from pydantic import ValidationError

from backend.ingestion.standardizer import Standardizer
from backend.ingestion.subscriber import Subscriber, envelope
from backend.ml.inference import predict_placeholder
from backend.ml.model_maintenance import maintenance_plan
from backend.ml.model_test import artifact_status


class StandardizerTests(unittest.TestCase):
    def setUp(self):
        # schema tests must not inherit live model settings from the local machine.
        self.enterContext(patch.dict("os.environ", {"IOT_MODEL_ENABLED": "false"}))
        self.payload = {
            "device_id": "sensor-01",
            "timestamp": "2026-10-01T12:00:00-05:00",
            "metrics": {"temperature": "77", "units": "F"},
            "status": "active",
        }
        self.standardizer = Standardizer({"sensor-01": "bedroom"}, {"bedroom": 1})

    def test_common_normalization(self):
        normalized = self.standardizer.normalize(self.payload, "iot/sensors/sensor-01/temperature")
        self.assertEqual(normalized["temperature_c"], 25)
        self.assertEqual(normalized["timestamp"], "2026-10-01T17:00:00+00:00")
        self.assertEqual(normalized["room_name"], "bedroom")
        self.assertEqual(normalized["raw"], self.payload)
        self.assertEqual(
            set(normalized["quality_flags"]), {"numeric_string_converted", "converted_fahrenheit"}
        )
        self.payload["metrics"]["temperature"] = "999"
        self.assertEqual(normalized["raw"]["metrics"]["temperature"], "77")

    def test_model_and_database_formats_are_distinct(self):
        normalized = self.standardizer.normalize(self.payload, "iot/sensors/sensor-01/temperature")
        features = self.standardizer.prepare_model_input(normalized)
        self.assertEqual(features["room_encoded"], 1)
        self.assertEqual(features["hour_utc"], 17)
        self.assertNotIn("raw", features)
        self.assertNotIn("device_id", features)
        self.assertTrue(
            all(value is None or isinstance(value, (int, float)) for value in features.values())
        )
        prediction = {
            "status": "scored",
            "is_anomaly": False,
            "anomaly_score": 0.12,
            "model_version": "test-v1",
        }
        record = self.standardizer.prepare_database_input(normalized, prediction, features)
        self.assertEqual(record["measured_at"], normalized["timestamp"])
        self.assertNotIn("timestamp", record)
        self.assertEqual(record["raw_payload"], self.payload)
        self.assertEqual(record["processing"]["prediction"], prediction)
        self.assertEqual(record["processing"]["features"], features)

    def test_unknown_room_and_untrained_model_remain_explicit(self):
        standardizer = Standardizer()
        normalized = standardizer.normalize(self.payload, "iot/sensors/sensor-01/temperature")
        features = standardizer.prepare_model_input(normalized)
        self.assertIsNone(normalized["room_name"])
        self.assertIsNone(features["room_encoded"])
        record = standardizer.prepare_database_input(
            normalized, predict_placeholder(features), features
        )
        self.assertIsNone(record["processing"]["prediction"]["is_anomaly"])

    def test_invalid_input_and_inconsistent_prediction_are_rejected(self):
        with self.assertRaises(ValueError):
            self.standardizer.normalize(self.payload, "iot/sensors/wrong/temperature")
        normalized = self.standardizer.normalize(self.payload, "iot/sensors/sensor-01/temperature")
        with self.assertRaises(ValidationError):
            self.standardizer.prepare_database_input(
                normalized,
                {
                    "status": "not_ready",
                    "is_anomaly": False,
                    "anomaly_score": None,
                    "model_version": None,
                },
            )

    def test_subscriber_normalizes_once_and_uses_separate_reader_writer(self):
        reader, writer = Mock(), Mock()
        reader.devices.return_value = {"sensor-01": "bedroom"}
        reader.readings.return_value = []
        writer.write_batch.return_value = {"accepted": 1}
        shared = Standardizer(room_encoder={"bedroom": 1})
        standardizer = Mock(wraps=shared)
        # the room mapping is persistent configuration, not a mocked lookup result.
        standardizer.room_mapping = shared.room_mapping
        processor = Subscriber(reader, writer, standardizer)
        processor.process_batch([envelope(self.payload, "iot/sensors/sensor-01/temperature")])
        standardizer.normalize.assert_called_once()
        standardizer.prepare_model_input.assert_called_once()
        standardizer.prepare_database_input.assert_called_once()
        writer.write_batch.assert_called_once()
        reader.write_batch.assert_not_called()
        record = writer.write_batch.call_args.args[0][0]
        self.assertEqual(record["_room_name"], "bedroom")
        self.assertEqual(record["processing"]["prediction"]["status"], "not_ready")

    def test_experimental_artifact_is_installed_but_retraining_remains_deferred(self):
        status = artifact_status()
        self.assertTrue(status["artifact_present"])
        self.assertEqual(status["training_status"], "trained_experimental")
        plan = maintenance_plan(date(2026, 11, 28))
        self.assertFalse(plan["training_started"])
        self.assertEqual(plan["proposed_window_start"], "2026-10-01")
        self.assertEqual(plan["proposed_window_end_exclusive"], "2026-11-01")
