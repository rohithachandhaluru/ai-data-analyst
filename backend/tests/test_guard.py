import pytest

from app.sql.guard import SqlRejected, enforce_row_limit, validate

ACCEPTED = [
    "SELECT region, sum(amount) AS revenue FROM orders GROUP BY region",
    "SELECT * FROM orders WHERE status = 'completed' ORDER BY amount DESC LIMIT 10",
    "WITH monthly AS (SELECT date_trunc('month', order_date) AS m, sum(amount) AS rev "
    "FROM orders GROUP BY 1) SELECT m, rev FROM monthly ORDER BY m",
    "SELECT region, sum(amount) FILTER (WHERE status = 'completed') AS rev FROM orders GROUP BY region",
    "SELECT o.region, count(*) FROM orders o WHERE o.amount > (SELECT avg(amount) FROM orders) GROUP BY 1",
    "SELECT region, category, sum(amount) AS rev FROM orders GROUP BY GROUPING SETS ((region), (region, category))",
    "SELECT region, rev, rev - lag(rev) OVER (ORDER BY region) AS delta FROM "
    "(SELECT region, sum(amount) AS rev FROM orders GROUP BY region)",
]

REJECTED = [
    ("DROP TABLE orders", "SELECT"),
    ("DELETE FROM orders", "SELECT"),
    ("UPDATE orders SET amount = 0", "SELECT"),
    ("INSERT INTO orders VALUES ('x')", "SELECT"),
    ("CREATE TABLE t AS SELECT 1", "SELECT"),
    ("SELECT * FROM orders; DROP TABLE orders", "one statement"),
    ("SELECT * FROM read_csv('/etc/passwd')", "not allowed"),
    ("SELECT * FROM read_parquet('s3://bucket/x.parquet')", "not allowed"),
    ("COPY orders TO '/tmp/leak.csv'", "SELECT"),
    ("ATTACH '/tmp/other.db' AS other", "SELECT"),
    ("PRAGMA database_list", "SELECT"),
    ("INSTALL httpfs", "SELECT"),
    ("SELECT getenv('HOME')", "not allowed"),
    ("SELECT * FROM customers", "Unknown table"),
    ("SELECT margin FROM orders", "Unknown column"),
    ("SELECT * FROM other_db.main.orders", "Cross-database"),
    ("SELECT 1", "must read from a loaded table"),
    ("", "Empty"),
]


@pytest.mark.parametrize("sql", ACCEPTED)
def test_accepts_read_only_analytics(sql, schema):
    result = validate(sql, schema)
    assert "orders" in result.tables


@pytest.mark.parametrize("sql,fragment", REJECTED)
def test_rejects_unsafe_or_ungrounded(sql, fragment, schema):
    with pytest.raises(SqlRejected) as err:
        validate(sql, schema)
    assert fragment.lower() in str(err.value).lower()


def test_rejection_message_lists_available_columns(schema):
    with pytest.raises(SqlRejected) as err:
        validate("SELECT profit FROM orders", schema)
    assert "amount" in str(err.value)


def test_cte_names_are_not_treated_as_unknown_tables(schema):
    sql = "WITH x AS (SELECT region FROM orders) SELECT region FROM x"
    assert validate(sql, schema).tables == {"orders"}


def test_output_aliases_are_allowed_downstream(schema):
    sql = (
        "WITH t AS (SELECT region, sum(amount) AS rev FROM orders GROUP BY region) "
        "SELECT region, rev FROM t WHERE rev > 100"
    )
    validate(sql, schema)


def test_row_limit_wraps_the_statement():
    wrapped = enforce_row_limit("SELECT 1", 25)
    assert wrapped.strip().endswith("LIMIT 25")
