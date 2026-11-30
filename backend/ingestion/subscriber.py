"""receive mqtt messages and commit batches after validation and feature preparation."""

# file flow:
# receive mqtt -> validate each message -> prepare causal inputs -> infer -> commit storage
# and baseline state -> acknowledge.

import json
import logging
import os
import socket
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from queue import Empty, Full, Queue
from threading import Event
from uuid import uuid4

import paho.mqtt.client as mqtt
from dotenv import load_dotenv

from backend.database.connection import StorageUnavailable
from backend.database.database_read import DatabaseRead
from backend.database.database_write import DatabaseWrite
from backend.ingestion.devices import registered_devices
from backend.ingestion.standardizer import Standardizer
from backend.ingestion.validation import decode_payload
from backend.ml.inference import (
    live_features,
    load_model,
    model_enabled,
    predict,
    predict_placeholder,
)
from backend.ml.live_baseline import LiveBaselineState


def envelope(payload, topic, received_at=None):
    """capture receipt time once and retain a stable id across database retries."""
    # the envelope is internal transport metadata, not part of noah's sensor schema.
    # its id identifies this arrival; device_id + measured time identifies the reading.
    # retain the same envelope on retries so operational counters stay idempotent.
    return {
        "payload": payload,
        "topic": topic,
        "id": str(uuid4()),
        "received_at": received_at or datetime.now(timezone.utc).isoformat(),
    }


class Subscriber:
    """orchestrate validation, two standardizer outputs, prediction, and persistence."""

    def __init__(self, reader=None, writer=None, standardizer=None):
        self.reader = reader if reader is not None else DatabaseRead()
        self.writer = writer if writer is not None else DatabaseWrite()
        self.standardizer = standardizer or Standardizer()
        self.model_state = None
        # production accepts only configured sensors; injected test repositories stay isolated.
        self.allowed_devices = (
            set(registered_devices()) if isinstance(self.reader, DatabaseRead) else None
        )

    def process_batch(self, messages):
        """validate independently, calculate causal features, then atomically persist a batch."""
        readings, events = [], []
        # register the lookup before normalization so the standardizer owns room resolution.
        # this is metadata only; it does not normalize or modify a reading.
        if messages:
            lookup = getattr(self.reader, "devices", None)
            rooms = lookup() if callable(lookup) else {}
            if isinstance(rooms, dict):
                self.standardizer.room_mapping.update(rooms)
        # step 1: validate each arrival independently so one bad message does not
        # prevent the other valid messages in this batch from reaching storage.
        for message in messages:
            try:
                payload = decode_payload(message["payload"])
                if (
                    self.allowed_devices is not None
                    and payload.get("device_id") not in self.allowed_devices
                ):
                    raise ValueError("unregistered device")
                reading = self.standardizer.normalize(payload, message["topic"])
            except (ValueError, TypeError, KeyError, OverflowError):
                # save a safe reason, not the complete exception or rejected payload.
                # continue skips feature preparation for this invalid message only.
                events.append(
                    {
                        "id": message["id"],
                        "outcome": "rejected",
                        "received_at": message["received_at"],
                        "reason": "invalid json, schema, or mqtt topic",
                    }
                )
                continue
            # step 2: attach arrival time and a version for our standardized json shape.
            # noah's timestamp remains measurement time; batching must not replace it.
            reading.update(
                received_at=message["received_at"],
                _event_id=message["id"],
                schema_version=1,
                units="C",
            )
            readings.append(reading)

        if readings:
            # step 3: fetch just the surrounding history required by the longest window.
            # fetching through the batch's latest time does not itself prevent leakage;
            # build_features applies a separate past-only cutoff for every reading.
            earliest = min(datetime.fromisoformat(row["timestamp"]) for row in readings)
            latest = max(datetime.fromisoformat(row["timestamp"]) for row in readings)
            history = self.reader.readings(
                start=(earliest - timedelta(seconds=600)).isoformat(), end=latest.isoformat()
            )
            # a unique device/time contributes once even when mqtt redelivers it.
            context = {(row["device_id"], row["timestamp"]): row for row in history}
            for row in readings:
                # setdefault keeps an already-stored reading when a duplicate arrives.
                # duplicates can still be submitted to storage for outcome counting.
                context.setdefault((row["device_id"], row["timestamp"]), row)

            # plan ml state independently of the database transaction. it stays temporary
            # until the writer confirms that every accepted row has committed.
            planned_state = baseline_features = None
            if model_enabled() and load_model()[0].get("kind") == "isolation_forest":
                if self.model_state is None:
                    checkpoint = (
                        Path(__file__).resolve().parents[2] / ".runtime/isolation_baseline.json"
                    )
                    self.model_state = LiveBaselineState(
                        load_model()[1]["model_version"],
                        checkpoint if isinstance(self.reader, DatabaseRead) else None,
                    )
                planned_state, baseline_features = self.model_state.prepare(readings)

            # prepare one model input and one storage record for each valid arrival.
            records = []
            for row in readings:
                # the same normalized object feeds both branches; do not normalize it again.
                model_input = self.standardizer.prepare_model_input(row, list(context.values()))
                if model_enabled():
                    if baseline_features is not None:
                        model_input.update(baseline_features[(row["device_id"], row["timestamp"])])
                    else:
                        model_input.update(live_features(row, list(context.values())))
                prediction = predict(model_input)
                records.append(
                    self.standardizer.prepare_database_input(row, prediction, model_input)
                )
        else:
            records = []

        # database errors propagate: the subscriber retains the envelopes and does not acknowledge them.

        # database failure raises here: neither baseline state nor mqtt acknowledgement advances.
        result = self.writer.write_batch(records, events)
        if readings and planned_state is not None:
            self.model_state.commit(planned_state)
        return result


def process_batch(database, messages):
    """allow worker/tests to use either a subscriber object or an injected demo repository."""
    processor = database if isinstance(database, Subscriber) else Subscriber(database, database)
    return processor.process_batch(messages)


def ingest(database, payload, topic):
    """single-message helper; use the same standardizer outputs as the batch path."""
    standardizer = Standardizer()
    arrival = envelope(payload, topic)
    try:
        normalized = standardizer.normalize(decode_payload(payload), topic)
    except (ValueError, TypeError, KeyError, OverflowError):
        database.record_quality("rejected")
        raise
    normalized.update(received_at=arrival["received_at"], _event_id=arrival["id"])
    features = standardizer.prepare_model_input(normalized, database.readings())
    return database.insert(
        standardizer.prepare_database_input(normalized, predict_placeholder(features), features)
    )


# two parts run concurrently: paho receives messages on its network thread,
# while run_worker handles slower validation/features/database work on this thread.
# the queue passes arrivals between them without blocking mqtt keepalive traffic.


# batch worker: collect -> process -> save -> acknowledge -> repeat.
def run_worker(client, database, inbox, stopping, batch_size=20, batch_seconds=5, pending=None):
    """flush on size or elapsed time; keep a failed batch until storage recovers."""
    if pending is None:
        pending = []

    # monotonic measures elapsed time without depending on wall-clock adjustments.
    # pending is shared with main so ctrl+c does not discard a partly processed batch.
    deadline = time.monotonic() + batch_seconds

    # keep working until shutdown is requested and all queued/pending work is handled.
    while not stopping.is_set() or pending or not inbox.empty():
        # step 1: take one arrival from the queue when there is room in this batch.
        if len(pending) < batch_size:
            try:
                # wait briefly instead of busy-looping. wake in time for the batch deadline.
                pending.append(inbox.get(timeout=max(0.01, min(0.2, deadline - time.monotonic()))))
            except Empty:
                # no message arrived during the short wait; still check the deadline below.
                pass

        # process whichever happens first: enough messages, enough elapsed time, or shutdown.
        due = len(pending) >= batch_size or time.monotonic() >= deadline or stopping.is_set()

        # step 2: send the batch into validation, feature preparation, and storage.
        if pending and due:
            try:
                result = process_batch(database, [entry[0] for entry in pending])
            except StorageUnavailable:
                # do not clear pending: the same envelopes must be retried after recovery.
                logging.error(
                    "batch not saved; retaining it for retry; check supabase and migrations"
                )

                if stopping.is_set():
                    # qos 1 messages remain unacknowledged; qos 0 cannot be recovered this way.
                    logging.error(
                        "shutdown with %s unsaved messages; no acknowledgements sent", len(pending)
                    )
                    return False

                # a short backoff avoids hammering an unavailable database.
                stopping.wait(2)
                continue

            # step 3: tell the broker that processing finished successfully.
            for _, mid, qos in pending:
                # mid is the mqtt message id; qos is its actual delivered quality level.
                # acknowledge only after the database transaction has committed.
                if qos >= 1:
                    client.ack(mid, qos)

            logging.info(
                "batch saved: accepted=%s duplicate=%s rejected=%s",
                result["accepted"],
                result["duplicates"],
                result["rejected"],
            )

            # step 4: start a fresh batch and a fresh timer.
            # only saved/handled messages leave the pending batch.
            pending.clear()
            deadline = time.monotonic() + batch_seconds
        elif not pending:
            # do not carry an expired deadline through a long idle period.
            deadline = time.monotonic() + batch_seconds

    return True


# application setup: settings -> database -> mqtt client -> callbacks -> worker.
def main():

    # step 1: load settings from the project folder, regardless of the terminal location.
    logging.basicConfig(level=logging.INFO)
    root = Path(__file__).resolve().parents[2]
    load_dotenv(root / ".env", override=False)
    config = json.loads((root / "ds_config.json").read_text())["mqtt"]

    # .env overrides allow cloud broker settings without editing noah's config file.
    batch_size = int(os.getenv("MQTT_BATCH_SIZE", "20"))
    batch_seconds = float(os.getenv("MQTT_BATCH_SECONDS", "5"))

    if not 1 <= batch_size <= 1000 or not 0 < batch_seconds <= 60:
        raise ValueError(
            "batch size must be 1..1000 and interval must be greater than 0 and at most 60 seconds"
        )

    # step 2: verify storage before we accept messages that need to be saved.
    database = Subscriber()
    # fail before accepting traffic if storage/schema is not ready.
    try:
        database.reader.health()
    except StorageUnavailable:
        logging.error(
            "supabase is not ready; check connection settings and apply the processing migration"
        )
        return 1

    # inbox holds arrivals; stopping is a thread-safe signal shared by callbacks and worker.
    inbox, stopping = Queue(maxsize=1000), Event()

    # step 3: configure mqtt connection behaviour and acknowledgement control.
    # clean_session=False requests a persistent broker session for this stable client id.
    # manual_ack=True lets our worker decide when processing is safely complete.
    # neither setting upgrades the qos 0 messages currently published by noah's script.
    client = mqtt.Client(
        callback_api_version=mqtt.CallbackAPIVersion.VERSION2,
        # separate computers must not disconnect one another from the cloud broker.
        client_id=os.getenv("MQTT_CLIENT_ID") or f"ali-temperature-{socket.gethostname()}",
        clean_session=False,
        protocol=mqtt.MQTTv311,
        manual_ack=True,
    )

    # use broker credentials if supplied; never print their values in logs.
    username = os.getenv("MQTT_USERNAME", config.get("username"))
    if username:
        client.username_pw_set(username, os.getenv("MQTT_PASSWORD", config.get("password")))

    # port 8883 conventionally uses tls; MQTT_TLS can also enable it on another port.
    port = int(os.getenv("MQTT_PORT", config.get("port", 1883)))
    if port == 8883 or os.getenv("MQTT_TLS", "").lower() == "true":
        # resolve relative certificate paths from the project root.
        ca_cert = os.getenv("MQTT_CA_CERT")
        client.tls_set(ca_certs=str(root / ca_cert) if ca_cert else None)

    # step 4: register what should happen after a connection or message arrival.
    # paho supplies callback arguments; unused arguments stay for its required signature.
    def on_connect(client, userdata, flags, reason_code, properties):
        if reason_code == 0:
            # '+' matches one device-id segment: all rooms use the same topic pattern.
            client.subscribe("iot/sensors/+/temperature", qos=1)
            logging.info("connected; waiting for temperature readings")
        else:
            logging.error("mqtt connection refused")

    def on_message(client, userdata, message):
        logging.info(
            "mqtt received: topic=%s bytes=%s; queued for validation and standardization",
            message.topic,
            len(message.payload),
        )
        # keep network callbacks quick; validation and storage run in the worker.
        if stopping.is_set():
            # do not acknowledge additional qos 1 arrivals during shutdown.
            return

        try:
            inbox.put_nowait((envelope(message.payload, message.topic), message.mid, message.qos))
        except Full:
            # bounded memory is intentional. qos 1 can be redelivered by the broker;
            # qos 0 can be lost because this queue is not a durable on-disk spool.
            logging.error("input queue full; disconnecting without acknowledging this message")
            stopping.set()
            client.disconnect()

    # assigning the functions tells paho to call them when those events occur.
    client.on_connect = on_connect
    client.on_message = on_message

    # step 5: connect to the configured broker and start its background network loop.
    client.connect(os.getenv("MQTT_HOST", config.get("broker", "localhost")), port, 60)
    client.loop_start()

    # start the worker only after the network loop is running.
    pending = []

    # step 6: run batch processing on the main thread until shutdown.
    try:
        success = run_worker(client, database, inbox, stopping, batch_size, batch_seconds, pending)
    except KeyboardInterrupt:
        # ctrl+c requests a graceful stop; reuse pending so the current batch is not forgotten.
        stopping.set()
        logging.info("stopping; flushing queued messages")
        success = run_worker(client, database, inbox, stopping, batch_size, batch_seconds, pending)
    finally:
        # always close network resources, whether shutdown was normal or interrupted.
        client.disconnect()
        client.loop_stop()

    # a nonzero exit code lets the terminal or a supervisor detect an unsuccessful shutdown.
    return 0 if success else 1


if __name__ == "__main__":
    # importing this module for tests does not automatically start mqtt.
    raise SystemExit(main())
