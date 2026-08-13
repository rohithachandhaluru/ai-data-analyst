from __future__ import annotations

import copy
from typing import Any

from app.config import get_settings


class Repository:
    """Thin async wrapper over the four collections this app uses."""

    def __init__(self, database):
        self.db = database

    async def ensure_indexes(self) -> None:
        await self.db.datasets.create_index("dataset_id", unique=True)
        await self.db.profiles.create_index("dataset_id", unique=True)
        await self.db.analyses.create_index("analysis_id", unique=True)
        await self.db.analyses.create_index("dataset_id")
        await self.db.definitions.create_index("term")

    async def insert_dataset(self, doc: dict) -> None:
        await self.db.datasets.insert_one(doc)

    async def update_dataset(self, dataset_id: str, changes: dict) -> None:
        await self.db.datasets.update_one({"dataset_id": dataset_id}, {"$set": changes})

    async def get_dataset(self, dataset_id: str) -> dict | None:
        return await self.db.datasets.find_one({"dataset_id": dataset_id}, {"_id": 0})

    async def list_datasets(self) -> list[dict]:
        cursor = self.db.datasets.find({}, {"_id": 0}).sort("created_at", -1).limit(50)
        return [doc async for doc in cursor]

    async def save_profile(self, doc: dict) -> None:
        await self.db.profiles.replace_one({"dataset_id": doc["dataset_id"]}, doc, upsert=True)

    async def get_profile(self, dataset_id: str) -> dict | None:
        return await self.db.profiles.find_one({"dataset_id": dataset_id}, {"_id": 0})

    async def insert_analysis(self, doc: dict) -> None:
        await self.db.analyses.insert_one(doc)

    async def update_analysis(self, analysis_id: str, changes: dict) -> None:
        await self.db.analyses.update_one({"analysis_id": analysis_id}, {"$set": changes})

    async def push_analysis_step(self, analysis_id: str, step: dict) -> None:
        await self.db.analyses.update_one({"analysis_id": analysis_id}, {"$push": {"steps": step}})

    async def get_analysis(self, analysis_id: str) -> dict | None:
        return await self.db.analyses.find_one({"analysis_id": analysis_id}, {"_id": 0})

    async def list_analyses(self, dataset_id: str) -> list[dict]:
        cursor = (
            self.db.analyses.find({"dataset_id": dataset_id}, {"_id": 0, "steps": 0})
            .sort("created_at", -1)
            .limit(50)
        )
        return [doc async for doc in cursor]

    async def upsert_definition(self, doc: dict) -> None:
        await self.db.definitions.replace_one({"term": doc["term"]}, doc, upsert=True)

    async def list_definitions(self) -> list[dict]:
        return [doc async for doc in self.db.definitions.find({}, {"_id": 0})]

    async def delete_definition(self, term: str) -> None:
        await self.db.definitions.delete_one({"term": term})


class _InMemoryCollection:
    def __init__(self):
        self.docs: list[dict] = []

    async def create_index(self, *_args, **_kwargs):
        return None

    def _match(self, doc: dict, query: dict) -> bool:
        return all(doc.get(k) == v for k, v in query.items())

    async def insert_one(self, doc: dict):
        self.docs.append(copy.deepcopy(doc))

    async def find_one(self, query: dict, projection: dict | None = None):
        for doc in self.docs:
            if self._match(doc, query):
                return _project(doc, projection)
        return None

    def find(self, query: dict, projection: dict | None = None):
        matched = [_project(d, projection) for d in self.docs if self._match(d, query)]
        return _InMemoryCursor(matched)

    async def update_one(self, query: dict, update: dict, upsert: bool = False):
        for doc in self.docs:
            if self._match(doc, query):
                doc.update(copy.deepcopy(update.get("$set", {})))
                for key, value in update.get("$push", {}).items():
                    doc.setdefault(key, []).append(copy.deepcopy(value))
                return
        if upsert:
            new = dict(query)
            new.update(update.get("$set", {}))
            self.docs.append(new)

    async def replace_one(self, query: dict, doc: dict, upsert: bool = False):
        for index, existing in enumerate(self.docs):
            if self._match(existing, query):
                self.docs[index] = copy.deepcopy(doc)
                return
        if upsert:
            self.docs.append(copy.deepcopy(doc))

    async def delete_one(self, query: dict):
        self.docs = [d for d in self.docs if not self._match(d, query)]


class _InMemoryCursor:
    def __init__(self, docs: list[dict]):
        self.docs = docs

    def sort(self, key: str, direction: int = 1):
        self.docs.sort(key=lambda d: d.get(key) or "", reverse=direction < 0)
        return self

    def limit(self, count: int):
        self.docs = self.docs[:count]
        return self

    def __aiter__(self):
        async def generator():
            for doc in self.docs:
                yield doc

        return generator()


class _InMemoryDatabase:
    def __init__(self):
        self._collections: dict[str, _InMemoryCollection] = {}

    def __getattr__(self, name: str) -> _InMemoryCollection:
        return self._collections.setdefault(name, _InMemoryCollection())


def _project(doc: dict, projection: dict | None) -> dict:
    result = copy.deepcopy(doc)
    if not projection:
        return result
    for key, keep in projection.items():
        if not keep:
            result.pop(key, None)
    return result


_repository: Repository | None = None
_client: Any = None


async def connect() -> Repository:
    global _repository, _client
    if _repository is not None:
        return _repository
    settings = get_settings()
    if not settings.mongodb_uri:
        raise RuntimeError("MONGODB_URI is not set. Copy .env.example to .env and fill it in.")
    from motor.motor_asyncio import AsyncIOMotorClient

    _client = AsyncIOMotorClient(settings.mongodb_uri, serverSelectionTimeoutMS=8000)
    _repository = Repository(_client[settings.mongodb_db])
    await _repository.ensure_indexes()
    return _repository


async def disconnect() -> None:
    global _repository, _client
    if _client is not None:
        _client.close()
    _client = None
    _repository = None


def set_repository(repository: Repository | None) -> None:
    global _repository
    _repository = repository


def in_memory_repository() -> Repository:
    return Repository(_InMemoryDatabase())


def get_repository() -> Repository:
    if _repository is None:
        raise RuntimeError("Database is not connected.")
    return _repository
