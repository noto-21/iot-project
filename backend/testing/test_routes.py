import json
import tempfile
import unittest
from datetime import datetime, timezone, timedelta
from pathlib import Path
from fastapi.testclient import TestClient
from backend.services.database import Database
from backend.services.data_to_feature import create_app
from backend.services.ingestion import ingest


class RoutesTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db = Database(Path(self.temp.name) / 'test.sqlite3')
        self.client = TestClient(create_app(self.db))
        self.now = datetime.now(timezone.utc) - timedelta(seconds=1)

    def tearDown(self):
        self.client.close()
        self.temp.cleanup()

    def send(self, value=22, device='temp-sensor-001', seconds=0, units='C'):
        # Exact structure produced by Noah's data_source.py.
        payload = {'device_id': device, 'timestamp': (self.now + timedelta(seconds=seconds)).isoformat(),
                   'metrics': {'temperature': value, 'units': units}, 'status': 'active'}
        return ingest(self.db, json.dumps(payload), f'iot/sensors/{device}/temperature')

    def test_noah_payload_to_all_dashboard_routes(self):
        self.send(22, seconds=-4)
        self.send(26)
        self.send(21, device='temp-sensor-002')
        for route in ['/health', '/readings/latest', '/readings', '/statistics', '/trends',
                      '/comparisons', '/anomalies', '/alerts', '/sensors/status', '/quality', '/openapi.json']:
            response = self.client.get(route)
            self.assertEqual(response.status_code, 200, (route, response.text))
        self.assertEqual(self.client.get('/comparisons').json()['status'], 'available')
        stats = self.client.get('/statistics', params={'device_id':'temp-sensor-001'}).json()
        self.assertEqual(stats['average_c'], 24)
        self.assertEqual(stats['count'], 2)
        self.assertEqual(self.client.get('/alerts').json()['active_alert_count'], 1)
        self.assertIsNone(self.client.get('/anomalies').json()['items'][0]['is_anomaly'])
        self.assertEqual(self.client.get('/sensors/status').json()['items'][0]['status'], 'fresh')

    def test_invalid_duplicate_and_conversion(self):
        self.assertEqual(self.send('77', units='F'), 'accepted')
        self.assertEqual(self.send('77', units='F'), 'duplicate')
        for bad in [None, True, 'nan', 'oops']:
            with self.assertRaises(ValueError):
                self.send(bad)
        with self.assertRaises(ValueError):
            ingest(self.db, b'not json', 'iot/sensors/x/temperature')
        quality = self.client.get('/quality').json()
        self.assertEqual(quality['accepted'], 1)
        self.assertEqual(quality['duplicates'], 1)
        self.assertEqual(quality['rejected'], 5)
        self.assertEqual(self.client.get('/readings/latest').json()['items'][0]['temperature_c'], 25)

    def test_empty_and_one_sensor_are_honest(self):
        self.assertIsNone(self.client.get('/statistics').json()['average_c'])
        self.assertEqual(self.client.get('/readings').json()['items'], [])
        self.send()
        comparison = self.client.get('/comparisons').json()
        self.assertEqual(comparison['status'], 'insufficient_sensors')
        self.assertIsNone(comparison['items'][0]['difference_from_other_rooms_c'])
        self.assertEqual(self.client.get('/trends').json()['items'][0]['trend'], 'insufficient_data')

    def test_stale_excluded_and_out_of_order_alert_resolution(self):
        self.send(22, seconds=-100)
        self.send(27, seconds=-200)
        self.assertEqual(self.client.get('/comparisons').json()['items'], [])
        alerts = self.client.get('/alerts').json()
        self.assertEqual(alerts['active_alert_count'], 0)
        self.assertEqual(alerts['items'][0]['event'], 'resolved')

    def test_filter_validation_and_persistence(self):
        self.send()
        self.assertEqual(len(Database(self.db.path).readings()), 1)
        self.assertEqual(self.client.get('/readings?limit=0').status_code, 422)
        self.assertEqual(self.client.get('/readings?start=2026-01-01T00:00:00').status_code, 422)
        self.assertEqual(self.client.get('/statistics?start=2026-02-01T00:00:00Z&end=2026-01-01T00:00:00Z').status_code, 422)

    def test_schema_rejects_topic_mismatch_and_naive_timestamp(self):
        payload = {'device_id': 'temp-sensor-001', 'timestamp': self.now.isoformat(),
                   'metrics': {'temperature': 22, 'units': 'C'}, 'status': 'active'}
        with self.assertRaises(ValueError):
            ingest(self.db, payload, 'iot/sensors/other/temperature')
        payload['timestamp'] = '2026-11-22T12:00:00'
        with self.assertRaises(ValueError):
            ingest(self.db, payload, 'iot/sensors/temp-sensor-001/temperature')


if __name__ == '__main__':
    unittest.main()
