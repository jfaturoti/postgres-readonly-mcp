"""Print the server's tool list as tools.json, the file the tool registry reviews and pins."""

import asyncio
import json

from mcp.shared.memory import create_connected_server_and_client_session

from postgres_readonly_mcp import server
from postgres_readonly_mcp.config import Settings


async def main() -> None:
    settings = Settings(dsn="postgresql://unused", schemas=("public",), max_rows=200, statement_timeout_ms=1000,
                        max_cell_chars=100, max_result_bytes=200_000, log_sql=False)
    async with create_connected_server_and_client_session(server.build(settings)) as client:
        tools = (await client.list_tools()).tools
    out = sorted(({"name": t.name, "description": t.description, "inputSchema": t.inputSchema} for t in tools),
                 key=lambda t: t["name"])
    print(json.dumps({"tools": out}, indent=2))


asyncio.run(main())
