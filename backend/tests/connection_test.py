"""connection diagnostics must explain failures without disclosing credentials."""

# file flow:
# exercise configuration, transaction handling and safe connection diagnostics without
# exposing credentials.

import os
import unittest
from unittest.mock import Mock, patch

import psycopg

from backend.database.connection import connect, failure_details

LOGGER = "backend.database.connection"
SECRET = "test-password-must-not-appear"
URI = f"postgresql://demo:{SECRET}@db.private.invalid:5432/postgres"


class ConnectionLoggingTests(unittest.TestCase):
    def setUp(self):
        self.env = patch.dict(os.environ, {"SUPABASE_DATABASE_URL": URI}, clear=True)
        self.env.start()
        self.addCleanup(self.env.stop)
        self.dotenv = patch(LOGGER + ".load_dotenv")
        self.dotenv.start()
        self.addCleanup(self.dotenv.stop)

    def assert_private(self, logs):
        text = "\n".join(logs.output)
        for private in (SECRET, URI, "db.private.invalid"):
            self.assertNotIn(private, text)
        return text

    def test_dns_failure_has_stage_hint_and_no_credentials(self):
        error = psycopg.OperationalError(f"could not translate host name db.private.invalid {URI}")
        with patch(LOGGER + ".psycopg.connect", side_effect=error):
            with self.assertLogs(LOGGER, level="INFO") as logs:
                with self.assertRaises(psycopg.OperationalError):
                    with connect():
                        pass
        text = self.assert_private(logs)
        self.assertIn("category=dns", text)
        self.assertIn("stage=opening tls connection", text)

    def test_sqlstate_classifies_authentication_and_schema_errors(self):
        for error, expected in (
            (psycopg.errors.InvalidPassword(SECRET), "authentication"),
            (psycopg.errors.InsufficientPrivilege(SECRET), "permissions"),
            (psycopg.errors.UndefinedTable(SECRET), "missing_table"),
            (psycopg.errors.UndefinedColumn(SECRET), "missing_column"),
        ):
            with self.subTest(expected=expected):
                category, hint, state = failure_details(error)
                self.assertEqual(category, expected)
                self.assertNotIn(SECRET, hint)
                self.assertNotEqual(state, "unknown")

    def test_network_categories(self):
        for message, expected in (
            ("connection refused", "connection_refused"),
            ("timeout expired", "timeout"),
            ("ssl certificate verification failed", "tls"),
            ("tenant or user not found", "pooler_identity"),
        ):
            with self.subTest(expected=expected):
                self.assertEqual(failure_details(psycopg.OperationalError(message))[0], expected)

    def test_caller_query_failure_is_not_labelled_connection_failure(self):
        manager = Mock()
        manager.__enter__ = Mock(return_value=Mock())
        manager.__exit__ = Mock(return_value=False)
        with patch(LOGGER + ".psycopg.connect", return_value=manager):
            with self.assertLogs(LOGGER, level="INFO") as logs:
                with self.assertRaises(psycopg.errors.UndefinedTable):
                    with connect():
                        raise psycopg.errors.UndefinedTable(SECRET)
        text = self.assert_private(logs)
        self.assertIn("stage=caller sql transaction", text)
        self.assertIn("category=missing_table", text)

    def test_success_logs_setup_and_completion(self):
        manager = Mock()
        connection = Mock()
        manager.__enter__ = Mock(return_value=connection)
        manager.__exit__ = Mock(return_value=False)
        with patch(LOGGER + ".psycopg.connect", return_value=manager):
            with self.assertLogs(LOGGER, level="INFO") as logs:
                with connect("read"):
                    pass
        text = self.assert_private(logs)
        self.assertIn("read_only=True", text)
        self.assertIn("database session completed", text)

    def test_missing_configuration_is_explicit(self):
        with patch.dict(os.environ, {}, clear=True):
            with self.assertLogs(LOGGER, level="INFO") as logs:
                with self.assertRaises(RuntimeError):
                    with connect():
                        pass
        self.assertIn("configuration failed", self.assert_private(logs))

    def test_malformed_uri_is_reported_without_echoing_it(self):
        with patch.dict(os.environ, {"SUPABASE_DATABASE_URL": f"unknown_option={SECRET}"}):
            with self.assertLogs(LOGGER, level="INFO") as logs:
                with self.assertRaises(psycopg.ProgrammingError):
                    with connect():
                        pass
        self.assertIn("category=connection_string", self.assert_private(logs))
