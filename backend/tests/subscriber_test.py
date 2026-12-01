"""verify commit-before-ack behaviour without needing an mqtt broker."""

# file flow:
# exercise batching, retry retention and acknowledgement timing with a controlled
# broker/client.

import unittest
from queue import Queue
from threading import Event
from unittest.mock import Mock, patch

from backend.database.connection import StorageUnavailable
from backend.ingestion.subscriber import run_worker


class BatchWorkerTests(unittest.TestCase):
    def test_acknowledges_only_after_batch_commit(self):
        client = Mock()
        inbox = Queue()
        inbox.put(({"id": "example"}, 7, 1))
        stopping = Event()

        def persist(database, messages):
            client.ack.assert_not_called()
            stopping.set()
            return {"accepted": 1, "duplicates": 0, "rejected": 0}

        with patch("backend.ingestion.subscriber.process_batch", side_effect=persist):
            self.assertTrue(run_worker(client, Mock(), inbox, stopping, batch_size=1))
        client.ack.assert_called_once_with(7, 1)

    def test_failed_shutdown_keeps_pending_batch_and_does_not_ack(self):
        client = Mock()
        inbox = Queue()
        pending = [({"id": "example"}, 7, 1)]
        stopping = Event()
        stopping.set()
        with (
            self.assertLogs(level="ERROR"),
            patch(
                "backend.ingestion.subscriber.process_batch",
                side_effect=StorageUnavailable("offline"),
            ),
        ):
            self.assertFalse(run_worker(client, Mock(), inbox, stopping, pending=pending))
        self.assertEqual(len(pending), 1)
        client.ack.assert_not_called()
