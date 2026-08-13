from __future__ import annotations

import asyncio
import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException

from app.agent.llm import GeminiClient, LlmClient, LlmError
from app.agent.loop import AnalysisAgent
from app.agent.tools import DatasetContext
from app.api.schemas import AnalysisCreated, AnalysisRequest
from app.db.mongo import Repository, get_repository
from app.rag.definitions import retrieve

router = APIRouter(prefix="/api/analyses", tags=["analyses"])

_llm_factory = GeminiClient


def set_llm_factory(factory) -> None:
    """Tests and the eval harness swap the client here."""
    global _llm_factory
    _llm_factory = factory


@router.post("", response_model=AnalysisCreated, status_code=202)
async def create_analysis(
    request: AnalysisRequest, repo: Repository = Depends(get_repository)
):
    dataset = await repo.get_dataset(request.dataset_id)
    if not dataset:
        raise HTTPException(404, "No dataset with that id.")
    if dataset.get("status") != "ready":
        raise HTTPException(409, f"The dataset is not ready (status: {dataset.get('status')}).")

    analysis_id = uuid.uuid4().hex
    await repo.insert_analysis(
        {
            "analysis_id": analysis_id,
            "dataset_id": request.dataset_id,
            "question": request.question,
            "status": "queued",
            "created_at": datetime.now(timezone.utc).isoformat(),
            "steps": [],
            "plan": None,
            "result": None,
            "evidence": [],
            "charts": [],
        }
    )
    asyncio.create_task(run_analysis(repo, analysis_id, request.dataset_id, request.question))
    return AnalysisCreated(analysis_id=analysis_id, status="queued")


@router.get("/{analysis_id}")
async def get_analysis(analysis_id: str, repo: Repository = Depends(get_repository)):
    doc = await repo.get_analysis(analysis_id)
    if not doc:
        raise HTTPException(404, "No analysis with that id.")
    return doc


@router.get("")
async def list_analyses(dataset_id: str, repo: Repository = Depends(get_repository)):
    return await repo.list_analyses(dataset_id)


async def build_context(repo: Repository, dataset_id: str) -> DatasetContext:
    dataset = await repo.get_dataset(dataset_id)
    profile = await repo.get_profile(dataset_id)
    if not dataset or not profile:
        raise LlmError("Dataset or profile is missing.")
    table = dataset["table"]
    columns = [column["name"] for column in profile["columns"]]
    return DatasetContext(
        dataset_id=dataset_id,
        table=table,
        schema={table: columns},
        profile=profile,
        column_map=(dataset.get("ingestion") or {}).get("column_map", {}),
    )


async def run_analysis(
    repo: Repository,
    analysis_id: str,
    dataset_id: str,
    question: str,
    llm: LlmClient | None = None,
) -> None:
    await repo.update_analysis(analysis_id, {"status": "running"})
    try:
        client = llm or _llm_factory()
        context = await build_context(repo, dataset_id)
        definitions = await retrieve(repo, question, client)
    except Exception as err:
        await repo.update_analysis(
            analysis_id,
            {"status": "failed", "error": str(err), "finished_at": _now()},
        )
        return

    async def sink(step: dict) -> None:
        await repo.push_analysis_step(analysis_id, step)
        if step["kind"] == "plan":
            await repo.update_analysis(analysis_id, {"plan": step["plan"]})

    agent = AnalysisAgent(client, context, definitions=definitions, on_step=sink)
    try:
        outcome = await agent.run(question)
    except Exception as err:
        await repo.update_analysis(
            analysis_id, {"status": "failed", "error": str(err), "finished_at": _now()}
        )
        return

    await repo.update_analysis(
        analysis_id,
        {
            "status": outcome.status,
            "plan": outcome.plan,
            "result": outcome.result,
            "evidence": outcome.evidence,
            "charts": outcome.charts,
            "definitions": outcome.definitions,
            "tokens_used": outcome.tokens_used,
            "stop_reason": outcome.stop_reason,
            "error": outcome.error,
            "finished_at": _now(),
        },
    )


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()
