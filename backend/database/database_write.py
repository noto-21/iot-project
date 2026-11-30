"""supabase write operations; accept database-shaped records from the standardizer."""

# file flow:
# validate table-shaped records -> insert unique readings -> link alerts -> record outcomes
# in one transaction.

from datetime import datetime, timezone
from uuid import uuid4

from psycopg.types.json import Jsonb

from backend.database.connection import database_session
from backend.database.table_models import DailySummary, IngestionEvent, Reading


class DatabaseWrite:
    """commit readings, linked alerts, and operational events atomically."""

    def write_daily_summary(self, day_utc, report):
        """update only the historical summary; leave all original sensor readings intact."""
        summary = DailySummary(day_utc=day_utc, report=report)
        with database_session("write") as connection:
            connection.execute(
                "insert into backend_internal.daily_summaries(day_utc,report) values (%s,%s) "
                "on conflict (day_utc) do update set report=excluded.report,updated_at=now()",
                (summary.day_utc, Jsonb(summary.report)),
            )
        return {"day_utc": str(day_utc), "status": "saved"}

    def record_quality(self, outcome):
        # a rejected arrival has no valid reading, but still needs an operational counter.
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
        # compatibility helper: even one insert uses the batch transaction implementation.
        return self.write_batch([reading], [])["outcomes"][0]

    def write_batch(self, readings, events):
        """commit readings, threshold alerts, and counters together; rollback all on failure."""
        outcomes = []
        # one session surrounds the entire batch: partial writes must never be committed.
        with database_session("write") as connection:
            for reading in readings:
                # the standardizer already performed the schema mapping and prediction merge.
                # validate that shape, but never normalize again or replace the supplied result.
                record = Reading.model_validate(
                    {
                        key: value
                        for key, value in reading.items()
                        if key not in {"_event_id", "_room_name"}
                    }
                )
                processing = record.processing
                temperature_status = processing["temperature_status"]
                # step 1: register new ids without changing an existing room assignment.
                connection.execute(
                    "insert into public.devices(device_id,room_name) values (%s,%s) "
                    "on conflict (device_id) do nothing",
                    (record.device_id, reading.get("_room_name")),
                )
                # step 2: let postgres enforce uniqueness on device_id + measured_at.
                # a duplicate returns no id and must not generate another threshold alert.
                # Jsonb adapts python dictionaries/lists to postgres jsonb values.
                result = connection.execute(
                    "insert into public.readings "
                    "(id,device_id,measured_at,received_at,temperature_c,reported_status,"
                    "raw_payload,quality_flags,processing) values (%s,%s,%s,%s,%s,%s,%s,%s,%s) "
                    "on conflict (device_id,measured_at) do nothing returning id",
                    (
                        record.id,
                        record.device_id,
                        record.measured_at,
                        record.received_at,
                        record.temperature_c,
                        record.reported_status,
                        Jsonb(record.raw_payload),
                        Jsonb(record.quality_flags),
                        Jsonb(processing),
                    ),
                ).fetchone()
                outcome = "accepted" if result else "duplicate"
                outcomes.append(outcome)
                alert_types = [temperature_status] if temperature_status != "normal" else []
                prediction = processing.get("prediction") or {}
                if prediction.get("status") == "scored" and prediction.get("is_anomaly") is True:
                    alert_types.append("anomaly")
                for alert_type in alert_types if result else []:
                    # rules and actual model alerts share the same evidence transaction.
                    alert_id = uuid4()
                    # step 3: store the event itself before linking its evidence reading.
                    connection.execute(
                        "insert into public.alerts(id,alert_type,message,created_at) values (%s,%s,%s,%s)",
                        (
                            alert_id,
                            alert_type,
                            (
                                f"model anomaly: {prediction['model_version']}; policy={prediction.get('alert_policy_version', 'legacy')}"
                                if alert_type == "anomaly"
                                else f"{alert_type} threshold reading"
                            ),
                            record.measured_at,
                        ),
                    )
                    # partitioned readings have a composite key: id alone is insufficient.
                    # alert_readings supports several readings per alert and vice versa.
                    connection.execute(
                        "insert into public.alert_readings(alert_id,reading_id,measured_at) values (%s,%s,%s)",
                        (alert_id, record.id, record.measured_at),
                    )
                # step 4: record the accepted/duplicate outcome in the same transaction.
                self._event(
                    connection,
                    {
                        "id": reading.get("_event_id") or str(uuid4()),
                        "outcome": outcome,
                        "received_at": record.received_at,
                        "reason": None,
                    },
                )
            for event in events:
                # invalid messages only contribute operational records, not sensor readings.
                self._event(connection, event)
        # this block runs after commit, so the subscriber can safely acknowledge the batch.
        return {
            "outcomes": outcomes,
            "accepted": outcomes.count("accepted"),
            "duplicates": outcomes.count("duplicate"),
            "rejected": len(events),
        }

    @staticmethod
    def _event(connection, event):
        # validate sql-shaped fields before adapting them for the driver.
        record = IngestionEvent.model_validate(event)
        # stable envelope ids prevent double-counting when a committed batch is retried.
        connection.execute(
            "insert into backend_internal.ingestion_events(id,outcome,received_at,reason) "
            "values (%s,%s,%s,%s) on conflict (id) do nothing",
            (record.id, record.outcome, record.received_at, record.reason),
        )
