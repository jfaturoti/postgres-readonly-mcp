"""Settings, all from the environment so no secret ever sits in a client config file."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass

SCHEMA_RE = re.compile(r"^[a-z_][a-z0-9_]{0,62}$")


class ConfigError(ValueError):
    pass


def _int(name: str, default: int, low: int, high: int) -> int:
    raw = os.environ.get(name, str(default))
    try:
        value = int(raw)
    except ValueError as e:
        raise ConfigError(f"{name} must be a whole number") from e
    if not low <= value <= high:
        raise ConfigError(f"{name} must be between {low} and {high}")
    return value


@dataclass(frozen=True)
class Settings:
    dsn: str
    schemas: tuple[str, ...]
    max_rows: int
    statement_timeout_ms: int
    max_cell_chars: int
    max_result_bytes: int
    log_sql: bool

    @classmethod
    def from_env(cls) -> Settings:
        dsn = os.environ.get("PG_DSN", "")
        if not dsn:
            raise ConfigError("PG_DSN is not set; put it in your secrets manager or the client's env, never in a file")
        schemas = tuple(s.strip() for s in os.environ.get("PGRO_SCHEMAS", "public").split(",") if s.strip())
        bad = [s for s in schemas if not SCHEMA_RE.match(s)]
        if bad or not schemas:
            raise ConfigError(f"PGRO_SCHEMAS must be plain lowercase schema names, got {bad or 'nothing'}")
        return cls(dsn=dsn, schemas=schemas,
                   max_rows=_int("PGRO_MAX_ROWS", 200, 1, 5000),
                   statement_timeout_ms=_int("PGRO_STATEMENT_TIMEOUT_MS", 5000, 100, 120_000),
                   max_cell_chars=_int("PGRO_MAX_CELL_CHARS", 500, 16, 100_000),
                   max_result_bytes=_int("PGRO_MAX_RESULT_BYTES", 200_000, 1_000, 5_000_000),
                   log_sql=os.environ.get("PGRO_LOG_SQL") == "1")
