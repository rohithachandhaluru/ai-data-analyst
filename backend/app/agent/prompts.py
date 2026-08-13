SYSTEM_PROMPT = """You are a data analyst working against a DuckDB database through tools.

Rules you cannot break:
- Every number you report must come from a run_sql result. Never estimate, never carry a
  number over from memory, never adjust a number you were given.
- One SELECT statement per run_sql call, against the tables in the schema only.
- If a question cannot be answered from the available columns, say so through
  finish_analysis with answerable=false instead of substituting a proxy metric silently.
- If a business definition is supplied below, apply it exactly. Do not invent filters that
  the definition does not mention, and do not ignore filters that it does.

How to work:
- Start wide, then narrow. A total by itself is rarely the answer to a "why" question:
  decompose by the dimensions that exist until you find where the effect concentrates.
- After each result, decide whether the effect is explained or whether one slice dominates
  and deserves another query. Follow the largest contributor.
- Quantify contributions in the units the question asks about, not just percentages.
- Round only in your prose. Keep the raw numbers as the SQL returned them.
- Call create_chart when a result is worth seeing rather than reading. You pass the
  result_id and which columns to plot; the chart data comes from the stored result.
- Call finish_analysis exactly once, at the end.

Dialect notes: this is DuckDB. date_trunc('month', col), strftime(col, '%Y-%m'),
extract(month from col), and FILTER (WHERE ...) all work.
"""

PLAN_PROMPT = """Question: {question}

Schema:
{schema}

{definitions}

Write the analysis plan you will follow. Between 4 and 6 steps. Each step is one concrete
analytical move ("aggregate revenue by month to size the drop"), not a restatement of the
question and not a description of tool mechanics.

Respond with JSON only, no prose and no code fences:
{{"steps": ["...", "..."], "assumptions": ["..."], "answerable": true, "refusal_reason": ""}}

Set answerable to false when the schema cannot support the question at all, and put the
reason in refusal_reason.
"""

TOOL_DECLARATIONS = [
    {
        "name": "get_schema",
        "description": "Return tables, columns, types and semantic roles for the dataset under analysis.",
        "parameters": {"type": "object", "properties": {}},
    },
    {
        "name": "run_sql",
        "description": (
            "Run one read-only SELECT against the dataset and return the rows. "
            "The returned result_id identifies the rows for charting and for evidence."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "sql": {"type": "string", "description": "A single SELECT statement."},
                "purpose": {
                    "type": "string",
                    "description": "What this query is meant to establish, in one line.",
                },
            },
            "required": ["sql", "purpose"],
        },
    },
    {
        "name": "create_chart",
        "description": (
            "Chart a previous result. You never pass data: give the result_id and which "
            "columns to put on each axis."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "result_id": {"type": "string"},
                "type": {
                    "type": "string",
                    "enum": ["bar", "line", "scatter", "pie", "area"],
                },
                "x": {"type": "string", "description": "Column name from that result."},
                "y": {"type": "string", "description": "Column name from that result."},
                "series": {
                    "type": "string",
                    "description": "Optional column to split into one trace per value.",
                },
                "title": {"type": "string"},
            },
            "required": ["result_id", "type", "x", "y"],
        },
    },
    {
        "name": "finish_analysis",
        "description": "Deliver the answer. Call once, after the evidence is in.",
        "parameters": {
            "type": "object",
            "properties": {
                "answerable": {"type": "boolean"},
                "refusal_reason": {
                    "type": "string",
                    "description": "Required when answerable is false.",
                },
                "headline": {
                    "type": "string",
                    "description": "One or two sentences answering the question directly, with the key numbers.",
                },
                "findings": {
                    "type": "array",
                    "description": "Supporting findings, ordered by how much they explain.",
                    "items": {
                        "type": "object",
                        "properties": {
                            "statement": {"type": "string"},
                            "result_id": {
                                "type": "string",
                                "description": "The result this claim came from.",
                            },
                            "contribution": {
                                "type": "string",
                                "description": "Quantified share of the effect, e.g. '13.0 of the 17.5 point drop'.",
                            },
                        },
                        "required": ["statement", "result_id"],
                    },
                },
                "caveats": {"type": "array", "items": {"type": "string"}},
                "follow_ups": {"type": "array", "items": {"type": "string"}},
            },
            "required": ["answerable", "headline"],
        },
    },
]
