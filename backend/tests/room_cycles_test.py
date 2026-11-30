"""check synthetic fault labels, causal baselines, and independent recovery."""

# file flow:
# verify synthetic labels, independent recovery and causal baselines without label leakage.

import unittest

import numpy as np

from backend.ml.room_cycles import adaptive_baseline, feature_day, generate_day


class RoomCycleTests(unittest.TestCase):
    def test_daily_labels_follow_injected_offset_and_faults_recover(self):
        arrays, events = generate_day(0)
        offset = arrays["temperature_c"] - arrays["normal_c"]
        positive = arrays["expected_anomaly"] == 1
        self.assertTrue(np.all(offset[positive] >= 1.99999))
        self.assertTrue(np.all(arrays["event_id"][positive] > 0))
        self.assertTrue(np.all(offset[arrays["event_id"] == 0] == 0))
        self.assertTrue(np.any((arrays["event_id"] > 0) & ~positive))
        for event in events:
            sensor = int(event["device_id"][-3:]) - 1
            end = (
                event["start_second"]
                + event["rise_seconds"]
                + event["hold_seconds"]
                + event["recovery_seconds"]
                + 1
            ) // 2
            self.assertEqual(arrays["temperature_c"][end, sensor], arrays["normal_c"][end, sensor])

    def test_baseline_freezes_during_heat_and_recovers_without_a_model(self):
        values = np.r_[np.full(100, 22.0), np.full(200, 29.0), np.full(100, 22.0)]
        baseline = adaptive_baseline(values)
        np.testing.assert_allclose(baseline, 22.0)

    def test_future_values_cannot_change_earlier_baselines(self):
        original = np.linspace(21.0, 22.0, 500)
        changed = np.r_[original[:250], np.full(250, 35.0)]
        np.testing.assert_array_equal(
            adaptive_baseline(original)[:250], adaptive_baseline(changed)[:250]
        )

    def test_labels_and_counterfactual_values_cannot_leak_into_features(self):
        arrays, _ = generate_day(3)
        expected, _ = feature_day(arrays, 3)
        changed = {name: value.copy() for name, value in arrays.items()}
        changed["expected_anomaly"][:] = 1
        changed["event_id"][:] = 999
        changed["normal_c"][:] = 99
        actual, _ = feature_day(changed, 3)
        np.testing.assert_array_equal(expected, actual)

    def test_day_seed_is_reproducible_but_new_days_have_different_patterns(self):
        first, events = generate_day(4)
        repeated, repeated_events = generate_day(4)
        different, _ = generate_day(5)
        np.testing.assert_array_equal(first["temperature_c"], repeated["temperature_c"])
        self.assertEqual(events, repeated_events)
        self.assertFalse(np.array_equal(first["temperature_c"], different["temperature_c"]))
