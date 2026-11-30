"""fixed device registry checks: unexpected mqtt ids cannot create rooms."""

# file flow:
# verify that publishing, ingestion and storage agree on the same approved device ids.

import unittest
from unittest.mock import Mock

from backend.database.database_read import DatabaseRead
from backend.ingestion.devices import registered_devices
from backend.ingestion.subscriber import Subscriber, envelope


class DeviceRegistryTests(unittest.TestCase):
    def test_registry_has_four_unique_rooms(self):
        devices = registered_devices()
        self.assertEqual(set(devices), {f"temp-sensor-{i:03}" for i in range(1, 5)})
        self.assertEqual(
            {device["room_name"] for device in devices.values()},
            {"living room", "bedroom", "kitchen", "basement"},
        )

    def test_unknown_device_is_rejected_before_normalization_or_write(self):
        reader = Mock(spec=DatabaseRead)
        reader.devices.return_value = {}
        writer, standardizer = Mock(), Mock()
        subscriber = Subscriber(reader, writer, standardizer)
        subscriber.process_batch(
            [
                envelope(
                    {"device_id": "unexpected-sensor"}, "iot/sensors/unexpected-sensor/temperature"
                )
            ]
        )
        standardizer.normalize.assert_not_called()
        reader.readings.assert_not_called()
        rows, events = writer.write_batch.call_args.args
        self.assertEqual(rows, [])
        self.assertEqual(events[0]["outcome"], "rejected")
