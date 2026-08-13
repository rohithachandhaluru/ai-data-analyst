"""Generate a messy but reproducible orders dataset with a known planted cause.

March revenue falls because the South region collapses, and inside South the drop is
concentrated in Electronics. Anything the agent claims can be checked against
sample_data/expected_answers.json, which is computed from the rows actually written.
"""

import argparse
import json
import random
from datetime import date, timedelta
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
OUT_DIR = ROOT / "sample_data"

REGIONS = {"South": 0.44, "North": 0.22, "East": 0.19, "West": 0.15}
CATEGORIES = ["Electronics", "Apparel", "Home", "Grocery"]
CATEGORY_MIX = {
    "South": {"Electronics": 0.60, "Apparel": 0.16, "Home": 0.14, "Grocery": 0.10},
    "North": {"Electronics": 0.35, "Apparel": 0.25, "Home": 0.22, "Grocery": 0.18},
    "East": {"Electronics": 0.30, "Apparel": 0.28, "Home": 0.24, "Grocery": 0.18},
    "West": {"Electronics": 0.32, "Apparel": 0.26, "Home": 0.22, "Grocery": 0.20},
}
TICKET = {"Electronics": 620.0, "Apparel": 95.0, "Home": 180.0, "Grocery": 55.0}
REPS = ["A. Okafor", "M. Silva", "J. Tan", "R. Kaur", "L. Novak", "D. Brennan"]

MARCH_MULTIPLIER = {
    ("South", "Electronics"): 0.539,
    ("South", "Apparel"): 0.862,
    ("South", "Home"): 0.851,
    ("South", "Grocery"): 0.866,
    ("North", "*"): 0.918,
    ("East", "*"): 0.905,
    ("West", "*"): 0.912,
}

MONTHS = [(2024, 1), (2024, 2), (2024, 3), (2024, 4)]
BASE_REVENUE_PER_MONTH = 900_000.0
MEAN_TICKET_FACTOR = 1.05


def multiplier(region: str, category: str, month: int) -> float:
    if month != 3:
        return 1.0
    return MARCH_MULTIPLIER.get((region, category), MARCH_MULTIPLIER.get((region, "*"), 1.0))


def month_days(year: int, month: int) -> int:
    first = date(year, month, 1)
    following = date(year + (month == 12), month % 12 + 1, 1)
    return (following - first).days


def status_cycle(count: int, rng: random.Random) -> list[str]:
    """Fixed status proportions per group so the planted effect is not blurred by sampling noise."""
    completed = round(count * 0.87)
    cancelled = round(count * 0.08)
    statuses = (
        ["completed"] * completed
        + ["cancelled"] * cancelled
        + ["refunded"] * max(0, count - completed - cancelled)
    )
    rng.shuffle(statuses)
    return statuses


def build_rows(rng: random.Random) -> list[dict]:
    rows: list[dict] = []
    order_number = 100000
    for year, month in MONTHS:
        days = month_days(year, month)
        seasonal = {1: 0.95, 2: 1.0, 3: 1.02, 4: 1.01}[month]
        for region, region_share in REGIONS.items():
            for category, category_share in CATEGORY_MIX[region].items():
                expected_revenue = (
                    BASE_REVENUE_PER_MONTH
                    * seasonal
                    * region_share
                    * category_share
                    * multiplier(region, category, month)
                )
                expected = expected_revenue / (TICKET[category] * MEAN_TICKET_FACTOR)
                count = max(1, int(round(rng.gauss(expected, expected * 0.02))))
                statuses = status_cycle(count, rng)
                for index in range(count):
                    order_number += 1
                    day = rng.randint(1, days)
                    ticket = TICKET[category] * rng.uniform(0.7, 1.4)
                    status = statuses[index]
                    rows.append(
                        {
                            "Order ID": f"ORD-{order_number}",
                            "Order Date": date(year, month, day).isoformat(),
                            " Amount (USD) ": round(ticket, 2),
                            "Customer Region": region,
                            "Product Category": category,
                            "Status": status,
                            "Sales Rep": rng.choice(REPS),
                            "Discount %": f"{rng.choice([0, 0, 5, 10, 15])}%",
                            "Currency": "USD",
                            "Notes": rng.choice([None, None, None, None, "expedited", "gift wrap"]),
                        }
                    )
    rng.shuffle(rows)
    return rows


def messy_copy(rows: list[dict], rng: random.Random) -> list[dict]:
    """Same facts, formatted the way real exports arrive."""
    messy = []
    for row in rows:
        row = dict(row)
        amount = row[" Amount (USD) "]
        style = rng.random()
        if style < 0.5:
            row[" Amount (USD) "] = f"${amount:,.2f}"
        elif style < 0.6:
            row[" Amount (USD) "] = f"{amount:,.2f} "
        else:
            row[" Amount (USD) "] = f"{amount:.2f}"
        messy.append(row)

    for row in rng.sample(messy, 12):
        row[" Amount (USD) "] = rng.choice(["n/a", "pending", ""])
    for row in rng.sample(messy, 9):
        row["Order Date"] = rng.choice(["", "unknown", "2024-13-01"])
    for row in rng.sample(messy, 20):
        row["Sales Rep"] = None
    messy.extend([dict(r) for r in rng.sample(messy, 8)])
    rng.shuffle(messy)
    return messy


def truth_table(rows: list[dict]) -> dict:
    frame = pd.DataFrame(rows)
    frame["month"] = pd.to_datetime(frame["Order Date"]).dt.month
    completed = frame[frame["Status"] == "completed"].copy()
    completed["amount"] = completed[" Amount (USD) "].astype(float)

    def revenue(**filters) -> float:
        subset = completed
        for column, value in filters.items():
            subset = subset[subset[column] == value]
        return round(float(subset["amount"].sum()), 2)

    def change(before: float, after: float) -> float:
        return round((after - before) / before * 100, 2)

    feb_total, mar_total = revenue(month=2), revenue(month=3)
    regions = {}
    for region in REGIONS:
        feb = revenue(month=2, **{"Customer Region": region})
        mar = revenue(month=3, **{"Customer Region": region})
        categories = {}
        for category in CATEGORIES:
            cat_feb = revenue(month=2, **{"Customer Region": region, "Product Category": category})
            cat_mar = revenue(month=3, **{"Customer Region": region, "Product Category": category})
            categories[category] = {
                "february": cat_feb,
                "march": cat_mar,
                "pct_change": change(cat_feb, cat_mar),
            }
        regions[region] = {
            "february": feb,
            "march": mar,
            "pct_change": change(feb, mar),
            "contribution_to_total_change_pct_points": round(
                (mar - feb) / feb_total * 100, 2
            ),
            "categories": categories,
        }

    monthly = {
        str(month): revenue(month=month) for month in sorted(frame["month"].dropna().unique())
    }

    return {
        "revenue_definition": "sum of amount where status = 'completed'",
        "monthly_revenue": monthly,
        "february_revenue": feb_total,
        "march_revenue": mar_total,
        "march_pct_change": change(feb_total, mar_total),
        "planted_cause": {
            "region": "South",
            "category": "Electronics",
            "south_pct_change": regions["South"]["pct_change"],
            "south_electronics_pct_change": regions["South"]["categories"]["Electronics"][
                "pct_change"
            ],
        },
        "by_region": regions,
        "total_orders": int(len(frame)),
        "completed_orders": int(len(completed)),
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--seed", type=int, default=17)
    parser.add_argument("--out", type=Path, default=OUT_DIR)
    args = parser.parse_args()

    rng = random.Random(args.seed)
    rows = build_rows(rng)
    truth = truth_table(rows)
    messy = messy_copy(rows, rng)

    args.out.mkdir(parents=True, exist_ok=True)
    frame = pd.DataFrame(messy)
    csv_path = args.out / "orders.csv"
    xlsx_path = args.out / "orders.xlsx"
    frame.to_csv(csv_path, index=False)
    with pd.ExcelWriter(xlsx_path, engine="openpyxl") as writer:
        frame.to_excel(writer, sheet_name="orders", index=False)
        pd.DataFrame(
            [{"region": r, "manager": m} for r, m in zip(REGIONS, REPS)]
        ).to_excel(writer, sheet_name="region_owners", index=False)

    (args.out / "expected_answers.json").write_text(json.dumps(truth, indent=2))

    print(f"rows written: {len(messy)}")
    print(f"march change: {truth['march_pct_change']}%")
    print(f"south change: {truth['planted_cause']['south_pct_change']}%")
    print(f"south electronics change: {truth['planted_cause']['south_electronics_pct_change']}%")
    print(f"files: {csv_path}, {xlsx_path}")


if __name__ == "__main__":
    main()
