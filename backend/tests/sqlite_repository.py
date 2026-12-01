"""isolated sqlite storage used only by dashboard feature tests."""

# file flow:
# provide disposable local storage for route tests; production reads use supabase.

import json
import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from backend.database.database_read import DatabaseRead


class Database:
    """provide deterministic temporary storage for dashboard feature tests."""

    def __init__(self, path=None):
        self.path = str(
            path
            or os.getenv("IOT_DB_PATH")
            or Path(__file__).resolve().parents[1] / "development.sqlite3"
        )
        with self.connect() as db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS readings (device TEXT, timestamp TEXT, received TEXT, payload TEXT, PRIMARY KEY(device,timestamp))"
            )
            db.execute("CREATE TABLE IF NOT EXISTS quality (received TEXT, outcome TEXT)")

    @contextmanager
    def connect(self):
        connection = sqlite3.connect(self.path, timeout=10)
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    # flow: record the outcome without inserting an invalid measurement.
    def record_quality(self, outcome):
        with self.connect() as db:
            db.execute(
                "INSERT INTO quality VALUES (?,?)",
                (datetime.now(timezone.utc).isoformat(), outcome),
            )

    # flow: add receipt time -> insert once -> count accepted or duplicate -> return outcome.
    def insert(self, reading):
        if "measured_at" in reading:
            reading = DatabaseRead.to_contract(reading)
        # receipt time is assigned here; the sensor's measurement time stays unchanged.
        received = datetime.now(timezone.utc).isoformat()
        reading = dict(reading, received_at=received)
        with self.connect() as db:
            # the device/timestamp primary key prevents storing the same message twice.
            cursor = db.execute(
                "INSERT OR IGNORE INTO readings VALUES (?,?,?,?)",
                (
                    reading["device_id"],
                    reading["timestamp"],
                    received,
                    json.dumps(reading, allow_nan=False),
                ),
            )
            outcome = "accepted" if cursor.rowcount else "duplicate"
            db.execute("INSERT INTO quality VALUES (?,?)", (received, outcome))
        return outcome

    # flow: collect optional filters -> query ordered history -> decode stored readings.
    def readings(self, device_id=None, start=None, end=None):
        # bind filter values as parameters instead of inserting them into sql strings.
        clauses, args = [], []
        for column, op, value in [
            ("device", "=", device_id),
            ("timestamp", ">=", start),
            ("timestamp", "<=", end),
        ]:
            if value is not None:
                clauses.append(f"{column} {op} ?")
                args.append(value)
        query = "SELECT payload FROM readings"
        if clauses:
            query += " WHERE " + " and ".join(clauses)
        with self.connect() as db:
            return [
                json.loads(row[0]) for row in db.execute(query + " ORDER BY timestamp,device", args)
            ]

    # flow: group recorded outcomes -> return counts for the dashboard.
    def quality(self):
        # count outcomes independently so rejected messages do not become readings.
        with self.connect() as db:
            return dict(db.execute("SELECT outcome,COUNT(*) FROM quality GROUP BY outcome"))
