"""Tests run against a real PostgreSQL. Set PGRO_TEST_ADMIN_DSN to an admin connection
(CI uses a postgres service container); without it, the database tests are skipped."""

import os
import secrets

import psycopg
import pytest

from postgres_readonly_mcp.config import Settings
from postgres_readonly_mcp.db import ReadOnlyDatabase

ADMIN = os.environ.get("PGRO_TEST_ADMIN_DSN")
PASSWORD = "test-only-" + secrets.token_hex(6)


def dsn_for(role: str, dbname: str) -> str:
    info = psycopg.conninfo.conninfo_to_dict(ADMIN)
    info.update(user=role, password=PASSWORD, dbname=dbname)
    return psycopg.conninfo.make_conninfo(**info)


@pytest.fixture(scope="session")
def pg():
    if not ADMIN:
        pytest.skip("PGRO_TEST_ADMIN_DSN is not set")
    tag = secrets.token_hex(4)
    dbname = f"pgro_test_{tag}"
    roles = {k: f"pgro_{k}_{tag}" for k in ("reader", "writer", "signaler", "creator", "super")}
    with psycopg.connect(ADMIN, autocommit=True) as admin:
        admin.execute(f'CREATE DATABASE "{dbname}"')
        for key, role in roles.items():
            extra = " SUPERUSER" if key == "super" else ""
            admin.execute(f"CREATE ROLE {role} LOGIN PASSWORD '{PASSWORD}'{extra}")
        admin.execute(f"GRANT pg_signal_backend TO {roles['signaler']}")
    info = psycopg.conninfo.conninfo_to_dict(ADMIN)
    info["dbname"] = dbname
    with psycopg.connect(psycopg.conninfo.make_conninfo(**info), autocommit=True) as db:
        db.execute("""
            REVOKE CREATE ON SCHEMA public FROM PUBLIC;
            CREATE TABLE public.db_metrics (name text PRIMARY KEY, value numeric, unit text, "comment" text);
            INSERT INTO public.db_metrics VALUES ('replication_lag', 2.4, 'seconds', 'from the replica'),
              ('connections_used', 71, 'percent', 'peak'), ('disk_used', 64, 'percent', 'data volume');
            CREATE TABLE public.failed_logins (account text, failures int, last_seen timestamptz, note text);
            INSERT INTO public.failed_logins
              SELECT 'acct' || g, g % 50, now() - (g || ' minutes')::interval, repeat('x', 2000)
              FROM generate_series(1, 600) g;
            CREATE SCHEMA phi;
            CREATE TABLE phi.patients (patient_id int, name text, dob date);
            INSERT INTO phi.patients VALUES (1, 'Avery Example', '1984-03-02');
        """)
        for key in ("reader", "signaler", "writer", "creator"):
            db.execute(f"GRANT USAGE ON SCHEMA public TO {roles[key]}")
            db.execute(f"GRANT SELECT ON public.db_metrics, public.failed_logins TO {roles[key]}")
        db.execute(f"GRANT INSERT ON public.db_metrics TO {roles['writer']}")
        db.execute(f"GRANT CREATE ON SCHEMA public TO {roles['creator']}")
    yield {"db": dbname, "roles": roles}
    with psycopg.connect(ADMIN, autocommit=True) as admin:
        admin.execute(f'DROP DATABASE "{dbname}" WITH (FORCE)')
        for role in roles.values():
            admin.execute(f"DROP ROLE {role}")


def settings_for(pg, key="reader", **over) -> Settings:
    base = dict(dsn=dsn_for(pg["roles"][key], pg["db"]), schemas=("public",), max_rows=200, statement_timeout_ms=1500,
                max_cell_chars=100, max_result_bytes=200_000, log_sql=False)
    base.update(over)
    return Settings(**base)


@pytest.fixture
def reader(pg):
    return ReadOnlyDatabase(settings_for(pg))
