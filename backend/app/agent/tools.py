from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import Any

from app.charts.builder import ChartError, build_chart
from app.sql.executor import SqlExecutionError, run_guarded
from app.sql.guard import SqlRejected

PREVIEW_ROWS = 40


class ToolError(Exception):
    """A failure the agent is expected to read and recover from."""


@dataclass
class DatasetContext:
    dataset_id: str
    table: str
    schema: dict[str, list[str]]
    profile: dict
    column_map: dict[str, str] = field(default_factory=dict)


class Toolbox:
    def __init__(self, context: DatasetContext, max_rows: int):
        self.context = context
        self.max_rows = max_rows
        self.results: dict[str, dict] = {}
        self.charts: list[dict] = []
        self._counter = 0

    def schema_text(self) -> str:
        lines = [f"table {self.context.table} ({self.context.profile.get('row_count', 0)} rows)"]
        for column in self.context.profile.get("columns", []):
            bits = [
                f"  {column['name']} {column['duck_type']} [{column['semantic_type']}]",
            ]
            if column.get("original_name") and column["original_name"] != column["name"]:
                bits.append(f"from \"{column['original_name']}\"")
            if column["semantic_type"] in {"categorical", "date"}:
                sample = [str(v["value"]) for v in column.get("top_values", [])[:6]]
                if sample:
                    bits.append("values: " + ", ".join(sample))
            if column.get("null_count"):
                bits.append(f"nulls: {column['null_count']}")
            lines.append(" ".join(bits))
        flags = self.context.profile.get("quality_flags", [])
        if flags:
            lines.append("quality notes:")
            lines.extend(f"  {flag['message']}" for flag in flags)
        return "\n".join(lines)

    def get_schema(self) -> dict:
        return {
            "table": self.context.table,
            "row_count": self.context.profile.get("row_count", 0),
            "columns": [
                {
                    "name": column["name"],
                    "type": column["duck_type"],
                    "semantic_type": column["semantic_type"],
                    "original_name": column.get("original_name"),
                    "null_count": column.get("null_count"),
                    "distinct_count": column.get("distinct_count"),
                    "top_values": [v["value"] for v in column.get("top_values", [])[:8]],
                }
                for column in self.context.profile.get("columns", [])
            ],
            "quality_flags": self.context.profile.get("quality_flags", []),
        }

    async def run_sql(self, sql: str, purpose: str = "") -> dict:
        try:
            result = await asyncio.to_thread(
                run_guarded, sql, self.context.schema, self.max_rows
            )
        except SqlRejected as err:
            raise ToolError(f"Rejected by the SQL guard: {err}") from err
        except SqlExecutionError as err:
            raise ToolError(f"DuckDB error: {err}") from err

        self._counter += 1
        result_id = f"r{self._counter}"
        stored = {
            "result_id": result_id,
            "sql": sql,
            "purpose": purpose,
            "columns": result.columns,
            "rows": result.rows,
            "row_count": result.row_count,
            "truncated": result.truncated,
        }
        self.results[result_id] = stored
        return stored

    def preview(self, stored: dict) -> dict:
        return {
            "result_id": stored["result_id"],
            "columns": stored["columns"],
            "rows": stored["rows"][:PREVIEW_ROWS],
            "row_count": stored["row_count"],
            "truncated": stored["truncated"] or stored["row_count"] > PREVIEW_ROWS,
        }

    def create_chart(
        self,
        result_id: str,
        type: str,
        x: str,
        y: str,
        series: str | None = None,
        title: str = "",
    ) -> dict:
        stored = self.results.get(result_id)
        if stored is None:
            known = ", ".join(self.results) or "none yet"
            raise ToolError(f"No result named '{result_id}'. Available results: {known}.")
        try:
            chart = build_chart(stored, type, x, y, series, title)
        except ChartError as err:
            raise ToolError(str(err)) from err
        chart["chart_id"] = f"c{len(self.charts) + 1}"
        self.charts.append(chart)
        return {
            "chart_id": chart["chart_id"],
            "result_id": result_id,
            "type": chart["type"],
            "points": len(stored["rows"]),
            "status": "rendered",
        }

    def evidence(self) -> list[dict]:
        return list(self.results.values())

    async def dispatch(self, name: str, args: dict[str, Any]) -> dict:
        if name == "get_schema":
            return self.get_schema()
        if name == "run_sql":
            sql = args.get("sql")
            if not isinstance(sql, str):
                raise ToolError("run_sql needs a 'sql' string.")
            stored = await self.run_sql(sql, args.get("purpose", ""))
            return self.preview(stored)
        if name == "create_chart":
            return self.create_chart(
                result_id=str(args.get("result_id", "")),
                type=str(args.get("type", "")),
                x=str(args.get("x", "")),
                y=str(args.get("y", "")),
                series=args.get("series") or None,
                title=args.get("title", "") or "",
            )
        raise ToolError(f"Unknown tool '{name}'.")
