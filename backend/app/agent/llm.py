from __future__ import annotations

import asyncio
import json
import random
from dataclasses import dataclass, field
from typing import Any, Protocol

import httpx

from app.config import get_settings


class LlmError(Exception):
    pass


@dataclass
class ToolCall:
    name: str
    args: dict[str, Any]


@dataclass
class LlmReply:
    text: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)
    tokens_used: int = 0
    raw_parts: list[dict] = field(default_factory=list)


class LlmClient(Protocol):
    async def generate(
        self,
        contents: list[dict],
        system_instruction: str,
        tools: list[dict] | None = None,
        temperature: float = 0.1,
    ) -> LlmReply: ...

    async def embed(self, texts: list[str]) -> list[list[float]]: ...


RETRYABLE_STATUS = {408, 429, 500, 502, 503, 504}
MAX_ATTEMPTS = 5
BASE_BACKOFF = 2.0


class GeminiClient:
    def __init__(self, api_key: str | None = None, model: str | None = None):
        settings = get_settings()
        self.api_key = api_key or settings.gemini_api_key
        self.model = model or settings.gemini_model
        self.embedding_model = settings.gemini_embedding_model
        self.base_url = settings.gemini_base_url.rstrip("/")
        if not self.api_key:
            raise LlmError("GEMINI_API_KEY is not set. Copy .env.example to .env and fill it in.")

    async def _post(self, path: str, payload: dict, timeout: float = 120.0) -> dict:
        """Retries overload and rate-limit responses, which Gemini returns often enough that a
        single one should not end an analysis. Backoff is exponential with jitter."""
        url = f"{self.base_url}/{path}"
        headers = {"x-goog-api-key": self.api_key, "Content-Type": "application/json"}
        last_error = ""

        for attempt in range(MAX_ATTEMPTS):
            try:
                async with httpx.AsyncClient(timeout=timeout) as client:
                    response = await client.post(url, headers=headers, json=payload)
            except (httpx.TimeoutException, httpx.TransportError) as err:
                last_error = f"network error: {err}"
            else:
                if response.status_code < 400:
                    return response.json()
                last_error = f"Gemini returned {response.status_code}: {response.text[:400]}"
                if response.status_code not in RETRYABLE_STATUS:
                    raise LlmError(last_error)

            if attempt < MAX_ATTEMPTS - 1:
                delay = BASE_BACKOFF * (2**attempt) + random.uniform(0, 1)
                await asyncio.sleep(delay)

        raise LlmError(f"{last_error} (gave up after {MAX_ATTEMPTS} attempts)")

    async def generate(
        self,
        contents: list[dict],
        system_instruction: str,
        tools: list[dict] | None = None,
        temperature: float = 0.1,
    ) -> LlmReply:
        payload: dict[str, Any] = {
            "contents": contents,
            "systemInstruction": {"parts": [{"text": system_instruction}]},
            "generationConfig": {"temperature": temperature},
        }
        if tools:
            payload["tools"] = [{"functionDeclarations": tools}]
            payload["toolConfig"] = {"functionCallingConfig": {"mode": "AUTO"}}

        data = await self._post(f"models/{self.model}:generateContent", payload)
        candidates = data.get("candidates") or []
        if not candidates:
            feedback = data.get("promptFeedback", {})
            raise LlmError(f"Gemini returned no candidates: {json.dumps(feedback)[:300]}")

        parts = candidates[0].get("content", {}).get("parts", []) or []
        text = "".join(part.get("text", "") for part in parts)
        calls = [
            ToolCall(name=part["functionCall"]["name"], args=part["functionCall"].get("args") or {})
            for part in parts
            if "functionCall" in part
        ]
        tokens = (data.get("usageMetadata") or {}).get("totalTokenCount", 0)
        return LlmReply(text=text, tool_calls=calls, tokens_used=tokens, raw_parts=parts)

    async def embed(self, texts: list[str]) -> list[list[float]]:
        requests = [
            {
                "model": f"models/{self.embedding_model}",
                "content": {"parts": [{"text": text}]},
            }
            for text in texts
        ]
        data = await self._post(
            f"models/{self.embedding_model}:batchEmbedContents", {"requests": requests}
        )
        return [item["values"] for item in data.get("embeddings", [])]


def json_from_text(text: str) -> Any:
    """Gemini often wraps JSON in fences even when told not to."""
    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = cleaned.split("```")[1]
        if cleaned.lstrip().startswith("json"):
            cleaned = cleaned.lstrip()[4:]
    cleaned = cleaned.strip()
    start = min((i for i in (cleaned.find("{"), cleaned.find("[")) if i >= 0), default=-1)
    if start > 0:
        cleaned = cleaned[start:]
    return json.loads(cleaned)