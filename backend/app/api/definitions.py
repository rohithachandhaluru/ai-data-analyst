from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException

from app.agent.llm import GeminiClient, LlmError
from app.api.schemas import DefinitionRequest
from app.db.mongo import Repository, get_repository
from app.rag.definitions import save_definition, seed_defaults

router = APIRouter(prefix="/api/definitions", tags=["definitions"])


def _llm_or_none():
    try:
        return GeminiClient()
    except LlmError:
        return None


@router.get("")
async def list_definitions(repo: Repository = Depends(get_repository)):
    return [
        {"term": doc["term"], "definition": doc["definition"], "embedded": bool(doc.get("embedding"))}
        for doc in await repo.list_definitions()
    ]


@router.post("", status_code=201)
async def create_definition(
    request: DefinitionRequest, repo: Repository = Depends(get_repository)
):
    return await save_definition(repo, request.term, request.definition, _llm_or_none())


@router.post("/seed")
async def seed(repo: Repository = Depends(get_repository)):
    created = await seed_defaults(repo, _llm_or_none())
    return {"created": [doc["term"] for doc in created]}


@router.delete("/{term}", status_code=204)
async def delete_definition(term: str, repo: Repository = Depends(get_repository)):
    existing = {doc["term"] for doc in await repo.list_definitions()}
    if term not in existing:
        raise HTTPException(404, "No definition with that term.")
    await repo.delete_definition(term)
