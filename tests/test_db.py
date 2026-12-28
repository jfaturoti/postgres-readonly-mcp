"""The database layer on its own, with the guard out of the way: these prove the read-only
transaction, prepared statements and grants hold even if the guard were bypassed."""

import pytest
from conftest import settings_for

from postgres_readonly_mcp.db import QueryError, ReadOnlyDatabase, UnsafeRoleError


def test_reader_role_passes_check(pg, reader):
    assert reader.check_role()["role"] == pg["roles"]["reader"]


@pytest.mark.parametrize("key, why", [
    ("super", "superuser"),
    ("writer", "can write to public.db_metrics"),
    ("signaler", "pg_signal_backend"),
    ("creator", "can create objects in schema public"),
])
def test_unsafe_roles_refused(pg, key, why):
    with pytest.raises(UnsafeRoleError, match=why):
        ReadOnlyDatabase(settings_for(pg, key)).check_role()


def test_select_and_types(reader):
    r = reader.query("SELECT name, value, unit FROM db_metrics ORDER BY name")
    assert r.columns == ["name", "value", "unit"] and r.rows[0] == ["connections_used", "71", "percent"]
    r = reader.query("SELECT now()::date AS d, '\\x0102'::bytea AS b, gen_random_uuid() AS u")
    assert isinstance(r.rows[0][0], str) and r.rows[0][1]["bytes"] == 2 and len(r.rows[0][2]) == 36


def test_writes_refused_by_transaction_even_without_guard(pg):
    # the writer role has INSERT, so this shows the READ ONLY transaction alone stops it
    db = ReadOnlyDatabase(settings_for(pg, "writer"))
    with pytest.raises(QueryError, match="read-only transaction"):
        db.query("WITH x AS (INSERT INTO db_metrics VALUES ('new', 1, 'x', '') RETURNING *) SELECT * FROM x")
    with pytest.raises(QueryError):
        db.query("SELECT * INTO copy_of FROM db_metrics")
    assert len(db.query("SELECT * FROM db_metrics").rows) == 3


def test_multiple_statements_refused_by_postgres(reader):
    with pytest.raises(QueryError, match="multiple commands|SyntaxError|cannot insert"):
        reader.query("SELECT 1; SELECT 2")


def test_grants_hold_for_phi(reader):
    with pytest.raises(QueryError, match="permission denied"):
        reader.query("SELECT * FROM phi.patients")


def test_timeout(reader):
    with pytest.raises(QueryError, match="ms limit"):
        reader.query("SELECT count(*) FROM generate_series(1, 400000000)")


def test_row_cell_and_size_limits(pg):
    db = ReadOnlyDatabase(settings_for(pg, max_rows=50, max_cell_chars=40, max_result_bytes=2_000))
    r = db.query("SELECT account, note FROM failed_logins ORDER BY account", max_rows=500)
    assert r.truncated and len(r.rows) < 50
    assert r.rows[0][1].startswith("x" * 40) and "more characters" in r.rows[0][1]


def test_session_settings_cannot_be_raised(reader):
    with pytest.raises(QueryError):
        reader.query("SET statement_timeout = 0")
    r = reader.query("SELECT current_setting('default_transaction_read_only'), "
                     "current_setting('transaction_read_only')")
    assert r.rows[0] == ["on", "on"]


def test_bad_dsn_does_not_leak_password(pg):
    db = ReadOnlyDatabase(settings_for(pg, dsn="postgresql://nobody:secret-pw@127.0.0.1:1/x"))
    with pytest.raises(QueryError) as exc:
        db.check_role()
    assert "secret-pw" not in str(exc.value)
