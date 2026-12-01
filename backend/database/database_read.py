"""supabase read operations and the api response mapping."""

# file flow:
# query approved sensor data -> map sql column names to api fields -> return history, status
# and linked alerts.

from datetime import datetime, timezone

from psycopg.rows import dict_row

from backend.database.connection import database_session
from backend.ingestion.devices import registered_devices


class DatabaseRead:
    """read data only; writes live in database_write.py."""

    provider = "supabase"

    def devices(self):
        """resolve registered room names; never invent a room from a sensor id."""
        with database_session() as connection:
            return dict(
                connection.execute(
                    "select device_id,room_name from public.devices where device_id = any(%s)",
                    (list(registered_devices()),),
                ).fetchall()
            )

    def latest(self):
        """return four latest rows in sql instead of transferring the complete archive."""
        with database_session() as connection:
            with connection.cursor(row_factory=dict_row) as cursor:
                cursor.execute(
                    # one backward index lookup per device, rather than sorting its archive.
                    "select r.*,d.room_name from public.devices d "
                    "cross join lateral (select * from public.readings "
                    "where device_id=d.device_id order by measured_at desc limit 1) r "
                    "where d.device_id=any(%s) order by d.device_id",
                    (list(registered_devices()),),
                )
                return [self.to_contract(row) for row in cursor.fetchall()]

    def recent(self, device_id, limit=48):
        """bound dashboard history in postgres and return it in chronological order."""
        if device_id not in registered_devices():
            return []
        with database_session() as connection:
            with connection.cursor(row_factory=dict_row) as cursor:
                cursor.execute(
                    "select r.*,d.room_name from public.readings r "
                    "join public.devices d using(device_id) where r.device_id=%s "
                    "order by r.measured_at desc limit %s",
                    (device_id, limit),
                )
                return [self.to_contract(row) for row in reversed(cursor.fetchall())]

    def dashboard_readings(self, limit=48):
        """read at most 48 rows per registered sensor in one indexed batch."""
        if not 1 <= limit <= 48:
            raise ValueError("dashboard history limit must be 1..48")

        with database_session() as connection:
            with connection.cursor(row_factory=dict_row) as cursor:
                cursor.execute(
                    "select r.*,d.room_name from public.devices d "
                    "cross join lateral (select * from public.readings "
                    "where device_id=d.device_id order by measured_at desc limit %s) r "
                    "where d.device_id=any(%s) order by d.device_id,r.measured_at",
                    (limit, list(registered_devices())),
                )
                return [self.to_contract(row) for row in cursor.fetchall()]

    def dashboard_alerts(self):
        """read only eight recent alert events; do not count the full alert archive."""
        with database_session() as connection:
            with connection.cursor(row_factory=dict_row) as cursor:
                cursor.execute(
                    "with recent as (select a.* from public.alerts a "
                    "where a.created_at >= now()-interval '10 minutes' "
                    "and exists (select 1 from public.alert_readings l "
                    "join public.readings r on r.id=l.reading_id and r.measured_at=l.measured_at "
                    "where l.alert_id=a.id and r.device_id=any(%s)) "
                    "order by a.created_at desc,a.id limit 8) "
                    "select a.id,a.alert_type as type,a.message,a.created_at as timestamp, "
                    "jsonb_agg(jsonb_build_object('device_id',r.device_id)) as evidence "
                    "from recent a join public.alert_readings l on l.alert_id=a.id "
                    "join public.readings r on r.id=l.reading_id and r.measured_at=l.measured_at "
                    "group by a.id,a.alert_type,a.message,a.created_at order by a.created_at desc,a.id",
                    (list(registered_devices()),),
                )
                return [
                    dict(row, id=str(row["id"]), timestamp=row["timestamp"].isoformat())
                    for row in cursor.fetchall()
                ]

    def daily_summary(self, day_utc):
        """read the last persisted report for this utc day, or return an explicit absence."""
        with database_session() as connection:
            result = connection.execute(
                "select report,updated_at from backend_internal.daily_summaries where day_utc=%s",
                (day_utc,),
            ).fetchone()
        return {
            "day_utc": str(day_utc),
            "status": "available" if result else "not_generated",
            "report": result[0] if result else None,
            "updated_at": result[1].isoformat() if result else None,
        }

    def health(self):
        # verify the tables/columns actually used, not just an open tcp connection.
        # limit 0 checks existence/access without loading application records.
        with database_session() as connection:
            connection.execute("select processing from public.readings limit 0")
            connection.execute("select id from backend_internal.ingestion_events limit 0")
            connection.execute("select measured_at from public.alert_readings limit 0")
        return {"provider": self.provider, "connected": True}

    def readings(self, device_id=None, start=None, end=None):
        # build optional filters from hard-coded columns/operators only.
        # values go in arguments and are bound to %s placeholders by psycopg.
        # do not interpolate user values directly into the sql string.
        # archived seed/test devices stay stored but are excluded from the active dashboard.
        clauses, arguments = ["r.device_id = any(%s)"], [list(registered_devices())]
        for column, operator, value in (
            ("r.device_id", "=", device_id),
            ("r.measured_at", ">=", start),
            ("r.measured_at", "<=", end),
        ):
            if value is not None:
                clauses.append(f"{column} {operator} %s")
                arguments.append(value)
        where = " where " + " and ".join(clauses) if clauses else ""
        with database_session() as connection:
            with connection.cursor(row_factory=dict_row) as cursor:
                # dict_row gives named column access instead of positional tuples.
                # the join adds room_name without repeating it on every stored reading.
                cursor.execute(
                    "select r.*, d.room_name from public.readings r "
                    "join public.devices d on d.device_id = r.device_id"
                    + where
                    + " order by r.measured_at, r.device_id",
                    arguments,
                )
                return [self.to_contract(row) for row in cursor.fetchall()]

    @staticmethod
    def to_contract(row):
        # old fake data has no model/features; expose that absence explicitly.
        # postgres stores measured_at/raw_payload; existing api callers expect timestamp/raw.
        # uuid and datetime objects are converted into json-friendly strings here.
        processing = row.get("processing") or {}
        prediction = processing.get("prediction") or {}
        value = row["temperature_c"]

        def utc_iso(value):
            if isinstance(value, str):
                value = datetime.fromisoformat(value.replace("Z", "+00:00"))
            return value.astimezone(timezone.utc).isoformat()

        return {
            "id": str(row["id"]),
            "device_id": row["device_id"],
            "room_name": row.get("room_name"),
            "timestamp": utc_iso(row["measured_at"]),
            "received_at": utc_iso(row["received_at"]),
            "temperature_c": value,
            "units": "C",
            "temperature_status": "cold" if value <= 19 else "hot" if value >= 24.5 else "normal",
            "reported_status": row["reported_status"],
            "raw": row["raw_payload"],
            "quality_flags": row["quality_flags"],
            "schema_version": processing.get("schema_version", 1),
            "features": processing.get("features"),
            "feature_status": processing.get("feature_status", "not_prepared"),
            "prediction_status": prediction.get("status", "not_ready"),
            "is_anomaly": prediction.get("is_anomaly"),
            "anomaly_score": prediction.get("anomaly_score"),
            "model_version": prediction.get("model_version"),
            "model_is_anomaly": prediction.get("model_is_anomaly"),
            "house_average_c": prediction.get("house_average_c"),
            "deviation_from_house_average_c": prediction.get("deviation_from_house_average_c"),
            "minimum_deviation_c": prediction.get("minimum_deviation_c"),
            "alert_policy_version": prediction.get("alert_policy_version"),
            "alert_reason": prediction.get("alert_reason"),
            "baseline_c": prediction.get("baseline_c"),
            "deviation_from_baseline_c": prediction.get("deviation_from_baseline_c"),
            "baseline_frozen": prediction.get("baseline_frozen"),
            "score_threshold": prediction.get("score_threshold"),
        }

    def quality(self):
        # logs count ingestion outcomes; readings also include history loaded outside mqtt.
        with database_session() as connection:
            counts = dict(
                connection.execute(
                    "select outcome,count(*) from backend_internal.ingestion_events group by outcome"
                ).fetchall()
            )
            # seeded history is stored data even if it bypassed mqtt ingestion.
            accepted, converted = connection.execute(
                "select count(*),count(*) filter (where quality_flags ?| "
                "array['numeric_string_converted','converted_fahrenheit']) "
                "from public.readings where device_id=any(%s)",
                (list(registered_devices()),),
            ).fetchone()
            counts["accepted"] = accepted
            counts["converted_readings"] = converted

        return counts

    def alerts(self, device_id=None, start=None, end=None, limit=100, offset=0):
        # filter persisted alert events instead of inferring model results from temperatures.
        # archived seed/test devices stay stored but are excluded from the active dashboard.
        clauses, arguments = ["r.device_id = any(%s)"], [list(registered_devices())]
        for column, op, value in (
            ("r.device_id", "=", device_id),
            ("a.created_at", ">=", start),
            ("a.created_at", "<=", end),
        ):
            if value is not None:
                clauses.append(f"{column} {op} %s")
                arguments.append(value)
        where = " where " + " and ".join(clauses) if clauses else ""
        # join through the junction table and group evidence under one alert.
        # the join uses both reading_id and measured_at because readings are partitioned.
        # jsonb_agg makes a list that sami can use to explain an alert in the ui.
        query = (
            "select a.id,a.alert_type,a.message,a.created_at,a.resolved_at,"
            "jsonb_agg(jsonb_build_object('device_id',r.device_id,'reading_id',r.id,"
            "'timestamp',r.measured_at,'temperature_c',r.temperature_c) order by r.measured_at,r.id) as evidence "
            "from public.alerts a join public.alert_readings link on link.alert_id=a.id "
            "join public.readings r on r.id=link.reading_id and r.measured_at=link.measured_at"
            + where
            + " group by a.id"
        )
        with database_session() as connection:
            with connection.cursor(row_factory=dict_row) as cursor:
                cursor.execute(
                    query + " order by a.created_at desc,a.id limit %s offset %s",
                    arguments + [limit, offset],
                )
                rows = cursor.fetchall()
                # count matching alerts before pagination, not individual evidence links.
                cursor.execute(
                    "select count(*) as total,count(*) filter (where resolved_at is null) as active "
                    "from (" + query + ") matching",
                    arguments,
                )
                counts = cursor.fetchone()
        # an alert stays open until another workflow sets resolved_at; no auto-resolution here.
        return {
            "items": [
                {
                    "id": str(row["id"]),
                    "type": row["alert_type"],
                    "message": row["message"],
                    "timestamp": row["created_at"].isoformat(),
                    "event": "resolved" if row["resolved_at"] else "opened",
                    "resolved_at": row["resolved_at"].isoformat() if row["resolved_at"] else None,
                    "evidence": row["evidence"],
                }
                for row in rows
            ],
            "total": counts["total"],
            "active_alert_count": counts["active"],
            "thresholds_c": {"cold_at_or_below": 19, "hot_at_or_above": 24.5},
            "alert_semantics": "stored events; no automatic resolution",
        }
