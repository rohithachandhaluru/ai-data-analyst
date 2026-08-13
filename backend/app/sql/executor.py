import math
import threading
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Any

import duckdb

from app.config import get_settings
from app.sql.guard import SqlRejected, enforce_row_limit, validate

_lock = threading.Lock()
_conn: duckdb.DuckDBPyConnection | None = None
_pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="duckdb")


class SqlExecutionError(Exception):
    pass


def connection() -> duckdb.DuckDBPyConnection:
    global _conn
    with _lock:
        if _conn is None:
            _conn = duckdb.connect(get_settings().duckdb_path)
            _conn.execute("SET enable_external_access = false")
        return _conn


def reset_connection_for_tests(path: str) -> None:
    global _conn
    with _lock:
        if _conn is not None:
            _conn.close()
        _conn = duckdb.connect(path)


@dataclass
class QueryResult:
    columns: list[str]
    rows: list[list[Any]]
    row_count: int
    truncated: bool


def _to_jsonable(value: Any) -> Any:
    if value is None:
        return None
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, float) and (math.isnan(value) or math.isinf(value)):
        return None
    if isinstance(value, (bytes, bytearray)):
        return value.hex()
    if isinstance(value, (int, float, str, bool)):
        return value
    return str(value)


def run_raw(sql: str, params: list[Any] | None = None, timeout: float | None = None) -> QueryResult:
    """Execute without validation. Only for trusted internal SQL (ingestion, profiling)."""
    settings = get_settings()
    timeout = timeout or settings.sql_timeout_seconds
    cursor = connection().cursor()

    def work() -> tuple[list[str], list[tuple]]:
        cursor.execute(sql, params or [])
        description = cursor.description or []
        return [d[0] for d in description], cursor.fetchall()

    future = _pool.submit(work)
    try:
        columns, rows = future.result(timeout=timeout)
    except FutureTimeout as err:
        cursor.interrupt()
        raise SqlExecutionError(f"Query exceeded the {timeout:g}s time limit.") from err
    except duckdb.Error as err:
        raise SqlExecutionError(str(err)) from err
    finally:
        cursor.close()

    return QueryResult(
        columns=columns,
        rows=[[_to_jsonable(v) for v in row] for row in rows],
        row_count=len(rows),
        truncated=False,
    )


def table_schema(table: str) -> list[str]:
    result = run_raw(
        "SELECT column_name FROM information_schema.columns "
        "WHERE table_name = ? ORDER BY ordinal_position",
        [table],
    )
    return [row[0] for row in result.rows]


def run_guarded(sql: str, schema: dict[str, list[str]], max_rows: int | None = None) -> QueryResult:
    """Validate against the schema, then execute with a row cap and a timeout."""
    settings = get_settings()
    max_rows = max_rows or settings.sql_max_rows
    validated = validate(sql, schema)
    result = run_raw(enforce_row_limit(validated.sql, max_rows + 1))
    truncated = result.row_count > max_rows
    rows = result.rows[:max_rows]
    return QueryResult(columns=result.columns, rows=rows, row_count=len(rows), truncated=truncated)


__all__ = [
    "QueryResult",
    "SqlExecutionError",
    "SqlRejected",
    "connection",
    "run_guarded",
    "run_raw",
    "table_schema",
    "reset_connection_for_tests",
]
