# AI Data Analyst

Upload a spreadsheet, ask a question in English, get an answer where every number is traceable to
the SQL that produced it.

The model decides what to ask. DuckDB decides what is true. The agent plans an analysis, writes
SQL, reads the rows, and narrows in on what explains the result — but it never supplies a figure
itself. Each claim in the answer expands into the statement that produced it and the rows that
came back.

## What it does

- **Ingests one CSV, XLS or XLSX file.** Detects encoding and delimiter, works out whether row
  one is a header, picks an Excel sheet, cleans column names while keeping the originals, and
  coerces numbers and dates while recording every value that failed to convert.
- **Profiles in DuckDB.** Per column: type, nulls, distinct count, range, mean, top values,
  samples, and a semantic role (numeric, categorical, date, identifier, text). Flags high nulls,
  constant columns, duplicate rows and mixed-type columns.
- **Runs a planned analysis.** A 4–6 step plan first, shown before any query runs. Then a tool
  loop that queries, inspects, and decides whether to dig deeper — revenue down 17% → which
  region → South down 30% → which category → Electronics down 42%.
- **Guards every statement.** sqlglot AST validation: SELECT only, one statement, no file
  functions, and both table and column names grounded against the real schema.
- **Charts from stored results.** The agent names a result and two columns; the backend builds
  the Plotly spec from the rows it already has.
- **Applies your definitions.** "Revenue means sum(amount) where status = 'completed'" is stored,
  embedded, retrieved per question and injected into the agent's context.
- **Exposes an MCP server** with `get_schema`, `run_sql` and `profile_column`, importing the same
  guard the API uses.
- **Ships an evaluation harness** — twelve questions across five tiers, graded on SQL
  correctness, factual correctness, investigation depth and hallucinations.

## Setup

### 1. Prerequisites

- Python 3.11 or newer
- Node.js 18 or newer
- A MongoDB Atlas cluster (the free tier is enough)
- A Gemini API key from https://aistudio.google.com/apikey

### 2. Configure

```bash
cp .env.example .env
```

Edit `.env` and replace two values:

- `MONGODB_URI` — your Atlas connection string, with the password filled in. In Atlas, add your
  IP under Network Access first, or the driver will hang on connect.
- `GEMINI_API_KEY` — your key.

Everything else has a working default.

### 3. Backend

```bash
cd backend
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
uvicorn app.main:app --reload --port 8000
```

Check it: `curl http://127.0.0.1:8000/api/health` should report both `gemini_configured` and
`mongodb_configured` as true.

### 4. Frontend

In a second terminal:

```bash
cd frontend
npm install
npm run dev
```

Open http://localhost:5173. Vite proxies `/api` to port 8000, so no extra configuration.

### 5. Sample data

```bash
python scripts/generate_sample_data.py
```

Writes `sample_data/orders.csv` (22,244 rows), `orders.xlsx` and `expected_answers.json`. The
data has a planted cause: March revenue falls 17.5%, the South region falls 30.0%, and inside
South the collapse is Electronics at 41.9%. Ask *"Why did revenue decrease in March?"* and you
can check the answer against ground truth.

The file is deliberately messy — mixed currency formatting, a few unparseable dates, blank
amounts, a constant column, eight duplicated rows — so the ingestion report has something to say.

### 6. Definitions

In the app, open **Definitions → Load the starter set**. This matters for correctness: without
the revenue definition, "total revenue in February" sums cancelled and refunded orders too.

## Using it

1. Drop `sample_data/orders.csv` onto the upload panel. The dataset id comes back immediately and
   the status moves `uploaded → processing → ready` while the browser polls.
2. Read the profile: columns, semantic types, and what to watch.
3. Ask a question. The plan appears first, then the work timeline fills in step by step — each
   query with its purpose, its SQL, and its row count. Rejected queries appear too, with the
   reason.
4. Read the finding. Expand any claim to see the SQL and the rows behind it.

## Tests

```bash
cd backend
python -m pytest
```

76 tests, no Gemini key and no MongoDB required: the LLM client is replaced with a scripted fake
and the repository with an in-memory twin. Coverage includes 29 SQL guard cases, ingestion and
coercion against messy input, DuckDB profiling, the full agent loop with error recovery and every
bound, the API end to end, retrieval, and the eval grader itself.

## Evaluation

Needs a real key; costs a handful of Gemini calls.

```bash
cd backend
python -m eval.run_eval                 # all twelve
python -m eval.run_eval --only investigation
```

Twelve questions across five tiers — simple, multi-step, investigation, definition-dependent, and
two that should be refused. Each is graded on four axes:

| axis                 | how it is judged                                                       |
| -------------------- | ---------------------------------------------------------------------- |
| SQL correctness      | queries ran, passed the guard, and match required shapes for that question |
| factual correctness  | stated numbers match `expected_answers.json` within 2%                 |
| investigation depth  | how many successive narrowing queries the agent actually ran           |
| hallucinations       | every number in the prose appears in a result set, or derives from one |

Results land in `backend/eval/results.json`.

## MCP server

```bash
cd backend
python mcp_server/server.py
```

Speaks stdio. For Claude Desktop, add to `claude_desktop_config.json`:

```json
{
  "mcpServers": {
    "ai-data-analyst": {
      "command": "/absolute/path/to/backend/.venv/bin/python",
      "args": ["/absolute/path/to/backend/mcp_server/server.py"]
    }
  }
}
```

`run_sql` there calls the same `run_guarded` the agent calls. The guard is imported, not
reimplemented, so there is no second set of rules to drift.

## Architecture

```
┌──────────────────────────────────────────────────────────────────────┐
│  React + Vite + TypeScript          upload · profile · ask · evidence │
│  Plotly.js renders specs the backend built                            │
└───────────────────────────────┬──────────────────────────────────────┘
                                │  REST, polled
┌───────────────────────────────▼──────────────────────────────────────┐
│  FastAPI                                                              │
│                                                                       │
│  ingestion ──── pandas reads ──▶ clean ──▶ coerce ──▶ CREATE TABLE     │
│                                                                       │
│  agent loop                                                           │
│    plan (4–6 steps, shown first)                                      │
│    ┌──────────────────────────────────────────────┐                   │
│    │ get_schema → run_sql → inspect → narrow      │  ≤12 steps        │
│    │             ↓                                │  ≤240s            │
│    │        SQL GUARD  sqlglot AST                │  ≤250k tokens     │
│    │        SELECT only · one statement           │  ≤2 SQL retries   │
│    │        no file functions · schema grounded   │                   │
│    │             ↓                                │                   │
│    │        DuckDB   timeout · row cap            │                   │
│    │             ↓                                │                   │
│    │        stored result set (result_id)         │                   │
│    │             ↓                                │                   │
│    │        create_chart(result_id, x, y)         │                   │
│    └──────────────────────────────────────────────┘                   │
│    finish_analysis → headline · findings · caveats · follow-ups        │
│                                                                       │
│  RAG: definitions embedded and retrieved per question                 │
└──────┬─────────────────────────────────────────┬──────────────────────┘
       │                                         │
┌──────▼───────────────┐              ┌──────────▼───────────────────────┐
│  DuckDB              │              │  MongoDB Atlas                   │
│  one table per file  │              │  datasets · profiles ·           │
│  every number        │              │  analyses (full audit trail) ·   │
│  originates here     │              │  definitions                     │
└──────────────────────┘              └──────────────────────────────────┘
       ▲
┌──────┴───────────────┐
│  MCP server          │  get_schema · run_sql · profile_column
│  imports the guard   │  (the same module, not a copy)
└──────────────────────┘
```

`docs/architecture.md` goes deeper. The four decisions worth arguing about are in `docs/adr/`:
why AST validation, why the model never produces numbers, why not LangGraph, why single-file
scope.

## Limitations

Things this does not do, and where it will disappoint you.

**One file, no joins.** A question spanning two sources cannot be answered. Join keys cannot be
inferred safely, and a wrong join produces confident wrong numbers backed by real SQL — the worst
possible failure for a tool built on evidence. Pre-join upstream. See ADR 0004.

**The guard is a parser, and parsers have gaps.** sqlglot's DuckDB dialect may fail to parse
valid new syntax, which shows up as a rejected legitimate query. `enable_external_access = false`,
the outer row limit and the query timeout sit behind it. There is no separate database user with
restricted grants; adding one would be the next hardening step.

**Numbers are grounded, prose is not.** Every figure comes from a result set, and the eval checks
that. The sentence *around* the figure is the model's, and it can misattribute causation —
"Electronics fell because of supply issues" when the data shows only that Electronics fell. Read
the caveats, and read the SQL.

**Investigation depth is not guaranteed.** The agent usually decomposes properly, but on some
questions it stops at the first layer and reports a total. The eval measures this rather than
assuming it. A shallow answer is visible in the step timeline.

**Type coercion is heuristic.** A column is numeric if 90% of its values parse. A column named
like a date is a date if 60% parse. These thresholds are tuned against messy real-world exports
and will be wrong for some file. Every conversion failure is reported in the ingestion panel with
examples, so a wrong guess is visible rather than silent — but it is still a guess, and dropped
values become nulls.

**Results are capped.** Queries return at most 5,000 rows and the model sees the first 40. Fine
for aggregates, which is what analysis questions produce; wrong if you want a full extract.

**Sampling and grain are unchecked.** The system trusts that the file is what you say it is. If
your export accidentally contains only one region, the profile reports that faithfully and the
agent analyses it faithfully.

**No concurrency story.** DuckDB runs through a single process-wide connection with a lock and a
small worker pool. It is fine for one person on a laptop and would need connection-per-request
plus a real queue before more.

**Costs and latency are real.** An investigation runs 5–10 Gemini calls. Expect 30–90 seconds.

## Not built, on purpose

Documented as roadmap, deliberately out of scope for this version:

| item                    | why it was left out                                                    |
| ----------------------- | ---------------------------------------------------------------------- |
| multi-file upload       | needs declared joins with cardinality validation, not inference — ADR 0004 |
| relationship inference  | guessing join keys produces confidently wrong numbers                   |
| SSE streaming           | polling is adequate for a 30–90s task and much simpler to reason about  |
| numeric verifier        | a second pass re-checking every stated number against evidence          |
| authentication          | single-user local tool for now                                          |
| analysis history        | analyses are stored and the API lists them; there is no UI for it       |
| export                  | no PDF or notebook output                                               |
| cancellation            | a running analysis cannot be stopped, only bounded                      |

The next thing worth building is the numeric verifier: the eval harness already implements the
check offline, and promoting it to a request-time pass would close the gap between "grounded by
construction" and "grounded and verified".

## Repository

```
backend/          FastAPI, ingestion, profiling, guard, agent, MCP, tests, eval
frontend/         React + Vite + TypeScript + Plotly
scripts/          sample data generator
sample_data/      generated CSV, XLSX and ground truth
docs/             architecture and four ADRs
.env.example      copy to .env
```
