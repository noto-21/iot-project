"""Persistent SQLite DEVELOPMENT adapter. Supabase is not connected yet."""
import json
import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path


def supabase_status():
    return {'provider': 'supabase', 'connected': False,
            'status': 'not_implemented',
            'configured': bool(os.getenv('SUPABASE_URL') and os.getenv('SUPABASE_KEY'))}


class Database:
    def __init__(self, path=None):
        self.path = str(path or os.getenv('IOT_DB_PATH') or
                        Path(__file__).resolve().parents[1] / 'development.sqlite3')
        with self.connect() as db:
            db.execute('CREATE TABLE IF NOT EXISTS readings (device TEXT, timestamp TEXT, received TEXT, payload TEXT, PRIMARY KEY(device,timestamp))')
            db.execute('CREATE TABLE IF NOT EXISTS quality (received TEXT, outcome TEXT)')

    @contextmanager
    def connect(self):
        connection = sqlite3.connect(self.path, timeout=10)
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    def record_quality(self, outcome):
        with self.connect() as db:
            db.execute('INSERT INTO quality VALUES (?,?)', (datetime.now(timezone.utc).isoformat(), outcome))

    def insert(self, reading):
        received = datetime.now(timezone.utc).isoformat()
        reading = dict(reading, received_at=received)
        with self.connect() as db:
            cursor = db.execute('INSERT OR IGNORE INTO readings VALUES (?,?,?,?)',
                                (reading['device_id'], reading['timestamp'], received, json.dumps(reading, allow_nan=False)))
            outcome = 'accepted' if cursor.rowcount else 'duplicate'
            db.execute('INSERT INTO quality VALUES (?,?)', (received, outcome))
        return outcome

    def readings(self, device_id=None, start=None, end=None):
        clauses, args = [], []
        for column, op, value in [('device', '=', device_id), ('timestamp', '>=', start), ('timestamp', '<=', end)]:
            if value is not None:
                clauses.append(f'{column} {op} ?')
                args.append(value)
        query = 'SELECT payload FROM readings'
        if clauses:
            query += ' WHERE ' + ' AND '.join(clauses)
        with self.connect() as db:
            return [json.loads(row[0]) for row in db.execute(query + ' ORDER BY timestamp,device', args)]

    def quality(self):
        with self.connect() as db:
            return dict(db.execute('SELECT outcome,COUNT(*) FROM quality GROUP BY outcome'))
