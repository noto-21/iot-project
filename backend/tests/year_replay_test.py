"""publisher cadence and resume checks without mqtt or real waiting."""

# file flow:
# use a fake clock to verify source cadence, resume checkpoints and failure handling.

import csv
import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from backend.ingestion.year_replay import replay_year


class ReplayTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.path = self.root / "year.csv"
        self.states = self.root / "states"
        self.seconds = 0.0
        self.waits = []
        self.anchor = datetime.now(timezone.utc)
        self.published = []
        with self.path.open("w", newline="") as handle:
            writer = csv.DictWriter(
                handle,
                fieldnames=[
                    "timestamp",
                    "device_id",
                    "temperature_c",
                    "expected_anomaly",
                    "fault_type",
                ],
            )
            writer.writeheader()
            for gap, device in [
                (0, "temp-sensor-001"),
                (32, "temp-sensor-002"),
                (66, "temp-sensor-001"),
            ]:
                writer.writerow(
                    {
                        "timestamp": (
                            datetime(2025, 1, 1, tzinfo=timezone.utc) + timedelta(seconds=gap)
                        ).isoformat(),
                        "device_id": device,
                        "temperature_c": 22.0,
                        "expected_anomaly": 1,
                        "fault_type": "bias",
                    }
                )
        frozen = patch("backend.ingestion.validation.datetime", wraps=datetime)
        mocked = frozen.start()
        mocked.now.side_effect = lambda tz: self.now()
        self.addCleanup(frozen.stop)

    def now(self):
        return self.anchor + timedelta(seconds=self.seconds)

    def sleep(self, seconds):
        self.waits.append(seconds)
        self.seconds += seconds

    def replay(self, **kwargs):
        return replay_year(
            self.path,
            publish=lambda topic, message: self.published.append((topic, message)),
            state_dir=self.states,
            clock=lambda: self.seconds,
            sleep=self.sleep,
            now=self.now,
            **kwargs,
        )

    def test_resume_keeps_intervals_and_omits_answer_labels(self):
        self.assertEqual(self.replay(limit=2), 2)
        self.assertEqual(self.waits, [0, 32])
        self.seconds += 3600  # script/device is off; no dataset rows are consumed.
        self.assertEqual(self.replay(), 1)
        self.assertEqual(self.waits[-1], 34)
        self.assertEqual(len(self.published), 3)
        self.assertEqual(self.published[-1][1]["source_timestamp"], "2025-01-01T00:01:06+00:00")
        for _, message in self.published:
            self.assertFalse(
                {"expected_anomaly", "fault_type", "event_id", "split"} & message.keys()
            )
        state = json.loads(next(self.states.glob("*.json")).read_text())
        self.assertEqual(state["published_count"], 3)
        self.assertEqual(self.replay(), 0)

    def test_preview_never_waits_publishes_or_creates_checkpoint(self):
        self.assertEqual(self.replay(dry_run=True, limit=2), 2)
        self.assertEqual(self.published, [])
        self.assertEqual(self.waits, [])
        self.assertFalse(self.states.exists())

    def test_modified_dataset_refuses_stale_checkpoint(self):
        self.replay(limit=1)
        with self.path.open("a") as handle:
            handle.write("\n")
        with self.assertRaisesRegex(RuntimeError, "dataset changed"):
            self.replay(limit=1)

    def test_failed_publication_does_not_advance_checkpoint(self):
        def failing(topic, message):
            raise RuntimeError("broker acknowledgement missing")

        with self.assertRaises(RuntimeError):
            replay_year(
                self.path,
                publish=failing,
                state_dir=self.states,
                clock=lambda: self.seconds,
                sleep=self.sleep,
                now=self.now,
            )
        self.assertFalse(self.states.exists())
        self.replay(limit=1)
        self.assertEqual(self.published[0][1]["source_timestamp"], "2025-01-01T00:00:00+00:00")

    def test_sleeping_computer_does_not_publish_a_catchup_burst(self):
        calls = []

        def simulate_sleep(seconds):
            calls.append(seconds)
            self.seconds += seconds + (3600 if len(calls) == 2 else 0)

        replay_year(
            self.path,
            publish=lambda topic, message: self.published.append((topic, message)),
            state_dir=self.states,
            clock=lambda: self.seconds,
            sleep=simulate_sleep,
            now=self.now,
        )
        self.assertEqual(len(self.published), 3)
        self.assertEqual(calls, [0, 32, 34])
        self.assertEqual(
            datetime.fromisoformat(self.published[1][1]["timestamp"]),
            self.anchor + timedelta(seconds=3632),
        )
