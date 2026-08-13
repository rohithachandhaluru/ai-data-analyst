# ADR 0002 — The model never produces a number

Status: accepted

## Context

A language model asked for revenue will answer. Given a table it has partly seen, it will produce
a figure with the right magnitude and the wrong digits, phrased with the same confidence as a
correct one. Nothing downstream can tell the two apart. For a tool whose entire output is
numbers, a plausible wrong number is the failure mode that destroys trust, and it is invisible
precisely when it matters.

The risk is not only outright invention. It also appears as arithmetic the model does in its
head ("revenue fell from 760,652 to 640,791, so about 14%" — it is 15.8%), as a value carried
between turns and subtly altered, and as chart data assembled from what the model remembers of a
result set.

## Decision

Numbers only ever travel one way: DuckDB → stored result set → user interface. The model is
never on that path.

Concretely:

- Every reported figure traces to a `run_sql` result stored under a `result_id`. The interface
  renders the SQL and the returned rows beneath each claim, one click away.
- `create_chart(result_id, type, x, y, series)` takes no data. It names a stored result and the
  columns to encode. The backend reads the rows and builds the Plotly spec. There is no way to
  express "plot these values" in the tool schema.
- `finish_analysis` findings carry a `result_id`. On the way into storage, a citation that does
  not match a produced result is replaced with `null`, and the interface labels it "no result set
  attached to this claim" rather than hiding it.
- The system prompt forbids estimating, adjusting a returned value, or recalling one, and
  requires refusal over substituting a proxy metric.
- The evaluation harness extracts every number from the prose and checks it against the numbers
  in the evidence, allowing differences and percentage changes derived from retrieved pairs. An
  unexplained number is scored as a hallucination, per question.

The model keeps the work it is good at: deciding which decomposition is worth running, reading a
result and choosing where to look next, and writing the sentence that explains it.

## Consequences

Anything requiring arithmetic across two result sets has to be written as SQL, which is more
round trips and a slower answer than letting the model subtract two numbers. That cost buys the
property that makes the tool usable: no claim exists without a receipt.

The interface must always show evidence, so it cannot be a chat transcript. That constraint
shaped the whole result view.
