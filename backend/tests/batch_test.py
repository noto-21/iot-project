"""historical reporting checks without cloud access or model training."""

# file flow:
# verify historical statistics and completed-day updates using controlled test readings.

import argparse
import unittest
from datetime import datetime, timezone
from unittest.mock import Mock

from backend.processing.batch import analyze_history, parse_timestamp, summarize_history


class HistoricalBatchTests(unittest.TestCase):
    def rows(self):
        return [
            {
                "device_id": "a",
                "timestamp": "2026-10-02T00:00:00+00:00",
                "temperature_c": 24,
                "quality_flags": ["converted_fahrenheit"],
                "raw": {"source": "fake"},
            },
            {
                "device_id": "b",
                "timestamp": "2026-10-01T12:00:00+00:00",
                "temperature_c": 20,
                "quality_flags": [],
                "raw": {},
            },
            {
                "device_id": "a",
                "timestamp": "2026-10-01T12:00:00+00:00",
                "temperature_c": 22,
                "quality_flags": [],
                "raw": {},
            },
        ]

    def test_period_statistics_comparisons_and_daily_groups(self):
        report = summarize_history(self.rows())
        self.assertEqual(report["statistics"]["average_c"], 22)
        self.assertEqual(report["statistics"]["count"], 3)
        self.assertEqual(len(report["daily_statistics"]), 2)
        room = report["room_comparisons"][0]
        self.assertEqual(room["net_change_c"], 2)
        self.assertEqual(room["difference_from_other_rooms_c"], 3)
        self.assertEqual(report["data_quality"]["converted_readings"], 1)
        self.assertEqual(report["data_quality"]["fake_readings"], 1)
        self.assertIsNone(report["data_quality"]["rejected_messages"])
        self.assertEqual(report["anomaly_analysis"]["training_status"], "not_implemented")

    def test_empty_history_is_explicit(self):
        report = summarize_history([])
        self.assertIsNone(report["statistics"]["average_c"])
        self.assertEqual(report["daily_statistics"], [])
        self.assertEqual(report["room_comparisons"], [])

    def test_report_fetches_all_alert_pages_without_writing(self):
        database = Mock()
        database.readings.return_value = self.rows()
        database.alerts.side_effect = [
            {"items": [{"id": "first"}], "total": 2},
            {"items": [{"id": "second"}], "total": 2},
        ]
        start = parse_timestamp("2026-10-01T00:00:00Z")
        end = parse_timestamp("2026-10-03T00:00:00Z")
        report = analyze_history(database, start, end)
        self.assertEqual(report["alert_history"]["total"], 2)
        self.assertEqual(database.alerts.call_args.kwargs["offset"], 1)
        database.write_batch.assert_not_called()
        database.insert.assert_not_called()

    def test_requires_ordered_timezone_aware_bounds(self):
        with self.assertRaises(argparse.ArgumentTypeError):
            parse_timestamp("2026-10-01T00:00:00")
        database = Mock()
        with self.assertRaises(ValueError):
            analyze_history(
                database,
                datetime(2026, 10, 2, tzinfo=timezone.utc),
                datetime(2026, 10, 1, tzinfo=timezone.utc),
            )
        database.readings.assert_not_called()

    def test_timestamp_offsets_are_normalized(self):
        self.assertEqual(
            parse_timestamp("2026-10-01T02:00:00+02:00"), datetime(2026, 10, 1, tzinfo=timezone.utc)
        )
