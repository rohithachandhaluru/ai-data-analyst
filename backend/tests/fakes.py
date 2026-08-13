import json
from typing import Callable

from app.agent.llm import LlmReply, ToolCall


def plan_reply(steps: list[str], answerable: bool = True, reason: str = "") -> LlmReply:
    return LlmReply(
        text=json.dumps(
            {
                "steps": steps,
                "assumptions": [],
                "answerable": answerable,
                "refusal_reason": reason,
            }
        ),
        tokens_used=120,
    )


def call(name: str, **args) -> LlmReply:
    return LlmReply(
        tool_calls=[ToolCall(name=name, args=args)],
        tokens_used=90,
        raw_parts=[{"functionCall": {"name": name, "args": args}}],
    )


class FakeLlm:
    """Replays a script of replies. A callable entry receives the conversation so far."""

    def __init__(self, script: list, repeat_last: bool = False):
        self.script = list(script)
        self.repeat_last = repeat_last
        self.calls: list[list[dict]] = []
        self.embed_calls: list[list[str]] = []

    async def generate(self, contents, system_instruction, tools=None, temperature=0.1) -> LlmReply:
        self.calls.append(contents)
        if not self.script:
            raise AssertionError("FakeLlm ran out of scripted replies")
        entry = self.script[0] if (self.repeat_last and len(self.script) == 1) else self.script.pop(0)
        if isinstance(entry, Callable):
            return entry(contents)
        return entry

    async def embed(self, texts: list[str]) -> list[list[float]]:
        self.embed_calls.append(texts)
        return [[float(len(text)), 1.0, 0.5] for text in texts]


def last_tool_responses(contents: list[dict]) -> list[dict]:
    for message in reversed(contents):
        parts = message.get("parts", [])
        responses = [part["functionResponse"]["response"] for part in parts if "functionResponse" in part]
        if responses:
            return responses
    return []
