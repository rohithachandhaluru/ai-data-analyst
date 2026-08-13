import pytest

from app.agent.llm import LlmError
from app.agent.loop import AgentBounds, AnalysisAgent
from app.agent.tools import DatasetContext
from app.profiling.profiler import profile_table
from tests.fakes import FakeLlm, call, last_tool_responses, plan_reply

pytestmark = pytest.mark.asyncio


@pytest.fixture()
def context(duckdb_table):
    profile = profile_table("orders")
    return DatasetContext(
        dataset_id="d1",
        table="orders",
        schema={"orders": [c["name"] for c in profile["columns"]]},
        profile=profile,
    )


def agent(llm, context, **kwargs):
    bounds = kwargs.pop(
        "bounds", AgentBounds(max_steps=12, time_limit=60, token_budget=100000, max_sql_retries=2)
    )
    return AnalysisAgent(llm, context, bounds=bounds, **kwargs)


async def test_full_investigation_produces_grounded_evidence(context):
    llm = FakeLlm(
        [
            plan_reply(["size the drop", "split by region", "split South by category", "quantify"]),
            call("get_schema"),
            call(
                "run_sql",
                sql="SELECT strftime(order_date, '%Y-%m') AS month, sum(amount) AS revenue "
                "FROM orders WHERE status = 'completed' GROUP BY 1 ORDER BY 1",
                purpose="size the drop",
            ),
            call(
                "run_sql",
                sql="SELECT region, sum(amount) AS revenue FROM orders "
                "WHERE status = 'completed' AND strftime(order_date, '%Y-%m') = '2024-03' "
                "GROUP BY 1 ORDER BY 2 DESC",
                purpose="split by region",
            ),
            call("create_chart", result_id="r1", type="line", x="month", y="revenue"),
            call(
                "finish_analysis",
                answerable=True,
                headline="March revenue fell, driven by South.",
                findings=[
                    {"statement": "March revenue was 85", "result_id": "r1", "contribution": "all of it"},
                    {"statement": "South contributed most", "result_id": "r2"},
                ],
                caveats=["Only two months of data."],
                follow_ups=["Break South down by category."],
            ),
        ]
    )
    outcome = await agent(llm, context).run("why did revenue fall in March?")

    assert outcome.status == "complete"
    assert outcome.plan["steps"][0] == "size the drop"
    assert [step["kind"] for step in outcome.steps] == [
        "plan",
        "schema",
        "sql",
        "sql",
        "chart",
        "finish",
    ]
    revenue_by_month = dict(outcome.evidence[0]["rows"])
    assert revenue_by_month["2024-02"] == pytest.approx(350.0)
    assert revenue_by_month["2024-03"] == pytest.approx(85.0)
    assert outcome.charts[0]["spec"]["data"][0]["y"] == [350.0, 85.0]
    assert [f["result_id"] for f in outcome.result["findings"]] == ["r1", "r2"]
    assert outcome.tokens_used > 0


async def test_agent_recovers_from_a_bad_column(context):
    llm = FakeLlm(
        [
            plan_reply(["total revenue"]),
            call("run_sql", sql="SELECT sum(revenue) FROM orders", purpose="total"),
            call("run_sql", sql="SELECT sum(amount) AS revenue FROM orders", purpose="total"),
            call("finish_analysis", answerable=True, headline="Total is 540.", findings=[]),
        ]
    )
    outcome = await agent(llm, context).run("what is total revenue?")

    kinds = [step["kind"] for step in outcome.steps]
    assert kinds == ["plan", "sql_error", "sql", "finish"]
    error_text = outcome.steps[1]["error"]
    assert "unknown column" in error_text.lower() and "amount" in error_text
    assert outcome.status == "complete"
    assert len(outcome.evidence) == 1


async def test_retry_budget_is_capped(context):
    bad = call("run_sql", sql="SELECT nope FROM orders", purpose="bad")
    llm = FakeLlm(
        [
            plan_reply(["try"]),
            bad,
            bad,
            bad,
            call("finish_analysis", answerable=True, headline="Could not get there.", findings=[]),
        ]
    )
    outcome = await agent(llm, context).run("q")

    errors = [step for step in outcome.steps if step["kind"] == "sql_error"]
    assert [step["attempt"] for step in errors] == [1, 2, 3]
    last_response = last_tool_responses(llm.calls[-1])[0]
    assert "retry budget" in last_response["note"].lower()


async def test_write_statements_never_reach_duckdb(context):
    llm = FakeLlm(
        [
            plan_reply(["delete"]),
            call("run_sql", sql="DELETE FROM orders", purpose="clean up"),
            call("finish_analysis", answerable=True, headline="Stopped.", findings=[]),
        ]
    )
    outcome = await agent(llm, context).run("delete the cancelled orders")

    assert outcome.steps[1]["kind"] == "sql_error"
    assert "guard" in outcome.steps[1]["error"].lower()
    from app.sql.executor import run_raw

    assert run_raw("SELECT count(*) FROM orders").rows[0][0] == 7


async def test_step_limit_stops_the_loop(context):
    llm = FakeLlm(
        [
            plan_reply(["loop forever"]),
            call("run_sql", sql="SELECT count(*) FROM orders", purpose="again"),
        ],
        repeat_last=True,
    )
    outcome = await agent(
        llm,
        context,
        bounds=AgentBounds(max_steps=4, time_limit=60, token_budget=99999, max_sql_retries=2),
    ).run("q")

    assert outcome.status == "incomplete"
    assert outcome.stop_reason == "step limit reached"
    assert "No conclusion was reached" in outcome.result["headline"]


async def test_token_budget_stops_the_loop(context):
    llm = FakeLlm(
        [plan_reply(["x"]), call("run_sql", sql="SELECT count(*) FROM orders", purpose="x")],
        repeat_last=True,
    )
    outcome = await agent(
        llm,
        context,
        bounds=AgentBounds(max_steps=12, time_limit=60, token_budget=150, max_sql_retries=2),
    ).run("q")

    assert outcome.stop_reason == "token budget reached"


async def test_plan_refusal_short_circuits(context):
    llm = FakeLlm(
        [plan_reply([], answerable=False, reason="The dataset has no customer age column.")]
    )
    outcome = await agent(llm, context).run("what is the average customer age?")

    assert outcome.status == "refused"
    assert "age" in outcome.result["refusal_reason"]
    assert outcome.evidence == []


async def test_tool_refusal_is_reported(context):
    llm = FakeLlm(
        [
            plan_reply(["check"]),
            call(
                "finish_analysis",
                answerable=False,
                refusal_reason="No cost column, so margin cannot be computed.",
                headline="Cannot answer from this dataset.",
            ),
        ]
    )
    outcome = await agent(llm, context).run("what was our margin?")
    assert outcome.status == "refused"
    assert outcome.result["answerable"] is False


async def test_findings_cannot_cite_results_that_do_not_exist(context):
    llm = FakeLlm(
        [
            plan_reply(["one query"]),
            call("run_sql", sql="SELECT sum(amount) AS revenue FROM orders", purpose="total"),
            call(
                "finish_analysis",
                answerable=True,
                headline="Revenue was 540.",
                findings=[
                    {"statement": "real", "result_id": "r1"},
                    {"statement": "invented", "result_id": "r99"},
                ],
            ),
        ]
    )
    outcome = await agent(llm, context).run("q")
    assert [f["result_id"] for f in outcome.result["findings"]] == ["r1", None]


async def test_chart_rejects_a_result_that_does_not_exist(context):
    llm = FakeLlm(
        [
            plan_reply(["chart it"]),
            call("create_chart", result_id="r7", type="bar", x="a", y="b"),
            call("finish_analysis", answerable=True, headline="done", findings=[]),
        ]
    )
    outcome = await agent(llm, context).run("q")
    assert outcome.steps[1]["kind"] == "tool_error"
    assert outcome.charts == []


async def test_definitions_reach_the_prompt(context):
    llm = FakeLlm(
        [
            plan_reply(["apply the definition"]),
            call("finish_analysis", answerable=True, headline="done", findings=[]),
        ]
    )
    definitions = [{"term": "revenue", "definition": "sum(amount) where status = 'completed'"}]
    await agent(llm, context, definitions=definitions).run("what was revenue?")

    plan_prompt = llm.calls[0][0]["parts"][0]["text"]
    assert "status = 'completed'" in plan_prompt


async def test_schema_text_includes_categorical_values(context):
    llm = FakeLlm([plan_reply(["x"]), call("finish_analysis", answerable=True, headline="x")])
    await agent(llm, context).run("q")
    prompt = llm.calls[0][0]["parts"][0]["text"]
    assert "South" in prompt and "order_date" in prompt


async def test_bound_hit_still_produces_a_conclusion(context):
    """Running out of steps should summarise the evidence, not give up on the user."""
    llm = FakeLlm(
        [
            plan_reply(["look around"]),
            call("run_sql", sql="SELECT region, sum(amount) AS revenue FROM orders GROUP BY 1", purpose="by region"),
            call("run_sql", sql="SELECT count(*) FROM orders", purpose="size"),
            call(
                "finish_analysis",
                answerable=True,
                headline="South leads on revenue at 365.",
                findings=[{"statement": "South is the largest region", "result_id": "r1"}],
                caveats=["Only two months of data."],
            ),
        ]
    )
    outcome = await agent(
        llm,
        context,
        bounds=AgentBounds(max_steps=2, time_limit=60, token_budget=99999, max_sql_retries=2),
    ).run("where does revenue come from?")

    assert outcome.status == "complete"
    assert outcome.stop_reason == "step limit reached"
    assert "South" in outcome.result["headline"]
    assert outcome.result["findings"][0]["result_id"] == "r1"
    assert "stopped early" in outcome.result["caveats"][0]
    assert outcome.steps[-1]["forced"] is True


async def test_forced_finish_sees_the_rows_already_retrieved(context):
    captured = {}

    def capture(contents):
        captured["prompt"] = contents[0]["parts"][0]["text"]
        return call("finish_analysis", answerable=True, headline="Total revenue is 540.", findings=[])

    llm = FakeLlm(
        [
            plan_reply(["total"]),
            call("run_sql", sql="SELECT sum(amount) AS revenue FROM orders", purpose="total revenue"),
            capture,
        ]
    )
    outcome = await agent(
        llm,
        context,
        bounds=AgentBounds(max_steps=1, time_limit=60, token_budget=99999, max_sql_retries=2),
    ).run("what is total revenue?")

    assert "540" in captured["prompt"]
    assert "total revenue" in captured["prompt"]
    assert outcome.status == "complete"


async def test_no_evidence_means_no_invented_conclusion(context):
    llm = FakeLlm([plan_reply(["think"]), call("get_schema")], repeat_last=True)
    outcome = await agent(
        llm,
        context,
        bounds=AgentBounds(max_steps=1, time_limit=60, token_budget=99999, max_sql_retries=2),
    ).run("q")

    assert outcome.status == "incomplete"
    assert "stopped before running any query" in outcome.result["headline"]


async def test_transient_llm_failure_still_salvages_the_evidence(context):
    """A 503 mid-run should not throw away queries that already succeeded."""

    def explode(_contents):
        raise LlmError("Gemini returned 503: model overloaded")

    llm = FakeLlm(
        [
            plan_reply(["revenue by region"]),
            call("run_sql", sql="SELECT region, sum(amount) AS revenue FROM orders GROUP BY 1", purpose="by region"),
            explode,
            call(
                "finish_analysis",
                answerable=True,
                headline="South leads at 365.",
                findings=[{"statement": "South is largest", "result_id": "r1"}],
            ),
        ]
    )
    outcome = await agent(llm, context).run("where does revenue come from?")

    assert outcome.status == "complete"
    assert "503" in (outcome.stop_reason or "")
    assert outcome.result["findings"][0]["result_id"] == "r1"


async def test_llm_failure_with_no_evidence_fails_cleanly(context):
    def explode(_contents):
        raise LlmError("Gemini returned 503: model overloaded")

    llm = FakeLlm([plan_reply(["start"]), explode, explode])
    outcome = await agent(llm, context).run("q")

    assert outcome.status == "failed"
    assert "503" in outcome.error



async def test_transient_overload_is_retried(monkeypatch, context):
    """A 503 from Gemini should cost a wait, not the whole analysis."""
    import httpx

    from app.agent import llm as llm_module

    sleeps: list[float] = []

    async def no_sleep(seconds):
        sleeps.append(seconds)

    monkeypatch.setattr(llm_module.asyncio, "sleep", no_sleep)

    attempts = {"n": 0}

    class FakeResponse:
        def __init__(self, status, body):
            self.status_code = status
            self.text = body

        def json(self):
            return {
                "candidates": [{"content": {"parts": [{"text": "ok"}]}}],
                "usageMetadata": {"totalTokenCount": 5},
            }

    class FakeAsyncClient:
        def __init__(self, **_kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return False

        async def post(self, *_args, **_kwargs):
            attempts["n"] += 1
            if attempts["n"] < 3:
                return FakeResponse(503, '{"error": {"code": 503}}')
            return FakeResponse(200, "{}")

    monkeypatch.setattr(httpx, "AsyncClient", FakeAsyncClient)

    client = llm_module.GeminiClient(api_key="test-key", model="test-model")
    reply = await client.generate([{"role": "user", "parts": [{"text": "hi"}]}], "system")

    assert attempts["n"] == 3
    assert len(sleeps) == 2
    assert reply.text == "ok"


async def test_non_retryable_error_fails_immediately(monkeypatch):
    import httpx

    from app.agent import llm as llm_module
    from app.agent.llm import LlmError

    attempts = {"n": 0}

    class FakeResponse:
        status_code = 400
        text = '{"error": {"message": "bad model"}}'

    class FakeAsyncClient:
        def __init__(self, **_kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return False

        async def post(self, *_args, **_kwargs):
            attempts["n"] += 1
            return FakeResponse()

    monkeypatch.setattr(httpx, "AsyncClient", FakeAsyncClient)
    client = llm_module.GeminiClient(api_key="test-key", model="test-model")

    with pytest.raises(LlmError):
        await client.generate([{"role": "user", "parts": [{"text": "hi"}]}], "system")
    assert attempts["n"] == 1


async def test_model_failure_mid_run_still_reports_what_ran(context):
    """A quota or outage error must not leave the user with an empty result card."""
    from app.agent.llm import LlmError

    def explode(_contents):
        raise LlmError("Gemini returned 429: quota exceeded")

    llm = FakeLlm(
        [
            plan_reply(["revenue by region"]),
            call("run_sql", sql="SELECT region, sum(amount) AS revenue FROM orders GROUP BY 1", purpose="by region"),
            explode,
            explode,
        ]
    )
    outcome = await agent(llm, context).run("where does revenue come from?")

    assert outcome.status == "failed"
    assert outcome.result["headline"]
    assert "1 query result" in outcome.result["headline"]
    assert "429" in outcome.error
    assert len(outcome.evidence) == 1


async def test_model_failure_before_planning_reports_cleanly(context):
    from app.agent.llm import LlmError

    def explode(_contents):
        raise LlmError("Gemini returned 429: quota exceeded")

    outcome = await agent(FakeLlm([explode]), context).run("q")

    assert outcome.status == "failed"
    assert "could not start" in outcome.result["headline"]
    assert outcome.result["caveats"][0].startswith("Gemini returned 429")