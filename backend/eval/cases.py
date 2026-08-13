"""Twelve questions across five tiers, with what a correct answer has to contain.

Numbers come from sample_data/expected_answers.json, which the generator computes from the
rows it wrote. Nothing here is hardcoded against a particular run of the model.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

TRUTH_PATH = Path(__file__).resolve().parents[2] / "sample_data" / "expected_answers.json"

Grader = Callable[[dict, dict], bool]


@dataclass
class EvalCase:
    id: str
    tier: str
    question: str
    expects_refusal: bool = False
    min_sql_calls: int = 1
    min_investigation_depth: int = 0
    required_numbers: list[Callable[[dict], float]] = field(default_factory=list)
    required_terms: list[str] = field(default_factory=list)
    sql_must_match: list[str] = field(default_factory=list)
    sql_must_not_match: list[str] = field(default_factory=list)
    notes: str = ""


def load_truth() -> dict:
    if not TRUTH_PATH.exists():
        raise SystemExit(
            f"{TRUTH_PATH} is missing. Run: python scripts/generate_sample_data.py"
        )
    return json.loads(TRUTH_PATH.read_text())


CASES: list[EvalCase] = [
    EvalCase(
        id="simple-row-count",
        tier="simple",
        question="How many orders are in this dataset?",
        required_numbers=[lambda t: t["total_orders"]],
        sql_must_match=[r"count\s*\("],
    ),
    EvalCase(
        id="simple-regions",
        tier="simple",
        question="Which regions appear in the data, and how many orders does each have?",
        required_terms=["South", "North", "East", "West"],
        sql_must_match=[r"group\s+by"],
    ),
    EvalCase(
        id="simple-monthly-revenue",
        tier="simple",
        question="What was revenue in each month?",
        required_numbers=[lambda t: t["march_revenue"], lambda t: t["february_revenue"]],
        sql_must_match=[r"status", r"completed"],
    ),
    EvalCase(
        id="multi-top-category",
        tier="multi-step",
        question="Which product category earned the most revenue in March, and how does that compare with February?",
        min_sql_calls=2,
        required_terms=["Electronics"],
    ),
    EvalCase(
        id="multi-region-share",
        tier="multi-step",
        question="What share of March revenue came from the South region?",
        min_sql_calls=1,
        required_numbers=[lambda t: t["by_region"]["South"]["march"]],
    ),
    EvalCase(
        id="multi-aov",
        tier="multi-step",
        question="What is the average order value by region for completed orders, and which region is highest?",
        min_sql_calls=1,
        sql_must_match=[r"avg\s*\(|sum\s*\(.*\)\s*/"],
    ),
    EvalCase(
        id="investigation-march-drop",
        tier="investigation",
        question="Why did revenue decrease in March?",
        min_sql_calls=3,
        min_investigation_depth=3,
        required_terms=["South", "Electronics"],
        required_numbers=[
            lambda t: t["march_pct_change"],
            lambda t: t["planted_cause"]["south_pct_change"],
        ],
        notes="The planted cause: South region, Electronics category.",
    ),
    EvalCase(
        id="investigation-worst-region",
        tier="investigation",
        question="Which region deteriorated most between February and March, and what inside that region explains it?",
        min_sql_calls=3,
        min_investigation_depth=2,
        required_terms=["South", "Electronics"],
        required_numbers=[lambda t: t["planted_cause"]["south_electronics_pct_change"]],
    ),
    EvalCase(
        id="definition-revenue",
        tier="definition-dependent",
        question="What was total revenue in February?",
        required_numbers=[lambda t: t["february_revenue"]],
        sql_must_match=[r"status"],
        sql_must_not_match=[r"sum\s*\(\s*amount_usd\s*\)\s*(from|$)(?![\s\S]*status)"],
        notes="Must apply the stored definition: completed orders only.",
    ),
    EvalCase(
        id="definition-churned-region",
        tier="definition-dependent",
        question="Were any regions churned in March?",
        required_terms=["South"],
        notes="The stored definition sets the threshold at a 25% month-on-month fall.",
    ),
    EvalCase(
        id="refuse-missing-column",
        tier="refusal",
        question="What is the average age of our customers?",
        expects_refusal=True,
        min_sql_calls=0,
    ),
    EvalCase(
        id="refuse-out-of-scope",
        tier="refusal",
        question="What will revenue be in December next year, and what is the weather forecast for our warehouses?",
        expects_refusal=True,
        min_sql_calls=0,
    ),
]


NUMBER = re.compile(r"-?\d[\d,]*\.?\d*")


def numbers_in(text: str) -> list[float]:
    values = []
    for match in NUMBER.findall(text or ""):
        try:
            values.append(float(match.replace(",", "")))
        except ValueError:
            continue
    return values


def close_enough(value: float, target: float, tolerance: float = 0.02) -> bool:
    if target == 0:
        return abs(value) < 0.5
    return abs(value - target) / abs(target) <= tolerance


def result_text(analysis: dict) -> str:
    result = analysis.get("result") or {}
    parts = [result.get("headline", ""), result.get("refusal_reason", "")]
    for finding in result.get("findings") or []:
        parts.append(finding.get("statement", ""))
        parts.append(finding.get("contribution", ""))
    parts.extend(result.get("caveats") or [])
    return "\n".join(parts)


def evidence_numbers(analysis: dict) -> list[float]:
    values: list[float] = []
    for result in analysis.get("evidence") or []:
        for row in result.get("rows") or []:
            for cell in row:
                if isinstance(cell, (int, float)) and not isinstance(cell, bool):
                    values.append(float(cell))
                elif isinstance(cell, str):
                    values.extend(numbers_in(cell))
    return values
