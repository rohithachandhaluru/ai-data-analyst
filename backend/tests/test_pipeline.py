import pandas as pd
import pytest

from app.charts.builder import ChartError, build_chart
from app.ingest.clean import clean_column_names, coerce_types
from app.ingest.pipeline import ingest_file
from app.ingest.reader import IngestError, detect_delimiter, read_any
from app.sql.executor import SqlExecutionError, run_guarded, run_raw
from app.sql.guard import SqlRejected


def test_guarded_query_returns_rows(duckdb_table, schema):
    result = run_guarded("SELECT region, sum(amount) AS rev FROM orders GROUP BY region", schema)
    assert set(result.columns) == {"region", "rev"}
    assert dict(result.rows)["South"] == pytest.approx(365.0)


def test_guarded_query_enforces_row_cap(duckdb_table, schema):
    result = run_guarded("SELECT * FROM orders", schema, max_rows=3)
    assert result.row_count == 3
    assert result.truncated is True


def test_guarded_query_rejects_writes(duckdb_table, schema):
    with pytest.raises(SqlRejected):
        run_guarded("DELETE FROM orders", schema)


def test_execution_error_is_surfaced(duckdb_table, schema):
    with pytest.raises(SqlExecutionError):
        run_guarded("SELECT sum(region) FROM orders", schema)


def test_column_name_cleaning_preserves_originals():
    names, mapping = clean_column_names([" Amount (USD) ", "Order ID", "Order ID", "2024"])
    assert names == ["amount_usd", "order_id", "order_id_2", "c_2024"]
    assert mapping["amount_usd"] == " Amount (USD) "


def test_numeric_coercion_records_failures():
    frame = pd.DataFrame({"amount": ["$1,200.50", "900", "pending", "300", "450", "(50)"]})
    out, notes = coerce_types(frame, {"amount": "Amount"}, numeric_threshold=0.8)
    note = notes[0]
    assert note.action == "numeric"
    assert note.failed == 1
    assert note.failure_examples == ["pending"]
    assert out["amount"].iloc[0] == pytest.approx(1200.5)
    assert out["amount"].iloc[5] == pytest.approx(-50.0)


def test_identifier_column_is_not_coerced_to_number():
    frame = pd.DataFrame({"order_id": ["ORD-1", "ORD-2", "ORD-3"]})
    _, notes = coerce_types(frame, {})
    assert notes[0].action == "kept_text"


def test_date_coercion_records_failures():
    frame = pd.DataFrame({"order_date": ["2024-01-05", "2024-02-30", "2024-03-11", "unknown", "2024-04-01"]})
    _, notes = coerce_types(frame, {})
    assert notes[0].action == "date"
    assert notes[0].failed == 2


def test_mostly_text_column_stays_text():
    frame = pd.DataFrame({"code": ["12", "13", "abc", "def", "ghi"]})
    out, notes = coerce_types(frame, {})
    assert notes[0].action == "kept_text"
    assert out["code"].dtype == object


def test_delimiter_sniffing():
    assert detect_delimiter("a;b;c\n1;2;3\n4;5;6") == ";"
    assert detect_delimiter("a\tb\tc\n1\t2\t3") == "\t"


def test_headerless_csv_gets_generated_names(tmp_path):
    path = tmp_path / "raw.csv"
    path.write_text("1,alpha,10.5\n2,beta,11.5\n3,gamma,12.5\n")
    read = read_any(path)
    assert read.header_detected is False
    assert list(read.frame.columns) == ["column_1", "column_2", "column_3"]


def test_latin1_csv_is_decoded(tmp_path):
    path = tmp_path / "latin.csv"
    path.write_bytes(b"region,city\nSouth,M\xfcnchen\nNorth,K\xf6ln\n")
    read = read_any(path)
    assert read.encoding in {"latin-1", "iso-8859-1", "windows-1252"}
    assert read.frame.shape == (2, 2)


def test_unsupported_extension_is_rejected(tmp_path):
    path = tmp_path / "notes.txt"
    path.write_text("hello")
    with pytest.raises(IngestError):
        read_any(path)


def test_excel_sheet_selection(tmp_path):
    path = tmp_path / "book.xlsx"
    with pd.ExcelWriter(path) as writer:
        pd.DataFrame({"a": [1, 2], "b": ["x", "y"]}).to_excel(writer, sheet_name="small", index=False)
        pd.DataFrame({"c": range(30), "d": list("ab" * 15)}).to_excel(
            writer, sheet_name="big", index=False
        )
    assert read_any(path).sheet == "big"
    assert list(read_any(path, "small").frame.columns) == ["a", "b"]


def test_end_to_end_ingestion_and_profile(tmp_path, duckdb_table):
    path = tmp_path / "messy.csv"
    path.write_text(
        "Order ID; Amount (USD) ;Customer Region;Order Date;Currency\n"
        "ORD-1;$100.00;South;2024-01-05;USD\n"
        "ORD-2;$250.50;North;2024-01-06;USD\n"
        "ORD-3;n/a;South;2024-02-07;USD\n"
        "ORD-4;$99.00;South;bad-date;USD\n"
    )
    outcome = ingest_file(path, "messy_table")
    assert outcome["delimiter"] == ";"
    profile = outcome["profile"]
    assert profile["row_count"] == 4
    by_name = {column["name"]: column for column in profile["columns"]}
    assert by_name["amount_usd"]["semantic_type"] == "numeric"
    assert by_name["amount_usd"]["null_count"] == 1
    assert by_name["customer_region"]["semantic_type"] == "categorical"
    assert by_name["order_date"]["semantic_type"] == "date"
    assert any(flag["kind"] == "constant_column" for flag in profile["quality_flags"])
    coercions = {note["column"]: note for note in outcome["coercions"]}
    assert coercions["amount_usd"]["failed"] == 0
    assert by_name["amount_usd"]["null_count"] == 1
    assert coercions["order_date"]["failed"] == 1


def test_duplicate_rows_are_flagged(tmp_path):
    path = tmp_path / "dupes.csv"
    path.write_text("a,b\n1,x\n1,x\n2,y\n")
    profile = ingest_file(path, "dupe_table")["profile"]
    assert profile["duplicate_rows"] == 1


def _result():
    return {
        "result_id": "r1",
        "columns": ["month", "revenue", "region"],
        "rows": [["2024-02", 100.0, "South"], ["2024-03", 60.0, "South"], ["2024-03", 40.0, "North"]],
    }


def test_chart_spec_is_built_from_stored_rows():
    chart = build_chart(_result(), "bar", "month", "revenue")
    assert chart["spec"]["data"][0]["y"] == [100.0, 60.0, 40.0]
    assert chart["spec"]["data"][0]["type"] == "bar"


def test_chart_series_splits_traces():
    chart = build_chart(_result(), "line", "month", "revenue", series="region")
    names = {trace["name"] for trace in chart["spec"]["data"]}
    assert names == {"South", "North"}


def test_chart_rejects_unknown_column():
    with pytest.raises(ChartError):
        build_chart(_result(), "bar", "month", "profit")


def test_chart_rejects_unknown_type():
    with pytest.raises(ChartError):
        build_chart(_result(), "sankey", "month", "revenue")
