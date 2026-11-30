"""live processing and cloud persistence have independent bounded work loops."""

import json
import logging
import sqlite3
from collections import OrderedDict
from datetime import datetime, timezone
from queue import Empty, Full, Queue
from threading import Event, Thread
from time import monotonic
from uuid import NAMESPACE_URL, uuid5

from backend.database.connection import StorageUnavailable
from backend.database.database_write import DatabaseWrite
from backend.ingestion.devices import registered_devices
from backend.ingestion.local_spool import LocalSpool
from backend.ingestion.standardizer import Standardizer
from backend.ingestion.validation import decode_payload


class MemoryHistory:
    """bounded recent context for inference; no cloud query is needed per reading."""

    def __init__(self):
        self.rows = OrderedDict()

    def devices(self):
        return {key: value["room_name"] for key, value in registered_devices().items()}

    def readings(self, start=None, end=None):
        return [
            row
            for row in self.rows.values()
            if (start is None or row["timestamp"] >= start)
            and (end is None or row["timestamp"] <= end)
        ]

    def remember(self, messages):
        for message in messages:
            row = message["normalized"]
            self.rows[(row["device_id"], row["timestamp"])] = row
        while len(self.rows) > 1200:
            self.rows.popitem(last=False)


class AdaptiveBatch:
    """100 wake-up slots, durable overflow, 50-row cloud batches and 60-second normal ttl."""

    def __init__(
        self, spool=None, capacity=100, batch_size=50, flush_seconds=5, ttl=60, writer=None
    ):
        self.spool = spool if spool is not None else LocalSpool()
        self.capacity = capacity
        self.batch_size = batch_size
        self.flush_seconds = flush_seconds
        self.ttl = ttl
        self.writer = writer if writer is not None else DatabaseWrite(statement_timeout_seconds=3)
        self.wakeups = Queue(maxsize=capacity)
        self.stopping = Event()
        self.history = MemoryHistory()
        self.standardizer = Standardizer(room_mapping=self.history.devices())
        self.threads = []

        # the existing subscriber commits ml state after this durable local transaction.
        from backend.ingestion.subscriber import Subscriber

        self.processor = Subscriber(self.history, self, self.standardizer)
        self.processing_messages = []

    def receive(self, payload, topic):
        """validate -> cache -> durable handoff; never wait for supabase here."""
        try:
            decoded = decode_payload(payload)
            if decoded.get("device_id") not in registered_devices():
                raise ValueError("unregistered device")
            normalized = self.standardizer.normalize(decoded, topic)
        except (ValueError, TypeError, KeyError, OverflowError):
            self.spool.increment("invalid")
            return True  # explicitly rejected; broker redelivery cannot fix invalid input.

        # a deterministic envelope id makes broker redelivery safe after local acceptance.
        key = str(uuid5(NAMESPACE_URL, topic + json.dumps(decoded, sort_keys=True)))
        received = datetime.now(timezone.utc).isoformat()
        message = dict(
            id=key, payload=decoded, topic=topic, received_at=received, normalized=normalized
        )
        row = dict(
            id=key,
            device_id=normalized["device_id"],
            room_name=normalized.get("room_name"),
            timestamp=normalized["timestamp"],
            received_at=received,
            temperature_c=normalized["temperature_c"],
            units="C",
            temperature_status=normalized["temperature_status"],
            reported_status=normalized["reported_status"],
            prediction_status="not_ready",
            is_anomaly=None,
            anomaly_score=None,
            model_version=None,
        )

        if self.spool.receive(message, row):
            try:
                self.wakeups.put_nowait(key)
            except Full:
                # an unscored reading is protected on disk, not silently called normal.
                self.spool.increment("durable_overflow")
        return True

    def write_batch(self, records, events):
        """local inference result commit; cloud writes happen on a different thread."""
        self.spool.stage(records, events, self.processing_messages, self.capacity)
        return {"accepted": len(records), "duplicates": 0, "rejected": len(events)}

    def process_once(self):
        messages = self.spool.arrivals(self.batch_size)
        if not messages:
            return False
        self.processing_messages = messages
        self.processor.process_batch(messages)
        self.history.remember(messages)
        # consume wake-up slots after their durable arrivals have been processed.
        for _ in messages:
            try:
                self.wakeups.get_nowait()
            except Empty:
                break
        return True

    def _inference_loop(self):
        while not self.stopping.is_set():
            try:
                if self.process_once():
                    continue
                self.wakeups.get(timeout=0.2)
            except Empty:
                pass
            except Exception as error:
                logging.error(
                    "local inference/spool failed (%s); durable arrivals retained",
                    type(error).__name__,
                )
                self.stopping.wait(1)

    def persist_once(self, retrying=False):
        self.spool.expire(self.ttl)
        batch = self.spool.batch(self.batch_size)
        if not batch:
            return "empty"

        oldest_age = datetime.now(timezone.utc).timestamp() - batch[0]["queued_utc"]
        if not retrying and len(batch) < self.batch_size and oldest_age < self.flush_seconds:
            return "waiting"

        # rows keep their original queue age because a failed transaction changes no spool row.
        try:
            result = self.writer.write_batch(
                [r["record"] for r in batch if r["record"]],
                [r["event"] for r in batch if r["event"]],
            )
        except StorageUnavailable:
            self.spool.increment("database_errors")
            return "failed"

        self.spool.finish(batch, result)
        logging.info("cloud batch saved: %s", result)
        return "saved"

    def _database_loop(self):
        delay = 1
        retrying = False
        last_status = monotonic()
        while not self.stopping.is_set():
            try:
                outcome = self.persist_once(retrying)
            except sqlite3.Error:
                logging.error("local spool unavailable; cloud batch retained")
                outcome = "failed"

            if monotonic() - last_status >= 30:
                logging.info("durable queue status: %s", self.spool.status())
                last_status = monotonic()

            if outcome == "failed":
                logging.warning("cloud write deferred; retry in %ss", delay)
                self.stopping.wait(delay)
                delay = min(30, delay * 2)
                retrying = True
            else:
                delay, retrying = 1, False
                self.stopping.wait(0.2 if outcome != "saved" else 0)

    def start(self):
        for name, target in (
            ("inference", self._inference_loop),
            ("cloud-writer", self._database_loop),
        ):
            thread = Thread(target=target, name=name, daemon=True)
            self.threads.append(thread)
            thread.start()

    def close(self):
        self.stopping.set()
        for thread in self.threads:
            thread.join(timeout=4)
        logging.info("durable subscriber status: %s", self.spool.status())
