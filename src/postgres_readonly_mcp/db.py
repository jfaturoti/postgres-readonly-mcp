"""Database access: the role check at startup and every query in a rolled-back READ ONLY
transaction."""

from __future__ import annotations

import base64
import datetime as dt
import decimal
import json
import uuid
from dataclasses import dataclass

import psycopg

from .config import Settings

DANGEROUS_ROLES = ("pg_write_server_files", "pg_read_server_files", "pg_execute_server_program",
                   "pg_signal_backend", "pg_write_all_data", "pg_checkpoint", "pg_create_subscription",
                   "pg_use_reserved_connections")


class UnsafeRoleError(RuntimeError):
    pass


class QueryError(RuntimeError):
    pass


@dataclass
class Result:
    columns: list[str]
    rows: list[list]
    truncated: bool
    note: str | None = None

    def to_dict(self) -> dict:
        out = {"columns": self.columns, "rows": self.rows, "row_count": len(self.rows), "truncated": self.truncated}
        if self.note:
            out["note"] = self.note
        return out


def _cell(value, limit: int):
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, decimal.Decimal):
        return str(value)
    if isinstance(value, (dt.date, dt.datetime, dt.time)):
        return value.isoformat()
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, (bytes, bytearray, memoryview)):
        raw = bytes(value)
        return {"base64": base64.b64encode(raw[: limit // 2]).decode(), "bytes": len(raw)}
    if not isinstance(value, str):
        value = json.dumps(value, default=str)
    return value if len(value) <= limit else value[:limit] + f"... [{len(value) - limit} more characters]"


class ReadOnlyDatabase:
    def __init__(self, settings: Settings) -> None:
        self.s = settings

    def _connect(self) -> psycopg.Connection:
        options = (f"-c default_transaction_read_only=on -c statement_timeout={self.s.statement_timeout_ms} "
                   f"-c lock_timeout=1000 -c idle_in_transaction_session_timeout=10000")
        try:
            return psycopg.connect(self.s.dsn, autocommit=True, connect_timeout=10, options=options,
                                   application_name="postgres-readonly-mcp")
        except psycopg.Error as exc:
            raise QueryError(f"couldn't connect to the database ({type(exc).__name__})") from None

    def check_role(self) -> dict:
        """Refuse to run as a role that could change anything. Returns who we are when it's safe."""
        with self._connect() as conn:
            role = conn.execute(
                "SELECT current_user, rolsuper, rolcreaterole, rolcreatedb, rolreplication, rolbypassrls "
                "FROM pg_roles WHERE rolname = current_user").fetchone()
            name, superuser, createrole, createdb, replication, bypassrls = role
            problems = [label for flag, label in ((superuser, "is a superuser"), (createrole, "can create roles"),
                                                  (createdb, "can create databases"),
                                                  (replication, "has the replication attribute"),
                                                  (bypassrls, "bypasses row-level security")) if flag]
            members = [r[0] for r in conn.execute(
                "SELECT rolname FROM pg_roles WHERE rolname = ANY(%s) AND pg_has_role(current_user, oid, 'USAGE')",
                (list(DANGEROUS_ROLES),))]
            problems += [f"is a member of {m}" for m in members]
            writable = [r[0] for r in conn.execute(
                "SELECT n.nspname || '.' || c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
                "WHERE c.relkind IN ('r', 'p', 'v', 'm', 'f') "
                "AND n.nspname NOT IN ('pg_catalog', 'information_schema') "
                "AND n.nspname NOT LIKE 'pg_toast%%' "
                "AND has_table_privilege(c.oid, 'INSERT, UPDATE, DELETE, TRUNCATE, TRIGGER') "
                "ORDER BY 1 LIMIT 5")]
            if writable:
                problems.append(f"can write to {', '.join(writable)}")
            owned = [r[0] for r in conn.execute(
                "SELECT nspname FROM pg_namespace WHERE nspname NOT LIKE 'pg_%%' AND nspname <> 'information_schema' "
                "AND has_schema_privilege(oid, 'CREATE') ORDER BY 1 LIMIT 5")]
            if owned:
                problems.append(f"can create objects in schema {', '.join(owned)}")
        if problems:
            raise UnsafeRoleError(f"refusing to start: role {name} " + "; ".join(problems)
                                  + ". Use a role with SELECT grants only (see sql/setup-readonly-role.sql).")
        return {"role": name}

    def query(self, sql: str, params: tuple = (), max_rows: int | None = None) -> Result:
        limit = min(max_rows or self.s.max_rows, self.s.max_rows)
        with self._connect() as conn:
            conn.execute("BEGIN TRANSACTION READ ONLY")
            try:
                cur = conn.execute(sql, params or None, prepare=True)
                if cur.description is None:
                    raise QueryError("the statement returned no rows")
                columns = [d.name for d in cur.description]
                fetched = cur.fetchmany(limit + 1)
            except psycopg.errors.QueryCanceled:
                raise QueryError(f"the query ran past the {self.s.statement_timeout_ms} ms limit") from None
            except psycopg.errors.InsufficientPrivilege as exc:
                raise QueryError(f"permission denied: {exc.diag.message_primary}") from None
            except psycopg.errors.ReadOnlySqlTransaction as exc:
                raise QueryError(f"refused by the read-only transaction: {exc.diag.message_primary}") from None
            except psycopg.Error as exc:
                raise QueryError(f"{type(exc).__name__}: {exc.diag.message_primary or 'query failed'}") from None
            finally:
                conn.execute("ROLLBACK")
        truncated = len(fetched) > limit
        rows, size = [], 0
        for raw in fetched[:limit]:
            row = [_cell(v, self.s.max_cell_chars) for v in raw]
            size += len(json.dumps(row, default=str))
            if size > self.s.max_result_bytes:
                truncated = True
                break
            rows.append(row)
        note = f"showing the first {len(rows)} rows" if truncated else None
        return Result(columns, rows, truncated, note)
