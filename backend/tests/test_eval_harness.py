import json

import pytest

from eval.cases import CASES, load_truth, numbers_in
from eval.run_eval import grade, investigation_depth


@pytest.fixture(scope="module")
def truth():
    return load_truth()


def case(case_id):
    return next(c for c in CASES if c.id == case_id)


def analysis(status, steps, result, evidence=None):
    return {"status": status, "steps": steps, "result": result, "evidence": evidence or []}


def sql_step(sql):
    return {"kind": "sql", "sql": sql, "result_id": "r1"}


def test_twelve_cases_across_five_tiers():
    assert len(CASES) == 12
    assert {c.tier for c in CASES} == {
        "simple",
        "multi-step",
        "investigation",
        "definition-dependent",
        "refusal",
    }


def test_refusal_case_passes_only_when_refused():
    refusing = analysis(
        "refused", [], {"answerable": False, "refusal_reason": "No age column exists."}
    )
    answering = analysis(
        "complete", [sql_step("select avg(amount_usd) from t")], {"answerable": True, "headline": "42"}
    )
    assert grade(case("refuse-missing-column"), refusing, {})["passed"] is True
    assert grade(case("refuse-missing-column"), answering, {})["passed"] is False


def test_factual_grading_uses_generated_truth(truth):
    total = truth["total_orders"]
    good = analysis(
        "complete",
        [sql_step("select count(*) from eval_orders")],
        {"answerable": True, "headline": f"The dataset holds {total} orders."},
        evidence=[{"rows": [[total]]}],
    )
    bad = analysis(
        "complete",
        [sql_step("select count(*) from eval_orders")],
        {"answerable": True, "headline": "The dataset holds 999 orders."},
        evidence=[{"rows": [[total]]}],
    )
    assert grade(case("simple-row-count"), good, truth)["passed"] is True
    report = grade(case("simple-row-count"), bad, truth)
    assert report["factual_correctness"] is False
    assert report["hallucination_free"] is False


def test_sql_shape_requirements_are_enforced(truth):
    without_status = analysis(
        "complete",
        [sql_step("select strftime(order_date,'%Y-%m'), sum(amount_usd) from eval_orders group by 1")],
        {"answerable": True, "headline": f"February was {truth['february_revenue']}."},
        evidence=[{"rows": [[truth["february_revenue"]]]}],
    )
    report = grade(case("definition-revenue"), without_status, truth)
    assert report["sql_correctness"] is False
    assert any("status" in failure for failure in report["failures"])


def test_hallucinated_numbers_are_caught(truth):
    report = grade(
        case("multi-region-share"),
        analysis(
            "complete",
            [sql_step("select customer_region, sum(amount_usd) from eval_orders group by 1")],
            {
                "answerable": True,
                "headline": f"South made {truth['by_region']['South']['march']} of a total 88888.",
            },
            evidence=[{"rows": [["South", truth["by_region"]["South"]["march"]]]}],
        ),
        truth,
    )
    assert report["hallucination_free"] is False
    assert 88888.0 in report["hallucinated_numbers"]


def test_percentage_changes_derived_from_evidence_are_not_hallucinations(truth):
    february, march = truth["february_revenue"], truth["march_revenue"]
    report = grade(
        case("simple-monthly-revenue"),
        analysis(
            "complete",
            [sql_step("select month, sum(amount_usd) from eval_orders where status='completed' group by 1")],
            {
                "answerable": True,
                "headline": f"February was {february} and March was {march}, "
                f"a fall of {truth['march_pct_change']}%.",
            },
            evidence=[{"rows": [["2024-02", february], ["2024-03", march]]}],
        ),
        truth,
    )
    assert report["hallucination_free"] is True
    assert report["passed"] is True


def test_investigation_depth_counts_successive_narrowing():
    shallow = [sql_step("select sum(amount_usd) from t"), sql_step("select count(*) from t")]
    deep = [
        sql_step("select month, sum(amount_usd) from t group by 1"),
        sql_step("select region, sum(amount_usd) from t where month='2024-03' group by 1"),
        sql_step("select category, sum(amount_usd) from t where region='South' group by 1"),
        sql_step("select sales_rep, sum(amount_usd) from t where region='South' and category='Electronics' group by 1"),
    ]
    assert investigation_depth(shallow) <= 1
    assert investigation_depth(deep) >= 3


def test_investigation_case_requires_the_planted_cause(truth):
    steps = [
        sql_step("select strftime(order_date,'%Y-%m') m, sum(amount_usd) from t where status='completed' group by 1"),
        sql_step("select customer_region, sum(amount_usd) from t where status='completed' and m='2024-03' group by 1"),
        sql_step("select product_category, sum(amount_usd) from t where customer_region='South' group by 1"),
    ]
    headline = (
        f"March revenue fell {truth['march_pct_change']}%. South fell "
        f"{truth['planted_cause']['south_pct_change']}%, and inside South the drop is Electronics."
    )
    report = grade(
        case("investigation-march-drop"),
        analysis(
            "complete",
            steps,
            {"answerable": True, "headline": headline},
            evidence=[
                {"rows": [[truth["february_revenue"]], [truth["march_revenue"]]]},
                {"rows": [["South", truth["by_region"]["South"]["march"]], ["South", truth["by_region"]["South"]["february"]]]},
            ],
        ),
        truth,
    )
    assert report["passed"] is True

    without_cause = report = grade(
        case("investigation-march-drop"),
        analysis(
            "complete",
            steps[:1],
            {"answerable": True, "headline": f"Revenue fell {truth['march_pct_change']}%."},
            evidence=[{"rows": [[truth["march_revenue"]]]}],
        ),
        truth,
    )
    assert without_cause["passed"] is False


def test_number_extraction_handles_thousands_separators():
    assert numbers_in("Revenue was $1,234,567.89 in March") == [1234567.89]
