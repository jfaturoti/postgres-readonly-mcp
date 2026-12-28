# postgres-readonly-mcp

<!-- mcp-name: io.github.jfaturoti/postgres-readonly-mcp -->

An MCP server that gives AI agents read-only access to PostgreSQL, built so that "read-only"
doesn't depend on the agent behaving or on one check being right.

It refuses to start if its database role could change anything, runs every query in a
READ ONLY transaction that is always rolled back, sends each query as a server-side
prepared statement (which PostgreSQL won't run if it holds more than one command), and caps
time, rows and result size. A SQL check in front gives the agent a clear reason before the
database refuses.

This is the server that [mcp-tool-registry](https://github.com/jfaturoti/mcp-tool-registry)
approves and [governed-agent-platform](https://github.com/jfaturoti/governed-agent-platform)
lets agents call. Its `tools.json` is the tool list the registry reviews, and a test fails if
the live tools ever drift from it.

## Tools

| Tool | What it does |
|---|---|
| `list_tables` | Tables and views the role can read, in the configured schemas |
| `describe_table` | Columns, types and nullability of one table or view |
| `run_select` | One SELECT, WITH, VALUES, TABLE or EXPLAIN statement, with row, size and time limits |

All three carry the MCP annotations `readOnlyHint: true` and `destructiveHint: false`.

## Five layers, each enough on its own to stop a write

| Layer | What it does | Where |
|---|---|---|
| Role check at startup | Refuses superusers; roles that can create roles or databases, replicate or bypass row-level security; members of `pg_signal_backend`, `pg_read_server_files`, `pg_write_server_files`, `pg_execute_server_program` or `pg_write_all_data`; and any role with INSERT, UPDATE, DELETE, TRUNCATE or TRIGGER on any table, or CREATE on any schema | `db.check_role` |
| Read-only session and transaction | Every connection sets `default_transaction_read_only`, and every query runs in `BEGIN TRANSACTION READ ONLY` followed by `ROLLBACK` | `db.query` |
| Prepared statements | Each query is prepared on the server, which rejects more than one command | `db.query` |
| Limits | Statement timeout (5 s default), lock timeout, idle-in-transaction timeout, row cap, per-cell and total size caps | `config.py`, `db.query` |
| SQL check | One statement; must start with a read keyword; no data-modifying CTEs, SELECT INTO or row locks; no EXPLAIN ANALYZE; no `pg_terminate_backend`, `pg_sleep`, `set_config`, file, large-object or dblink functions; no `U&` escapes. Strings, quoted identifiers, dollar quotes and nested comments are parsed, so a keyword inside a string doesn't count | `guard.py` |

The grants decide what the agent can read. Keep tables with personal or patient data out of
the role's grants entirely: the server can't tell which columns are sensitive, but
PostgreSQL can refuse the table.

## Set up

1. Create a role that can only read what agents should see:

   ```bash
   psql -d reporting -v mcp_reader_password="$(your-secrets-tool get mcp_reader)" -f sql/setup-readonly-role.sql
   ```

2. Check the role before connecting any agent. This exits 2 and says why if the role could
   write:

   ```bash
   PG_DSN="postgresql://mcp_reader:...@db.internal:5432/reporting" postgres-readonly-mcp --check
   ```

3. Add it to your MCP client with the DSN from your secrets manager, not typed into the file:

   ```json
   {
     "servers": {
       "postgres": {
         "type": "stdio",
         "command": "postgres-readonly-mcp",
         "env": {"PG_DSN": "${env:PG_DSN}", "PGRO_SCHEMAS": "public"}
       }
     }
   }
   ```

| Setting | Default | Range |
|---|---|---|
| `PG_DSN` | required | connection string for the read-only role |
| `PGRO_SCHEMAS` | `public` | schemas `list_tables` and `describe_table` show |
| `PGRO_MAX_ROWS` | 200 | 1 to 5,000 |
| `PGRO_STATEMENT_TIMEOUT_MS` | 5,000 | 100 to 120,000 |
| `PGRO_MAX_CELL_CHARS` | 500 | longer values are cut and marked |
| `PGRO_MAX_RESULT_BYTES` | 200,000 | rows past this are dropped and the result is marked truncated |
| `PGRO_LOG_SQL` | off | set to 1 to log full SQL text; otherwise only a SHA-256 and length |

Every call is written to stderr as one JSON line (tool, status, time, rows, SQL hash), ready
for a log shipper. SQL text isn't logged by default because WHERE clauses can carry
sensitive values.

## Supply chain

* Every GitHub Action is pinned to a full commit hash, with the version in a comment.
  Dependabot proposes updates weekly for actions and Python packages.
* CI runs `pip-audit` against the runtime dependencies and `gitleaks` against the history.
* Tagging a version builds the wheel and source archive, generates an SPDX SBOM, and signs
  build-provenance and SBOM attestations through Sigstore, with no long-lived signing keys.
  To check a download:

  ```bash
  gh attestation verify postgres_readonly_mcp-1.0.0-py3-none-any.whl --repo jfaturoti/postgres-readonly-mcp
  ```

* `server.json` is ready for the official MCP Registry, and the `mcp-name` line at the top
  of this README is what the registry uses to confirm the PyPI package belongs to this
  namespace. The package isn't published to PyPI yet.

## Tests

```bash
pip install -e ".[dev]"
ruff check .
PGRO_TEST_ADMIN_DSN=postgresql://postgres:postgres@localhost:5432/postgres pytest -q
```

The tests run against a real PostgreSQL (CI uses a `postgres:16` service). They create
roles that are superusers, can write, can signal other backends, or can create objects, and
check that the server refuses each one. They then go around the SQL check entirely to show
the transaction and the prepared statement still stop writes and multiple statements, check
that grants keep a PHI table out, check the timeout and size limits, and drive the tools
through a real MCP client session. Without `PGRO_TEST_ADMIN_DSN`, the database tests are
skipped and the rest still run.

## Limits

* The SQL check is a convenience layer. Read access is exactly what the grants allow, so the
  role is the control that matters.
* A role can still read anything it's granted, including large tables up to the time and
  size limits. Use views and grants to narrow what agents see.
* HTTP transport has no authentication of its own; it listens on 127.0.0.1 only. Put an
  authenticating proxy in front before exposing it.
* One connection per call keeps sessions clean but costs a little latency. A pool with
  `DISCARD ALL` between uses would be the next step at higher volume.

See [docs/security-design.md](docs/security-design.md) for the reasoning behind each layer.
