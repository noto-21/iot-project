"""check that the laptop never simulates the externally supplied living-room id."""

import contextlib
import io
import unittest
from unittest.mock import patch

from backend.ingestion.demo_source import publish_demo


class RealSensorTests(unittest.TestCase):
    def collect(self, excluded, limit):
        messages = []
        with (
            patch("backend.ingestion.demo_source.time.sleep"),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            publish_demo(
                lambda topic, payload: messages.append((topic, payload)),
                limit=limit,
                excluded_devices=excluded,
            )
        return messages

    def test_real_living_room_is_excluded_across_multiple_ticks(self):
        messages = self.collect({"temp-sensor-001"}, 6)
        self.assertEqual(len(messages), 6)
        for topic, payload in messages:
            self.assertIn(
                payload["device_id"], {"temp-sensor-002", "temp-sensor-003", "temp-sensor-004"}
            )
            self.assertEqual(topic, f"iot/sensors/{payload['device_id']}/temperature")
            self.assertEqual(payload["source"], "fake")
        self.assertEqual(len({payload["device_id"] for _, payload in messages}), 3)

    def test_default_demo_still_publishes_all_four_devices(self):
        messages = self.collect((), 4)
        self.assertEqual(
            {payload["device_id"] for _, payload in messages},
            {f"temp-sensor-{number:03}" for number in range(1, 5)},
        )

    def test_live_mode_change_resumes_local_living_room_on_next_tick(self):
        modes = iter(({"temp-sensor-001"}, set()))
        messages = self.collect(lambda: next(modes), 7)
        self.assertNotIn("temp-sensor-001", [p["device_id"] for _, p in messages[:3]])
        self.assertEqual(messages[3][1]["device_id"], "temp-sensor-001")


if __name__ == "__main__":
    unittest.main()
