"""store processed readings, alerts and ingestion events in postgres."""

from datetime import datetime, timezone
from uuid import uuid4

from psycopg.types.json import Jsonb

from backend.database.connection import database_session
from backend.database.table_models import DailySummary, IngestionEvent, Reading


class DatabaseWrite:
    """handle database writes using the write connection and transactions."""

    def __init__(self, statement_timeout_seconds=None):
        self.statement_timeout_seconds = statement_timeout_seconds

    def session(self):
        # use the write connection with an optional timeout per sql statement
        if self.statement_timeout_seconds is None:
            return database_session("write")
        return database_session("write", statement_timeout_seconds=self.statement_timeout_seconds)

    def write_daily_summary(self, day_utc, report):
        # insert or update a daily report without changing the original readings
        summary = DailySummary(day_utc=day_utc, report=report)
        with self.session() as connection:
            connection.execute(
                "insert into backend_internal.daily_summaries(day_utc,report) values (%s,%s) "
                "on conflict (day_utc) do update set report=excluded.report,updated_at=now()",
                (summary.day_utc, Jsonb(summary.report)),
            )
        return {"day_utc": str(day_utc), "status": "saved"}

    def record_quality(self, outcome):
        # record an ingestion event even when there is no valid reading
        return self.write_batch(
            [],
            [
                {
                    "id": str(uuid4()),
                    "outcome": outcome,
                    "received_at": datetime.now(timezone.utc).isoformat(),
                    "reason": "invalid message",
                }
            ],
        )

    def insert(self, reading):
        # use the same batch writer for a single reading
        return self.write_batch([reading], [])["outcomes"][0]

    def write_batch(self, readings, events):
        # remove internal metadata and validate records against the table models
        records = []
        for reading in readings:
            record = Reading.model_validate(
                {
                    key: value
                    for key, value in reading.items()
                    if key not in {"_event_id", "_room_name"}
                }
            )
            records.append((reading, record))
        validated_events = [IngestionEvent.model_validate(event) for event in events]
        outcomes, alerts, links = [], [], []

        # write readings, alerts, links and events within one transaction
        with self.session() as connection:
            with connection.cursor() as cursor:
                # ensure each device exists before inserting its readings
                devices = {
                    record.device_id: reading.get("_room_name") for reading, record in records
                }
                if devices:
                    cursor.executemany(
                        "insert into public.devices(device_id,room_name) values (%s,%s) "
                        "on conflict (device_id) do nothing",
                        list(devices.items()),
                    )
                if records:
                    # insert a batch and skip duplicate device/timestamp combinations
                    cursor.executemany(
                        "insert into public.readings "
                        "(id,device_id,measured_at,received_at,temperature_c,reported_status,"
                        "raw_payload,quality_flags,processing) values (%s,%s,%s,%s,%s,%s,%s,%s,%s) "
                        "on conflict (device_id,measured_at) do nothing returning id",
                        [
                            (
                                r.id,
                                r.device_id,
                                r.measured_at,
                                r.received_at,
                                r.temperature_c,
                                r.reported_status,
                                Jsonb(r.raw_payload),
                                Jsonb(r.quality_flags),
                                Jsonb(r.processing),
                            )
                            for _, r in records
                        ],
                        returning=True,
                    )
                    for reading, record in records:
                        inserted = cursor.fetchone() is not None
                        outcomes.append("accepted" if inserted else "duplicate")
                        processing = record.processing
                        prediction = processing.get("prediction") or {}

                        # create a hot or cold alert when the temperature is outside the normal range
                        types = (
                            [processing["temperature_status"]]
                            if processing["temperature_status"] != "normal"
                            else []
                        )

                        # add a separate anomaly alert when the model confirms unusual behaviour
                        if (
                            prediction.get("status") == "scored"
                            and prediction.get("is_anomaly") is True
                        ):
                            types.append("anomaly")

                        # only new readings create alerts, preventing duplicates on retries
                        for alert_type in types if inserted else []:
                            alert_id = uuid4()
                            message = (
                                f"model anomaly: {prediction['model_version']}; policy={prediction.get('alert_policy_version', 'legacy')}"
                                if alert_type == "anomaly"
                                else f"{alert_type} threshold reading"
                            )
                            alerts.append((alert_id, alert_type, message, record.measured_at))
                            links.append((alert_id, record.id, record.measured_at))

                        # record the accepted or duplicate outcome for this arrival
                        validated_events.append(
                            IngestionEvent.model_validate(
                                dict(
                                    id=reading.get("_event_id") or str(uuid4()),
                                    outcome=outcomes[-1],
                                    received_at=record.received_at,
                                    reason=None,
                                )
                            )
                        )
                        cursor.nextset()  # move to the next insert result

                # insert alerts and link each alert to its supporting measurement
                if alerts:
                    cursor.executemany(
                        "insert into public.alerts(id,alert_type,message,created_at) values (%s,%s,%s,%s)",
                        alerts,
                    )
                    cursor.executemany(
                        "insert into public.alert_readings(alert_id,reading_id,measured_at) values (%s,%s,%s)",
                        links,
                    )

                # stable event ids prevent duplicate ingestion records during retries
                if validated_events:
                    cursor.executemany(
                        "insert into backend_internal.ingestion_events(id,outcome,received_at,reason) "
                        "values (%s,%s,%s,%s) on conflict (id) do nothing",
                        [(e.id, e.outcome, e.received_at, e.reason) for e in validated_events],
                    )

        # return the batch outcomes after the transaction completes
        return {
            "outcomes": outcomes,
            "accepted": outcomes.count("accepted"),
            "duplicates": outcomes.count("duplicate"),
            "rejected": len(events),
        }

    @staticmethod
    def _event(connection, event):
        # validate and insert an individual ingestion event
        record = IngestionEvent.model_validate(event)
        connection.execute(
            "insert into backend_internal.ingestion_events(id,outcome,received_at,reason) "
            "values (%s,%s,%s,%s) on conflict (id) do nothing",
            (record.id, record.outcome, record.received_at, record.reason),
        )
