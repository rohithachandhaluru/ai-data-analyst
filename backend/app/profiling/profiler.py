from __future__ import annotations

import re

from app.sql.executor import run_raw

NUMERIC_TYPES = ("TINYINT", "SMALLINT", "INTEGER", "BIGINT", "HUGEINT", "DOUBLE", "FLOAT", "DECIMAL")
DATE_TYPES = ("DATE", "TIMESTAMP", "TIME")
ID_NAME_HINT = re.compile(r"(^|_)(id|uuid|guid|code|key|sku|number|no)$", re.I)

HIGH_NULL_RATIO = 0.3
IDENTIFIER_UNIQUENESS = 0.95
CATEGORICAL_MAX_DISTINCT = 50
CATEGORICAL_MAX_RATIO = 0.2


def _quote(identifier: str) -> str:
    return '"' + identifier.replace('"', '""') + '"'


def _is_numeric(duck_type: str) -> bool:
    return any(duck_type.upper().startswith(t) for t in NUMERIC_TYPES)


def _is_temporal(duck_type: str) -> bool:
    return any(duck_type.upper().startswith(t) for t in DATE_TYPES)


def _classify(name: str, duck_type: str, distinct: int, non_null: int, avg_length: float) -> str:
    ratio = distinct / non_null if non_null else 0
    if _is_temporal(duck_type):
        return "date"
    if ID_NAME_HINT.search(name) and ratio > 0.5:
        return "identifier"
    if _is_numeric(duck_type):
        if ratio > IDENTIFIER_UNIQUENESS and ID_NAME_HINT.search(name):
            return "identifier"
        if distinct <= 12 and ratio < 0.05:
            return "categorical"
        return "numeric"
    if ratio > IDENTIFIER_UNIQUENESS and non_null > 20:
        return "identifier" if avg_length <= 40 else "text"
    if distinct <= CATEGORICAL_MAX_DISTINCT or ratio <= CATEGORICAL_MAX_RATIO:
        return "categorical"
    return "text"


def profile_table(table: str, name_map: dict[str, str] | None = None) -> dict:
    name_map = name_map or {}
    quoted = _quote(table)
    row_count = run_raw(f"SELECT count(*) FROM {quoted}").rows[0][0]
    schema_rows = run_raw(
        "SELECT column_name, data_type FROM information_schema.columns "
        "WHERE table_name = ? ORDER BY ordinal_position",
        [table],
    ).rows

    columns = []
    for name, duck_type in schema_rows:
        columns.append(_profile_column(table, name, duck_type, row_count, name_map))

    distinct_rows = run_raw(f"SELECT count(*) FROM (SELECT DISTINCT * FROM {quoted})").rows[0][0]
    duplicate_rows = int(row_count) - int(distinct_rows)

    flags = []
    if duplicate_rows > 0:
        flags.append(
            {
                "kind": "duplicate_rows",
                "severity": "warning",
                "message": f"{duplicate_rows} fully duplicated row(s) out of {row_count}.",
            }
        )
    for column in columns:
        flags.extend(column.pop("_flags"))

    return {
        "table": table,
        "row_count": int(row_count),
        "column_count": len(columns),
        "duplicate_rows": duplicate_rows,
        "columns": columns,
        "quality_flags": flags,
    }


def _profile_column(
    table: str, name: str, duck_type: str, row_count: int, name_map: dict[str, str]
) -> dict:
    quoted_table = _quote(table)
    column = _quote(name)
    numeric = _is_numeric(duck_type)
    temporal = _is_temporal(duck_type)

    base = run_raw(
        f"SELECT count({column}) AS non_null, count(DISTINCT {column}) AS distinct_count, "
        f"avg(length(CAST({column} AS VARCHAR))) AS avg_length FROM {quoted_table}"
    ).rows[0]
    non_null, distinct_count, avg_length = int(base[0]), int(base[1]), float(base[2] or 0)
    null_count = int(row_count) - non_null

    stats: dict = {"min": None, "max": None, "mean": None, "stddev": None}
    if numeric and non_null:
        row = run_raw(
            f"SELECT min({column}), max({column}), avg({column}), stddev_pop({column}), "
            f"median({column}) FROM {quoted_table}"
        ).rows[0]
        stats.update(
            {"min": row[0], "max": row[1], "mean": row[2], "stddev": row[3], "median": row[4]}
        )
    elif temporal and non_null:
        row = run_raw(f"SELECT min({column}), max({column}) FROM {quoted_table}").rows[0]
        stats.update({"min": row[0], "max": row[1]})
    elif non_null:
        row = run_raw(
            f"SELECT min(CAST({column} AS VARCHAR)), max(CAST({column} AS VARCHAR)) "
            f"FROM {quoted_table}"
        ).rows[0]
        stats.update({"min": row[0], "max": row[1]})

    top_values = []
    if non_null and distinct_count <= 10_000:
        rows = run_raw(
            f"SELECT CAST({column} AS VARCHAR) AS value, count(*) AS n FROM {quoted_table} "
            f"WHERE {column} IS NOT NULL GROUP BY 1 ORDER BY n DESC, 1 LIMIT 10"
        ).rows
        top_values = [{"value": value, "count": int(count)} for value, count in rows]

    samples = [
        row[0]
        for row in run_raw(
            f"SELECT CAST({column} AS VARCHAR) FROM {quoted_table} "
            f"WHERE {column} IS NOT NULL LIMIT 5"
        ).rows
    ]

    semantic = _classify(name, duck_type, distinct_count, non_null, avg_length)

    flags = []
    null_ratio = null_count / row_count if row_count else 0
    if null_ratio > HIGH_NULL_RATIO:
        flags.append(
            {
                "kind": "high_nulls",
                "severity": "warning",
                "column": name,
                "message": f"{name} is {null_ratio:.0%} null.",
            }
        )
    if distinct_count <= 1 and row_count > 1:
        flags.append(
            {
                "kind": "constant_column",
                "severity": "info",
                "column": name,
                "message": f"{name} holds a single value for every row.",
            }
        )
    if duck_type.upper().startswith("VARCHAR") and non_null:
        numeric_like = run_raw(
            f"SELECT count(*) FROM {quoted_table} "
            f"WHERE {column} IS NOT NULL AND TRY_CAST({column} AS DOUBLE) IS NOT NULL"
        ).rows[0][0]
        share = int(numeric_like) / non_null
        if 0.2 < share < 1.0:
            flags.append(
                {
                    "kind": "mixed_types",
                    "severity": "warning",
                    "column": name,
                    "message": f"{name} mixes numbers and text ({share:.0%} of values parse as numbers).",
                }
            )

    return {
        "name": name,
        "original_name": name_map.get(name, name),
        "duck_type": duck_type,
        "semantic_type": semantic,
        "null_count": null_count,
        "null_ratio": round(null_ratio, 4),
        "distinct_count": distinct_count,
        "top_values": top_values,
        "samples": samples,
        **stats,
        "_flags": flags,
    }
