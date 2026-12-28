"""A first check on SQL before it reaches the database.

This is not what keeps the server read-only. Three things do, and each holds on its own:
the role check at startup (no write privilege anywhere), a READ ONLY transaction that is
always rolled back, and a server-side prepared statement, which PostgreSQL refuses to run
if it holds more than one command. This module exists to give the model a clear reason
before the database gives a less friendly one, and to block functions that are allowed
in a read-only transaction but have no place in an agent's hands.

It scans the statement with string literals, quoted identifiers, dollar-quoted bodies and
comments understood, so a semicolon or a keyword inside a string doesn't count.
"""

from __future__ import annotations

import re

STARTERS = {"select", "with", "values", "table", "explain"}
# A statement has to start with a read keyword, so DDL and utility commands are already out.
# What can still hide inside a read is a data-modifying CTE (WITH x AS (DELETE ...)) or
# SELECT ... INTO, which creates a table. Column names like "comment" or "set" stay usable.
BLOCKED_WORDS = {"insert", "update", "delete", "merge", "truncate", "into"}
BLOCKED_FUNCTIONS = {
    "pg_terminate_backend", "pg_cancel_backend", "pg_sleep", "pg_sleep_for", "pg_sleep_until",
    "pg_read_file", "pg_read_binary_file", "pg_ls_dir", "pg_stat_file", "pg_ls_logdir", "pg_ls_waldir",
    "lo_import", "lo_export", "lo_get", "lo_open", "lo_creat", "lo_create", "lo_unlink", "lo_put",
    "dblink", "dblink_exec", "dblink_connect", "set_config", "pg_reload_conf", "pg_rotate_logfile",
    "pg_advisory_lock", "pg_advisory_xact_lock", "pg_try_advisory_lock", "pg_notify", "query_to_xml",
    "pg_switch_wal", "pg_create_restore_point", "txid_current", "pg_current_xact_id",
}
WORD = re.compile(r"[a-z_][a-z0-9_$]*")


class Rejected(ValueError):  # noqa: N818 - the name reads as the outcome, like PermissionError
    pass


def _scan(sql: str) -> str:
    """Lower-cased SQL with literals blanked, quoted identifiers unquoted, comments removed."""
    out: list[str] = []
    i, n = 0, len(sql)
    while i < n:
        ch = sql[i]
        nxt = sql[i + 1] if i + 1 < n else ""
        if ch == "-" and nxt == "-":
            j = sql.find("\n", i)
            i = n if j < 0 else j
            out.append(" ")
        elif ch == "/" and nxt == "*":
            depth, i = 1, i + 2
            while i < n and depth:
                if sql.startswith("/*", i):
                    depth, i = depth + 1, i + 2
                elif sql.startswith("*/", i):
                    depth, i = depth - 1, i + 2
                else:
                    i += 1
            if depth:
                raise Rejected("a comment is never closed")
            out.append(" ")
        elif ch in "uU" and nxt == "&":
            raise Rejected("Unicode-escaped strings and identifiers (U&) are not allowed")
        elif ch == "'" or (ch in "eE" and nxt == "'" and (i == 0 or not sql[i - 1].isalnum())):
            backslash = ch in "eE"
            i += 2 if backslash else 1
            while i < n:
                if backslash and sql[i] == "\\":
                    i += 2
                    continue
                if sql[i] == "'":
                    if i + 1 < n and sql[i + 1] == "'":
                        i += 2
                        continue
                    break
                i += 1
            if i >= n:
                raise Rejected("a string is never closed")
            i += 1
            out.append(" '' ")
        elif ch == '"':
            j = i + 1
            buf = []
            while j < n:
                if sql[j] == '"':
                    if j + 1 < n and sql[j + 1] == '"':
                        buf.append('"')
                        j += 2
                        continue
                    break
                buf.append(sql[j])
                j += 1
            if j >= n:
                raise Rejected("a quoted identifier is never closed")
            out.append(" " + "".join(buf).lower() + " ")
            i = j + 1
        elif ch == "$":
            m = re.match(r"\$([A-Za-z_][A-Za-z0-9_]*)?\$", sql[i:])
            if not m:
                out.append(ch)
                i += 1
                continue
            tag = m.group(0)
            end = sql.find(tag, i + len(tag))
            if end < 0:
                raise Rejected("a dollar-quoted string is never closed")
            out.append(" '' ")
            i = end + len(tag)
        else:
            out.append(ch.lower())
            i += 1
    return "".join(out)


def check(sql: str) -> None:
    """Raise Rejected with the reason if the statement isn't a single plain read."""
    if not isinstance(sql, str) or not sql.strip():
        raise Rejected("the query is empty")
    if "\x00" in sql:
        raise Rejected("the query contains a null byte")
    text = _scan(sql).strip()
    body = text.rstrip().rstrip(";").rstrip()
    if ";" in body:
        raise Rejected("only one statement is allowed")
    words = WORD.findall(body)
    if not words or words[0] not in STARTERS:
        raise Rejected("only SELECT, WITH, VALUES, TABLE or EXPLAIN statements are allowed")
    if words[0] == "explain" and "analyze" in words:
        raise Rejected("EXPLAIN ANALYZE runs the query; use plain EXPLAIN")
    if re.search(r"\bfor\s+(no\s+key\s+)?(update|share|key\s+share)\b", body):
        raise Rejected("row locks (FOR UPDATE or FOR SHARE) are not allowed")
    found = sorted(set(words) & BLOCKED_WORDS)
    if found:
        raise Rejected(f"the query uses {', '.join(found).upper()}, which this server doesn't allow")
    calls = {m.group(1) for m in re.finditer(r"\b([a-z_][a-z0-9_$]*)\s*\(", body)}
    bad = sorted(calls & BLOCKED_FUNCTIONS)
    if bad:
        raise Rejected(f"the query calls {', '.join(bad)}, which this server doesn't allow")
