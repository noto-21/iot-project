"""opt-in live postgres permission checks; all probe writes roll back.

run: $env:RUN_DATABASE_SECURITY_TESTS='1'; python -B -m unittest backend.tests.security_test
these use actual role logins, without python's read-only transaction guard.
"""

# file flow:
# opt into real database-role checks that reject unauthorized operations.

import os
import unittest
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

import psycopg
from dotenv import dotenv_values


@unittest.skipUnless(
    os.getenv("RUN_DATABASE_SECURITY_TESTS") == "1", "live security checks are opt-in"
)
class DatabaseSecurityTests(unittest.TestCase):
    @contextmanager
    def session(self, access):
        settings = dotenv_values(Path(__file__).resolve().parents[2] / ".env")
        connection = psycopg.connect(
            settings[f"SUPABASE_{access.upper()}_DATABASE_URL"],
            sslmode="require",
            connect_timeout=10,
        )
        try:
            yield connection
        finally:
            # even successful probes must never change the live dataset.
            connection.rollback()
            connection.close()

    def test_reader_can_read_all_six_tables(self):
        with self.session("read") as c:
            for table in (
                "public.devices",
                "public.readings",
                "public.alerts",
                "public.alert_readings",
                "backend_internal.ingestion_events",
                "backend_internal.daily_summaries",
            ):
                c.execute("select * from " + table + " limit 0")

    def test_reader_cannot_insert_even_in_read_write_transaction(self):
        with self.session("read") as c:
            with self.assertRaises(psycopg.errors.InsufficientPrivilege):
                c.execute(
                    "insert into public.devices(device_id) values (%s)",
                    ("security-probe-" + uuid4().hex,),
                )

    def test_writer_can_insert_and_update_daily_summary(self):
        with self.session("write") as c:
            c.execute(
                "insert into public.devices(device_id) values (%s)",
                ("security-probe-" + uuid4().hex,),
            )
            c.execute(
                "insert into backend_internal.daily_summaries(day_utc,report) values ('1900-01-01','{}') "
                "on conflict(day_utc) do update set report=excluded.report"
            )
            c.execute(
                "update backend_internal.daily_summaries set report='{}' where day_utc='1900-01-01'"
            )

    def test_writer_cannot_delete_or_modify_sensor_history(self):
        for statement in (
            "delete from public.readings where false",
            "update public.readings set temperature_c=0 where false",
        ):
            with self.subTest(statement=statement), self.session("write") as c:
                with self.assertRaises(psycopg.errors.InsufficientPrivilege):
                    c.execute(statement)

    def test_diagnostics_cannot_read_sensor_data(self):
        with self.session("diagnostic") as c:
            self.assertEqual(c.execute("select 1").fetchone()[0], 1)
            with self.assertRaises(psycopg.errors.InsufficientPrivilege):
                c.execute("select * from public.readings limit 0")

    def test_logins_cannot_bypass_rls_or_manage_roles(self):
        for access in ("read", "write", "diagnostic"):
            with self.subTest(access=access), self.session(access) as c:
                row = c.execute(
                    "select rolsuper,rolcreatedb,rolcreaterole,rolreplication,rolbypassrls "
                    "from pg_roles where rolname=current_user"
                ).fetchone()
                self.assertEqual(row, (False, False, False, False, False))
                self.assertFalse(
                    c.execute(
                        "select has_schema_privilege(current_user,'public','create')"
                    ).fetchone()[0]
                )
