"""connect to supabase with safe stage-by-stage diagnostics.

run: python -m backend.database.connection
the diagnostic reads metadata only; it does not apply migrations or change storage.
"""

# file flow:
# select the restricted login -> require tls -> open a transaction -> commit or roll back ->
# close safely.

import logging
import os
import re
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import psycopg
from dotenv import load_dotenv
from psycopg.conninfo import conninfo_to_dict

logger = logging.getLogger(__name__)


class StorageUnavailable(RuntimeError):
    """safe storage failure for logs and api responses."""


def failure_details(error: psycopg.Error) -> tuple[str, str, str]:
    """inspect driver text privately and return only controlled diagnostic messages."""
    state = getattr(error, "sqlstate", None)
    state = state if isinstance(state, str) and re.fullmatch(r"[A-Z0-9]{5}", state) else "unknown"
    states = {
        "28P01": ("authentication", "check the database password for this login"),
        "28000": ("authentication", "check database login and authentication settings"),
        "3D000": ("database", "the requested database does not exist"),
        "42501": ("permissions", "check role grants and row-level security policies"),
        "42P01": ("missing_table", "check that the required migration was applied"),
        "42703": ("missing_column", "check that the processing migration matches the schema"),
        "57014": ("statement_cancelled", "query cancelled, possibly by statement_timeout"),
        "53300": ("connection_limit", "check active connections and pooler limits"),
        "25006": ("read_only", "a write was attempted in a read-only transaction"),
        "23505": ("duplicate", "a unique constraint rejected the write"),
        "23503": ("foreign_key", "a referenced device, reading, or alert is missing"),
    }
    if state in states:
        category, hint = states[state]
        return category, hint, state

    # failures before postgres is reached often have no sqlstate.
    # never emit this raw text: it may contain passwords or complete connection strings.
    text = str(error).lower()
    checks = [
        (
            (
                "could not translate host",
                "failed to resolve",
                "getaddrinfo",
                "name or service not known",
                "nodename nor servname",
            ),
            "dns",
            "hostname resolution failed; copy the session pooler endpoint from connect",
        ),
        (
            ("tenant or user not found",),
            "pooler_identity",
            "check pooler username and project reference",
        ),
        (
            ("password authentication failed",),
            "authentication",
            "check the database password for this login",
        ),
        (
            ("connection refused",),
            "connection_refused",
            "check endpoint, port, and whether the database is running",
        ),
        (
            ("timeout expired", "timed out", "connection timeout"),
            "timeout",
            "check network access, firewall rules, and endpoint",
        ),
        (
            ("ssl", "tls", "certificate"),
            "tls",
            "check tls support and certificates; do not disable encryption",
        ),
        (
            ("no pg_hba.conf entry",),
            "network_access",
            "check database network restrictions and login settings",
        ),
    ]
    for fragments, category, hint in checks:
        if any(fragment in text for fragment in fragments):
            return category, hint, state
    return "database_error", "check endpoint, credentials, permissions, and migrations", state


# settings -> parse -> connect -> configure transaction -> caller sql -> commit/close.
@contextmanager
def connect(
    access: str = "diagnostic", statement_timeout_seconds: int | None = None
) -> Iterator[psycopg.Connection]:
    """open a tls connection; commit on success and roll back on error."""
    if statement_timeout_seconds is not None and not 1 <= statement_timeout_seconds <= 15:
        raise ValueError("statement timeout must be 1..15 seconds")
    env_path = Path(__file__).resolve().parents[2] / ".env"
    # existing environment settings take priority over the local file.
    load_dotenv(env_path, override=False)
    if access not in {"read", "write", "diagnostic"}:
        logger.error("configuration failed | unsupported access type")
        raise ValueError("unsupported database access type")
    logger.info("loading settings | env_file_present=%s | access=%s", env_path.is_file(), access)

    specific_key = f"SUPABASE_{access.upper()}_DATABASE_URL"
    source_key = specific_key if os.getenv(specific_key) else "SUPABASE_DATABASE_URL"
    connection_string = os.getenv(source_key)
    # naming separate variables does not create separate database role permissions.
    if not connection_string:
        logger.error("configuration failed | missing %s and SUPABASE_DATABASE_URL", specific_key)
        raise RuntimeError("set SUPABASE_DATABASE_URL in the project's .env file")

    stage = "parsing connection settings"
    started = time.monotonic()
    try:
        parameters = conninfo_to_dict(connection_string)
        host = parameters.get("host", "")
        endpoint = (
            "pooler"
            if "pooler.supabase.com" in host
            else "direct"
            if host.startswith("db.")
            else "other"
        )
        # report only categories/presence, never the actual hostname, username, or password.
        logger.info(
            "settings parsed | source=%s | endpoint_type=%s | password_present=%s",
            source_key,
            endpoint,
            bool(parameters.get("password") or os.getenv("PGPASSWORD")),
        )
        if (
            "[YOUR" in connection_string.upper()
            or "YOUR-DATABASE-PASSWORD" in connection_string.upper()
        ):
            logger.error("configuration failed | replace the password placeholder locally in .env")
            raise RuntimeError("database password placeholder has not been replaced")

        stage = "opening tls connection"
        logger.info("opening database connection | tls=required | connect_timeout=10s")
        # disable automatic prepared statements for pooler compatibility.
        with psycopg.connect(
            connection_string, sslmode="require", connect_timeout=10, prepare_threshold=None
        ) as connection:
            logger.info(
                "database connection established | elapsed=%.2fs", time.monotonic() - started
            )
            stage = "configuring transaction"
            if access != "write":
                connection.execute("set transaction read only")
            # this limits each statement, not the total batch duration.
            timeout = statement_timeout_seconds or 15
            connection.execute(f"set local statement_timeout = '{timeout}s'")
            logger.info(
                "transaction ready | read_only=%s | statement_timeout=%ss",
                access != "write",
                timeout,
            )

            # errors in the caller's with-block also pass through this handler.
            stage = "caller sql transaction"
            yield connection
            stage = "committing and closing transaction"
        logger.info("database session completed | elapsed=%.2fs", time.monotonic() - started)
    except psycopg.Error as error:
        category, hint, state = failure_details(error)
        if stage == "parsing connection settings":
            category = "connection_string"
            hint = "invalid postgres uri or connection options; copy the connection string again"
        logger.error(
            "database failure | stage=%s | category=%s | sqlstate=%s | elapsed=%.2fs | hint=%s",
            stage,
            category,
            state,
            time.monotonic() - started,
            hint,
        )
        # preserve exception types for the repository; it already masks them for the api.
        raise


@contextmanager
def database_session(access="read", statement_timeout_seconds=None):
    # "yield" lends the connection to the caller's with-block.
    # leaving it successfully commits; an exception rolls back its transaction.
    try:
        session = (
            connect(access)
            if statement_timeout_seconds is None
            else connect(access, statement_timeout_seconds=statement_timeout_seconds)
        )
        with session as connection:
            yield connection
    except (psycopg.Error, RuntimeError) as error:
        # replace driver errors because their text can contain connection details.
        # "from none" also prevents the original error from leaking into this traceback.
        if isinstance(error, StorageUnavailable):
            raise
        raise StorageUnavailable(
            "supabase unavailable; check connection settings, permissions, and migrations"
        ) from None


def main() -> int:
    """test access and list visible public tables without changing records."""
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s | %(levelname)s | %(name)s | %(message)s"
    )
    logger.info("starting supabase diagnostic; credentials and raw driver errors are not logged")
    try:
        with connect() as connection:
            logger.info("checking sql execution with select 1")
            connection.execute("select 1").fetchone()
            logger.info("listing public tables visible to the diagnostic login")
            tables = connection.execute(
                "select table_name from information_schema.tables "
                "where table_schema = 'public' and table_type = 'BASE TABLE' order by table_name"
            ).fetchall()
    except RuntimeError:
        logger.error("diagnostic stopped because configuration is incomplete; see the stage above")
        return 1
    except psycopg.Error:
        logger.error("diagnostic failed; see the categorized failure above")
        return 1
    print("supabase connection successful")
    print("public tables: " + (", ".join(row[0] for row in tables) or "none"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
