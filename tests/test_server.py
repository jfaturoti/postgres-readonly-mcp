"""The MCP surface, through a real client session."""

import json
from pathlib import Path

import pytest
from conftest import settings_for
from mcp.shared.memory import create_connected_server_and_client_session

from postgres_readonly_mcp import server
from postgres_readonly_mcp.config import ConfigError, Settings

ROOT = Path(__file__).resolve().parent.parent


def body(res) -> dict:
    return res.structuredContent or json.loads(res.content[0].text)


def offline_settings() -> Settings:
    return Settings(dsn="postgresql://unused", schemas=("public",), max_rows=200, statement_timeout_ms=1000,
                    max_cell_chars=100, max_result_bytes=200_000, log_sql=False)


async def test_tools_match_published_tools_json():
    """Drift check: the registry approves tools.json, so the live tool list must match it."""
    async with create_connected_server_and_client_session(server.build(offline_settings())) as client:
        tools = (await client.list_tools()).tools
    live = sorted(({"name": t.name, "description": t.description, "inputSchema": t.inputSchema} for t in tools),
                  key=lambda t: t["name"])
    published = json.loads((ROOT / "tools.json").read_text())["tools"]
    assert live == published, "tools changed: run `python scripts/dump_tools.py > tools.json` and resubmit"
    assert all(t.annotations.readOnlyHint and not t.annotations.destructiveHint for t in tools)


async def test_guard_rejects_before_database():
    async with create_connected_server_and_client_session(server.build(offline_settings())) as client:
        res = await client.call_tool("run_select", {"sql": "DELETE FROM db_metrics"})
    assert res.isError and "rejected" in res.content[0].text


async def test_run_select_end_to_end(pg, capsys):
    async with create_connected_server_and_client_session(server.build(settings_for(pg))) as client:
        res = await client.call_tool("run_select", {"sql": "SELECT name FROM db_metrics ORDER BY 1", "max_rows": 2})
        listed = await client.call_tool("list_tables", {})
        described = await client.call_tool("describe_table", {"table": "db_metrics"})
        hidden = await client.call_tool("describe_table", {"table": "patients", "schema": "phi"})
        denied = await client.call_tool("run_select", {"sql": "SELECT * FROM phi.patients"})
    out = body(res)
    assert out["rows"] == [["connections_used"], ["disk_used"]] and out["truncated"]
    names = {t["name"] for t in body(listed)["tables"]}
    assert names == {"db_metrics", "failed_logins"}
    assert [c["column"] for c in body(described)["columns"]][:2] == ["name", "value"]
    assert hidden.isError and "isn't one this server exposes" in hidden.content[0].text
    assert denied.isError and "permission denied" in denied.content[0].text
    log = [json.loads(line) for line in capsys.readouterr().err.splitlines() if line.startswith("{")]
    assert {r["tool"] for r in log} == {"run_select", "list_tables", "describe_table"}
    assert all("sql" not in r for r in log) and any("sql_sha256" in r for r in log)


def test_main_refuses_unsafe_role(pg, monkeypatch, capsys):
    monkeypatch.setenv("PG_DSN", settings_for(pg, "writer").dsn)
    assert server.main(["--check"]) == 2
    assert "refusing to start" in capsys.readouterr().err
    monkeypatch.setenv("PG_DSN", settings_for(pg).dsn)
    assert server.main(["--check"]) == 0


@pytest.mark.parametrize("env, msg", [
    ({}, "PG_DSN"),
    ({"PG_DSN": "x", "PGRO_SCHEMAS": "Public;drop"}, "PGRO_SCHEMAS"),
    ({"PG_DSN": "x", "PGRO_MAX_ROWS": "0"}, "between"),
    ({"PG_DSN": "x", "PGRO_MAX_ROWS": "lots"}, "whole number"),
])
def test_config_errors(monkeypatch, env, msg):
    for k in ("PG_DSN", "PGRO_SCHEMAS", "PGRO_MAX_ROWS"):
        monkeypatch.delenv(k, raising=False)
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    with pytest.raises(ConfigError, match=msg):
        Settings.from_env()
