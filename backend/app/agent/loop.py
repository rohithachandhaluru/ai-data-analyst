from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Awaitable, Callable

from app.agent.llm import LlmClient, LlmError, json_from_text
from app.agent.prompts import PLAN_PROMPT, SYSTEM_PROMPT, TOOL_DECLARATIONS
from app.agent.tools import DatasetContext, ToolError, Toolbox
from app.config import get_settings

StepSink = Callable[[dict], Awaitable[None]]


@dataclass
class AgentBounds:
    max_steps: int
    time_limit: float
    token_budget: int
    max_sql_retries: int


@dataclass
class AgentOutcome:
    status: str
    plan: dict = field(default_factory=dict)
    result: dict = field(default_factory=dict)
    steps: list[dict] = field(default_factory=list)
    evidence: list[dict] = field(default_factory=list)
    charts: list[dict] = field(default_factory=list)
    definitions: list[dict] = field(default_factory=list)
    tokens_used: int = 0
    error: str | None = None
    stop_reason: str | None = None


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _definitions_block(definitions: list[dict]) -> str:
    if not definitions:
        return "No business definitions apply to this question."
    lines = ["Business definitions that apply (use them exactly):"]
    lines += [f"- {d['term']}: {d['definition']}" for d in definitions]
    return "\n".join(lines)


class AnalysisAgent:
    def __init__(
        self,
        llm: LlmClient,
        context: DatasetContext,
        definitions: list[dict] | None = None,
        bounds: AgentBounds | None = None,
        on_step: StepSink | None = None,
        max_rows: int | None = None,
    ):
        settings = get_settings()
        self.llm = llm
        self.context = context
        self.definitions = definitions or []
        self.bounds = bounds or AgentBounds(
            max_steps=settings.agent_max_steps,
            time_limit=settings.agent_time_limit_seconds,
            token_budget=settings.agent_token_budget,
            max_sql_retries=settings.sql_max_retries,
        )
        self.on_step = on_step
        self.tools = Toolbox(context, max_rows or settings.sql_max_rows)
        self.tokens_used = 0
        self.steps: list[dict] = []

    async def _record(self, step: dict) -> None:
        step["index"] = len(self.steps) + 1
        step["at"] = _now()
        self.steps.append(step)
        if self.on_step:
            await self.on_step(step)

    async def plan(self, question: str) -> dict:
        prompt = PLAN_PROMPT.format(
            question=question,
            schema=self.tools.schema_text(),
            definitions=_definitions_block(self.definitions),
        )
        reply = await self.llm.generate(
            contents=[{"role": "user", "parts": [{"text": prompt}]}],
            system_instruction=SYSTEM_PROMPT,
            temperature=0.2,
        )
        self.tokens_used += reply.tokens_used
        try:
            plan = json_from_text(reply.text)
        except (json.JSONDecodeError, ValueError):
            plan = {"steps": [line for line in reply.text.splitlines() if line.strip()][:6]}
        plan.setdefault("steps", [])
        plan.setdefault("assumptions", [])
        plan.setdefault("answerable", True)
        plan.setdefault("refusal_reason", "")
        return plan

    async def _forced_finish(self, question: str, stop_reason: str | None) -> dict | None:
        """One last call when a bound is hit: conclude from the evidence already gathered.

        Sent as a fresh, compact conversation rather than the accumulated history, since the
        history is usually what exhausted the budget in the first place.
        """
        if not self.tools.results:
            return None

        prompt = (
            f"Question: {question}\n\n"
            f"The analysis stopped early: {stop_reason}. No further queries are possible.\n\n"
            f"Evidence gathered so far:\n{_evidence_digest(self.tools.results)}\n\n"
            "Call finish_analysis now with the strongest conclusion these results support. "
            "State only what the rows show, cite each finding to its result_id, and record what "
            "remains unresolved in caveats and follow_ups. Do not invent numbers to fill gaps."
        )
        try:
            reply = await self.llm.generate(
                contents=[{"role": "user", "parts": [{"text": prompt}]}],
                system_instruction=SYSTEM_PROMPT,
                tools=TOOL_DECLARATIONS,
            )
        except LlmError:
            return None

        self.tokens_used += reply.tokens_used
        for call in reply.tool_calls:
            if call.name == "finish_analysis":
                result = _normalize_result(call.args, self.tools)
                result["caveats"] = [
                    f"The analysis stopped early ({stop_reason}); this conclusion rests on the "
                    f"{len(self.tools.results)} query result(s) gathered before that point.",
                    *result["caveats"],
                ]
                return result

        if reply.text.strip():
            return {
                "answerable": True,
                "refusal_reason": "",
                "headline": reply.text.strip(),
                "findings": [],
                "caveats": [f"The analysis stopped early ({stop_reason})."],
                "follow_ups": [],
            }
        return None

    async def run(self, question: str) -> AgentOutcome:
        started = time.monotonic()
        outcome = AgentOutcome(status="running", definitions=self.definitions)

        try:
            plan = await self.plan(question)
        except LlmError as err:
            return AgentOutcome(
                status="failed",
                error=str(err),
                stop_reason="the model was unreachable before the analysis started",
                result={
                    "answerable": True,
                    "refusal_reason": "",
                    "headline": "The analysis could not start: the model was unreachable, so no "
                    "query was run and there is nothing to report.",
                    "findings": [],
                    "caveats": [str(err)],
                    "follow_ups": [],
                },
            )

        outcome.plan = plan
        await self._record({"kind": "plan", "plan": plan})

        if plan.get("answerable") is False and plan.get("refusal_reason"):
            outcome.status = "refused"
            outcome.result = {
                "answerable": False,
                "refusal_reason": plan["refusal_reason"],
                "headline": plan["refusal_reason"],
                "findings": [],
                "caveats": [],
                "follow_ups": [],
            }
            outcome.steps = self.steps
            return outcome

        contents: list[dict] = [
            {
                "role": "user",
                "parts": [
                    {
                        "text": (
                            f"Question: {question}\n\n"
                            f"Schema:\n{self.tools.schema_text()}\n\n"
                            f"{_definitions_block(self.definitions)}\n\n"
                            f"Plan you committed to:\n"
                            + "\n".join(f"{i + 1}. {s}" for i, s in enumerate(plan['steps']))
                            + "\n\nWork the plan with the tools. Call finish_analysis when the "
                            "evidence supports an answer."
                        )
                    }
                ],
            }
        ]

        consecutive_sql_failures = 0
        stop_reason = None

        for _ in range(self.bounds.max_steps):
            if time.monotonic() - started > self.bounds.time_limit:
                stop_reason = "time limit reached"
                break
            if self.tokens_used > self.bounds.token_budget:
                stop_reason = "token budget reached"
                break

            try:
                reply = await self.llm.generate(
                    contents=contents,
                    system_instruction=SYSTEM_PROMPT,
                    tools=TOOL_DECLARATIONS,
                )
            except LlmError as err:
                outcome.error = str(err)
                stop_reason = f"the model became unavailable ({err})"
                await self._record({"kind": "tool_error", "tool": "llm", "error": str(err)})
                break

            self.tokens_used += reply.tokens_used

            if not reply.tool_calls:
                if reply.text.strip():
                    await self._record({"kind": "note", "text": reply.text.strip()})
                contents.append({"role": "model", "parts": reply.raw_parts or [{"text": reply.text}]})
                contents.append(
                    {
                        "role": "user",
                        "parts": [
                            {
                                "text": "Continue using tools. Call finish_analysis if you already "
                                "have the evidence."
                            }
                        ],
                    }
                )
                continue

            contents.append({"role": "model", "parts": reply.raw_parts})
            responses = []
            finished: dict | None = None

            for call in reply.tool_calls:
                if call.name == "finish_analysis":
                    finished = call.args
                    break
                try:
                    payload = await self.tools.dispatch(call.name, call.args)
                    if call.name == "run_sql":
                        consecutive_sql_failures = 0
                        await self._record(
                            {
                                "kind": "sql",
                                "purpose": call.args.get("purpose", ""),
                                "sql": call.args.get("sql", ""),
                                "result_id": payload["result_id"],
                                "row_count": payload["row_count"],
                                "columns": payload["columns"],
                            }
                        )
                    elif call.name == "create_chart":
                        await self._record(
                            {"kind": "chart", "chart_id": payload["chart_id"], **call.args}
                        )
                    else:
                        await self._record({"kind": "schema"})
                    responses.append(_tool_response(call.name, payload))
                except ToolError as err:
                    if call.name == "run_sql":
                        consecutive_sql_failures += 1
                        await self._record(
                            {
                                "kind": "sql_error",
                                "sql": call.args.get("sql", ""),
                                "error": str(err),
                                "attempt": consecutive_sql_failures,
                            }
                        )
                        if consecutive_sql_failures > self.bounds.max_sql_retries:
                            responses.append(
                                _tool_response(
                                    call.name,
                                    {
                                        "error": str(err),
                                        "note": "Retry budget for this query is spent. Change "
                                        "approach or finish with what you have.",
                                    },
                                )
                            )
                            continue
                    else:
                        await self._record(
                            {"kind": "tool_error", "tool": call.name, "error": str(err)}
                        )
                    responses.append(_tool_response(call.name, {"error": str(err)}))

            if finished is not None:
                outcome.status = "refused" if finished.get("answerable") is False else "complete"
                outcome.result = _normalize_result(finished, self.tools)
                await self._record({"kind": "finish", "result": outcome.result})
                break

            contents.append({"role": "user", "parts": responses})
        else:
            stop_reason = "step limit reached"

        if outcome.status == "running":
            outcome.stop_reason = stop_reason or outcome.error
            forced = await self._forced_finish(question, outcome.stop_reason)
            if forced:
                outcome.status = "complete"
                outcome.result = forced
                await self._record({"kind": "finish", "result": forced, "forced": True})
            elif outcome.error:
                outcome.status = "failed"
                outcome.result = outcome.result or _partial_result(self.tools, outcome.stop_reason)
            else:
                outcome.status = "incomplete"
                outcome.result = _partial_result(self.tools, stop_reason)

        outcome.stop_reason = outcome.stop_reason or stop_reason
        outcome.steps = self.steps
        outcome.evidence = self.tools.evidence()
        outcome.charts = self.tools.charts
        outcome.tokens_used = self.tokens_used
        return outcome


def _evidence_digest(results: dict[str, dict], row_limit: int = 15) -> str:
    blocks = []
    for stored in results.values():
        rows = json.dumps(stored["rows"][:row_limit], default=str)
        more = "" if stored["row_count"] <= row_limit else f" (of {stored['row_count']} rows)"
        blocks.append(
            f"{stored['result_id']} — {stored['purpose'] or 'query'}\n"
            f"{stored['sql']}\n"
            f"columns: {', '.join(stored['columns'])}\n"
            f"rows{more}: {rows}"
        )
    return "\n\n".join(blocks)


def _tool_response(name: str, payload: dict[str, Any]) -> dict:
    return {"functionResponse": {"name": name, "response": payload}}


def _normalize_result(args: dict, tools: Toolbox) -> dict:
    findings = []
    for item in args.get("findings") or []:
        result_id = item.get("result_id") or ""
        findings.append(
            {
                "statement": item.get("statement", ""),
                "result_id": result_id if result_id in tools.results else None,
                "contribution": item.get("contribution", ""),
            }
        )
    return {
        "answerable": bool(args.get("answerable", True)),
        "refusal_reason": args.get("refusal_reason", ""),
        "headline": args.get("headline", ""),
        "findings": findings,
        "caveats": list(args.get("caveats") or []),
        "follow_ups": list(args.get("follow_ups") or []),
    }


def _partial_result(tools: Toolbox, stop_reason: str | None) -> dict:
    count = len(tools.results)
    if count:
        headline = (
            f"No conclusion was reached ({stop_reason or 'unknown reason'}), but "
            f"{count} query result{'' if count == 1 else 's'} did come back. "
            "They are listed below as evidence and every number in them is from DuckDB."
        )
    else:
        headline = (
            f"The analysis stopped before running any query ({stop_reason or 'unknown reason'}), "
            "so there is nothing to report."
        )
    return {
        "answerable": True,
        "refusal_reason": "",
        "headline": headline,
        "findings": [],
        "caveats": ["This run did not reach a conclusion, so nothing here is a finding."],
        "follow_ups": ["Ask the question again once the model is reachable."],
    }