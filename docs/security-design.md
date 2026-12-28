# Security design

## What could go wrong

An agent connected to a database can be told to do things by anyone who can put text in
front of it: a ticket body, a document it reads, a row it queried earlier. So the question
isn't whether the agent means well. It's what the server allows when the agent asks for the
worst thing it can.

| Risk | Example | What stops it |
|---|---|---|
| A write | `WITH x AS (DELETE FROM t RETURNING *) SELECT * FROM x` | SQL check, READ ONLY transaction, and a role with no write grants |
| A second statement | `SELECT 1; DROP TABLE t` | SQL check and the prepared statement |
| Turning off the limits | `SELECT set_config('statement_timeout', '0', false)`, `SET ...` | SQL check, and the role's own settings in `setup-readonly-role.sql` |
| Ending other sessions | `SELECT pg_terminate_backend(pid)` | SQL check, and the role check refuses `pg_signal_backend` members |
| Reading server files | `pg_read_file`, `lo_import`, `COPY ... FROM PROGRAM` | SQL check, and the role check refuses the file-access roles |
| Reading data it shouldn't | `SELECT * FROM phi.patients` | Grants: the role has none on that schema |
| Locking rows other work needs | `SELECT ... FOR UPDATE` | SQL check and the read-only transaction |
| Running forever | a huge cross join | Statement timeout, row cap and result-size cap |
| Leaking the connection string | an error message that echoes the DSN | Connection errors are reported by type only |
| Hiding the attack from the check | `U&"\0070g_sleep"`, keywords inside strings or comments | The scanner understands literals, quoted identifiers, dollar quotes and nested comments, and refuses `U&` |

## Why the role check refuses to start instead of warning

A warning in a log is read after the incident. If the role can write, the safest server is
one that doesn't run, with a message that says which privilege to remove. There's no flag to
override it.

## Why one connection per call

Session state can't carry from one call to the next: no settings changed by an earlier
query, no open transaction, no temporary objects. It costs a few milliseconds per call,
which is cheap next to a model's response time.
