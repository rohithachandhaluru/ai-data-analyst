from dataclasses import dataclass, field

import sqlglot
from sqlglot import exp

DIALECT = "duckdb"

BLOCKED_FUNCTIONS = {
    "read_csv",
    "read_csv_auto",
    "read_parquet",
    "read_json",
    "read_json_auto",
    "read_json_objects",
    "read_text",
    "read_blob",
    "read_ndjson",
    "read_ndjson_auto",
    "parquet_scan",
    "csv_scan",
    "json_scan",
    "sniff_csv",
    "glob",
    "copy",
    "install",
    "load",
    "attach",
    "detach",
    "shell",
    "system",
    "getenv",
    "duckdb_extensions",
    "sqlite_scan",
    "postgres_scan",
    "postgres_query",
    "mysql_scan",
    "mysql_query",
    "iceberg_scan",
    "delta_scan",
    "read_xlsx",
    "st_read",
}

FORBIDDEN_NODES = (
    exp.Insert,
    exp.Update,
    exp.Delete,
    exp.Drop,
    exp.Create,
    exp.Alter,
    exp.Command,
    exp.Copy,
    exp.Merge,
    exp.Grant,
    exp.Set,
    exp.Use,
    exp.Attach,
    exp.Detach,
    exp.Pragma,
    exp.Transaction,
    exp.Commit,
    exp.Rollback,
)

ALLOWED_ROOTS = (exp.Select, exp.Union, exp.Intersect, exp.Except, exp.Subquery)


class SqlRejected(Exception):
    """Raised when a statement fails validation. The message is fed back to the agent."""

    def __init__(self, reason: str, hint: str = ""):
        super().__init__(reason if not hint else f"{reason} {hint}")
        self.reason = reason
        self.hint = hint


@dataclass
class ValidationResult:
    sql: str
    tables: set[str] = field(default_factory=set)
    columns: set[str] = field(default_factory=set)


def _normalize(name: str) -> str:
    return name.strip().strip('"').lower()


def _collect_local_names(tree: exp.Expression) -> set[str]:
    """Names introduced by the query itself: CTEs, subquery aliases, output aliases."""
    names: set[str] = set()
    for cte in tree.find_all(exp.CTE):
        names.add(_normalize(cte.alias_or_name))
        for col in cte.args.get("alias").columns if cte.args.get("alias") else []:
            names.add(_normalize(col.name))
    for alias in tree.find_all(exp.TableAlias):
        names.add(_normalize(alias.name))
        for col in alias.columns:
            names.add(_normalize(col.name))
    for alias in tree.find_all(exp.Alias):
        names.add(_normalize(alias.alias))
    for subquery in tree.find_all(exp.Subquery):
        if subquery.alias:
            names.add(_normalize(subquery.alias))
    return names


def _referenced_tables(tree: exp.Expression, local: set[str]) -> set[str]:
    tables = set()
    for table in tree.find_all(exp.Table):
        name = _normalize(table.name)
        if not name or name in local:
            continue
        if table.args.get("db") or table.args.get("catalog"):
            raise SqlRejected("Cross-database and cross-schema references are not allowed.")
        tables.add(name)
    return tables


def _check_functions(tree: exp.Expression) -> None:
    for node in tree.find_all(exp.Func):
        name = node.sql_name() if not isinstance(node, exp.Anonymous) else node.name
        if _normalize(name or "") in BLOCKED_FUNCTIONS:
            raise SqlRejected(f"Function '{name}' is not allowed.")
    for node in tree.find_all(exp.Table):
        # `FROM read_csv('x')` parses the function as the table expression in some versions.
        if isinstance(node.this, exp.Func):
            name = node.this.name or node.this.sql_name()
            if _normalize(name) in BLOCKED_FUNCTIONS:
                raise SqlRejected(f"Function '{name}' is not allowed.")


def validate(sql: str, schema: dict[str, list[str]]) -> ValidationResult:
    """Validate a single read-only statement against a concrete DuckDB schema.

    `schema` maps table name -> column names. Anything not grounded in it is rejected.
    """
    if not sql or not sql.strip():
        raise SqlRejected("Empty statement.")

    try:
        statements = [s for s in sqlglot.parse(sql, read=DIALECT) if s is not None]
    except Exception as err:
        raise SqlRejected(f"Could not parse SQL: {err}") from err

    if len(statements) == 0:
        raise SqlRejected("No statement found.")
    if len(statements) > 1:
        raise SqlRejected("Only one statement per call is allowed.")

    tree = statements[0]
    if isinstance(tree, exp.Command) or not isinstance(tree, ALLOWED_ROOTS):
        raise SqlRejected(f"Only SELECT statements are allowed, got {type(tree).__name__.upper()}.")

    for node in tree.find_all(*FORBIDDEN_NODES):
        raise SqlRejected(f"Statement type {type(node).__name__.upper()} is not allowed.")

    _check_functions(tree)

    normalized_schema = {_normalize(t): {_normalize(c) for c in cols} for t, cols in schema.items()}
    local = _collect_local_names(tree)
    tables = _referenced_tables(tree, local)

    if not tables:
        raise SqlRejected("The query must read from a loaded table.")

    unknown = sorted(t for t in tables if t not in normalized_schema)
    if unknown:
        raise SqlRejected(
            f"Unknown table(s): {', '.join(unknown)}.",
            f"Available tables: {', '.join(sorted(normalized_schema)) or 'none'}.",
        )

    allowed_columns: set[str] = set()
    for table in tables:
        allowed_columns |= normalized_schema[table]

    used: set[str] = set()
    for column in tree.find_all(exp.Column):
        name = _normalize(column.name)
        if not name:
            continue
        used.add(name)
        if name not in allowed_columns and name not in local:
            raise SqlRejected(
                f"Unknown column: {column.name}.",
                f"Columns available: {', '.join(sorted(allowed_columns))}.",
            )

    return ValidationResult(sql=tree.sql(dialect=DIALECT), tables=tables, columns=used)


def enforce_row_limit(sql: str, max_rows: int) -> str:
    return f"SELECT * FROM (\n{sql}\n) AS _guarded LIMIT {int(max_rows)}"
