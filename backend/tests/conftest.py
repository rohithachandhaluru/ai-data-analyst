import os
import sys
import tempfile
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

os.environ.setdefault("DUCKDB_PATH", str(Path(tempfile.mkdtemp()) / "test.duckdb"))
os.environ.setdefault("UPLOAD_DIR", tempfile.mkdtemp())
os.environ.setdefault("MONGODB_URI", "")

from app.sql.executor import reset_connection_for_tests  # noqa: E402

SAMPLE_ROWS = [
    ("ORD-1", "2024-02-05", 100.0, "South", "Electronics", "completed"),
    ("ORD-2", "2024-02-11", 200.0, "South", "Electronics", "completed"),
    ("ORD-3", "2024-02-14", 50.0, "North", "Apparel", "completed"),
    ("ORD-4", "2024-02-20", 80.0, "North", "Apparel", "cancelled"),
    ("ORD-5", "2024-03-03", 40.0, "South", "Electronics", "completed"),
    ("ORD-6", "2024-03-09", 45.0, "North", "Apparel", "completed"),
    ("ORD-7", "2024-03-22", 25.0, "South", "Home", "refunded"),
]


@pytest.fixture()
def duckdb_table(tmp_path):
    reset_connection_for_tests(str(tmp_path / "warehouse.duckdb"))
    from app.sql.executor import run_raw

    run_raw(
        "CREATE OR REPLACE TABLE orders (order_id VARCHAR, order_date DATE, amount DOUBLE, "
        "region VARCHAR, category VARCHAR, status VARCHAR)"
    )
    values = ", ".join(
        f"('{r[0]}', DATE '{r[1]}', {r[2]}, '{r[3]}', '{r[4]}', '{r[5]}')" for r in SAMPLE_ROWS
    )
    run_raw(f"INSERT INTO orders VALUES {values}")
    yield "orders"


@pytest.fixture()
def schema():
    return {"orders": ["order_id", "order_date", "amount", "region", "category", "status"]}


@pytest.fixture()
def repo():
    from app.db.mongo import in_memory_repository

    return in_memory_repository()
