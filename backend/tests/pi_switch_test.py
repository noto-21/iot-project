"""verify source commands and truthful feedback without physical hardware."""

import unittest
from unittest.mock import patch

from scripts.pi_mode import request_mode
from Webpage.dashboard import observed_pi_source, send_pi_request


class PiSwitchTests(unittest.TestCase):
    @patch("scripts.pi_mode.connect_publisher")
    def test_simulation_sends_retained_off(self, connect):
        connect.return_value.publish.return_value.is_published.return_value = True
        self.assertEqual(request_mode("simulation"), "simulation")
        connect.return_value.publish.assert_called_once_with(
            "iot/sensors/temp-sensor-001/thermostat", "OFF", qos=1, retain=True
        )

    @patch("Webpage.dashboard.request_mode", side_effect=RuntimeError("private error"))
    def test_command_failure_is_safe_and_visible(self, request):
        result = send_pi_request("hardware")
        self.assertIn("mqtt command failed", result)
        self.assertNotIn("private error", result)

    @patch("Webpage.dashboard.request_mode")
    def test_command_ack_does_not_claim_hardware_confirmation(self, request):
        self.assertIn("waiting for a new reading", send_pi_request("hardware"))

    def test_source_and_staleness_come_from_reading(self):
        row = dict(device_id="temp-sensor-001", source="fake", fresh=False, age_seconds=140)
        self.assertIn("simulated (stale", observed_pi_source({"rooms": [row]}))
        row.update(source="hardware", fresh=True, age_seconds=1)
        self.assertIn("real hardware (fresh", observed_pi_source({"rooms": [row]}))


if __name__ == "__main__":
    unittest.main()
