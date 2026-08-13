# ADR 0004 — One file per analysis

Status: accepted

## Context

The natural next feature is multi-file upload: several tables, inferred relationships, joins
across them. It is also where this kind of tool usually starts producing wrong answers.

Relationship inference is guesswork. `orders.customer_id` might join `customers.id`, or
`customers.external_id`, or nothing at all. Name and type overlap suggest a join; they do not
establish one. Once the agent joins on the wrong key, every number downstream is wrong and every
number is still backed by real SQL over real rows. The evidence trail — the thing this project
sells — would faithfully document a false result. Fan-out from a many-to-one join silently
multiplies a revenue total, and there is no signal in the output that anything went wrong.

The scope questions also compound. Which table is the grain? Should the profiler sample joined
output or base tables? What does the guard ground column names against when three tables share a
`status` column?

## Decision

One file per analysis, one DuckDB table, one grain. The guard grounds against that table's
columns. The profiler describes that table. The agent's schema view contains that table.

This is a scope decision, not a technical limit: DuckDB joins fine, and the guard already handles
multi-table grounding — `validate` takes a `schema` mapping of table to columns and the MCP server
passes it the whole warehouse. What is deliberately absent is anything that guesses a join key.

## Consequences

Questions needing two sources cannot be answered, and the honest response is to say so rather
than approximate. Users pre-join in their existing tools, which is where the join semantics are
already known and where a mistake is visible.

The path forward is not inference. It is a declared join: the user states the key, the system
validates cardinality against the data, warns on fan-out, and only then exposes both tables to
the agent. Under that design the guard and the executor need no changes, which is a reasonable
sign the boundary was drawn in the right place.
