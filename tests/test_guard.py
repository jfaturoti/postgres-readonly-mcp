import pytest

from postgres_readonly_mcp.guard import Rejected, check

ALLOWED = [
    "SELECT * FROM db_metrics",
    "select name from db_metrics;",
    "WITH m AS (SELECT * FROM db_metrics) SELECT * FROM m",
    "VALUES (1), (2)",
    "TABLE db_metrics",
    "EXPLAIN SELECT * FROM failed_logins",
    "SELECT 'a;b; DELETE FROM x' AS s",
    "SELECT $$ drop table x; $$ AS body",
    "SELECT $tag$ ; $tag$",
    'SELECT "comment" FROM db_metrics',
    "SELECT E'it\\'s; fine'",
    "SELECT 1 -- trailing; comment",
    "SELECT /* nested /* ; */ ok */ 1",
    "SELECT name FROM db_metrics WHERE name LIKE 'repl%'",
    "SELECT updated_at, deleted FROM t",
]

BLOCKED = [
    ("", "empty"),
    ("SELECT 1; SELECT 2", "one statement"),
    ("DELETE FROM db_metrics", "only SELECT"),
    ("WITH gone AS (DELETE FROM db_metrics RETURNING *) SELECT * FROM gone", "DELETE"),
    ("SELECT * INTO copy_of FROM db_metrics", "INTO"),
    ("SELECT * FROM db_metrics FOR UPDATE", "row locks"),
    ("SELECT * FROM db_metrics FOR NO KEY UPDATE", "row locks"),
    ("EXPLAIN ANALYZE SELECT 1", "EXPLAIN ANALYZE"),
    ("SELECT pg_terminate_backend(123)", "pg_terminate_backend"),
    ('SELECT "pg_terminate_backend"(123)', "pg_terminate_backend"),
    ("SELECT pg_catalog.pg_sleep(30)", "pg_sleep"),
    ("SELECT set_config('statement_timeout', '0', false)", "set_config"),
    ("SELECT pg_read_file('/etc/passwd')", "pg_read_file"),
    ("SELECT lo_export(1, '/tmp/x')", "lo_export"),
    ('SELECT U&"\\0070g_sleep"(5)', "U&"),
    ("SELECT 'never closed", "never closed"),
    ("SELECT /* never closed", "never closed"),
    ("SELECT 1\x00", "null byte"),
    ("SET statement_timeout = 0", "only SELECT"),
    ("COMMIT; DELETE FROM db_metrics", "one statement"),
]


@pytest.mark.parametrize("sql", ALLOWED)
def test_allowed(sql):
    check(sql)


@pytest.mark.parametrize("sql, why", BLOCKED)
def test_blocked(sql, why):
    with pytest.raises(Rejected, match=why):
        check(sql)
