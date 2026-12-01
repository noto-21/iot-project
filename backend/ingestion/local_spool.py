"""durable local handoff; this is not a replacement for historical cloud storage."""

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from time import monotonic

ROOT = Path(__file__).resolve().parents[2]
SPOOL_PATH = ROOT / ".runtime/subscriber_spool.sqlite3"


class LocalSpool:
    """serialize local writes; retain important readings through cloud failures/restarts."""

    def __init__(self, path=SPOOL_PATH):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.executescript("""
                pragma journal_mode=wal;
                create table if not exists arrivals (
                    id text primary key, message text not null, queued_at real not null,
                    queued_utc real not null
                );
                create table if not exists pending (
                    id text primary key, record text, event text, normal integer not null,
                    queued_at real not null, queued_utc real not null
                );
                create index if not exists pending_age on pending(queued_utc);
                create table if not exists live (
                    device_id text primary key, timestamp text not null, row_json text not null
                );
                create table if not exists counters (name text primary key, value integer not null);
                create table if not exists receipts (id text primary key);
            """)

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path, timeout=3)
        try:
            with db:
                # full synchronous commits make acknowledgement depend on durable storage.
                db.execute("pragma synchronous=full")
                yield db
        finally:
            db.close()

    @staticmethod
    def count(db, name, amount=1):
        db.execute(
            "insert into counters values (?,?) on conflict(name) do update set value=value+excluded.value",
            (name, amount),
        )

    @staticmethod
    def update_live(db, row):
        db.execute(
            "insert into live values (?,?,?) on conflict(device_id) do update set "
            "timestamp=excluded.timestamp,row_json=excluded.row_json where excluded.timestamp>=live.timestamp",
            (row["device_id"], row["timestamp"], json.dumps(row, allow_nan=False)),
        )

    def receive(self, message, row):
        # preserve the original age on duplicate delivery and on every later retry.
        with self.connect() as db:
            inserted = db.execute(
                "insert into receipts values (?) on conflict(id) do nothing", (message["id"],)
            ).rowcount
            if not inserted:
                return False
            db.execute(
                "insert into arrivals values (?,?,?,?) on conflict(id) do nothing",
                (
                    message["id"],
                    json.dumps(message, allow_nan=False),
                    monotonic(),
                    datetime.now(timezone.utc).timestamp(),
                ),
            )
            self.update_live(db, row)
            return True

    def arrivals(self, limit=50):
        with self.connect() as db:
            return [
                dict(json.loads(msg), _queued_at=at, _queued_utc=utc)
                for msg, at, utc in db.execute(
                    "select message,queued_at,queued_utc from arrivals order by queued_utc desc limit ?",
                    (limit,),
                )
            ]

    def stage(self, records, events, messages, capacity=100):
        from backend.database.database_read import DatabaseRead

        origins = {m["id"]: m for m in messages}
        with self.connect() as db:
            for record in records:
                key = record["_event_id"]
                origin = origins[key]
                prediction = record["processing"].get("prediction") or {}
                normal = (
                    record["processing"]["temperature_status"] == "normal"
                    and prediction.get("status") == "scored"
                    and prediction.get("is_anomaly") is False
                )
                db.execute(
                    "insert into pending values (?,?,null,?,?,?) on conflict(id) do nothing",
                    (
                        key,
                        json.dumps(record, allow_nan=False),
                        int(normal),
                        origin["_queued_at"],
                        origin["_queued_utc"],
                    ),
                )
                row = DatabaseRead.to_contract(record | {"room_name": record.get("_room_name")})
                self.update_live(db, row)

            for event in events:
                origin = origins[event["id"]]
                db.execute(
                    "insert into pending values (?,null,?,0,?,?) on conflict(id) do nothing",
                    (event["id"], json.dumps(event), origin["_queued_at"], origin["_queued_utc"]),
                )

            db.executemany("delete from arrivals where id=?", [(m["id"],) for m in messages])
            excess = max(0, db.execute("select count(*) from pending").fetchone()[0] - capacity)
            # only confirmed normal readings can be evicted. unknown/alert spill is durable.
            if excess:
                cursor = db.execute(
                    "delete from pending where id in (select id from pending "
                    "where normal=1 order by queued_utc limit ?)",
                    (excess,),
                )
                self.count(db, "overflow_normal", cursor.rowcount)

    def expire(self, ttl=60):
        with self.connect() as db:
            now = monotonic()
            utc = datetime.now(timezone.utc).timestamp()
            # monotonic age survives retries; utc age also handles a reboot clock origin.
            cursor = db.execute(
                "delete from pending where normal=1 and "
                "((?>=queued_at and ?-queued_at>=?) or ?-queued_utc>=?)",
                (now, now, ttl, utc, ttl),
            )
            self.count(db, "expired_normal", cursor.rowcount)

    def batch(self, limit=50):
        with self.connect() as db:
            return [
                dict(
                    id=key,
                    record=json.loads(record) if record else None,
                    event=json.loads(event) if event else None,
                    queued_utc=utc,
                )
                for key, record, event, utc in db.execute(
                    "select id,record,event,queued_utc from pending order by queued_utc limit ?",
                    (limit,),
                )
            ]

    def finish(self, batch, result):
        with self.connect() as db:
            db.executemany("delete from pending where id=?", [(row["id"],) for row in batch])
            self.count(db, "cloud_accepted", result.get("accepted", 0))
            self.count(db, "cloud_duplicates", result.get("duplicates", 0))

    def increment(self, name):
        with self.connect() as db:
            self.count(db, name)

    def status(self):
        with self.connect() as db:
            counters = dict(db.execute("select name,value from counters"))
            counters["unscored_durable"] = db.execute("select count(*) from arrivals").fetchone()[0]
            counters["pending_cloud"] = db.execute("select count(*) from pending").fetchone()[0]
            counters["protected_durable"] = db.execute(
                "select count(*) from pending where normal=0"
            ).fetchone()[0]
            return counters


def read_live(path=SPOOL_PATH):
    """read the subscriber's local cache without creating or writing a database."""
    path = Path(path)
    if not path.exists():
        return []
    try:
        db = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=0.1)
        try:
            return [json.loads(row[0]) for row in db.execute("select row_json from live")]
        finally:
            db.close()
    except (sqlite3.Error, ValueError):
        return []
