import asyncio

import httpx
import pytest

from app.api.analyses import router as analyses_router  # noqa: F401
from app.db.mongo import get_repository
from app.main import create_app
from app.rag.definitions import retrieve, save_definition, seed_defaults
from app.sql.executor import reset_connection_for_tests
from tests.fakes import FakeLlm, call, plan_reply

pytestmark = pytest.mark.asyncio

CSV = (
    "Order ID, Amount (USD) ,Customer Region,Order Date,Status\n"
    "ORD-1,$100.00,South,2024-02-01,completed\n"
    "ORD-2,$250.00,South,2024-02-05,completed\n"
    "ORD-3,$80.00,North,2024-02-07,completed\n"
    "ORD-4,$40.00,South,2024-03-02,completed\n"
    "ORD-5,$70.00,North,2024-03-08,cancelled\n"
)


@pytest.fixture()
async def client(tmp_path, repo, monkeypatch):
    reset_connection_for_tests(str(tmp_path / "api.duckdb"))
    app = create_app()
    app.dependency_overrides[get_repository] = lambda: repo
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as session:
        yield session


async def upload(session, name="orders.csv", content=CSV):
    response = await session.post(
        "/api/datasets", files={"file": (name, content.encode(), "text/csv")}
    )
    assert response.status_code == 202
    dataset_id = response.json()["dataset_id"]
    for _ in range(60):
        await asyncio.sleep(0.05)
        status = (await session.get(f"/api/datasets/{dataset_id}")).json()
        if status["status"] in {"ready", "failed"}:
            return dataset_id, status
    raise AssertionError("ingestion never finished")


async def test_upload_returns_immediately_then_becomes_ready(client):
    dataset_id, status = await upload(client)
    assert status["status"] == "ready"
    assert status["row_count"] == 5
    assert status["ingestion"]["column_map"]["amount_usd"] == " Amount (USD) "


async def test_profile_is_available_after_ingestion(client):
    dataset_id, _ = await upload(client)
    profile = (await client.get(f"/api/datasets/{dataset_id}/profile")).json()
    columns = {column["name"]: column for column in profile["columns"]}
    assert columns["amount_usd"]["semantic_type"] == "numeric"
    assert columns["customer_region"]["distinct_count"] == 2
    assert profile["row_count"] == 5


async def test_profile_before_ready_returns_conflict(client, repo):
    await repo.insert_dataset(
        {"dataset_id": "pending", "filename": "x.csv", "status": "processing", "created_at": "now"}
    )
    response = await client.get("/api/datasets/pending/profile")
    assert response.status_code == 409


async def test_unsupported_upload_is_rejected(client):
    response = await client.post(
        "/api/datasets", files={"file": ("notes.txt", b"hello", "text/plain")}
    )
    assert response.status_code == 400


async def test_empty_file_is_rejected_at_upload(client):
    response = await client.post(
        "/api/datasets", files={"file": ("broken.csv", b"", "text/csv")}
    )
    assert response.status_code == 400


async def test_unparseable_file_marks_the_dataset_failed(client):
    _, status = await upload(client, name="broken.csv", content="\n\n\n")
    assert status["status"] == "failed"
    assert status["error"]


async def test_analysis_runs_end_to_end(client, repo, monkeypatch):
    dataset_id, _ = await upload(client)
    table = (await repo.get_dataset(dataset_id))["table"]

    llm = FakeLlm(
        [
            plan_reply(["revenue by month", "revenue by region"]),
            call(
                "run_sql",
                sql=f"SELECT customer_region, sum(amount_usd) AS revenue FROM {table} "
                "WHERE status = 'completed' GROUP BY 1 ORDER BY 2 DESC",
                purpose="revenue by region",
            ),
            call("create_chart", result_id="r1", type="bar", x="customer_region", y="revenue"),
            call(
                "finish_analysis",
                answerable=True,
                headline="South drives revenue at 390.",
                findings=[{"statement": "South leads", "result_id": "r1", "contribution": "83%"}],
                caveats=["Cancelled orders excluded."],
                follow_ups=["Split by category."],
            ),
        ]
    )
    monkeypatch.setattr("app.api.analyses._llm_factory", lambda: llm)

    created = await client.post(
        "/api/analyses", json={"dataset_id": dataset_id, "question": "where does revenue come from?"}
    )
    assert created.status_code == 202
    analysis_id = created.json()["analysis_id"]

    for _ in range(80):
        await asyncio.sleep(0.05)
        analysis = (await client.get(f"/api/analyses/{analysis_id}")).json()
        if analysis["status"] in {"complete", "failed", "refused", "incomplete"}:
            break

    assert analysis["status"] == "complete"
    assert analysis["plan"]["steps"][0] == "revenue by month"
    assert dict(analysis["evidence"][0]["rows"])["South"] == pytest.approx(390.0)
    assert analysis["charts"][0]["spec"]["data"][0]["type"] == "bar"
    assert analysis["result"]["findings"][0]["result_id"] == "r1"
    assert [step["kind"] for step in analysis["steps"]] == ["plan", "sql", "chart", "finish"]


async def test_analysis_on_unready_dataset_is_rejected(client, repo):
    await repo.insert_dataset(
        {"dataset_id": "x", "filename": "x.csv", "status": "processing", "created_at": "now"}
    )
    response = await client.post("/api/analyses", json={"dataset_id": "x", "question": "why?"})
    assert response.status_code == 409


async def test_analysis_for_missing_dataset_is_404(client):
    response = await client.post("/api/analyses", json={"dataset_id": "nope", "question": "why?"})
    assert response.status_code == 404


async def test_definitions_crud(client):
    created = await client.post(
        "/api/definitions", json={"term": "revenue", "definition": "sum(amount) where completed"}
    )
    assert created.status_code == 201
    listed = (await client.get("/api/definitions")).json()
    assert listed[0]["term"] == "revenue"
    assert (await client.delete("/api/definitions/revenue")).status_code == 204
    assert (await client.get("/api/definitions")).json() == []


async def test_health_reports_configuration(client):
    body = (await client.get("/api/health")).json()
    assert body["status"] == "ok"
    assert set(body) == {"status", "gemini_configured", "mongodb_configured"}


async def test_retrieval_prefers_the_matching_definition(repo):
    llm = FakeLlm([])
    await save_definition(repo, "revenue", "sum(amount) where status = 'completed'", None)
    await save_definition(repo, "churned region", "a region down more than 25%", None)
    hits = await retrieve(repo, "what was revenue last month", None)
    assert hits[0]["term"] == "revenue"


async def test_retrieval_returns_nothing_when_unrelated(repo):
    await save_definition(repo, "revenue", "sum(amount) where status = 'completed'", None)
    assert await retrieve(repo, "how many rows are there", None) == []


async def test_embeddings_are_used_when_available(repo):
    llm = FakeLlm([])
    await save_definition(repo, "revenue", "sum of completed amounts", llm)
    stored = (await repo.list_definitions())[0]
    assert stored["embedding"] == [len("revenue: sum of completed amounts"), 1.0, 0.5]
    hits = await retrieve(repo, "revenue please", llm)
    assert hits and hits[0]["term"] == "revenue"


async def test_seeded_definitions_are_idempotent(repo):
    first = await seed_defaults(repo, None)
    second = await seed_defaults(repo, None)
    assert len(first) == 4 and second == []
