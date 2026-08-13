"""MCP server over the same DuckDB warehouse the API uses.

Every tool here routes through app.sql.executor.run_guarded, so the validation rules are
the ones in app/sql/guard.py rather than a second implementation that can drift.
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from mcp.server import Server  # noqa: E402
from mcp.server.stdio import stdio_server  # noqa: E402
from mcp.types import TextContent, Tool  # noqa: E402

from app.profiling.profiler import profile_table  # noqa: E402
from app.sql.executor import SqlExecutionError, run_guarded, run_raw  # noqa: E402
from app.sql.guard import SqlRejected  # noqa: E402

server = Server("ai-data-analyst")


def list_tables() -> list[str]:
    rows = run_raw(
        "SELECT table_name FROM information_schema.tables WHERE table_schema = 'main' "
        "ORDER BY table_name"
    ).rows
    return [row[0] for row in rows]


def schema_map() -> dict[str, list[str]]:
    rows = run_raw(
        "SELECT table_name, column_name FROM information_schema.columns "
        "WHERE table_schema = 'main' ORDER BY table_name, ordinal_position"
    ).rows
    schema: dict[str, list[str]] = {}
    for table, column in rows:
        schema.setdefault(table, []).append(column)
    return schema


@server.list_tools()
async def tools() -> list[Tool]:
    return [
        Tool(
            name="get_schema",
            description="List tables and columns available in the warehouse.",
            inputSchema={
                "type": "object",
                "properties": {"table": {"type": "string"}},
            },
        ),
        Tool(
            name="run_sql",
            description="Run one read-only SELECT. Validated by the same guard the API uses.",
            inputSchema={
                "type": "object",
                "properties": {
                    "sql": {"type": "string"},
                    "max_rows": {"type": "integer", "default": 500},
                },
                "required": ["sql"],
            },
        ),
        Tool(
            name="profile_column",
            description="Profile one column: type, nulls, distinct count, range and top values.",
            inputSchema={
                "type": "object",
                "properties": {"table": {"type": "string"}, "column": {"type": "string"}},
                "required": ["table", "column"],
            },
        ),
    ]


@server.call_tool()
async def call_tool(name: str, arguments: dict) -> list[TextContent]:
    try:
        payload = await asyncio.to_thread(_dispatch, name, arguments)
    except (SqlRejected, SqlExecutionError, ValueError) as err:
        payload = {"error": str(err)}
    return [TextContent(type="text", text=json.dumps(payload, indent=2, default=str))]


def _dispatch(name: str, arguments: dict) -> dict:
    if name == "get_schema":
        schema = schema_map()
        table = arguments.get("table")
        if table:
            if table not in schema:
                raise ValueError(f"Unknown table '{table}'. Available: {', '.join(schema)}.")
            return {"table": table, "columns": schema[table]}
        return {"tables": schema}

    if name == "run_sql":
        result = run_guarded(
            arguments["sql"], schema_map(), int(arguments.get("max_rows") or 500)
        )
        return {
            "columns": result.columns,
            "rows": result.rows,
            "row_count": result.row_count,
            "truncated": result.truncated,
        }

    if name == "profile_column":
        table, column = arguments["table"], arguments["column"]
        schema = schema_map()
        if table not in schema:
            raise ValueError(f"Unknown table '{table}'.")
        if column not in schema[table]:
            raise ValueError(f"Unknown column '{column}' in {table}.")
        profile = profile_table(table)
        for entry in profile["columns"]:
            if entry["name"] == column:
                entry.pop("_flags", None)
                return entry
        raise ValueError(f"Column '{column}' disappeared during profiling.")

    raise ValueError(f"Unknown tool '{name}'.")


async def main() -> None:
    async with stdio_server() as (read_stream, write_stream):
        await server.run(read_stream, write_stream, server.create_initialization_options())


if __name__ == "__main__":
    asyncio.run(main())
