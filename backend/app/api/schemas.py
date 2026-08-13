from typing import Any

from pydantic import BaseModel, Field


class DatasetCreated(BaseModel):
    dataset_id: str
    status: str
    filename: str


class DatasetSummary(BaseModel):
    dataset_id: str
    filename: str
    status: str
    created_at: str
    table: str | None = None
    row_count: int | None = None
    column_count: int | None = None
    error: str | None = None
    ingestion: dict[str, Any] | None = None


class AnalysisRequest(BaseModel):
    dataset_id: str
    question: str = Field(min_length=3, max_length=1000)


class AnalysisCreated(BaseModel):
    analysis_id: str
    status: str


class DefinitionRequest(BaseModel):
    term: str = Field(min_length=1, max_length=120)
    definition: str = Field(min_length=3, max_length=2000)
