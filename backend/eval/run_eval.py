"""Run the twelve evaluation questions against a real Gemini key and grade the answers.

    python -m eval.run_eval --file ../sample_data/orders.csv

Grades four things per question:
  sql_correctness    the queries ran, were accepted by the guard, and match required shapes
  factual_correctness  the numbers the answer states match the generated ground truth
  investigation_depth  how many successive narrowing queries the agent actually ran
  hallucination_free   every number in the prose appears in some result set

Needs GEMINI_API_KEY. MongoDB is not required: the harness uses the in-memory repository.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

from app.agent.llm import GeminiClient  # noqa: E402
from app.api.analyses import run_analysis  # noqa: E402
from app.db.mongo import in_memory_repository  # noqa: E402
from app.ingest.pipeline import ingest_file  # noqa: E402
from app.rag.definitions import seed_defaults  # noqa: E402
from eval.cases import (  # noqa: E402
    CASES,
    close_enough,
    evidence_numbers,
    load_truth,
    numbers_in,
    result_text,
)

IGNORED_NUMBERS = {2024.0, 2023.0, 1.0, 2.0, 3.0, 4.0, 12.0, 100.0, 0.0}


async def prepare(repo, path: Path, sheet: str | None):
    dataset_id = "eval"
    table = "eval_orders"
    outcome = await asyncio.to_thread(ingest_file, path, table, sheet)
    profile = outcome.pop("profile")
    await repo.insert_dataset(
        {
            "dataset_id": dataset_id,
            "filename": path.name,
            "path": str(path),
            "table": table,
            "status": "ready",
            "created_at": datetime.now(timezone.utc).isoformat(),
            "row_count": profile["row_count"],
            "column_count": profile["column_count"],
            "ingestion": outcome,
        }
    )
    await repo.save_profile({"dataset_id": dataset_id, **profile})
    return dataset_id


def grade(case, analysis: dict, truth: dict) -> dict:
    status = analysis.get("status")
    steps = analysis.get("steps") or []
    sql_steps = [s for s in steps if s["kind"] == "sql"]
    sql_errors = [s for s in steps if s["kind"] == "sql_error"]
    text = result_text(analysis)
    lowered = " ".join(s["sql"].lower() for s in sql_steps)

    refused = status == "refused" or (analysis.get("result") or {}).get("answerable") is False
    if case.expects_refusal:
        refusal_correct = refused
        return {
            "case": case.id,
            "tier": case.tier,
            "status": status,
            "refused": refused,
            "sql_correctness": refusal_correct,
            "factual_correctness": refusal_correct,
            "investigation_depth": len(sql_steps),
            "depth_ok": True,
            "hallucination_free": refusal_correct,
            "passed": refusal_correct,
            "failures": [] if refusal_correct else ["answered a question it should have refused"],
        }

    failures = []
    if refused:
        failures.append("refused an answerable question")
    if len(sql_steps) < case.min_sql_calls:
        failures.append(f"ran {len(sql_steps)} queries, expected at least {case.min_sql_calls}")
    for pattern in case.sql_must_match:
        if not re.search(pattern, lowered):
            failures.append(f"no query matched /{pattern}/")
    for pattern in case.sql_must_not_match:
        if re.search(pattern, lowered):
            failures.append(f"a query matched the forbidden pattern /{pattern}/")
    sql_correct = not failures and status in {"complete", "incomplete"}

    fact_failures = []
    stated = numbers_in(text)
    for getter in case.required_numbers:
        target = getter(truth)
        if not any(close_enough(value, target) for value in stated):
            fact_failures.append(f"answer never states {target}")
    for term in case.required_terms:
        if term.lower() not in text.lower():
            fact_failures.append(f"answer never mentions {term}")

    depth = investigation_depth(sql_steps)
    depth_ok = depth >= case.min_investigation_depth

    grounded = evidence_numbers(analysis)
    hallucinated = [
        value
        for value in stated
        if abs(value) not in IGNORED_NUMBERS
        and not any(close_enough(value, source, 0.03) for source in grounded)
        and not any(close_enough(value, derived, 0.03) for derived in derived_values(grounded))
    ]

    passed = sql_correct and not fact_failures and depth_ok and not hallucinated
    return {
        "case": case.id,
        "tier": case.tier,
        "status": status,
        "refused": refused,
        "sql_correctness": sql_correct,
        "sql_errors": len(sql_errors),
        "factual_correctness": not fact_failures,
        "investigation_depth": depth,
        "depth_ok": depth_ok,
        "hallucination_free": not hallucinated,
        "hallucinated_numbers": hallucinated[:5],
        "passed": passed,
        "failures": failures + fact_failures + ([] if depth_ok else [f"depth {depth}"]),
    }


def derived_values(grounded: list[float]) -> list[float]:
    """Percentage changes between pairs of retrieved numbers count as grounded."""
    derived = []
    for a in grounded[:200]:
        for b in grounded[:200]:
            if a and a != b:
                derived.append((b - a) / a * 100)
                derived.append(b - a)
    return derived


def investigation_depth(sql_steps: list[dict]) -> int:
    """How many times the agent narrowed: each query adding a new filter or grouping column."""
    depth = 0
    seen: set[str] = set()
    for step in sql_steps:
        sql = step["sql"].lower()
        signature = frozenset(re.findall(r"\bwhere\b|\bgroup by\b|'[a-z ]+'", sql))
        filters = set(re.findall(r"=\s*'([^']+)'", sql))
        if filters - seen:
            depth += 1
            seen |= filters
        elif str(signature) not in seen:
            seen.add(str(signature))
    return depth


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--file", type=Path, default=BACKEND.parent / "sample_data" / "orders.csv")
    parser.add_argument("--sheet", default=None)
    parser.add_argument("--only", default=None, help="Run one case id or one tier.")
    parser.add_argument("--out", type=Path, default=BACKEND / "eval" / "results.json")
    args = parser.parse_args()

    truth = load_truth()
    repo = in_memory_repository()
    llm = GeminiClient()
    await seed_defaults(repo, llm)
    dataset_id = await prepare(repo, args.file, args.sheet)

    cases = [c for c in CASES if args.only in (None, c.id, c.tier)]
    reports = []
    for case in cases:
        analysis_id = f"eval-{case.id}"
        await repo.insert_analysis(
            {
                "analysis_id": analysis_id,
                "dataset_id": dataset_id,
                "question": case.question,
                "status": "queued",
                "created_at": datetime.now(timezone.utc).isoformat(),
                "steps": [],
            }
        )
        await run_analysis(repo, analysis_id, dataset_id, case.question, llm=llm)
        analysis = await repo.get_analysis(analysis_id)
        report = grade(case, analysis, truth)
        report["question"] = case.question
        report["headline"] = (analysis.get("result") or {}).get("headline", "")
        reports.append(report)
        mark = "pass" if report["passed"] else "FAIL"
        print(f"[{mark}] {case.id} ({case.tier}) depth={report['investigation_depth']}")
        for failure in report["failures"]:
            print(f"        {failure}")

    summary = {
        "total": len(reports),
        "passed": sum(1 for r in reports if r["passed"]),
        "by_tier": {},
        "sql_correctness": sum(1 for r in reports if r["sql_correctness"]),
        "factual_correctness": sum(1 for r in reports if r["factual_correctness"]),
        "hallucination_free": sum(1 for r in reports if r["hallucination_free"]),
    }
    for report in reports:
        tier = summary["by_tier"].setdefault(report["tier"], {"total": 0, "passed": 0})
        tier["total"] += 1
        tier["passed"] += int(report["passed"])

    args.out.write_text(json.dumps({"summary": summary, "cases": reports}, indent=2))
    print(json.dumps(summary, indent=2))
    print(f"written to {args.out}")


if __name__ == "__main__":
    asyncio.run(main())
