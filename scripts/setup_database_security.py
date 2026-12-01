"""provision least-privilege database logins and save private role connection strings.

run: python -B -m scripts.setup_database_security
requires the owner uri in SUPABASE_ADMIN_DATABASE_URL (or initial common uri).
existing managed login passwords are preserved; secrets are never printed.
"""

# file flow:
# use the provisioning login -> create restricted roles -> save private role uris locally
# without printing secrets.

from io import StringIO
from pathlib import Path
from secrets import token_urlsafe
from urllib.parse import quote, urlsplit, urlunsplit

import psycopg
from dotenv import dotenv_values
from psycopg import sql


def main():
    root = Path(__file__).resolve().parents[1]
    path = root / ".env"
    before = dict(dotenv_values(path))
    admin = before.get("SUPABASE_ADMIN_DATABASE_URL") or before["SUPABASE_DATABASE_URL"]
    parsed = urlsplit(admin)
    suffix = parsed.username.split(".", 1)[1]
    updates = {"SUPABASE_ADMIN_DATABASE_URL": admin}
    # stage all credentials before applying any change, preserving existing role passwords.
    for access in ("read", "write", "diagnostic"):
        key = f"SUPABASE_{access.upper()}_DATABASE_URL"
        role = f"iot_{access}_login"
        password = urlsplit(before[key]).password if before.get(key) else token_urlsafe(36)
        uri = urlunsplit(
            (
                parsed.scheme,
                f"{role}.{suffix}:{quote(password, safe='')}@{parsed.hostname}:{parsed.port}",
                parsed.path,
                parsed.query,
                parsed.fragment,
            )
        )
        updates[key] = uri
    # use the owner only for provisioning, never for runtime service connections.
    with psycopg.connect(
        admin, sslmode="require", connect_timeout=10, prepare_threshold=None
    ) as connection:
        connection.execute((root / "supabase/access_roles.sql").read_text())
        # installs the daily-table policies after the permission groups exist.
        connection.execute(
            (root / "supabase/migrations/202611280002_daily_summaries.sql").read_text()
        )
        # remove the old diagnostic daily-read policy if an earlier setup granted it.
        connection.execute(
            "drop policy if exists iot_diagnostic_daily_read on backend_internal.daily_summaries"
        )
        connection.execute("revoke select on backend_internal.daily_summaries from iot_diagnostic")
        for access, group in (
            ("read", "iot_reader"),
            ("write", "iot_writer"),
            ("diagnostic", "iot_diagnostic"),
        ):
            role = f"iot_{access}_login"
            password = urlsplit(updates[f"SUPABASE_{access.upper()}_DATABASE_URL"]).password
            exists = connection.execute(
                "select 1 from pg_roles where rolname=%s", (role,)
            ).fetchone()
            command = "alter" if exists else "create"
            connection.execute(
                sql.SQL(
                    command
                    + " role {} login inherit nosuperuser nocreatedb nocreaterole noreplication nobypassrls password {}"
                ).format(sql.Identifier(role), sql.Literal(password))
            )
            connection.execute(
                sql.SQL("grant {} to {}").format(sql.Identifier(group), sql.Identifier(role))
            )
            connection.execute(
                sql.SQL("grant connect on database postgres to {}").format(sql.Identifier(role))
            )
    for access in ("read", "write", "diagnostic"):
        with psycopg.connect(
            updates[f"SUPABASE_{access.upper()}_DATABASE_URL"],
            sslmode="require",
            connect_timeout=10,
        ) as connection:
            assert connection.execute("select current_user").fetchone()[0] == f"iot_{access}_login"
        print(access + " login verified")
    # removing the common uri prevents fallback to the owner when a role uri is missing.
    removed = set(updates) | {"SUPABASE_DATABASE_URL"}
    lines = [line for line in path.read_text().splitlines() if line.split("=", 1)[0] not in removed]
    lines += ["", "# separate postgres logins; admin is reserved for manual maintenance"]
    lines += [f"{key}='{value}'" for key, value in updates.items()]
    rendered = "\n".join(lines) + "\n"
    expected = {
        key: value for key, value in before.items() if key != "SUPABASE_DATABASE_URL"
    } | updates
    assert dict(dotenv_values(stream=StringIO(rendered))) == expected
    path.write_text(rendered, encoding="utf-8")
    print("private role credentials saved; runtime owner fallback removed")


if __name__ == "__main__":
    main()
