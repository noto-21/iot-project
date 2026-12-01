"""verify the hardware command without contacting the live pi."""

import unittest
from unittest.mock import patch

from scripts.pi_mode import main


class PiModeTests(unittest.TestCase):
    @patch("scripts.pi_mode.connect_publisher")
    def test_requests_retained_hardware_mode_and_closes_connection(self, connect):
        client = connect.return_value
        client.publish.return_value.is_published.return_value = True
        self.assertEqual(main(), 0)
        client.publish.assert_called_once_with(
            "iot/sensors/temp-sensor-001/thermostat", "ON", qos=1, retain=True
        )
        client.disconnect.assert_called_once()
        client.loop_stop.assert_called_once()

    @patch("scripts.pi_mode.connect_publisher")
    def test_unacknowledged_request_fails_and_closes_connection(self, connect):
        client = connect.return_value
        client.publish.return_value.is_published.return_value = False
        with self.assertRaises(RuntimeError):
            main()
        client.disconnect.assert_called_once()
        client.loop_stop.assert_called_once()
