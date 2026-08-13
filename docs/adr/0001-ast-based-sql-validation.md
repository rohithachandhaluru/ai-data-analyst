# ADR 0001 — Validate SQL by parsing it, not by matching strings

Status: accepted

## Context

The agent writes SQL and something has to decide whether that SQL is allowed to run. The obvious
cheap options are a blocklist of dangerous words, a regex that insists a statement starts with
`SELECT`, or a read-only database connection.

Each fails in a way that matters here:

- **Keyword blocklists** cannot tell `DELETE FROM orders` from `SELECT 'delete from orders'` or
  from a column legitimately named `deleted_at`. They reject valid analysis and pass invalid
  input, and every new evasion adds another rule.
- **Prefix checks** stop at the first statement. `SELECT 1; DROP TABLE orders` starts with
  `SELECT`. So does a query whose fifth CTE calls `read_csv('/etc/passwd')`.
- **A read-only connection** would stop writes, which is the smaller half of the problem. It
  would not stop `read_csv`, `read_parquet` over HTTP, `postgres_scan`, or `getenv`, all of which
  are reads. Nor would it stop a query against a table belonging to a different upload.

The threat is not only a malicious user. A model that hallucinates a `customers` table and gets
silently empty results produces a confident wrong answer, which for an analysis tool is a worse
outcome than an error.

## Decision

Parse every statement with sqlglot into an abstract syntax tree and validate the tree.

The tree makes the questions answerable exactly rather than approximately. How many statements
are there: count the parse results. Is this a read: check the root node type. Does it call a file
function: walk for function nodes and compare names. Does it touch a table that exists: collect
table nodes, subtract the CTE and subquery aliases the query defines itself, compare what remains
against `information_schema`. Same for columns.

Two things follow from validating a tree rather than a string. Schema grounding becomes possible
at all — a regex has no notion of which names in a string are tables. And rejection messages
become specific: "Unknown column: margin. Columns available: amount, order_date, region, status."
That message is written for the model. It is why one retry usually fixes the query.

Belt and braces: DuckDB is opened with `enable_external_access = false`, the validated statement
is wrapped in an outer `LIMIT`, and execution runs on a worker thread that is interrupted at the
timeout. The parser is the primary control, not the only one.

## Consequences

sqlglot's DuckDB dialect has to keep up with DuckDB's syntax. If it fails to parse something
valid, that query is rejected — a false negative, which is the direction we want to fail in. The
column check treats every name the query defines as in scope everywhere in that query rather than
resolving scopes precisely; it is a deliberate loosening, since the alternative rejects legitimate
correlated subqueries, and the table check still holds.

`tests/test_guard.py` covers seven accepted shapes, including window functions, `GROUPING SETS`,
`FILTER (WHERE ...)` and CTE chains, against eighteen rejections spanning writes, statement
stacking, file functions, extension loading and ungrounded names.
