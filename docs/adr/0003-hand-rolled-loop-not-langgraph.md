# ADR 0003 — A hand-rolled tool loop instead of LangGraph

Status: accepted

## Context

The agent does one thing: plan, then repeat {call tools, read results, decide} until it finishes
or hits a bound. There is no branching topology, no parallel fan-out, no multi-agent handoff, no
human-in-the-loop interrupt, no checkpoint-and-resume. It is a `for` loop with an early exit.

An orchestration framework would supply graph construction, state channels, checkpointers and a
streaming abstraction, none of which this control flow needs.

## Decision

Write the loop. It is about 150 lines in `agent/loop.py`.

The deciding argument is that every bound in this system is a bound on the loop, and the loop is
where we need to see them. Step count, wall clock and token budget are three lines at the top of
the iteration. The SQL retry counter has to be per-consecutive-failure and has to change what the
model is told when it is exhausted — the message becomes "your retry budget is spent, change
approach or finish" — which is loop-local state feeding back into prompt content. In a framework
that is a custom node with custom state; here it is a variable.

Second: progress reporting. Steps are pushed to MongoDB as they occur, through one injected async
callback. That callback is also what the tests use to assert the exact step sequence, and what the
eval harness reads to measure investigation depth. A framework's streaming abstraction would sit
between us and that, and would have to be adapted to our document shape anyway.

Third: debuggability. When an analysis goes wrong the question is always "what did the model see
and what did it send back". With a plain loop that is one place to add a print. The stack trace
points at our code.

Fourth: dependencies. Gemini function calling is reached over REST with `httpx`. There is no SDK
in the dependency tree whose breaking change can strand us, and no framework version pinned
against that SDK.

## Consequences

We own retries, tool dispatch, message-history assembly and the Gemini part-format quirks —
`functionCall` in, `functionResponse` out, model turns echoed back verbatim. That is real code we
maintain, and it is covered by twelve loop tests using a scripted fake client, which run in about
a second with no key and no network.

If the shape changes — parallel branch exploration, a second agent reviewing the first, resumable
long-running sessions — this decision should be revisited. The threshold is a real topology, not
a longer loop.
