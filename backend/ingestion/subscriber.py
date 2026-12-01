"""receive into a durable local queue; infer live and flush cloud batches independently."""

# receive and validate messages, save them locally, then acknowledge mqtt.
# inference and cloud writes run on separate workers.

import json
import logging
import os
import socket
import sqlite3
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from queue import Empty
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
    # keep the arrival id and receipt time unchanged when retrying this envelope.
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
        # check registered devices when using the database reader.
        # the adaptive receiver checks device registration before local storage.
        self.allowed_devices = (
            set(registered_devices()) if isinstance(self.reader, DatabaseRead) else None
        )

    def process_batch(self, messages):
        """validate readings, calculate past-only features and hand records to the writer."""
        readings, events = [], []
        # load device-to-room mappings before processing readings.
        if messages:
            lookup = getattr(self.reader, "devices", None)
            rooms = lookup() if callable(lookup) else {}
            if isinstance(rooms, dict):
                self.standardizer.room_mapping.update(rooms)
        # handle each message separately so one invalid reading does not stop the batch.
        for message in messages:
            try:
                if "normalized" in message:
                    # reuse the reading already validated by the local receiver.
                    reading = dict(message["normalized"])
                else:
                    payload = decode_payload(message["payload"])
                    if (
                        self.allowed_devices is not None
                        and payload.get("device_id") not in self.allowed_devices
                    ):
                        raise ValueError("unregistered device")
                    reading = self.standardizer.normalize(payload, message["topic"])

            except (ValueError, TypeError, KeyError, OverflowError):
                # record a general rejection reason and skip the invalid message.
                events.append(
                    {
                        "id": message["id"],
                        "outcome": "rejected",
                        "received_at": message["received_at"],
                        "reason": "invalid json, schema, or mqtt topic",
                    }
                )
                continue
            # attach receipt metadata without changing the sensor's measurement time.
            reading.update(
                received_at=message["received_at"],
                _event_id=message["id"],
                schema_version=1,
                units="C",
            )
            readings.append(reading)

        if readings:
            # retrieve history from ten minutes before the earliest reading to the latest.
            # each feature calculation uses only data available at its measurement time.
            earliest = min(datetime.fromisoformat(row["timestamp"]) for row in readings)
            latest = max(datetime.fromisoformat(row["timestamp"]) for row in readings)
            history = self.reader.readings(
                start=(earliest - timedelta(seconds=600)).isoformat(), end=latest.isoformat()
            )
            # keep one history entry for each device and timestamp.
            context = {(row["device_id"], row["timestamp"]): row for row in history}
            for row in readings:
                # keep the existing history entry if the measurement is repeated.
                context.setdefault((row["device_id"], row["timestamp"]), row)

            # prepare temporary baseline updates before processing the batch.
            # the state is only updated after the writer succeeds.
            planned_state = baseline_features = None
            if model_enabled() and load_model()[0].get("kind") == "isolation_forest":
                if self.model_state is None:
                    # use a checkpoint only with the database reader, not the local history reader.
                    checkpoint = (
                        Path(__file__).resolve().parents[2] / ".runtime/isolation_baseline.json"
                    )
                    self.model_state = LiveBaselineState(
                        load_model()[1]["model_version"],
                        checkpoint if isinstance(self.reader, DatabaseRead) else None,
                    )
                # calculate room baseline and peer features for the batch.
                planned_state, baseline_features = self.model_state.prepare(readings)

            # prepare features, run inference and build one record per valid reading.
            records = []
            for row in readings:
                # reuse the normalized reading to calculate temporal features.
                model_input = self.standardizer.prepare_model_input(row, list(context.values()))
                if model_enabled():
                    if baseline_features is not None:
                        # add the features required by the deployed isolation forest.
                        model_input.update(baseline_features[(row["device_id"], row["timestamp"])])
                    else:
                        # use the feature path for older model types.
                        model_input.update(live_features(row, list(context.values())))
                prediction = predict(model_input)  # score the reading if the model is ready
                # combine the prediction and features into a database-shaped record.
                records.append(
                    self.standardizer.prepare_database_input(row, prediction, model_input)
                )
        else:
            records = []

        # send records and rejection events to the configured writer.
        # the adaptive path stages records locally; the direct database path writes to postgres.
        result = self.writer.write_batch(records, events)
        if readings and planned_state is not None:
            self.model_state.commit(planned_state)  # update baseline state after a successful write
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


# legacy batch worker: acknowledge after storage succeeds.
# main() uses adaptive workers instead of this older processing path.
def run_worker(client, database, inbox, stopping, batch_size=20, batch_seconds=5, pending=None):
    """flush on size or elapsed time; keep a failed batch until storage recovers."""
    if pending is None:
        pending = []

    # use a timer that is unaffected by changes to the system clock.
    deadline = time.monotonic() + batch_seconds

    # continue until shutdown is requested and pending work is handled.
    while not stopping.is_set() or pending or not inbox.empty():
        # collect another message if the batch has room.
        if len(pending) < batch_size:
            try:
                # wait briefly for another message or the batch deadline.
                pending.append(inbox.get(timeout=max(0.01, min(0.2, deadline - time.monotonic()))))
            except Empty:
                # check the deadline even if no message arrives.
                pass

        # flush when the batch is full, the timer ends or shutdown is requested.
        due = len(pending) >= batch_size or time.monotonic() >= deadline or stopping.is_set()

        # process and write the collected messages.
        if pending and due:
            try:
                result = process_batch(database, [entry[0] for entry in pending])
            except StorageUnavailable:
                # keep the same pending messages for retry.
                logging.error(
                    "batch not saved; retaining it for retry; check supabase and migrations"
                )

                if stopping.is_set():
                    # leave unsaved qos 1 messages unacknowledged.
                    logging.error(
                        "shutdown with %s unsaved messages; no acknowledgements sent", len(pending)
                    )
                    return False

                # wait before trying the unavailable storage again.
                stopping.wait(2)
                continue

            # acknowledge messages after the legacy writer succeeds.
            for _, mid, qos in pending:
                # acknowledge only deliveries that require acknowledgement.
                if qos >= 1:
                    client.ack(mid, qos)

            logging.info(
                "batch saved: accepted=%s duplicate=%s rejected=%s",
                result["accepted"],
                result["duplicates"],
                result["rejected"],
            )

            # clear handled messages and reset the batch timer.
            pending.clear()
            deadline = time.monotonic() + batch_seconds
        elif not pending:
            # reset the timer while the queue is empty.
            deadline = time.monotonic() + batch_seconds

    return True


# production setup uses the adaptive local and cloud workers.
def main():

    # load settings from the project folder.
    logging.basicConfig(level=logging.INFO)
    root = Path(__file__).resolve().parents[2]
    load_dotenv(root / ".env", override=False)
    config = json.loads((root / "ds_config.json").read_text())["mqtt"]

    # read batch settings from environment variables or use defaults.
    batch_size = int(os.getenv("MQTT_BATCH_SIZE", "50"))
    batch_seconds = float(os.getenv("MQTT_BATCH_SECONDS", "5"))

    if not 1 <= batch_size <= 1000 or not 0 < batch_seconds <= 60:
        raise ValueError(
            "batch size must be 1..1000 and interval must be greater than 0 and at most 60 seconds"
        )

    # create the runtime that separates local processing from cloud writes.
    from backend.ingestion.adaptive_batch import AdaptiveBatch

    runtime = AdaptiveBatch(
        capacity=100,  # in-memory wake-up slots, not the disk storage limit
        batch_size=min(batch_size, 50),  # at most 50 readings per cloud batch
        flush_seconds=batch_seconds,
        ttl=60,  # expiry applies to eligible normal readings
    )
    stopping = runtime.stopping

    # keep a persistent mqtt session and manually acknowledge handled messages.
    client = mqtt.Client(
        callback_api_version=mqtt.CallbackAPIVersion.VERSION2,
        # use a different default client id for each computer.
        client_id=os.getenv("MQTT_CLIENT_ID") or f"ali-temperature-{socket.gethostname()}",
        clean_session=False,
        protocol=mqtt.MQTTv311,
        manual_ack=True,
    )

    # load broker credentials without logging their values.
    username = os.getenv("MQTT_USERNAME", config.get("username"))
    if username:
        client.username_pw_set(username, os.getenv("MQTT_PASSWORD", config.get("password")))

    # enable tls on port 8883 or when explicitly configured.
    port = int(os.getenv("MQTT_PORT", config.get("port", 1883)))
    if port == 8883 or os.getenv("MQTT_TLS", "").lower() == "true":
        # load the certificate path from the project folder.
        ca_cert = os.getenv("MQTT_CA_CERT")
        client.tls_set(ca_certs=str(root / ca_cert) if ca_cert else None)

    # define callbacks for broker connections and incoming messages.
    def on_connect(client, userdata, flags, reason_code, properties):
        if reason_code == 0:
            # subscribe to temperature messages from all device ids.
            client.subscribe("iot/sensors/+/temperature", qos=1)
            logging.info("connected; waiting for temperature readings")
        else:
            logging.error("mqtt connection refused")

    def on_message(client, userdata, message):
        if stopping.is_set():
            return
        try:
            # validate and hand off the incoming message to local storage.
            accepted = runtime.receive(message.payload, message.topic)
        except (OSError, RuntimeError, sqlite3.Error) as error:
            # stop without acknowledging the message if local storage fails.
            logging.error("local handoff unavailable: %s", type(error).__name__)
            stopping.set()
            client.disconnect()
            return
        if accepted and message.qos >= 1:
            # acknowledge local acceptance or handled rejection, not a cloud commit.
            client.ack(message.mid, message.qos)

    # register both mqtt callbacks.
    client.on_connect = on_connect
    client.on_message = on_message

    # connect to the broker and start the mqtt network loop.
    client.connect(os.getenv("MQTT_HOST", config.get("broker", "localhost")), port, 60)
    client.loop_start()

    # start the separate inference and cloud persistence workers.
    runtime.start()
    try:
        while not stopping.wait(0.2):
            pass
    except KeyboardInterrupt:
        logging.info("stopping; pending readings remain in the durable local spool")
    finally:
        client.disconnect()
        client.loop_stop()
        runtime.close()
    return 0


if __name__ == "__main__":
    # start mqtt only when this file is run directly.
    raise SystemExit(main())
