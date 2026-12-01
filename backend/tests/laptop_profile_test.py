"""verify client identity isolation between laptop services."""

import unittest

from scripts.live_pipeline import service_environment


class LaptopProfileTests(unittest.TestCase):
    def test_subscriber_gets_the_selected_laptop_identity(self):
        for identity in ("ali-temperature-Ali", "ali-temperature-SamisLaptop2"):
            environment = service_environment("subscriber", ["temp-sensor-001"], identity)
            self.assertEqual(environment["MQTT_CLIENT_ID"], identity)

    def test_simulator_excludes_the_pi_device(self):
        environment = service_environment("publisher", ["temp-sensor-001"], "sami")
        self.assertEqual(environment["IOT_REAL_DEVICE_IDS"], "temp-sensor-001")


if __name__ == "__main__":
    unittest.main()
