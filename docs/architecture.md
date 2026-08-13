# Architecture

## The one rule

The model decides what to ask. DuckDB decides what is true.

Every number that reaches the user came out of a `SELECT` that DuckDB executed and that is
stored, verbatim, next to the claim it supports. The model chooses which questions are worth
asking, writes the SQL, and interprets the rows. It never supplies a value, never adjusts one,
and never fills a gap from memory. Where the model's output touches numbers at all — charts —
it passes column names and a result identifier, and the backend looks up the rows itself.

## Request paths

Two things happen in the background, and both return an id immediately so the browser can poll.

```
Upload                                    Analysis
------                                    --------
POST /api/datasets                        POST /api/analyses
  write file to disk                        insert analyses doc (queued)
  insert datasets doc (uploaded)            return analysis_id  ── 202
  return dataset_id  ── 202                 │
  │                                         └─ background task
  └─ background task                           retrieve definitions (RAG)
       status: processing                      ask for a plan          → steps stored
       read → clean → coerce                   loop:
       CREATE TABLE in DuckDB                    get_schema
       profile in DuckDB                         run_sql → guard → DuckDB
       write profiles doc                        inspect rows, narrow
       status: ready | failed                    create_chart
                                                 finish_analysis
GET /api/datasets/{id}      polled           status: complete | refused | incomplete | failed
GET /api/datasets/{id}/profile             GET /api/analyses/{id}   polled
```

Steps are pushed into the analysis document as they happen, so a poll midway through returns a
partial timeline rather than nothing.

## Components

```
frontend/                     React + Vite + TypeScript, Plotly.js
  lib/api.ts                  fetch wrapper and the polling helper
  components/                 upload, profile, ask, step rail, findings, charts

backend/app/
  api/                        FastAPI routers: datasets, analyses, definitions
  ingest/reader.py            encoding, delimiter, header, Excel sheets
  ingest/clean.py             column names, numeric and date coercion, failure records
  ingest/pipeline.py          orchestration, DuckDB load, status transitions
  profiling/profiler.py       per-column statistics, semantic types, quality flags (all SQL)
  sql/guard.py                sqlglot AST validation and schema grounding
  sql/executor.py             timeouts, interrupts, row caps, JSON coercion
  agent/prompts.py            system prompt, plan prompt, tool declarations
  agent/tools.py              get_schema, run_sql, create_chart, result storage
  agent/loop.py               plan, tool loop, retries, bounds, result normalisation
  agent/llm.py                Gemini REST client (generateContent, batchEmbedContents)
  charts/builder.py           result set + encodings → Plotly spec
  rag/definitions.py          store, embed, retrieve business definitions
  db/mongo.py                 repository over four collections, in-memory twin for tests
backend/mcp_server/server.py  MCP tools that import the same guard
backend/eval/                 twelve questions, grader, runner
```

## Storage

DuckDB holds one table per dataset and nothing else. It is the analytical surface: profiling
runs there, the agent queries there, the MCP server reads there.

MongoDB holds application state, in four collections:

| collection    | key           | contents                                                        |
| ------------- | ------------- | --------------------------------------------------------------- |
| `datasets`    | `dataset_id`  | filename, path, table, status, ingestion report, column map      |
| `profiles`    | `dataset_id`  | row count, per-column profile, quality flags                     |
| `analyses`    | `analysis_id` | question, plan, steps, evidence, charts, result, token usage     |
| `definitions` | `term`        | definition text and its embedding vector                         |

The analysis document is the audit trail. Reading one tells you what was asked, what the agent
intended to do, every statement it ran, every statement the guard rejected and why, and which
result each claim was drawn from.

## The SQL guard

`validate(sql, schema)` runs before anything reaches DuckDB:

1. Parse with sqlglot in the DuckDB dialect. Exactly one statement, or reject.
2. The root must be `SELECT`, `UNION`, `INTERSECT`, `EXCEPT` or a subquery. `DROP`, `COPY`,
   `ATTACH`, `PRAGMA` and friends parse into their own node types and are refused by name.
3. Walk for forbidden node types anywhere in the tree, including nested.
4. Walk for blocked functions: `read_csv`, `read_parquet`, `getenv`, `postgres_scan`, and the
   rest of the file and network surface.
5. Ground every table name against the real schema, after subtracting CTE and subquery aliases.
6. Ground every column name against the columns of the referenced tables, plus names the query
   defines itself.
7. Reject cross-database and cross-schema references.

Then `enforce_row_limit` wraps the statement in an outer `LIMIT`, and the executor runs it on a
worker thread that gets interrupted at the timeout. DuckDB is additionally opened with
`enable_external_access = false`, so even a parser gap cannot reach the filesystem.

Rejection messages are written for the model, not for a log file: an unknown column comes back
with the list of columns that do exist, which is what makes single-shot self-correction work.

## The agent loop

Plan first. The model receives the question, the schema with sample values and quality flags,
and any retrieved definitions, and returns a 4–6 step plan as JSON. The plan is stored and shown
before any query runs, so the user sees the approach rather than only the conclusion. A plan may
declare the question unanswerable, which ends the run there.

Then a bounded loop of at most twelve turns. Each turn: send the conversation, receive tool
calls, execute them, append the results as `functionResponse` parts. Tool errors are returned to
the model rather than raised, because a rejected query is information. Consecutive SQL failures
are counted; after two retries the response carries an explicit note that the budget is spent,
which stops the model grinding on one broken idea. Wall-clock and token budgets are checked at
the top of every turn.

`finish_analysis` ends the run. Its arguments are normalised before storage: a finding citing a
`result_id` that was never produced has that citation stripped to `null`, and the interface shows
"no result set attached to this claim". A fabricated citation is visible rather than plausible.

## Retrieval

Definitions are short strings ("revenue = sum(amount) where status = 'completed'"). Each is
embedded once on write with `text-embedding-004`. Per question, the question is embedded and
cosine similarity picks the top few above a floor, which are injected into both the plan prompt
and the loop prompt. Without a key, or before any embedding exists, retrieval falls back to
keyword overlap weighted towards the term itself. This matters for correctness, not convenience:
"what was revenue in February" produces a different, and wrong, number if the completed-status
filter is not applied.

## Bounds

| bound             | default | why                                                    |
| ----------------- | ------- | ------------------------------------------------------ |
| agent steps       | 12      | enough for four levels of narrowing plus charts        |
| wall clock        | 240s    | a poll-driven UI needs a worst case                    |
| token budget      | 250k    | caps cost per question                                 |
| SQL retries       | 2       | one genuine correction, one more, then move on         |
| query timeout     | 20s     | a runaway query cannot hold the worker                 |
| rows per query    | 5000    | keeps result documents and the context window bounded  |
| rows to the model | 40      | the model reasons over a preview; the UI shows the rest |
