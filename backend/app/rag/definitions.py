from __future__ import annotations

import math
import re
from datetime import datetime, timezone

from app.agent.llm import LlmClient
from app.db.mongo import Repository

TOP_K = 4
STOPWORDS = {
    "the", "was", "were", "what", "which", "how", "why", "did", "does", "and", "for",
    "our", "last", "this", "that", "with", "from", "are", "has", "have", "per", "month",
    "week", "year", "please", "show", "give",
}
MIN_SCORE = 0.25


def _text_for_embedding(term: str, definition: str) -> str:
    return f"{term}: {definition}"


def _cosine(a: list[float], b: list[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    norm_a = math.sqrt(sum(x * x for x in a))
    norm_b = math.sqrt(sum(y * y for y in b))
    if not norm_a or not norm_b:
        return 0.0
    return dot / (norm_a * norm_b)


def _keyword_score(question: str, doc: dict) -> float:
    """Overlap measured against the term, not the whole definition: a long definition
    should not dilute a direct hit on the word the question actually used."""
    words = set(re.findall(r"[a-z]{3,}", question.lower())) - STOPWORDS
    term_words = set(re.findall(r"[a-z]{3,}", doc["term"].lower()))
    body_words = set(re.findall(r"[a-z]{3,}", doc["definition"].lower()))
    if not words or not term_words:
        return 0.0
    term_hit = len(words & term_words) / len(term_words)
    body_hit = len(words & body_words) / len(words)
    return max(term_hit, body_hit * 0.5)


async def save_definition(
    repo: Repository, term: str, definition: str, llm: LlmClient | None
) -> dict:
    embedding: list[float] = []
    if llm is not None:
        try:
            embedding = (await llm.embed([_text_for_embedding(term, definition)]))[0]
        except Exception:
            embedding = []
    doc = {
        "term": term.strip(),
        "definition": definition.strip(),
        "embedding": embedding,
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }
    await repo.upsert_definition(doc)
    return {k: v for k, v in doc.items() if k != "embedding"}


async def retrieve(
    repo: Repository, question: str, llm: LlmClient | None, top_k: int = TOP_K
) -> list[dict]:
    """Embedding similarity when embeddings exist, keyword overlap when they do not."""
    docs = await repo.list_definitions()
    if not docs:
        return []

    query_embedding: list[float] = []
    if llm is not None and any(doc.get("embedding") for doc in docs):
        try:
            query_embedding = (await llm.embed([question]))[0]
        except Exception:
            query_embedding = []

    scored = []
    for doc in docs:
        if query_embedding and doc.get("embedding"):
            score = _cosine(query_embedding, doc["embedding"])
        else:
            score = _keyword_score(question, doc)
        scored.append((score, doc))

    scored.sort(key=lambda pair: pair[0], reverse=True)
    selected = [
        {"term": doc["term"], "definition": doc["definition"], "score": round(score, 4)}
        for score, doc in scored[:top_k]
        if score >= MIN_SCORE
    ]
    return selected


DEFAULT_DEFINITIONS = [
    ("revenue", "Revenue is sum(amount) over rows where status = 'completed'. Cancelled and refunded orders are excluded."),
    ("active customer", "A customer with at least one completed order in the trailing 90 days."),
    ("average order value", "Revenue divided by the number of completed orders over the same period."),
    ("churned region", "A region whose completed revenue fell by more than 25% against the previous month."),
]


async def seed_defaults(repo: Repository, llm: LlmClient | None) -> list[dict]:
    existing = {doc["term"] for doc in await repo.list_definitions()}
    created = []
    for term, definition in DEFAULT_DEFINITIONS:
        if term not in existing:
            created.append(await save_definition(repo, term, definition, llm))
    return created
