from __future__ import annotations

import asyncio
import shutil
import uuid
from datetime import datetime, timezone
from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile

from app.api.schemas import DatasetCreated, DatasetSummary
from app.config import get_settings
from app.db.mongo import Repository, get_repository
from app.ingest.pipeline import process_dataset, table_name_for

router = APIRouter(prefix="/api/datasets", tags=["datasets"])
ALLOWED_SUFFIXES = {".csv", ".xls", ".xlsx"}


@router.post("", response_model=DatasetCreated, status_code=202)
async def upload_dataset(
    file: UploadFile = File(...),
    sheet: str | None = Form(default=None),
    repo: Repository = Depends(get_repository),
):
    settings = get_settings()
    filename = file.filename or "upload"
    suffix = Path(filename).suffix.lower()
    if suffix not in ALLOWED_SUFFIXES:
        raise HTTPException(400, f"Unsupported file type '{suffix or 'unknown'}'. Upload CSV, XLS or XLSX.")

    dataset_id = uuid.uuid4().hex
    target = Path(settings.upload_dir) / f"{dataset_id}{suffix}"
    size = 0
    limit = settings.max_upload_mb * 1024 * 1024
    with target.open("wb") as handle:
        while chunk := await file.read(1024 * 1024):
            size += len(chunk)
            if size > limit:
                handle.close()
                target.unlink(missing_ok=True)
                raise HTTPException(413, f"File exceeds the {settings.max_upload_mb} MB limit.")
            handle.write(chunk)
    if size == 0:
        target.unlink(missing_ok=True)
        raise HTTPException(400, "The uploaded file is empty.")

    table = table_name_for(dataset_id, filename)
    await repo.insert_dataset(
        {
            "dataset_id": dataset_id,
            "filename": filename,
            "path": str(target),
            "table": table,
            "sheet": sheet,
            "size_bytes": size,
            "status": "uploaded",
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
    )

    asyncio.create_task(process_dataset(repo, dataset_id, str(target), table, sheet))
    return DatasetCreated(dataset_id=dataset_id, status="uploaded", filename=filename)


@router.get("", response_model=list[DatasetSummary])
async def list_datasets(repo: Repository = Depends(get_repository)):
    return [DatasetSummary(**_summary(doc)) for doc in await repo.list_datasets()]


@router.get("/{dataset_id}", response_model=DatasetSummary)
async def get_dataset(dataset_id: str, repo: Repository = Depends(get_repository)):
    doc = await repo.get_dataset(dataset_id)
    if not doc:
        raise HTTPException(404, "No dataset with that id.")
    return DatasetSummary(**_summary(doc))


@router.get("/{dataset_id}/profile")
async def get_profile(dataset_id: str, repo: Repository = Depends(get_repository)):
    profile = await repo.get_profile(dataset_id)
    if not profile:
        dataset = await repo.get_dataset(dataset_id)
        if not dataset:
            raise HTTPException(404, "No dataset with that id.")
        raise HTTPException(409, f"The profile is not ready yet (status: {dataset['status']}).")
    return profile


@router.post("/{dataset_id}/sheet", response_model=DatasetCreated, status_code=202)
async def choose_sheet(
    dataset_id: str, sheet: str = Form(...), repo: Repository = Depends(get_repository)
):
    """Reload an Excel upload from a different sheet."""
    dataset = await repo.get_dataset(dataset_id)
    if not dataset:
        raise HTTPException(404, "No dataset with that id.")
    if Path(dataset["path"]).suffix.lower() not in {".xls", ".xlsx"}:
        raise HTTPException(400, "Sheet selection only applies to Excel uploads.")
    await repo.update_dataset(dataset_id, {"sheet": sheet, "status": "uploaded", "error": None})
    asyncio.create_task(
        process_dataset(repo, dataset_id, dataset["path"], dataset["table"], sheet)
    )
    return DatasetCreated(dataset_id=dataset_id, status="uploaded", filename=dataset["filename"])


def _summary(doc: dict) -> dict:
    keys = {
        "dataset_id",
        "filename",
        "status",
        "created_at",
        "table",
        "row_count",
        "column_count",
        "error",
        "ingestion",
    }
    return {key: doc.get(key) for key in keys}


def cleanup_upload(path: str) -> None:
    shutil.rmtree(path, ignore_errors=True)
